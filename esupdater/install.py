"""Inspection of a EuroScope sector installation (e.g. C:\\EPWW)."""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .paths import FIR

AIRAC_RE = re.compile(r"AIRAC\s+(\d{4})\s*/\s*(\d+)")
# EPWW-Sector_20261126164114-261201-0001.sct  ->  AIRAC 2612, revision 01, version 1
SECTOR_RE = re.compile(r"-(\d{2})(\d{2})(\d{2})-(\d{4})\.sct$", re.I)


@dataclass
class InstallInfo:
    root: Path
    sector: Path | None
    airac: str | None
    revision: int | None
    version: int | None      # the package version AeroNav lists next to the AIRAC
    profiles: list[str]

    @property
    def label(self) -> str:
        if not self.airac:
            return "—"
        return f"{self.airac}/{self.revision:02d}"


def find_sector(root: Path) -> Path | None:
    scts = sorted(root.glob("*.sct"), key=lambda p: p.stat().st_mtime, reverse=True)
    return scts[0] if scts else None


def read_airac(root: Path) -> tuple[str | None, int | None]:
    cr = root / "aeronav_copyright.txt"
    if cr.exists():
        m = AIRAC_RE.search(cr.read_text("latin-1", errors="replace"))
        if m:
            return m.group(1), int(m.group(2))
    sct = find_sector(root)
    if sct:
        m = SECTOR_RE.search(sct.name)
        if m:
            return m.group(1) + m.group(2), int(m.group(3))
    return None, None


def inspect(root: Path) -> InstallInfo:
    airac, rev = read_airac(root)
    sector = find_sector(root)
    m = SECTOR_RE.search(sector.name) if sector else None
    return InstallInfo(
        root=root,
        sector=sector,
        airac=airac,
        revision=rev,
        version=int(m.group(4)) if m else None,
        profiles=sorted(p.name for p in root.glob("*.prf")),
    )


def is_newer(pkg, info: InstallInfo) -> bool:
    """Is this AeroNav package newer than what is installed?"""
    have = (info.airac or "", info.revision or 0)
    return (pkg.airac, pkg.revision) > have or (
        (pkg.airac, pkg.revision) == have and info.version is not None and pkg.version > info.version)


def looks_like_install(root: Path) -> bool:
    return root.is_dir() and any(root.glob("*.prf")) and (root / FIR).is_dir()


def is_empty(root: Path) -> bool:
    """A folder for a first installation."""
    return root.is_dir() and not any(root.iterdir())


def find_euroscope() -> Path | None:
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if base and (p := Path(base) / "EuroScope" / "EuroScope.exe").is_file():
            return p
    return None


def euroscope_running() -> bool:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq EuroScope.exe", "/NH"],
            capture_output=True, text=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "euroscope.exe" in out.lower()


def package_root(extracted: Path) -> Path:
    """Folder inside an extracted package that holds the *.prf files and the FIR folder."""
    if any(extracted.glob("*.prf")):
        return extracted
    for prf in extracted.rglob("*.prf"):
        return prf.parent
    raise ValueError("W paczce nie znaleziono plików .prf — to nie wygląda na paczkę sektora EuroScope.")
