"""Persistent app state: install folder, what was shipped by the last package, plugin versions.

Never put a password here – remembered logins live in credentials.py.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .paths import DEFAULT_INSTALL, app_data, sub

_FILE = app_data() / "state.json"


def _key(install: Path) -> str:
    return str(Path(install).resolve()).lower()


class State:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        if _FILE.exists():
            try:
                self.data = json.loads(_FILE.read_text("utf-8"))
            except (OSError, ValueError):
                self.data = {}

    def save(self) -> None:
        tmp = _FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False), "utf-8")
        tmp.replace(_FILE)

    # -- install folder ---------------------------------------------------
    @property
    def install_dir(self) -> Path | None:
        v = self.data.get("install_dir")
        if v:
            return Path(v)
        return DEFAULT_INSTALL if DEFAULT_INSTALL.exists() else None

    @install_dir.setter
    def install_dir(self, p: Path) -> None:
        self.data["install_dir"] = str(p)
        self.save()

    # -- per install ------------------------------------------------------
    def inst(self, install: Path) -> dict[str, Any]:
        return self.data.setdefault("installs", {}).setdefault(_key(install), {})

    def peek(self, install: Path) -> dict[str, Any]:
        """Read-only view: unlike inst() it never adds an entry (safe in worker threads)."""
        return self.data.get("installs", {}).get(_key(install), {})

    def baseline_dir(self, install: Path) -> Path:
        """Copies of config files exactly as the vACC shipped them (base for 3-way merges)."""
        import hashlib

        h = hashlib.sha1(_key(install).encode()).hexdigest()[:10]
        return sub("baseline") / h
