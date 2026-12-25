"""Reads the public package list on files.aero-nav.com (no login needed to *see* versions)."""
from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

import requests

from .paths import AERONAV_URL, sub

UA = "ESUpdater/1.0 (+EuroScope sector updater)"


@dataclass
class Package:
    client: str
    name: str
    airac: str          # "2612"
    revision: int       # 1
    version: int
    released: str       # "2026-11-26 16:41:14"

    @property
    def is_full(self) -> bool:
        return "full" in self.name.lower()

    @property
    def label(self) -> str:
        return f"{self.airac}/{self.revision:02d}"

    def key(self) -> tuple:
        return (self.airac, self.revision, self.version)


class _Table(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            if self._cell is not None:  # the site leaves some <td> unclosed
                self._row.append(" ".join("".join(self._cell).split()))
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._row is not None and self._cell is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def parse_packages(html: str) -> list[Package]:
    t = _Table()
    t.feed(html)
    out = []
    for r in t.rows:
        if len(r) < 5 or r[0] == "Client":
            continue
        m = re.match(r"(\d{4})\s*/\s*(\d+)", r[2])
        if not m:
            continue
        try:
            ver = int(r[3])
        except ValueError:
            ver = 0
        out.append(Package(r[0], r[1], m.group(1), int(m.group(2)), ver, r[4]))
    return out


def fetch_packages(timeout: float = 15) -> list[Package]:
    r = requests.get(AERONAV_URL, headers={"User-Agent": UA}, timeout=timeout)
    r.raise_for_status()
    return parse_packages(r.text)


def full_package(pkgs: list[Package]) -> Package | None:
    es = [p for p in pkgs if p.client.upper() == "ES" and p.is_full]
    return max(es, key=lambda p: p.key()) if es else None


def downloaded(pkg: Package | None) -> Path | None:
    """The package on disk, if it is exactly this version: ..._20261224193955-261301-0002.zip"""
    if pkg is None:
        return None
    for p in sub("downloads").glob("*.zip"):
        m = re.search(r"-(\d{4})(\d{2})-(\d{4})\.zip$", p.name)
        if m and (m[1], int(m[2]), int(m[3])) == pkg.key() and zipfile.is_zipfile(p):
            return p
    return None


# JavaScript run inside the logged-in page to find the real download link of the
# full package (the anchors are "#" + disabled until the user is logged in).
FIND_LINK_JS = r"""
(function(){
  var rows = document.querySelectorAll('table tr');
  for (var i=0;i<rows.length;i++){
    var t = rows[i].innerText || '';
    if (!/full/i.test(t)) continue;
    var as = rows[i].querySelectorAll('a');
    for (var j=0;j<as.length;j++){
      var a = as[j];
      if ((a.textContent||'').trim().toLowerCase()==='zip' &&
          !a.classList.contains('disabled') &&
          a.getAttribute('href') && a.getAttribute('href') !== '#') return a.href;
    }
  }
  var loggedOut = !!document.querySelector('a[href*="users.aero-nav.com/login"]');
  return loggedOut ? 'LOGIN' : '';
})()
"""
