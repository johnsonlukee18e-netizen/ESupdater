"""Which installed files are the user's, and which are still exactly as the vACC shipped them?

Used both when an update is merged (merge.py) and when settings are backed up (settings_backup.py).
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from . import formats
from .install import find_sector
from .state import State

# without a manifest these are taken to be the user's, however old they are
PROTECTED = [re.compile(p) for p in (
    r"/logs/", r"\.log$", r"cdm_data_", r"hoppie", r"settingslocal", r"/aircraft_db",
)]

MTIME_SLACK = 120  # s – without a manifest: newer than the sector file => edited by the user/ES


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def is_protected(rel: str) -> bool:
    low = "/" + rel.lower()
    return any(p.search(low) for p in PROTECTED)


class Ownership:
    """Compares the installed files with what the last package contained.

    What we remember about that package (hashes of every file and copies of the config files) is
    only used while its sector file is still the installed one. If somebody unpacked another
    package by hand or restored an older backup, we fall back to modification dates.
    """

    def __init__(self, install: Path, state: State):
        rec = state.peek(install)
        sector = find_sector(install)
        self.install = install
        self.ref_mtime = sector.stat().st_mtime if sector else 0.0
        recorded = rec.get("sector", "").lower()
        self.known = bool(rec.get("manifest")) and (not recorded or sector is None or recorded == sector.name.lower())
        self.manifest: dict[str, str] = (
            {k.lower(): v for k, v in rec.get("manifest", {}).items()} if self.known else {})
        # files of an earlier package that the current one no longer has
        self.leftovers: dict[str, str] = (
            {k.lower(): v for k, v in rec.get("leftovers", {}).items()} if self.known else {})
        self.github: dict[str, str] = {
            v.get("rel", "").lower(): v.get("sha", "") for v in rec.get("plugins", {}).values()}
        self._baseline = state.baseline_dir(install)

    # -- as shipped --------------------------------------------------------
    def as_shipped(self, rel: str, path: Path) -> bool:
        """Does this file (installed, or from a newer package) still have the shipped content?"""
        want = self.manifest.get(rel.lower()) or self.leftovers.get(rel.lower())
        if want is None:
            return False
        if sha(path) == want:
            return True
        b = self.shipped(rel)
        return b is not None and formats.same_text(path.read_bytes(), b.read_bytes())

    def shipped(self, rel: str) -> Path | None:
        """Copy of a config file exactly as the vACC shipped it (base for 3-way merges)."""
        if not self.known:
            return None
        b = self._baseline / rel
        return b if b.is_file() else None

    # -- modified by the user? ---------------------------------------------
    def file_modified(self, rel: str, dest: Path) -> bool:
        low = rel.lower()
        if self.github.get(low) and self.github[low] == sha(dest):
            return True  # plugin updated from GitHub
        if self.known:
            return not self.as_shipped(rel, dest)  # also true for files the package didn't contain
        return is_protected(rel) or dest.stat().st_mtime > self.ref_mtime + MTIME_SLACK

    def asr_modified(self, rel: str, dest: Path) -> bool:
        # we rewrite SECTORFILE/SECTORTITLE ourselves, so compare views without those lines
        b = self.shipped(rel)
        if b:
            return formats.asr_norm(formats.read(dest)) != formats.asr_norm(formats.read(b))
        return self.file_modified(rel, dest)
