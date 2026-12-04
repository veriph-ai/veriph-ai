"""The user's own veriph.ai settings: the saved CourtListener token and the lookups answer.

Addendum W-TOKEN v3 (K2, K3, K7, K7b). `veriph-ai token` writes them; the CLI, `doctor` and
the MCP server read them through `resolve_token` and `resolve_lookups`, and the environment
wins over both (ruling C).

Folders (K7b; `tests/test_user_settings.py` pins the strings):
- settings (token, settings.json): macOS and Linux `$XDG_CONFIG_HOME/veriph-ai/`, else
  `~/.config/veriph-ai/`; Windows `%LOCALAPPDATA%\\veriph-ai\\`.
- data (the MCP server's default audit log): macOS and Linux `$XDG_DATA_HOME/veriph-ai/`,
  else `veriph-ai` under `.local/share` in the home folder; Windows
  `%LOCALAPPDATA%\\veriph-ai\\`.

Privacy: on POSIX the folder is 0700 and each file is created 0600 by `os.open`, never
chmod-ed afterwards. On Windows each folder and file gets a new protected DACL with one
entry, for the current user's SID taken from the process token; the DACL is read back
through the Windows security API, and any other entry deletes the file and refuses
(ruling B). The token is stored in plain text: administrators can still read it.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

TOKEN_ENV = "COURTLISTENER_API_TOKEN"
NETWORK_ENV = "BEACON_NETWORK"
APP = "veriph-ai"
TOKEN_FILE = "courtlistener-token"
SETTINGS_FILE = "settings.json"
AUDIT_FILE = "audit.jsonl"

ACL_REFUSAL = "Could not make the token file readable only by you; nothing was saved."


class SettingsNotPrivate(OSError):
    """The file or folder could not be made readable by the current user only."""


# --- folders ---------------------------------------------------------------------------


def _windows() -> bool:
    return os.name == "nt"


def _localappdata() -> Path:
    value = os.environ.get("LOCALAPPDATA")
    if not value:
        raise OSError("LOCALAPPDATA is not set")
    return Path(value) / APP


def settings_dir() -> Path:
    if _windows():
        return _localappdata()
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / APP


def data_dir() -> Path:
    if _windows():
        return _localappdata()
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return Path(base) / APP


def token_path() -> Path:
    return settings_dir() / TOKEN_FILE


def settings_path() -> Path:
    return settings_dir() / SETTINGS_FILE


def mcp_audit_default() -> Path:
    return data_dir() / AUDIT_FILE


# --- reading ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TokenSource:
    value: str | None
    #: "environment", "saved" or None
    source: str | None
    #: the saved file, when one exists (whether or not it is used)
    saved: Path | None


def _read_saved_token() -> tuple[str | None, Path | None]:
    try:
        p = token_path()
        text = p.read_text(encoding="utf-8").strip()
    except OSError:
        return None, None
    return (text or None), p


def resolve_token() -> TokenSource:
    """`COURTLISTENER_API_TOKEN` if set and not empty, else the saved file, else none."""
    saved, path = _read_saved_token()
    env = (os.environ.get(TOKEN_ENV) or "").strip()
    if env:
        return TokenSource(env, "environment", path if saved else None)
    if saved:
        return TokenSource(saved, "saved", path)
    return TokenSource(None, None, None)


def saved_lookups() -> bool | None:
    """The stored answer: True, False, or None when nothing (readable) is stored."""
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = data.get("lookups") if isinstance(data, dict) else None
    return {"on": True, "off": False}.get(value)


def resolve_lookups() -> tuple[bool, str]:
    """(on, source). Source is "environment", "saved" or "default". An invalid
    `BEACON_NETWORK` raises, as `netpolicy` always has; read at every call."""
    from beacon.netpolicy import NetworkSettingInvalid

    value = os.environ.get(NETWORK_ENV)
    if value is not None:
        if value == "on":
            return True, "environment"
        if value == "off":
            return False, "environment"
        raise NetworkSettingInvalid(
            f'BEACON_NETWORK must be "on" or "off" (unset means off); got {value!r}'
        )
    saved = saved_lookups()
    if saved is None:
        return False, "default"
    return saved, "saved"


# --- doctor and --status sentences (K4) ----------------------------------------------------


def token_sentence(t: TokenSource | None = None) -> str:
    """Where the token in use comes from; never the value."""
    t = t or resolve_token()
    if t.source == "environment" and t.saved is not None:
        return f"(from the environment; a saved token at {t.saved} is not used while the variable is set)"
    if t.source == "environment":
        return "(from the environment)"
    if t.source == "saved":
        return f"(saved by veriph-ai token, {t.saved})"
    return "not set: run veriph-ai token in a terminal window of your own"


def lookups_sentence() -> str:
    on, source = resolve_lookups()
    word = "on" if on else "off"
    if source == "environment":
        saved = saved_lookups()
        if saved is not None:
            return (f"lookups: {word} (from BEACON_NETWORK; the saved answer "
                    f"{'on' if saved else 'off'} is not used while it is set)")
        return f"lookups: {word} (from BEACON_NETWORK)"
    if source == "saved":
        return f"lookups: {word} (saved by veriph-ai token)"
    return "lookups: off (the default)"


def model_sending_sentence() -> str:
    """Whether a model on another host may be sent to, and why. Only `BEACON_NETWORK`
    decides it; the stored lookups answer never does (W-TOKEN v4, K3)."""
    from beacon.netpolicy import network_enabled

    if os.environ.get(NETWORK_ENV) is not None:
        return f"model sending: {'on' if network_enabled() else 'off'} (from BEACON_NETWORK)"
    return ("model sending: off: BEACON_NETWORK is not set; a saved lookups answer does "
            "not turn on model sending")


# --- writing ---------------------------------------------------------------------------


def _private_dir(d: Path) -> list[str]:
    """Create `d` private, or tighten it. Returns the notes for doctor (what was tightened)."""
    notes: list[str] = []
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    if _windows():
        _lock_down(d, folder=True)
    else:
        mode = d.stat().st_mode & 0o777
        if mode != 0o700:
            os.chmod(d, 0o700)
            notes.append(f"tightened {d} from {mode:o} to 700")
    return notes


def _write_private(path: Path, text: str) -> None:
    """Write `text` atomically: a temp file in the same folder, created private, then
    replaced. A failed write leaves the old file or none."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    if _windows():
        try:
            _lock_down(path, folder=False)
        except SettingsNotPrivate:
            with contextlib.suppress(OSError):
                os.unlink(path)
            raise


def save_token(value: str) -> Path:
    d = settings_dir()
    _private_dir(d)
    p = d / TOKEN_FILE
    _write_private(p, value + "\n")
    return p


def save_lookups(on: bool) -> Path:
    d = settings_dir()
    _private_dir(d)
    p = d / SETTINGS_FILE
    _write_private(p, json.dumps({"lookups": "on" if on else "off"}) + "\n")
    return p


def remove_token() -> bool:
    try:
        token_path().unlink()
    except FileNotFoundError:
        return False
    return True


def tighten_existing() -> list[str]:
    """POSIX: tighten a looser folder or file found in place. For doctor; Windows: none."""
    if _windows():
        return []
    notes: list[str] = []
    d = settings_dir()
    if not d.is_dir():
        return notes
    notes += _private_dir(d)
    for name in (TOKEN_FILE, SETTINGS_FILE):
        p = d / name
        if p.is_file():
            mode = p.stat().st_mode & 0o777
            if mode != 0o600:
                os.chmod(p, 0o600)
                notes.append(f"tightened {p} from {mode:o} to 600")
    return notes


# --- Windows ACL (ruling B) --------------------------------------------------------------


def _win_functions() -> dict:
    """The Win32 functions `_current_user` calls, each with its argument and return
    types declared. Undeclared, ctypes passes and returns a C int, which is 32 bits, so
    a HANDLE or a pointer could be cut on 64-bit Windows. Windows only;
    `tests/test_windows_ctypes.py` runs the calls on a stand-in library."""
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    BOOL, HANDLE, DWORD, PVOID = wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p
    PDWORD = ctypes.POINTER(DWORD)
    signatures = {
        (kernel32, "GetCurrentProcess"): (HANDLE, []),
        (advapi32, "OpenProcessToken"): (BOOL, [HANDLE, DWORD, ctypes.POINTER(HANDLE)]),
        (advapi32, "GetTokenInformation"): (BOOL, [HANDLE, ctypes.c_int, PVOID, DWORD, PDWORD]),
        (advapi32, "ConvertSidToStringSidW"): (BOOL, [PVOID, ctypes.POINTER(wintypes.LPWSTR)]),
        (kernel32, "LocalFree"): (PVOID, [PVOID]),
        (advapi32, "LookupAccountSidW"): (BOOL, [wintypes.LPCWSTR, PVOID, wintypes.LPWSTR, PDWORD,
                                                 wintypes.LPWSTR, PDWORD, PDWORD]),
        (kernel32, "CloseHandle"): (BOOL, [HANDLE]),
        # Returns a Windows error code (0 = success), not a BOOL.
        (advapi32, "GetNamedSecurityInfoW"): (DWORD, [wintypes.LPCWSTR, ctypes.c_int, DWORD,
                                                      ctypes.POINTER(PVOID), ctypes.POINTER(PVOID),
                                                      ctypes.POINTER(PVOID), ctypes.POINTER(PVOID),
                                                      ctypes.POINTER(PVOID)]),
        (advapi32, "ConvertSecurityDescriptorToStringSecurityDescriptorW"):
            (BOOL, [PVOID, DWORD, DWORD, ctypes.POINTER(wintypes.LPWSTR), PDWORD]),
        (advapi32, "ConvertStringSecurityDescriptorToSecurityDescriptorW"):
            (BOOL, [wintypes.LPCWSTR, DWORD, ctypes.POINTER(PVOID), PDWORD]),
        (advapi32, "GetSecurityDescriptorDacl"):
            (BOOL, [PVOID, ctypes.POINTER(BOOL), ctypes.POINTER(PVOID), ctypes.POINTER(BOOL)]),
        # Returns a Windows error code (0 = success), not a BOOL.
        (advapi32, "SetNamedSecurityInfoW"): (DWORD, [wintypes.LPWSTR, ctypes.c_int, DWORD,
                                                      PVOID, PVOID, PVOID, PVOID]),
    }
    out = {}
    for (lib, name), (restype, argtypes) in signatures.items():
        f = getattr(lib, name)
        f.restype = restype
        f.argtypes = argtypes
        out[name] = f
    return out


def _win_failed(name: str) -> SettingsNotPrivate:
    """The refusal, with the failed call and its Windows error number kept as the cause
    (the user sees only ACL_REFUSAL; a traceback or a test shows which call failed)."""
    import ctypes

    err = SettingsNotPrivate(ACL_REFUSAL)
    err.__cause__ = OSError(f"{name} failed, Windows error {ctypes.get_last_error()}")
    return err


def _current_user() -> tuple[str, str]:
    """(SID string, DOMAIN\\name) of the process token's user. Windows only."""
    import ctypes
    from ctypes import wintypes

    w = _win_functions()
    TOKEN_QUERY, TOKEN_USER_CLASS = 0x0008, 1
    token = wintypes.HANDLE()
    if not w["OpenProcessToken"](w["GetCurrentProcess"](), TOKEN_QUERY, ctypes.byref(token)):
        raise _win_failed("OpenProcessToken")
    try:
        size = wintypes.DWORD()
        # The first call only asks for the size; it fails with ERROR_INSUFFICIENT_BUFFER.
        w["GetTokenInformation"](token, TOKEN_USER_CLASS, None, 0, ctypes.byref(size))
        if not size.value:
            raise _win_failed("GetTokenInformation (size)")
        buf = ctypes.create_string_buffer(size.value)
        if not w["GetTokenInformation"](token, TOKEN_USER_CLASS, buf, size, ctypes.byref(size)):
            raise _win_failed("GetTokenInformation")
        # TOKEN_USER starts with SID_AND_ATTRIBUTES, whose first field is the PSID.
        psid = ctypes.c_void_p.from_buffer(buf).value
        sid_str = wintypes.LPWSTR()
        if not w["ConvertSidToStringSidW"](psid, ctypes.byref(sid_str)):
            raise _win_failed("ConvertSidToStringSidW")
        sid = sid_str.value
        w["LocalFree"](ctypes.cast(sid_str, ctypes.c_void_p))
        name = ctypes.create_unicode_buffer(256)
        dom = ctypes.create_unicode_buffer(256)
        n, m, use = wintypes.DWORD(256), wintypes.DWORD(256), wintypes.DWORD()
        if not w["LookupAccountSidW"](None, psid, name, ctypes.byref(n),
                                      dom, ctypes.byref(m), ctypes.byref(use)):
            raise _win_failed("LookupAccountSidW")
        return sid, f"{dom.value}\\{name.value}"
    finally:
        w["CloseHandle"](token)


def _icacls(*args: str) -> str:
    p = subprocess.run(["icacls", *args], capture_output=True)
    if p.returncode != 0:
        raise SettingsNotPrivate(ACL_REFUSAL)
    try:
        return p.stdout.decode("oem", errors="replace")
    except LookupError:
        return p.stdout.decode("utf-8", errors="replace")


def acl_principals(icacls_output: str, path: str) -> list[str]:
    """The principals `icacls <path>` lists, in order. The first line starts with the path;
    each entry is `PRINCIPAL:(perms)...`; the summary line after a blank line is ignored."""
    out: list[str] = []
    for i, line in enumerate(icacls_output.splitlines()):
        if not line.strip():
            break
        entry = line[len(path):] if i == 0 and line.startswith(path) else line
        entry = entry.strip()
        if ":(" not in entry:
            continue
        out.append(entry.split(":(", 1)[0])
    return out


def _dacl_sddl(path: str) -> str:
    """The DACL of `path` as an SDDL string, e.g. `D:PAI(A;OICI;FA;;;S-1-5-21-...)`.
    Windows only. Read through the Win32 security API, so the check compares SIDs and
    does not depend on how icacls prints names (Windows run 3: the names icacls printed
    did not equal LookupAccountSidW's DOMAIN\\name, so every save was refused)."""
    import ctypes
    from ctypes import wintypes

    w = _win_functions()
    SE_FILE_OBJECT, DACL_SECURITY_INFORMATION, SDDL_REVISION_1 = 1, 0x4, 1
    dacl, sd = ctypes.c_void_p(), ctypes.c_void_p()
    rc = w["GetNamedSecurityInfoW"](path, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
                                    None, None, ctypes.byref(dacl), None, ctypes.byref(sd))
    if rc != 0:
        err = SettingsNotPrivate(ACL_REFUSAL)
        err.__cause__ = OSError(f"GetNamedSecurityInfoW failed, Windows error {rc}")
        raise err
    try:
        text = wintypes.LPWSTR()
        if not w["ConvertSecurityDescriptorToStringSecurityDescriptorW"](
                sd, SDDL_REVISION_1, DACL_SECURITY_INFORMATION, ctypes.byref(text), None):
            raise _win_failed("ConvertSecurityDescriptorToStringSecurityDescriptorW")
        try:
            return text.value or ""
        finally:
            w["LocalFree"](ctypes.cast(text, ctypes.c_void_p))
    finally:
        w["LocalFree"](sd)


_SDDL_ALIAS_RID = {"LA": "-500", "LG": "-501"}  # the machine's own Administrator and Guest


def dacl_is_only(sddl: str, sid: str) -> bool:
    """True when the SDDL DACL is protected (inherits nothing) and every entry allows
    `sid` and nobody else. Anything not understood is False: a NULL DACL, a deny or
    conditional entry, another principal, or no entry at all."""
    m = re.fullmatch(r"D:([A-Z]*)((?:\([^()]*\))+)", sddl.strip())
    if not m:
        return False
    flags, aces = m.group(1), m.group(2)
    if not re.fullmatch(r"(?:P|AI|AR)*", flags) or "P" not in re.sub(r"AI|AR", "", flags):
        return False
    for ace in re.findall(r"\(([^()]*)\)", aces):
        fields = ace.split(";")
        if len(fields) != 6 or fields[0] != "A":
            return False
        who = fields[5]
        if who.upper() in _SDDL_ALIAS_RID:
            if not sid.endswith(_SDDL_ALIAS_RID[who.upper()]):
                return False
        elif who.upper() != sid.upper():
            return False
    return True


def user_only_sddl(sid: str, *, folder: bool) -> str:
    """The DACL Beacon sets: protected (inherits nothing), one entry, full control for
    the user; on a folder it is inherited by what is created inside."""
    return f"D:P(A;{'OICI' if folder else ''};FA;;;{sid})"


def _set_dacl(path: str, sddl: str) -> None:
    """Replace the DACL of `path` with `sddl`, protected. Windows only.

    The whole DACL is replaced, not edited: on CPython 3.12.4 and later,
    `mkdir(mode=0o700)` on Windows already gives a folder explicit SYSTEM,
    Administrators and OWNER RIGHTS entries, which an icacls grant leaves in place
    (Windows run 3). Setting the DACL also clears entries an earlier build left."""
    import ctypes
    from ctypes import wintypes

    w = _win_functions()
    SE_FILE_OBJECT, SDDL_REVISION_1 = 1, 1
    DACL_SECURITY_INFORMATION, PROTECTED_DACL_SECURITY_INFORMATION = 0x4, 0x80000000
    sd = ctypes.c_void_p()
    if not w["ConvertStringSecurityDescriptorToSecurityDescriptorW"](
            sddl, SDDL_REVISION_1, ctypes.byref(sd), None):
        raise _win_failed("ConvertStringSecurityDescriptorToSecurityDescriptorW")
    try:
        present, defaulted, dacl = wintypes.BOOL(), wintypes.BOOL(), ctypes.c_void_p()
        if not w["GetSecurityDescriptorDacl"](sd, ctypes.byref(present), ctypes.byref(dacl),
                                              ctypes.byref(defaulted)):
            raise _win_failed("GetSecurityDescriptorDacl")
        if not present.value or not dacl.value:
            # A missing or NULL DACL would let everyone in; never set one.
            err = SettingsNotPrivate(ACL_REFUSAL)
            err.__cause__ = OSError(f"{sddl!r} gave no DACL")
            raise err
        rc = w["SetNamedSecurityInfoW"](path, SE_FILE_OBJECT,
                                        DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION,
                                        None, None, dacl, None)
        if rc != 0:
            err = SettingsNotPrivate(ACL_REFUSAL)
            err.__cause__ = OSError(f"SetNamedSecurityInfoW failed, Windows error {rc}")
            raise err
    finally:
        w["LocalFree"](sd)


def _lock_down(p: Path, *, folder: bool) -> None:
    sid, name = _current_user()
    _set_dacl(str(p), user_only_sddl(sid, folder=folder))
    sddl = _dacl_sddl(str(p))
    if not dacl_is_only(sddl, sid):
        try:
            seen = acl_principals(_icacls(str(p)), str(p))
        except SettingsNotPrivate:
            seen = ["(icacls could not list it)"]
        err = SettingsNotPrivate(ACL_REFUSAL)
        err.__cause__ = OSError(f"read back {sddl!r}; icacls lists {seen!r}; "
                                f"expected only {sid} ({name})")
        raise err


def stdin_is_terminal() -> bool:
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (ValueError, OSError):
        return False
