"""Zip snapshots of the whole sector folder, taken before every change."""
from __future__ import annotations

import json
import os
import re
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .paths import sub

KEEP_LAST = 5
META = "__esupdater__.json"
# not worth backing up (and never deleted on restore)
EXCLUDE = [re.compile(p, re.I) for p in (r"(^|/)logs/", r"\.pdb$", r"\.esu-tmp$")]


def excluded(rel: str) -> bool:
    return any(p.search(rel) for p in EXCLUDE)


@dataclass
class Backup:
    path: Path
    created: datetime
    reason: str
    size: int


def _dir(install: Path) -> Path:
    import hashlib

    h = hashlib.sha1(str(install.resolve()).lower().encode()).hexdigest()[:10]
    d = sub("backups") / h
    d.mkdir(parents=True, exist_ok=True)
    return d


def create(install: Path, reason: str, protect: Path | None = None) -> Path:
    """protect: a backup that must survive pruning (e.g. the one about to be restored)."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = _dir(install) / f"{stamp}.zip"
    n = 2
    while target.exists():  # two snapshots within the same second
        target = _dir(install) / f"{stamp}-{n}.zip"
        n += 1
    tmp = target.with_suffix(".part")
    files = []
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        for p in install.rglob("*"):
            if not p.is_file():
                continue
            rel = p.relative_to(install).as_posix()
            if excluded(rel):
                continue
            z.write(p, rel)
            files.append(rel)
        z.writestr(META, json.dumps({"reason": reason, "created": stamp, "install": str(install), "files": files}))
    os.replace(tmp, target)
    _prune(install, protect)
    return target


def _prune(install: Path, protect: Path | None = None) -> None:
    zips = sorted(_dir(install).glob("*.zip"))
    for old in zips[:-KEEP_LAST]:
        if protect is not None and old.resolve() == protect.resolve():
            continue
        try:
            old.unlink()
        except OSError:
            pass


def list_backups(install: Path) -> list[Backup]:
    out = []
    for z in sorted(_dir(install).glob("*.zip"), reverse=True):
        reason = ""
        try:
            with zipfile.ZipFile(z) as f:
                reason = json.loads(f.read(META)).get("reason", "")
        except (KeyError, zipfile.BadZipFile, ValueError, OSError):
            pass
        try:
            created = datetime.strptime(z.stem[:15], "%Y%m%d-%H%M%S")
        except ValueError:
            created = datetime.fromtimestamp(z.stat().st_mtime)
        out.append(Backup(z, created, reason, z.stat().st_size))
    return out


def restore(zpath: Path, install: Path) -> None:
    """Puts the folder back exactly as it was in the snapshot (logs and *.pdb are left alone)."""
    with zipfile.ZipFile(zpath) as z:
        names = [n for n in z.namelist() if n != META]
        keep = {n.lower() for n in names}
        for p in list(install.rglob("*")):
            if p.is_file():
                rel = p.relative_to(install).as_posix()
                if rel.lower() not in keep and not excluded(rel):
                    p.unlink()
        for n in names:
            dest = install / n
            dest.parent.mkdir(parents=True, exist_ok=True)
            info = z.getinfo(n)
            with z.open(info) as src, open(dest, "wb") as out:
                while chunk := src.read(1 << 20):
                    out.write(chunk)
            ts = time.mktime(info.date_time + (0, 0, -1))
            os.utime(dest, (ts, ts))
