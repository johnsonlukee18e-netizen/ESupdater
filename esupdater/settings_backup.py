"""Small copies of the user's own EuroScope settings: profiles, views, lists, plugin options.

backup.py keeps the whole folder and can only roll everything back, sector included. A settings
copy holds just what the user set up, so it can be put back onto any newer sector (with the same
merges as an update) or moved to another computer.

EuroScope stores the VATSIM password in its profiles as plain text. It is never copied here; when
a profile is restored, the password of the currently installed profile stays.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath

from . import backup, formats
from .install import inspect
from .merge import merge_settings, write_file
from .ownership import Ownership, is_protected
from .paths import FIR, sub
from .state import State

FORMAT = 1
META = "settings.json"
KEEP_AUTO = 30             # automatic copies; the ones made by hand are never deleted
MAX_FILE = 5_000_000
MAX_TOTAL = 60_000_000

# Kinds of files a copy may contain – never anything executable, so importing a copy from somebody
# else cannot bring in a DLL that EuroScope would load.
_KINDS = {".prf", ".asr", ".txt", ".json", ".xml", ".ini", ".cfg", ".wav", ".cur"}
_NOT_SETTINGS = re.compile(r"(^|/)(logs|documentation)/|(^|/)cdm_data_|\.esu-tmp$|^aeronav_copyright", re.I)

NEW, CHANGED, SAME = "new", "changed", "same"


# ------------------------------------------------------------------ what belongs in a copy
def is_setting(rel: str) -> bool:
    return PurePosixPath(rel).suffix.lower() in _KINDS and not _NOT_SETTINGS.search(rel)


def category(rel: str) -> str:
    low = "/" + rel.lower()
    if low.endswith(".prf"):
        return "Profile"
    if low.endswith(".asr"):
        return "Widoki"
    if "/settings/" in low:
        return "Listy i okna"
    if "/plugins/" in low:
        return "Pluginy"
    return "Inne"


_text = formats.read


def _is_users(own: Ownership, rel: str, p: Path) -> bool:
    low = rel.lower()
    if low.endswith(".prf"):
        shipped = own.shipped(rel)
        return "/" not in rel and (shipped is None or formats.prf_norm(_text(p)) != formats.prf_norm(_text(shipped)))
    if low.endswith(".asr"):
        return own.asr_modified(rel, p)
    if is_protected(rel):  # e.g. the Hoppie code: the package ships it empty
        return p.stat().st_size > 0 and not own.as_shipped(rel, p)
    return own.file_modified(rel, p)


def users_files(install: Path, state: State) -> list[str]:
    own = Ownership(install, state)
    out = []
    for p in install.rglob("*"):
        rel = p.relative_to(install).as_posix()
        if is_setting(rel) and p.is_file() and p.stat().st_size <= MAX_FILE and _is_users(own, rel, p):
            out.append(rel)
    return sorted(out)


# ------------------------------------------------------------------ private data
_PRIVATE = r"(?:password|token|secret|hoppie|api_?key)"
_PRIVATE_NAME = re.compile(_PRIVATE, re.I)
_PRIVATE_LINE = re.compile(rf"^(\S*{_PRIVATE}[^\s=:]*\s*[=:])[^\r\n]*", re.I | re.M)          # key=value, a:b:value
_PRIVATE_JSON = re.compile(rf'("[^"\n]*{_PRIVATE}[^"\n]*"\s*:\s*)"(?:[^"\\]|\\.)*"', re.I)
_ASR_FOLDER = re.compile(r"^(SECTORFILE:)[^\r\n]*[\\/]", re.M)
_PRIVATE_XML = re.compile(rf'(\b\w*(?:{_PRIVATE}|user|host)\w*\s*=\s*)"[^"]*"', re.I)


def _without_password(rel: str, data: bytes) -> bytes:
    if not rel.lower().endswith(".prf"):
        return data
    return formats.prf_drop(data.decode(formats.ENC), lambda section, key: section == "LastSession"
                            and key.lower() == "password").encode(formats.ENC)


def _without_home(text: str) -> str:
    """C:\\Users\\<name>\\... would give away the Windows user name."""
    home = str(Path.home())
    for spelled in (home, home.replace("\\", "\\\\"), home.replace("\\", "/")):
        text = re.sub(re.escape(spelled), "%USERPROFILE%", text, flags=re.I)
    return text


def _for_sharing(rel: str, data: bytes) -> bytes | None:
    """None: leave the file out. Removes who the user is (login, name, CID) and their access codes."""
    low = rel.lower()
    if _PRIVATE_NAME.search(PurePosixPath(low).name):
        return None
    if low.endswith((".wav", ".cur")):
        return data
    text = data.decode(formats.ENC)
    if low.endswith(".prf"):
        text = formats.prf_drop(text, lambda section, key: section == "LastSession")
    elif low.endswith(".asr"):
        text = _ASR_FOLDER.sub(r"\1", text)  # the full path is filled in again when restoring
    elif low.endswith(".json"):
        text = _PRIVATE_JSON.sub(r'\1""', text)
    elif low.endswith(".xml"):
        text = _PRIVATE_XML.sub(r'\1""', text)
    else:
        text = _PRIVATE_LINE.sub(r"\1", text)
    return _without_home(text).encode(formats.ENC)


# ------------------------------------------------------------------ making copies
@dataclass
class Copy:
    path: Path
    created: datetime
    reason: str
    airac: str
    files: int
    size: int
    auto: bool


@dataclass
class Contents:
    meta: dict
    files: dict[str, bytes]                                    # as the user had them
    shipped: dict[str, bytes] = field(default_factory=dict)    # the vACC's version at that time, for merging


def folder(install: Path) -> Path:
    h = hashlib.sha1(str(install.resolve()).lower().encode()).hexdigest()[:10]
    d = sub("settings") / h
    d.mkdir(parents=True, exist_ok=True)
    return d


def read_settings(install: Path, state: State, private: bool = True) -> Contents:
    """private=False leaves out everything that identifies the user or gives access to something."""
    own = Ownership(install, state)
    files: dict[str, bytes] = {}
    shipped: dict[str, bytes] = {}
    for rel in users_files(install, state):
        data = _without_password(rel, (install / rel).read_bytes())
        if not private:
            data = _for_sharing(rel, data)
            if data is None:
                continue
        files[rel] = data
        base = own.shipped(rel)
        if base and (rel.lower().endswith((".prf", ".json")) or "/settings/" in "/" + rel.lower()):
            shipped[rel] = base.read_bytes()
    info = inspect(install)
    return Contents({"format": FORMAT, "fir": FIR, "created": datetime.now().isoformat(timespec="seconds"),
                     "airac": info.label, "private": private, "files": len(files), "print": _fingerprint(files)},
                    files, shipped)


def _fingerprint(files: dict[str, bytes]) -> str:
    """Changes only when a setting does: not with the last callsign, recently opened views, or
    the sector file that views point to."""
    h = hashlib.sha256()
    for rel, data in sorted(files.items()):
        low, lines = rel.lower(), None
        if low.endswith(".prf"):
            lines = formats.prf_norm(data.decode(formats.ENC), ignore=("LastSession", "RecentFiles"))
        elif low.endswith(".asr"):
            lines = formats.asr_norm(data.decode(formats.ENC))
        if lines is not None:
            data = "\n".join(lines).encode(formats.ENC)
        elif PurePosixPath(low).suffix in formats.TEXT_KINDS:
            data = data.replace(b"\r\n", b"\n")
        h.update(low.encode() + b"\0" + hashlib.sha256(data).digest())
    return h.hexdigest()


def write_copy(c: Contents, target: Path, reason: str, auto: bool = False) -> Path:
    tmp = target.with_name(target.name + ".part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(META, json.dumps({**c.meta, "reason": reason, "auto": auto}, indent=1, ensure_ascii=False))
        for rel, data in c.files.items():
            z.writestr(f"user/{rel}", data)
        for rel, data in c.shipped.items():
            z.writestr(f"shipped/{rel}", data)
    os.replace(tmp, target)
    return target


def create(install: Path, state: State, reason: str, auto: bool = False, only_if_changed: bool = False) -> Path | None:
    """None if there is nothing to copy, or nothing new since the last copy (only_if_changed)."""
    c = read_settings(install, state)
    if not c.files:
        return None
    d = folder(install)
    if only_if_changed:
        last = max(d.glob("*.zip"), default=None)
        if last is not None and _meta(last).get("print") == c.meta["print"]:
            return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target, n = d / f"{stamp}.zip", 2
    while target.exists():
        target, n = d / f"{stamp}-{n}.zip", n + 1
    write_copy(c, target, reason, auto)
    for old in [x for x in list_copies(install) if x.auto][KEEP_AUTO:]:
        try:
            old.path.unlink()
        except OSError:
            pass
    return target


def _meta(path: Path) -> dict:
    try:
        with zipfile.ZipFile(path) as z:
            m = json.loads(z.read(META))
        return m if isinstance(m, dict) else {}
    except (KeyError, ValueError, OSError, zipfile.BadZipFile):
        return {}


def list_copies(install: Path) -> list[Copy]:
    """Newest first. Damaged files are skipped."""
    out = []
    for p in sorted(folder(install).glob("*.zip"), reverse=True):
        m = _meta(p)
        try:
            created = datetime.fromisoformat(m["created"])
        except (KeyError, ValueError, TypeError):
            continue
        out.append(Copy(p, created, str(m.get("reason", "")), str(m.get("airac", "")), int(m.get("files", 0)),
                        p.stat().st_size, bool(m.get("auto"))))
    return out


# ------------------------------------------------------------------ reading and restoring
def _safe(rel: str) -> bool:
    p = PurePosixPath(rel)
    return (bool(p.parts) and not p.is_absolute() and ".." not in p.parts and not re.search(r'[\\:*?"<>|\0]', rel)
            and is_setting(rel) and ("/" in rel or p.suffix.lower() == ".prf"))


def read_copy(path: Path) -> Contents:
    """Raises ValueError (with a message for the user) if this is not a usable settings copy."""
    if not zipfile.is_zipfile(path):
        raise ValueError("To nie jest kopia ustawień.")
    meta = _meta(path)
    if meta.get("format") != FORMAT:
        raise ValueError("To nie jest kopia ustawień albo pochodzi z nowszej wersji programu.")
    if meta.get("fir") != FIR:
        raise ValueError(f"To kopia ustawień innego sektora ({meta.get('fir')}).")
    c = Contents(meta, {})
    with zipfile.ZipFile(path) as z:
        infos = [i for i in z.infolist() if not i.is_dir() and i.filename != META]
        if sum(i.file_size for i in infos) > MAX_TOTAL or any(i.file_size > MAX_FILE for i in infos):
            raise ValueError("Plik jest za duży jak na kopię ustawień.")
        for i in infos:
            where, _, rel = i.filename.partition("/")
            if where not in ("user", "shipped") or not _safe(rel):
                raise ValueError(f"Kopia zawiera niedozwolony plik: {i.filename}")
            (c.files if where == "user" else c.shipped)[rel] = z.read(i)
    return c


@dataclass
class Item:
    rel: str
    status: str        # NEW, CHANGED or SAME
    data: bytes = field(repr=False)
    note: str = ""


def plan_restore(c: Contents, install: Path, state: State) -> list[Item]:
    """What the user's files would look like on top of the sector that is installed now."""
    sector = inspect(install).sector
    if sector is None:
        raise ValueError("W folderze EuroScope nie ma pliku sektora (.sct).")
    own = Ownership(install, state)

    def exists(value: str) -> bool:
        return (install / value.replace("\\", "/").lstrip("/")).exists()

    def restored(rel: str, data: bytes) -> tuple[bytes, str]:
        low, now, then = rel.lower(), own.shipped(rel), c.shipped.get(rel)
        if low.endswith(".asr"):
            return formats.fix_asr(data.decode(formats.ENC), str(sector), sector.name).encode(formats.ENC), ""
        if low.endswith(".prf"):
            user = data.decode(formats.ENC)
            new = _text(now) if now else user
            added = None
            if now and then is not None:
                added = formats.prf_plugins(new) - formats.prf_plugins(then.decode(formats.ENC))
            out = formats.merge_prf(user, new, "\\" + sector.name, exists, added)
            if (install / rel).is_file():
                out = formats.prf_carry(out, _text(install / rel))
            left = formats.prf_plugins(out)
            gone = sorted({x.rsplit("\\", 1)[-1] for x in formats.prf_plugin_paths(user) if x.lower() not in left})
            return out.encode(formats.ENC), ("Brak pluginu: " + ", ".join(gone)) if gone else ""
        # same package file now as then (or unknown): the user's copy fits as it is
        if now is None or (then is not None and formats.same_text(now.read_bytes(), then)):
            return data, ""
        if low.endswith(".txt"):
            text = merge_settings(rel, data.decode(formats.ENC), _text(now),
                                  then.decode(formats.ENC) if then is not None else None)
            if text is not None:
                return text.encode(formats.ENC), ""
        if low.endswith(".json"):
            try:
                return formats.merge_json(data.decode("utf-8-sig"), formats.read(now, "utf-8-sig"),
                                          then.decode("utf-8-sig") if then is not None else None).encode("utf-8"), ""
            except ValueError:  # also UnicodeDecodeError
                pass
        return data, ""

    items = []
    for rel, data in sorted(c.files.items()):
        out, note = restored(rel, data)
        dest = install / rel
        if not dest.is_file():
            status = NEW
        else:
            cur = dest.read_bytes()
            same = formats.same_text(cur, out)
            if not same and rel.lower().endswith(".prf"):  # EuroScope may reorder the lines
                same = formats.prf_norm(cur.decode(formats.ENC)) == formats.prf_norm(out.decode(formats.ENC))
            status = SAME if same else CHANGED
        items.append(Item(rel, status, out, note))
    return items


def apply_restore(items: list[Item], install: Path, label: str) -> Path:
    """Backs up the whole folder first; if a write fails, everything is put back. Returns the backup."""
    bk = backup.create(install, f"Przed przywróceniem ustawień z {label}")
    try:
        for it in items:
            write_file(install / it.rel, it.data)
    except Exception:
        backup.restore(bk, install)
        raise
    return bk
