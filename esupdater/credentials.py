"""The VATSIM login the user chose to remember.

Kept in the Windows Credential Manager: encrypted by Windows for this user account, visible and
removable in Control Panel > Credential Manager > Windows Credentials. The password is never
written to our own files or to the log.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field

TARGET = "ESUpdater:auth.vatsim.net"

_TYPE_GENERIC = 1
_PERSIST_LOCAL_MACHINE = 2   # this user on this computer; does not roam
_ERROR_NOT_FOUND = 1168
_MAX_BLOB = 5 * 512


@dataclass(frozen=True)
class Login:
    user: str
    password: str = field(repr=False)  # repr=False keeps it out of tracebacks


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


_PCRED = ctypes.POINTER(_CREDENTIALW)
_api = ctypes.WinDLL("advapi32", use_last_error=True)
_api.CredWriteW.argtypes = [_PCRED, wintypes.DWORD]
_api.CredWriteW.restype = wintypes.BOOL
_api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_PCRED)]
_api.CredReadW.restype = wintypes.BOOL
_api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
_api.CredDeleteW.restype = wintypes.BOOL
_api.CredFree.argtypes = [ctypes.c_void_p]
_api.CredFree.restype = None


def save(login: Login, target: str = TARGET) -> None:
    """Raises OSError if Windows refuses (e.g. a policy forbids storing credentials)."""
    blob = login.password.encode("utf-16-le")
    if not login.user or not blob or len(blob) > _MAX_BLOB:
        raise ValueError("Nieprawidłowy login lub hasło")
    buf = ctypes.create_string_buffer(blob, len(blob))
    cred = _CREDENTIALW()
    cred.Type = _TYPE_GENERIC
    cred.TargetName = target
    cred.Comment = "Logowanie VATSIM zapamiętane przez EPWW Sector Updater"
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))
    cred.Persist = _PERSIST_LOCAL_MACHINE
    cred.UserName = login.user
    if not _api.CredWriteW(ctypes.byref(cred), 0):
        raise ctypes.WinError(ctypes.get_last_error())


def load(target: str = TARGET) -> Login | None:
    p = _PCRED()
    if not _api.CredReadW(target, _TYPE_GENERIC, 0, ctypes.byref(p)):
        return None  # not saved, or not readable: either way the user has to log in
    try:
        c = p.contents
        raw = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize) if c.CredentialBlobSize else b""
        user, password = c.UserName or "", raw.decode("utf-16-le", "replace")
        return Login(user, password) if user and password else None
    finally:
        _api.CredFree(p)


def delete(target: str = TARGET) -> bool:
    """True if there was something to delete."""
    if _api.CredDeleteW(target, _TYPE_GENERIC, 0):
        return True
    err = ctypes.get_last_error()
    if err == _ERROR_NOT_FOUND:
        return False
    raise ctypes.WinError(err)
