"""Locations used by the app (outside of the EuroScope folder)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

FIR = "EPWW"
AERONAV_URL = f"https://files.aero-nav.com/{FIR}"
AERONAV_LOGIN_URL = "https://users.aero-nav.com/login?returnTo=https%3A%2F%2Ffiles.aero-nav.com%2F" + FIR
DEFAULT_INSTALL = Path(r"C:\EPWW")


def app_data() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    p = Path(base) / "ESUpdater"
    p.mkdir(parents=True, exist_ok=True)
    return p


def sub(name: str) -> Path:
    p = app_data() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def resource(name: str) -> Path:
    """File shipped next to the code (works inside a PyInstaller bundle too)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / name
