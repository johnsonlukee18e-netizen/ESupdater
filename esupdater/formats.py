"""Format-aware merges of EuroScope / plugin configuration files.

All text is handled as latin-1 so that bytes round-trip exactly (ES uses ANSI files).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable

ENC = "latin-1"
TEXT_KINDS = {".txt", ".json", ".xml", ".asr", ".prf", ".ini", ".cfg"}


def read(p: Path, encoding: str = ENC) -> str:
    """Unlike Path.read_text() this keeps CRLF, so that merged files keep their line ends."""
    return p.read_bytes().decode(encoding)


def same_text(a: bytes, b: bytes) -> bool:
    """Equal apart from line ends (also at the end of the file). Those mean nothing here: GNG
    switches between LF and CRLF from one package to the next, and EuroScope writes its own."""
    return a == b or a.replace(b"\r\n", b"\n").rstrip(b"\n") == b.replace(b"\r\n", b"\n").rstrip(b"\n")


def split_lines(text: str) -> list[str]:
    """Like str.splitlines(), but only at real line ends. splitlines() also cuts at \\x85, which in
    ANSI files is an ordinary "..." character (it would break ATIS texts and aliases in two)."""
    lines = re.split(r"\r\n|\n|\r", text)
    if lines[-1] == "":
        lines.pop()
    return lines


def _split_lines(text: str) -> tuple[list[str], str]:
    return split_lines(text), "\r\n" if "\r\n" in text else "\n"


def _join(lines: list[str], nl: str) -> str:
    return nl.join(lines) + nl


# ---------------------------------------------------------------- .prf profiles
_PLUGIN_KEY = re.compile(r"^Plugin(\d+)(.*)$")
_KEEP_USER_SECTIONS = {"LastSession", "RecentFiles", "ASRFastKeys", "TeamSpeakVccs"}


def merge_prf(
    user: str,
    new: str,
    sector_value: str,
    exists: Callable[[str], bool],
    new_plugins_only: set[str] | None = None,
) -> str:
    """User profile stays the base. Only the sector reference is moved to the new file,
    dead file references are replaced by the package's, plugins added by the vACC are appended
    and plugins whose DLL no longer exists are dropped.

    new_plugins_only: if given, only plugin DLLs in this set (lower-case) may be appended
    (i.e. plugins that are new compared to the previous package) – so a plugin the user
    removed on purpose is not re-added every AIRAC.
    """
    ulines, nl = _split_lines(user)
    nlines, _ = _split_lines(new)

    def parse(lines):
        out = []
        for ln in lines:
            parts = ln.split("\t")
            out.append(parts if len(parts) >= 2 else None)
        return out

    up, np_ = parse(ulines), parse(nlines)
    new_map = {(p[0], p[1]): (p[2] if len(p) > 2 else "") for p in np_ if p}
    user_keys = {(p[0], p[1]) for p in up if p}

    # -- plugins: collect user groups in order
    def groups(parsed):
        g: dict[int, dict] = {}
        order: list[int] = []
        for p in parsed:
            if p and p[0] == "Plugins":
                m = _PLUGIN_KEY.match(p[1])
                if m:
                    n = int(m.group(1))
                    if n not in g:
                        g[n] = {"dll": None, "extra": []}
                        order.append(n)
                    val = p[2] if len(p) > 2 else ""
                    if m.group(2) == "":
                        g[n]["dll"] = val
                    else:
                        g[n]["extra"].append((m.group(2), val))
        return [g[n] for n in order]

    ugroups = [x for x in groups(up) if x["dll"] and exists(x["dll"])]
    have = {x["dll"].lower() for x in ugroups}
    for x in groups(np_):
        d = (x["dll"] or "").lower()
        if not d or d in have or not exists(x["dll"]):
            continue
        if new_plugins_only is not None and d not in new_plugins_only:
            continue
        ugroups.append(x)
        have.add(d)

    plugin_lines = []
    for i, x in enumerate(ugroups):
        plugin_lines.append(f"Plugins\tPlugin{i}\t{x['dll']}")
        for suffix, val in x["extra"]:
            plugin_lines.append(f"Plugins\tPlugin{i}{suffix}\t{val}")

    out: list[str] = []
    plugins_emitted = False
    sector_done = False
    for ln, p in zip(ulines, up):
        if p and p[0] == "Plugins" and _PLUGIN_KEY.match(p[1]):
            if not plugins_emitted:
                out.extend(plugin_lines)
                plugins_emitted = True
            continue
        if p and p[0] == "Settings" and p[1] == "sector":
            out.append(f"Settings\tsector\t{sector_value}")
            sector_done = True
            continue
        if p and p[0] == "Settings" and len(p) > 2 and p[2].startswith("\\"):
            # file reference – keep the user's unless it no longer exists
            if not exists(p[2]) and (p[0], p[1]) in new_map:
                out.append(f"Settings\t{p[1]}\t{new_map[(p[0], p[1])]}")
                continue
        out.append(ln)

    if not plugins_emitted and plugin_lines:
        out.extend(plugin_lines)
    # keys the vACC added (Settings / Sounds etc.) that the user doesn't have yet
    for p in np_:
        if not p or (p[0], p[1]) in user_keys:
            continue
        if p[0] in _KEEP_USER_SECTIONS or p[0] == "Plugins" or (p[0], p[1]) == ("Settings", "sector"):
            continue
        out.append("\t".join(p))
        user_keys.add((p[0], p[1]))
    if not sector_done:
        out.append(f"Settings\tsector\t{sector_value}")
    while out and out[-1] == "":
        out.pop()
    return _join(out, nl)


def prf_plugin_paths(text: str) -> list[str]:
    rows = [ln.split("\t") for ln in split_lines(text)]
    return [p[2] for p in rows if len(p) >= 3 and p[0] == "Plugins" and re.fullmatch(r"Plugin\d+", p[1])]


def prf_plugins(text: str) -> set[str]:
    return {path.lower() for path in prf_plugin_paths(text)}


def prf_add_plugin(text: str, dll: str, displays: tuple[str, ...]) -> str:
    """Loads a plugin with this profile, drawing on the given display types."""
    if dll.lower() in prf_plugins(text):
        return text
    lines, nl = _split_lines(text)
    used = [i for i, ln in enumerate(lines) if ln.startswith("Plugins\tPlugin")]
    n = 1 + max((int(re.match(r"Plugin(\d+)", lines[i].split("\t")[1])[1]) for i in used), default=-1)
    at = used[-1] + 1 if used else len(lines)
    lines[at:at] = [f"Plugins\tPlugin{n}\t{dll}"] + [f"Plugins\tPlugin{n}Display{i}\t{d}" for i, d in enumerate(displays)]
    return _join(lines, nl)


def prf_norm(text: str, ignore: tuple[str, ...] = ()) -> list[str]:
    """Content of a profile regardless of line order and of the sector it points to."""
    out = []
    for ln in split_lines(text):
        p = ln.rstrip().split("\t")
        if not ln.strip() or p[0] in ignore or p[:2] == ["Settings", "sector"]:
            continue
        out.append(ln.rstrip())
    return sorted(out)


def prf_drop(text: str, drop: Callable[[str, str], bool]) -> str:
    """Removes the 'section<TAB>key<TAB>value' lines for which drop(section, key) is true."""
    lines, nl = _split_lines(text)
    return _join([ln for ln in lines if ln.count("\t") < 1 or not drop(*ln.split("\t")[:2])], nl)


def prf_carry(text: str, current: str, section: str = "LastSession") -> str:
    """Adds the keys of a section that `text` lacks, taken from the profile installed now."""
    lines, nl = _split_lines(text)
    have = {ln.split("\t")[1] for ln in lines if ln.startswith(section + "\t")}
    add = [ln for ln in split_lines(current)
           if ln.startswith(section + "\t") and ln.split("\t")[1] not in have]
    at = max((i + 1 for i, ln in enumerate(lines) if ln.startswith(section + "\t")), default=len(lines))
    lines[at:at] = add
    return _join(lines, nl)


# ---------------------------------------------------------------- .asr views
def fix_asr(text: str, sector_path: str, sector_name: str) -> str:
    lines, nl = _split_lines(text)
    out = []
    for ln in lines:
        if ln.startswith("SECTORFILE:"):
            ln = "SECTORFILE:" + sector_path
        elif ln.startswith("SECTORTITLE:"):
            ln = "SECTORTITLE:" + sector_name
        out.append(ln)
    return _join(out, nl)


def asr_norm(text: str) -> list[str]:
    return [ln.rstrip() for ln in split_lines(text)
            if ln.strip() and not ln.startswith(("SECTORFILE:", "SECTORTITLE:"))]


# ---------------------------------------------------------------- key/value files
def _kv(line: str, sep: str, fields: int) -> str | None:
    s = line.strip()
    if not s or s.startswith("//") or s.startswith(";") or s.startswith("#"):
        return None
    parts = line.split(sep)
    if len(parts) <= fields:
        return None
    return sep.join(parts[:fields])


def merge_kv(user: str, new: str, base: str | None, sep: str = ":", fields: int = 1) -> str:
    """Three-way merge for 'key<sep>value' files.

    Result follows the package's file; a key keeps the user's value when the user changed it
    (compared to the base = what was shipped last time). Without a base every user value wins.
    Keys only the user has are appended (before a trailing END, if any).
    """
    ul, nl = _split_lines(user)
    nw, _ = _split_lines(new)
    bl = _split_lines(base)[0] if base is not None else None

    def to_map(lines):
        m = {}
        for ln in lines:
            k = _kv(ln, sep, fields)
            if k is not None and k not in m:
                m[k] = ln
        return m

    um, nm = to_map(ul), to_map(nw)
    bm = to_map(bl) if bl is not None else None

    def user_wins(k):
        if k not in um:
            return False
        if bm is None:
            return True
        return bm.get(k) != um[k]

    out = []
    for ln in nw:
        k = _kv(ln, sep, fields)
        if k is not None and user_wins(k):
            out.append(um[k])
        else:
            out.append(ln)
    extra = [um[k] for k in um if k not in nm and (bm is None or k not in bm)]
    if extra:
        idx = len(out)
        for i in range(len(out) - 1, -1, -1):
            if out[i].strip() == "END":
                idx = i
                break
            if out[i].strip():
                break
        out[idx:idx] = extra
    return _join(out, nl)


# ---------------------------------------------------------------- aircraft lists (columns)
def _column_ids(cols: list[str]) -> list[tuple]:
    """What a column shows: item code + the plugin it comes from. Titles repeat and get renamed.
    Column: title:width:align:item:left click:right click:visible:item plugin:left plugin:right plugin..."""
    seen: dict[tuple, int] = {}
    ids = []
    for c in cols:
        f = c.split(":")
        k = (f[3], f[7]) if len(f) > 7 else (c,)
        seen[k] = seen.get(k, 0) + 1
        ids.append((*k, seen[k]))
    return ids


def merge_columns(user: list[str], new: list[str], base: list[str]) -> list[str]:
    """Three-way merge of list columns. The user's order and own columns stay; columns the vACC added
    go next to the column they follow in the vACC's list; columns the vACC dropped go unless the user
    changed them; columns the user removed stay removed. Within a column, fields merge one by one."""
    u, n, b = (dict(zip(_column_ids(x), x)) for x in (user, new, base))

    def fields(k) -> str:
        fu, fn, fb = u[k].split(":"), n[k].split(":"), b.get(k, u[k]).split(":")
        if len({len(fu), len(fn), len(fb)}) != 1:
            return u[k]
        return ":".join(x if x != z else y for x, y, z in zip(fu, fn, fb))

    order = [k for k in u if k in n or u[k] != b.get(k)]
    prev = None
    for k in n:
        if k not in u and k not in b:
            order.insert(order.index(prev) + 1 if prev in order else (0 if prev is None else len(order)), k)
        if k in order:
            prev = k
    return [n[k] if k not in u else fields(k) if k in n else u[k] for k in order]


def _ordering(value: str, user: list[str], merged: list[str]) -> str:
    """The list is sorted by column number; keep it on the same column."""
    ids, out = _column_ids(user), _column_ids(merged)
    try:
        return str(out.index(ids[int(value)]))
    except (ValueError, IndexError):
        return value


def is_list(text: str) -> bool:
    return any(ln.startswith("m_Column:") for ln in split_lines(text))


def merge_list(user: str, new: str, base: str) -> str:
    """Settings/*/DEP.txt and the like: 'm_X:123' lines plus one 'm_Column:...' line per column."""
    pre, nl = "m_Column:", _split_lines(user)[1]

    def split(t):
        lines = split_lines(t)
        return [x for x in lines if not x.startswith(pre)], [x[len(pre):] for x in lines if x.startswith(pre)]

    (uh, uc), (nh, nc), (bh, bc) = split(user), split(new), split(base)
    cols = merge_columns(uc, nc, bc)
    head = split_lines(merge_kv("\n".join(uh), "\n".join(nh), "\n".join(bh)))
    head = ["m_OrderingColumn:" + _ordering(x.split(":", 1)[1], uc, cols)
            if x.startswith("m_OrderingColumn:") and x in uh else x for x in head]
    at = head.index("END") if "END" in head else len(head)
    return _join(head[:at] + [pre + c for c in cols] + head[at:], nl)


_PLUGIN_COLUMN = re.compile(r"^(.*:ACList/[^/]+/m_)Column_(\d+):(.*)$")


def merge_plugin_settings(user: str, new: str, base: str | None) -> str:
    """PLUGINS.txt: 'plugin:key:value', where the plugins' own lists have numbered column keys.
    Merged number by number, a column inserted by the vACC would mix up all that follow."""
    if base is None:
        return merge_kv(user, new, base, ":", 2)

    def split(t):
        rest, lists = [], {}
        for ln in split_lines(t):
            m = _PLUGIN_COLUMN.match(ln)
            if m:
                lists.setdefault(m.group(1), {})[int(m.group(2))] = m.group(3)
            else:
                rest.append(ln)
        return rest, {k: [v[i] for i in sorted(v)] for k, v in lists.items()}

    (ur, ul), (nr, nw), (br, bl) = split(user), split(new), split(base)
    nl = _split_lines(user)[1]
    lines = split_lines(merge_kv("\n".join(ur), "\n".join(nr), "\n".join(br), ":", 2))
    for key in dict.fromkeys([*nw, *ul]):
        if key in ul and key in nw:
            cols = merge_columns(ul[key], nw[key], bl.get(key, []))
        elif key in nw:
            if key in bl:
                continue
            cols = nw[key]
        elif ul[key] == bl.get(key):
            continue
        else:
            cols = ul[key]
        o = key + "OrderingColumn:"
        lines = [o + _ordering(x[len(o):], ul.get(key, []), cols) if x.startswith(o) and x in ur else x for x in lines]
        at = max((i + 1 for i, x in enumerate(lines) if x.startswith(key)),
                 default=lines.index("END") if "END" in lines else len(lines))
        lines[at:at] = [f"{key}Column_{i}:{c}" for i, c in enumerate(cols)]
    return _join(lines, nl)


# ---------------------------------------------------------------- JSON
_MISSING = object()


def _deep(user, new, base=_MISSING):
    """user wins where it differs from base; without a base the user always wins."""
    if isinstance(user, dict) and isinstance(new, dict):
        res = dict(new)
        bd = base if isinstance(base, dict) else None
        for k, uv in user.items():
            bk = bd.get(k, _MISSING) if bd is not None else _MISSING
            if k in new:
                res[k] = _deep(uv, new[k], bk)
            elif bk is _MISSING:      # user-only key (not something the vACC removed)
                res[k] = uv
        return res
    if base is _MISSING:
        return user
    return user if user != base else new


def merge_json(user: str, new: str, base: str | None) -> str:
    u, n = json.loads(user), json.loads(new)
    merged = _deep(u, n, json.loads(base)) if base is not None else _deep(u, n)
    m = re.search(r"\n( +)\S", new)
    indent = len(m.group(1)) if m else None
    nl = "\r\n" if "\r\n" in new else "\n"
    s = json.dumps(merged, indent=indent, ensure_ascii=False)
    return s.replace("\n", nl) + (nl if new.endswith(("\n",)) else "")
