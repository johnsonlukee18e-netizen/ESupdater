"""EuroScope plugin updates from GitHub releases."""
from __future__ import annotations

import ctypes
import hashlib
import io
import json
import re
import time
import zipfile
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

import requests

from . import backup, formats
from .merge import write_file
from .paths import app_data, resource, sub
from .state import State

UA = "ESUpdater/1.0"
API = "https://api.github.com"
CACHE_TTL = 30 * 60
DISPLAYS = ("Ground Radar display", "Standard ES radar screen")


@dataclass
class PluginSpec:
    name: str
    repo: str
    dll: str
    asset: str
    prerelease: bool = False
    optional: bool = False     # not part of the sector package; offered even if it isn't installed


@dataclass
class PluginStatus:
    spec: PluginSpec
    present: bool
    installed: str | None      # version string or None when unknown
    latest: str | None
    published: str | None
    asset_url: str | None
    asset_name: str | None
    error: str | None = None

    @property
    def update_available(self) -> bool:
        if not self.latest or self.error:
            return False
        if not self.present:
            return self.spec.optional
        if self.installed is None:
            return True
        return vkey(self.latest) > vkey(self.installed)


def load_specs() -> list[PluginSpec]:
    """Our list plus plugins the user added in %LOCALAPPDATA%\\ESUpdater\\plugins.json."""
    rows = json.loads(resource("plugins.json").read_text("utf-8"))["plugins"]
    own = app_data() / "plugins.json"
    if own.exists():
        try:
            known = {p["name"].lower() for p in rows}
            rows += [p for p in json.loads(own.read_text("utf-8"))["plugins"] if p["name"].lower() not in known]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return [PluginSpec(p["name"], p["repo"], p["dll"], p["asset"], bool(p.get("prerelease")), bool(p.get("optional")))
            for p in rows]


def vkey(v: str) -> tuple:
    s = v.strip().lstrip("vV")
    m = re.match(r"(\d+(?:\.\d+)*)(.*)", s)
    if not m:
        return (0,)
    nums = [int(x) for x in m.group(1).split(".")][:4]
    nums += [0] * (4 - len(nums))
    final = 0 if re.search(r"(rc|pre|beta|alpha|dev)", m.group(2), re.I) else 1
    return tuple(nums) + (final,)


def file_version(path: Path) -> str | None:
    """FileVersion from the DLL's version resource (Windows only)."""
    try:
        ver = ctypes.windll.version
    except (AttributeError, OSError):
        return None
    size = ver.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        return None
    buf = ctypes.create_string_buffer(size)
    if not ver.GetFileVersionInfoW(str(path), 0, size, buf):
        return None
    p = ctypes.c_void_p()
    n = wintypes.UINT()
    if not ver.VerQueryValueW(buf, "\\", ctypes.byref(p), ctypes.byref(n)) or not n.value:
        return None
    vals = ctypes.cast(p, ctypes.POINTER(wintypes.DWORD * 13)).contents
    ms, ls = vals[2], vals[3]
    parts = [ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF]
    def string(lang, key):
        sp = ctypes.c_wchar_p()
        if ver.VerQueryValueW(buf, f"\\StringFileInfo\\{lang}\\{key}", ctypes.byref(sp), ctypes.byref(n)) and sp.value:
            return sp.value.strip()
        return None

    langs = []
    tp = ctypes.c_void_p()
    if ver.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(tp), ctypes.byref(n)) and n.value >= 4:
        pairs = ctypes.cast(tp, ctypes.POINTER(wintypes.WORD * (n.value // 2))).contents
        langs = [f"{pairs[i]:04x}{pairs[i + 1]:04x}" for i in range(0, len(pairs) - 1, 2)]
    for lang in langs + ["040904b0", "040904e4", "000004b0"]:
        prod = string(lang, "ProductName") or ""
        if prod.startswith("TODO"):
            return None  # Visual Studio template resource – the number means nothing
        fv = string(lang, "FileVersion")
        if fv:
            return fv  # keeps suffixes like -rc1
    while len(parts) > 3 and parts[-1] == 0:
        parts.pop()
    return ".".join(map(str, parts))


def _get_json(url: str, cache_name: str):
    cf = sub("cache") / cache_name
    if cf.exists() and time.time() - cf.stat().st_mtime < CACHE_TTL:
        return json.loads(cf.read_text("utf-8"))
    r = requests.get(url, headers={"User-Agent": UA, "Accept": "application/vnd.github+json"}, timeout=20)
    if r.status_code == 403 and "rate limit" in r.text.lower():
        if cf.exists():
            return json.loads(cf.read_text("utf-8"))
        raise RuntimeError("Limit zapytań GitHub wyczerpany – spróbuj za godzinę.")
    r.raise_for_status()
    data = r.json()
    cf.write_text(json.dumps(data), "utf-8")
    return data


def latest_release(spec: PluginSpec) -> dict | None:
    key = spec.repo.replace("/", "_")
    if spec.prerelease:
        rels = _get_json(f"{API}/repos/{spec.repo}/releases?per_page=10", f"gh_{key}_all.json")
        rels = [r for r in rels if not r.get("draft")]
        return rels[0] if rels else None
    return _get_json(f"{API}/repos/{spec.repo}/releases/latest", f"gh_{key}_latest.json")


def _asset_bytes(url: str, name: str, tag: str, repo: str) -> bytes:
    d = sub("cache") / "plugins" / repo.replace("/", "_") / re.sub(r"[^\w.\-]", "_", tag)
    d.mkdir(parents=True, exist_ok=True)
    f = d / name
    if not f.exists():
        r = requests.get(url, headers={"User-Agent": UA}, timeout=120)
        r.raise_for_status()
        f.write_bytes(r.content)
    return f.read_bytes()


def dlls_from_asset(data: bytes, asset_name: str, target_name: str) -> dict[str, bytes]:
    """{filename: bytes} of binaries to install: the main DLL plus, for zips, sibling DLLs and
    debug symbols (.pdb). Never config files."""
    if asset_name.lower().endswith(".dll"):
        return {target_name: data}
    out: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for n in z.namelist():
            base = n.rsplit("/", 1)[-1]
            if base.lower().endswith((".dll", ".pdb")):
                out[target_name if base.lower() == target_name.lower() else base] = z.read(n)
    if target_name not in out:
        raise RuntimeError(f"W {asset_name} nie ma pliku {target_name}")
    return out


def check(install: Path, state: State, spec: PluginSpec) -> PluginStatus:
    dll = install / spec.dll
    present = dll.exists()
    st = PluginStatus(spec, present, None, None, None, None, None)
    if not present and not spec.optional:
        return st
    cur_sha = ""
    if present:
        cur_sha = hashlib.sha256(dll.read_bytes()).hexdigest()
        rec = state.peek(install).get("plugins", {}).get(spec.name)
        if rec and rec.get("sha") == cur_sha:
            st.installed = rec.get("tag")
        else:
            st.installed = file_version(dll)
    try:
        rel = latest_release(spec)
    except Exception as e:  # network / rate limit
        st.error = str(e)
        return st
    if not rel:
        st.error = "Brak wydań"
        return st
    st.latest = rel.get("tag_name")
    st.published = (rel.get("published_at") or "")[:10]
    for a in rel.get("assets", []):
        if re.search(spec.asset, a["name"], re.I):
            st.asset_url, st.asset_name = a["browser_download_url"], a["name"]
            break
    if not st.asset_url:
        st.error = "Wydanie bez pliku DLL"
        return st
    if present and st.installed is None:
        # no version info inside the DLL – compare with the released binary
        try:
            files = dlls_from_asset(_asset_bytes(st.asset_url, st.asset_name, st.latest, spec.repo),
                                    st.asset_name, dll.name)
            if hashlib.sha256(files[dll.name]).hexdigest() == cur_sha:
                st.installed = st.latest
        except Exception as e:
            st.error = f"Nie udało się pobrać wydania: {e}"
    return st


def install_updates(install: Path, state: State, sts: list[PluginStatus]) -> Path:
    """Replaces only binaries (configs stay untouched); a plugin that wasn't there yet is also added
    to every profile. One backup for the whole batch;
    if anything fails the folder is restored. Returns the backup path."""
    prepared = []
    for st in sts:  # download everything first – no half-done state because of the network
        dll = install / st.spec.dll
        data = _asset_bytes(st.asset_url, st.asset_name, st.latest, st.spec.repo)
        prepared.append((st, dll, dlls_from_asset(data, st.asset_name, dll.name)))
    names = ", ".join(f"{st.spec.name} {st.latest}" for st in sts)
    bk = backup.create(install, f"Przed aktualizacją pluginów: {names}")
    try:
        for st, dll, files in prepared:
            if not st.present:
                dll.parent.mkdir(parents=True, exist_ok=True)
                for prf in install.glob("*.prf"):
                    write_file(prf, formats.prf_add_plugin(formats.read(prf), "\\" + st.spec.dll.replace("/", "\\"),
                                                           DISPLAYS).encode(formats.ENC))
            for name, content in files.items():
                target = dll.parent / name
                if name != dll.name and not target.exists():
                    continue  # only refresh helper files that are already there
                tmp = target.with_name(target.name + ".esu-tmp")
                tmp.write_bytes(content)
                tmp.replace(target)
    except Exception:
        backup.restore(bk, install)
        raise
    plugs = state.inst(install).setdefault("plugins", {})
    for st, dll, files in prepared:
        plugs[st.spec.name] = {"tag": st.latest, "sha": hashlib.sha256(files[dll.name]).hexdigest(),
                               "rel": st.spec.dll}
    state.save()
    return bk
