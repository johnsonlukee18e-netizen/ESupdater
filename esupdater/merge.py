"""Builds and applies an update plan: package -> existing installation, keeping user settings."""
from __future__ import annotations

import os
import re
import shutil
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import backup, formats
from .install import inspect, package_root, read_airac
from .ownership import Ownership, is_protected, sha
from .state import State

ADD, UPDATE, MERGE, KEEP, REMOVE = "add", "update", "merge", "keep", "remove"

LABELS = {
    ADD: "Nowy",
    UPDATE: "Zaktualizuj",
    MERGE: "Scal",
    KEEP: "Zostaw mój",
    REMOVE: "Usuń",
}

# settings files made of key:value lines
KV_FILES = re.compile(r"/settings/[^/]+/(screen|[^/]*general)\.txt$")
PLUGIN_SETTINGS = re.compile(r"/settings/[^/]+/plugins\.txt$")

BASELINE_MAX = 2_000_000


def merge_settings(rel: str, user: str, new: str, base: str | None) -> str | None:
    """Merge of a EuroScope settings file; None if this file cannot be merged."""
    low = "/" + rel.lower()
    if KV_FILES.search(low):
        return formats.merge_kv(user, new, base)
    if PLUGIN_SETTINGS.search(low):
        return formats.merge_plugin_settings(user, new, base)
    if "/settings/" in low and base is not None and all(map(formats.is_list, (user, new, base))):
        return formats.merge_list(user, new, base)
    return None


_read = formats.read


def _same_file(a: Path, b: Path) -> bool:
    if a.suffix.lower() in formats.TEXT_KINDS:
        return formats.same_text(a.read_bytes(), b.read_bytes())
    return a.stat().st_size == b.stat().st_size and sha(a) == sha(b)


@dataclass
class Action:
    rel: str
    kind: str
    choices: list[str] = field(default_factory=list)
    note: str = ""
    # content generators per kind (None => copy the package file / do nothing)
    content: dict[str, Callable[[], bytes]] = field(default_factory=dict, repr=False)

    @property
    def needs_attention(self) -> bool:
        return len(self.choices) > 1


@dataclass
class Plan:
    install: Path
    pkg: Path
    actions: list[Action]
    new_sector: str
    unchanged: int
    airac: tuple[str | None, int | None]

    def counts(self) -> dict[str, int]:
        c: dict[str, int] = {}
        for a in self.actions:
            c[a.kind] = c.get(a.kind, 0) + 1
        return c


def _built(dll: Path) -> int:
    """When a DLL was linked (from its PE header). Most plugins carry no version number at all.
    0 if unknown – reproducible builds put a hash there, which rarely looks like a sane date."""
    try:
        with open(dll, "rb") as f:
            head = f.read(4096)
        at = struct.unpack_from("<I", head, 0x3C)[0]
        stamp = struct.unpack_from("<I", head, at + 8)[0] if head[at:at + 4] == b"PE\0\0" else 0
    except (OSError, struct.error):
        return 0
    return stamp if 946_684_800 < stamp < time.time() + 86_400 else 0


def _files(root: Path) -> dict[str, Path]:
    out = {}
    for p in root.rglob("*"):
        if p.is_file():
            out[p.relative_to(root).as_posix()] = p
    return out


def build_plan(install: Path, extracted: Path, state: State) -> Plan:
    pkg = package_root(extracted)
    own = Ownership(install, state)

    pfiles = _files(pkg)
    new_scts = [r for r in pfiles if "/" not in r and r.lower().endswith(".sct")]
    if len(new_scts) != 1:
        raise ValueError(f"Oczekiwano jednego pliku .sct w paczce, znaleziono {len(new_scts)}.")
    new_sct = new_scts[0]
    stem_new = new_sct[:-4]

    cur = inspect(install)
    old_stem = cur.sector.stem if cur.sector else None

    sector_abs = str(install / new_sct)

    def exists_after(value: str) -> bool:
        rel = value.replace("\\", "/").lstrip("/")
        return (install / rel).exists() or (pkg / rel).exists()

    def base_text(rel: str) -> str | None:
        b = own.shipped(rel)
        return _read(b) if b else None

    prev_pkg_plugins: dict[str, list[str]] = state.peek(install).get("pkg_prf_plugins", {})

    def prf_content(user_p: Path, new_p: Path | None, name: str) -> Callable[[], bytes]:
        def gen() -> bytes:
            user = _read(user_p)
            new = _read(new_p) if new_p else user
            sector_val = "\\" + new_sct
            if new_p:
                for ln in formats.split_lines(new):
                    p = ln.split("\t")
                    if len(p) >= 3 and p[0] == "Settings" and p[1] == "sector":
                        sector_val = p[2]
            only = None
            if name in prev_pkg_plugins and new_p:
                only = formats.prf_plugins(new) - set(prev_pkg_plugins[name])
            return formats.merge_prf(user, new, sector_val, exists_after, only).encode(formats.ENC)
        return gen

    def asr_content(src: Path) -> Callable[[], bytes]:
        return lambda: formats.fix_asr(_read(src), sector_abs, new_sct).encode(formats.ENC)

    actions: list[Action] = []
    unchanged = 0

    # The active runways are in <sector file name>.rwy. EuroScope writes it, packages normally don't
    # contain one, so it has to follow the new name (before the old sector files are removed below).
    new_rwy, old_rwy = stem_new + ".rwy", install / f"{old_stem}.rwy"
    if (old_stem and old_stem.lower() != stem_new.lower() and old_rwy.is_file() and old_rwy.stat().st_size > 0
            and not (install / new_rwy).exists()):
        actions.append(Action(new_rwy, MERGE, note="Aktywne pasy przeniesione", content={MERGE: old_rwy.read_bytes}))

    for rel, src in sorted(pfiles.items()):
        dest = install / rel
        low = rel.lower()
        top = "/" not in rel

        if top and low.endswith(".rwy"):
            if not dest.exists() and not any(a.rel.lower() == low for a in actions):
                actions.append(Action(rel, ADD))
            continue

        if low.endswith(".prf"):
            if dest.exists():
                actions.append(Action(rel, MERGE, [MERGE, UPDATE],
                                      "Twój profil, nowy sektor",
                                      {MERGE: prf_content(dest, src, rel)}))
            else:
                actions.append(Action(rel, ADD))
            continue

        if not dest.exists():
            if low.endswith(".asr"):
                actions.append(Action(rel, ADD, content={ADD: asr_content(src)}))
            else:
                actions.append(Action(rel, ADD))
            continue

        if low.endswith(".asr"):
            if own.asr_modified(rel, dest):
                actions.append(Action(rel, MERGE, [MERGE, UPDATE],
                                      "Twój widok, nowy sektor",
                                      {MERGE: asr_content(dest), UPDATE: asr_content(src)}))
            else:
                if formats.same_text(asr_content(src)(), dest.read_bytes()):
                    unchanged += 1
                else:
                    actions.append(Action(rel, UPDATE, content={UPDATE: asr_content(src)}))
            continue

        if _same_file(dest, src):
            unchanged += 1
            continue

        if top and (low.endswith(".sct") or low.endswith(".ese")):
            actions.append(Action(rel, UPDATE))
            continue

        if not own.file_modified(rel, dest):
            actions.append(Action(rel, UPDATE))
            continue

        # user changed this file
        if own.as_shipped(rel, src):
            unchanged += 1           # vACC didn't touch it – nothing to do, keep user's
            continue

        if low in own.github:
            if _built(src) > _built(dest) > 0:
                actions.append(Action(rel, UPDATE, [UPDATE, KEEP], "Nowszy niż Twój z GitHuba"))
            else:
                actions.append(Action(rel, KEEP, [KEEP, UPDATE], "Twój z GitHuba"))
            continue
        if is_protected(rel):
            actions.append(Action(rel, KEEP, [KEEP, UPDATE], "Plik osobisty"))
            continue

        text = merge_settings(rel, _read(dest), _read(src), base_text(rel)) if low.endswith(".txt") else None
        if text is not None:
            actions.append(Action(rel, MERGE, [MERGE, KEEP, UPDATE], "Twoje wartości + nowe od vACC",
                                  {MERGE: (lambda t=text: t.encode(formats.ENC))}))
            continue

        if low.endswith(".json"):
            # JSON is UTF-8 (not ANSI like the ES files)
            def rj(p: Path) -> str:
                return formats.read(p, "utf-8-sig")
            b = own.shipped(rel)
            try:
                merged = formats.merge_json(rj(dest), rj(src), rj(b) if b else None).encode("utf-8")
                actions.append(Action(rel, MERGE, [MERGE, KEEP, UPDATE], "Twoje wartości + nowe od vACC",
                                      {MERGE: (lambda m=merged: m)}))
            except ValueError:  # also UnicodeDecodeError
                actions.append(Action(rel, KEEP, [KEEP, UPDATE], "Zmieniony przez Ciebie"))
            continue

        actions.append(Action(rel, KEEP, [KEEP, UPDATE], "Zmieniony przez Ciebie i przez vACC"))

    # old sector files that the new package replaces
    pkg_top = {r.lower() for r in pfiles if "/" not in r}
    for p in sorted(install.iterdir()):
        if p.is_file() and p.suffix.lower() in (".sct", ".ese", ".rwy") and p.name.lower() not in pkg_top:
            if p.stem.lower() != stem_new.lower():
                actions.append(Action(p.name, REMOVE, note="Stary sektor"))

    # the user's own profiles / views that the package doesn't know about
    for p in sorted(install.glob("*.prf")):
        if p.name not in pfiles:
            actions.append(Action(p.name, MERGE, [MERGE, KEEP], "Twój profil, nowy sektor",
                                  {MERGE: prf_content(p, None, p.name)}))
    for p in sorted(install.rglob("*.asr")):
        rel = p.relative_to(install).as_posix()
        if rel not in pfiles:
            actions.append(Action(rel, MERGE, [MERGE, KEEP], "Twój widok, nowy sektor",
                                  {MERGE: asr_content(p)}))

    # drop generated results that say the same as what is already there
    kept: list[Action] = []
    for a in actions:
        gen = a.content.get(a.kind)
        dest = install / a.rel
        if gen and a.kind in (MERGE, UPDATE) and dest.exists() and formats.same_text(gen(), dest.read_bytes()):
            unchanged += 1
            continue
        kept.append(a)

    return Plan(install, pkg, kept, new_sct, unchanged, read_airac(pkg))


def write_file(dest: Path, data: bytes | None, src: Path | None = None) -> None:
    """Writes data (or a copy of src) so that a crash never leaves a half-written file behind."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".esu-tmp")
    try:
        if data is not None:
            tmp.write_bytes(data)
        else:
            shutil.copy2(src, tmp)
        os.replace(tmp, dest)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def apply_plan(plan: Plan, state: State, progress: Callable[[int, int, str], None] | None = None,
               package_label: str = "", package_id: str = "") -> Path:
    """Creates a backup, applies all actions, records the new baseline. Returns the backup path.
    If anything fails, the installation is restored from the backup."""
    install, pkg = plan.install, plan.pkg
    total = len(plan.actions)
    pfiles = _files(pkg)

    # untouched files of the previous package that this one no longer has: still the vACC's, not the user's
    own, shipped_now = Ownership(install, state), {rel.lower() for rel in pfiles}
    dropped = [rel for rel in sorted({*own.manifest, *own.leftovers} - shipped_now)
               if (install / rel).is_file()
               and not (own.asr_modified if rel.endswith(".asr") else own.file_modified)(rel, install / rel)]

    def prog(i, msg):
        if progress:
            progress(i, total, msg)

    prog(0, "Tworzenie kopii zapasowej…")
    bk = backup.create(install, f"Przed aktualizacją do {package_label or plan.new_sector}")

    try:
        for i, a in enumerate(plan.actions, 1):
            prog(i, a.rel)
            dest = install / a.rel
            if a.kind == REMOVE:
                if dest.exists():
                    dest.unlink()
                continue
            if a.kind == KEEP:
                continue
            gen = a.content.get(a.kind)
            data = gen() if gen else None
            write_file(dest, data, pkg / a.rel)
    except Exception:
        prog(total, "Błąd – przywracanie kopii…")
        backup.restore(bk, install)
        raise

    # remember what the vACC shipped this time
    inst = state.inst(install)
    manifest = {}
    base_dir = state.baseline_dir(install)
    if base_dir.exists():
        shutil.rmtree(base_dir, ignore_errors=True)
    prf_plugins = {}
    for rel, p in pfiles.items():
        manifest[rel] = sha(p)
        if p.suffix.lower() in formats.TEXT_KINDS and p.stat().st_size <= BASELINE_MAX:
            t = base_dir / rel
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, t)
        if p.suffix.lower() == ".prf":
            prf_plugins[rel] = sorted(formats.prf_plugins(_read(p)))
    # kept/merged files differ from these hashes, so next time they're recognised as the user's
    inst["manifest"] = manifest
    inst["leftovers"] = {rel: sha(install / rel) for rel in dropped if (install / rel).is_file()}
    inst["pkg_prf_plugins"] = prf_plugins
    inst["package"] = package_id  # "2612/01 v1" for AeroNav downloads, "" for a manually loaded ZIP
    inst["sector"] = plan.new_sector
    state.save()
    prog(total, "Gotowe")
    return bk
