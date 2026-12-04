"""The Win32 calls behind `veriph-ai token` on Windows, run on any OS against a stand-in.

On the first Windows run, saving a token failed in `user_settings._current_user`. That
code called advapi32 and kernel32 with no argument or return types declared. Undeclared,
ctypes passes and returns a 32-bit C int, so a HANDLE or a pointer can be cut on 64-bit
Windows. These tests replace `ctypes.WinDLL` with a stand-in library. Each stand-in
function checks that its types were declared before it was called, converts every
argument through the declared type (as ctypes does), and checks that each handle or
pointer slot has a pointer type. The handle and SID values used are wider than 32 bits,
so a cut value fails the test.

The real Windows calls are exercised by tests/test_token_command.py on Windows.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

import pytest

from beacon import user_settings as us
from sddl_sids import trustees, windows_sid

# Win32 signatures (Microsoft's documentation): "p" = a pointer type (HANDLE, PSID,
# LPWSTR, PDWORD, LPVOID, HLOCAL), 4 = a 32-bit integer on Windows (DWORD, BOOL, an enum).
SIGNATURES = {
    "GetCurrentProcess": ("p", []),
    "OpenProcessToken": (4, ["p", 4, "p"]),
    "GetTokenInformation": (4, ["p", 4, "p", 4, "p"]),
    "ConvertSidToStringSidW": (4, ["p", "p"]),
    "LocalFree": ("p", ["p"]),
    "LookupAccountSidW": (4, ["p", "p", "p", "p", "p", "p", "p"]),
    "CloseHandle": (4, ["p"]),
    "GetNamedSecurityInfoW": (4, ["p", 4, 4, "p", "p", "p", "p", "p"]),  # returns an error code
    "ConvertSecurityDescriptorToStringSecurityDescriptorW": (4, ["p", 4, 4, "p", "p"]),
    "ConvertStringSecurityDescriptorToSecurityDescriptorW": (4, ["p", 4, "p", "p"]),
    "GetSecurityDescriptorDacl": (4, ["p", "p", "p", "p"]),
    "SetNamedSecurityInfoW": (4, ["p", 4, 4, "p", "p", "p", "p"]),  # returns an error code
}
PROCESS = 0x7FFF_0000_0001  # wider than 32 bits on purpose
TOKEN = 0x7FFE_0000_0042
SID = 0x7FFD_0000_1000
SD = 0x7FFC_0000_2000
SDDL = "D:PAI(A;OICI;FA;;;S-1-5-21-7)"
NEW_SD = 0x7FFB_0000_3000
DACL = 0x7FFB_0000_3040
SET: list = []  # (path, SDDL) pairs the stand-in was asked to set
DACL_PRESENT = [1]  # set to [0] to make the stand-in return no DACL
_ERROR_CODE_CALLS = ("GetNamedSecurityInfoW", "SetNamedSecurityInfoW")
_UNSET = object()


_POINTERS = (ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_char_p, ctypes._Pointer)
# 4 bytes on Windows (LLP64); `long` is 8 bytes on macOS and Linux, so this is a type
# check, not a sizeof check.
_INT32 = (ctypes.c_int, ctypes.c_uint, ctypes.c_long, ctypes.c_ulong)


def _ok(t, want) -> bool:
    """A handle or pointer slot needs a pointer type, never an integer of any size."""
    if want == "p":
        return isinstance(t, type) and issubclass(t, _POINTERS)
    return t in _INT32


class _Fn:
    def __init__(self, log: list, name: str, impl):
        self.log, self.name, self.impl = log, name, impl
        self.restype = _UNSET
        self.argtypes = None

    def __call__(self, *args):
        assert self.restype is not _UNSET, f"{self.name}: restype was not declared"
        assert self.argtypes is not None, f"{self.name}: argtypes were not declared"
        res, params = SIGNATURES[self.name]
        assert len(self.argtypes) == len(params) == len(args), self.name
        assert _ok(self.restype, res), f"{self.name}: restype {self.restype} is not {res}"
        for i, (t, want) in enumerate(zip(self.argtypes, params, strict=True)):
            assert _ok(t, want), f"{self.name} argument {i}: {t} is not {want}"
            t.from_param(args[i])  # raises as ctypes would, for a value the type refuses
        self.log.append(self.name)
        return self.impl(*args)


def _value(x):
    return getattr(x, "value", x)


def _fake_windll(log: list, fail: str | None = None):
    def call(name, impl):
        if name != fail:
            return impl
        # GetNamedSecurityInfoW reports failure as a non-zero error code; the others as 0.
        return (lambda *a: 5) if name in _ERROR_CODE_CALLS else (lambda *a: 0)

    def get_token_information(token, cls, buf, length, size):
        assert _value(token) == TOKEN, "the token handle was cut"
        if buf is None:
            size._obj.value = 16
            return 0
        ctypes.c_void_p.from_buffer(buf).value = SID
        return 1

    def open_process_token(process, access, token):
        assert _value(process) == PROCESS, "the process handle was cut"
        token._obj.value = TOKEN
        return 1

    def convert(psid, out):
        assert _value(psid) == SID, "the SID pointer was cut"
        out._obj.value = "S-1-5-21-7"
        return 1

    def lookup(system, psid, name, n, dom, m, use):
        assert _value(psid) == SID
        name.value, dom.value = "alice", "HOST"
        return 1

    def get_named(path, objtype, info, owner, group, dacl, sacl, sd):
        assert isinstance(path, str) and objtype == 1 and info == 4
        assert owner is None and group is None and sacl is None
        sd._obj.value = SD
        return 0

    def to_sddl(sd, revision, info, out, length):
        assert _value(sd) == SD, "the security descriptor pointer was cut"
        out._obj.value = SDDL
        return 1

    pending: dict = {}

    def from_sddl(text, revision, out, size):
        assert revision == 1 and size is None
        pending["sddl"] = text
        out._obj.value = NEW_SD
        return 1

    def get_dacl(sd, present, dacl, defaulted):
        assert _value(sd) == NEW_SD, "the new security descriptor pointer was cut"
        present._obj.value = DACL_PRESENT[0]
        dacl._obj.value = DACL if DACL_PRESENT[0] else None
        return 1

    def set_named(path, objtype, info, owner, group, dacl, sacl):
        assert objtype == 1
        assert info == 0x80000004, f"the DACL must be set PROTECTED (info {info:#x})"
        assert owner is None and group is None and sacl is None
        assert _value(dacl) == DACL, "the DACL pointer was cut"
        SET.append((path, pending["sddl"]))
        return 0

    impls = {
        "ConvertStringSecurityDescriptorToSecurityDescriptorW": from_sddl,
        "GetSecurityDescriptorDacl": get_dacl,
        "SetNamedSecurityInfoW": set_named,
        "GetNamedSecurityInfoW": get_named,
        "ConvertSecurityDescriptorToStringSecurityDescriptorW": to_sddl,
        "GetCurrentProcess": lambda: PROCESS,
        "OpenProcessToken": open_process_token,
        "GetTokenInformation": get_token_information,
        "ConvertSidToStringSidW": convert,
        "LocalFree": lambda p: None,
        "LookupAccountSidW": lookup,
        "CloseHandle": lambda h: (_value(h) == TOKEN) or pytest.fail("the token handle was cut"),
    }
    libs: dict[str, object] = {}

    def windll(name, use_last_error=False):
        lib = libs.setdefault(name, type("Lib", (), {})())
        for fn, impl in impls.items():
            if not hasattr(lib, fn):
                setattr(lib, fn, _Fn(log, fn, call(fn, impl)))
        return lib

    return windll


@pytest.fixture
def fake(monkeypatch):
    def install(fail: str | None = None) -> list:
        log: list = []
        monkeypatch.setattr(ctypes, "WinDLL", _fake_windll(log, fail), raising=False)
        monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
        return log
    return install


def test_every_call_is_declared_and_no_handle_is_cut(fake):
    log = fake()
    assert us._current_user() == ("S-1-5-21-7", "HOST\\alice")
    assert log == ["GetCurrentProcess", "OpenProcessToken", "GetTokenInformation",
                   "GetTokenInformation", "ConvertSidToStringSidW", "LocalFree",
                   "LookupAccountSidW", "CloseHandle"]


def test_every_declared_signature_matches_windows():
    """The declared types, checked against the documented sizes without calling anything."""
    import types

    funcs = {}
    lib = type("Lib", (), {n: types.SimpleNamespace() for n in SIGNATURES})()

    def windll(name, use_last_error=False):
        return lib

    mp = pytest.MonkeyPatch()
    mp.setattr(ctypes, "WinDLL", windll, raising=False)
    try:
        funcs = us._win_functions()
    finally:
        mp.undo()
    assert set(funcs) == set(SIGNATURES)
    for name, (res, params) in SIGNATURES.items():
        f = funcs[name]
        assert _ok(f.restype, res), name
        assert len(f.argtypes) == len(params), name
        assert all(_ok(t, x) for t, x in zip(f.argtypes, params, strict=True)), name


@pytest.mark.parametrize("fail", ["OpenProcessToken", "GetTokenInformation",
                                  "ConvertSidToStringSidW", "LookupAccountSidW"])
def test_a_failed_call_refuses_and_names_the_call(fake, fail):
    log = fake(fail)
    with pytest.raises(us.SettingsNotPrivate) as e:
        us._current_user()
    assert str(e.value) == us.ACL_REFUSAL
    cause = str(e.value.__cause__)
    assert cause.startswith(fail) and cause.endswith("failed, Windows error 5"), cause
    if fail != "OpenProcessToken":
        assert log[-1] == "CloseHandle", "the token handle was not closed"


def test_the_dacl_is_read_through_the_security_api(fake):
    log = fake()
    assert us._dacl_sddl("C:\\Users\\alice\\AppData\\Local\\veriph-ai") == SDDL
    assert log == ["GetNamedSecurityInfoW", "ConvertSecurityDescriptorToStringSecurityDescriptorW",
                   "LocalFree", "LocalFree"]


@pytest.mark.parametrize("fail", ["GetNamedSecurityInfoW",
                                  "ConvertSecurityDescriptorToStringSecurityDescriptorW"])
def test_a_failed_dacl_read_refuses_and_names_the_call(fake, fail):
    log = fake(fail)
    with pytest.raises(us.SettingsNotPrivate) as e:
        us._dacl_sddl("C:\\x")
    assert str(e.value) == us.ACL_REFUSAL
    cause = str(e.value.__cause__)
    assert cause.startswith(fail) and cause.endswith("failed, Windows error 5"), cause
    if fail != "GetNamedSecurityInfoW":
        assert log[-1] == "LocalFree", "the security descriptor was not freed"


def test_the_whole_dacl_is_set_protected(fake):
    SET.clear()
    log = fake()
    us._set_dacl("C:\\x\\veriph-ai", "D:P(A;OICI;FA;;;S-1-5-21-7)")
    assert SET == [("C:\\x\\veriph-ai", "D:P(A;OICI;FA;;;S-1-5-21-7)")]
    assert log == ["ConvertStringSecurityDescriptorToSecurityDescriptorW", "GetSecurityDescriptorDacl",
                   "SetNamedSecurityInfoW", "LocalFree"]


@pytest.mark.parametrize("fail", ["ConvertStringSecurityDescriptorToSecurityDescriptorW",
                                  "GetSecurityDescriptorDacl", "SetNamedSecurityInfoW"])
def test_a_failed_set_refuses_and_names_the_call(fake, fail):
    SET.clear()
    log = fake(fail)
    with pytest.raises(us.SettingsNotPrivate) as e:
        us._set_dacl("C:\\x", "D:P(A;;FA;;;S-1-5-21-7)")
    assert str(e.value) == us.ACL_REFUSAL
    cause = str(e.value.__cause__)
    assert cause.startswith(fail) and cause.endswith("failed, Windows error 5"), cause
    assert SET == []
    if fail != "ConvertStringSecurityDescriptorToSecurityDescriptorW":
        assert log[-1] == "LocalFree", "the security descriptor was not freed"


def test_a_descriptor_without_a_dacl_is_never_set(fake):
    """A missing or NULL DACL lets everyone in; it must refuse, not be applied."""
    SET.clear()
    log = fake()
    DACL_PRESENT[0] = 0
    try:
        with pytest.raises(us.SettingsNotPrivate) as e:
            us._set_dacl("C:\\x", "D:P(A;;FA;;;S-1-5-21-7)")
    finally:
        DACL_PRESENT[0] = 1
    assert "gave no DACL" in str(e.value.__cause__)
    assert SET == [] and "SetNamedSecurityInfoW" not in log and log[-1] == "LocalFree"


def test_wintypes_handle_is_pointer_sized():
    assert ctypes.sizeof(wintypes.HANDLE) == ctypes.sizeof(ctypes.c_void_p)


@pytest.mark.skipif(os.name != "nt", reason="the real Win32 calls; Windows only")
def test_the_real_calls_return_the_current_user():
    try:
        sid, name = us._current_user()
    except us.SettingsNotPrivate as e:
        pytest.fail(f"_current_user refused: {e.__cause__}")
    assert sid.startswith("S-1-5-"), sid
    assert "\\" in name and name.split("\\", 1)[1], name


@pytest.mark.skipif(os.name != "nt", reason="the real Win32 calls; Windows only")
def test_the_real_read_back_of_a_locked_folder_is_only_the_user(tmp_path):
    """Through _private_dir itself: CPython 3.12.4+ mkdir(mode=0o700) adds SYSTEM,
    Administrators and OWNER RIGHTS entries (run 3); none may survive."""
    d = tmp_path / "private"
    us._private_dir(d)
    sid, _name = us._current_user()
    sddl = us._dacl_sddl(str(d))
    assert trustees(sddl) == [sid.upper()], sddl
    assert us.dacl_is_only(sddl, sid), sddl


# --- SDDL aliases in the read-back ---------------------------------------------------------

ADMIN = "S-1-5-21-1111-2222-3333-500"


def test_an_alias_trustee_is_read_as_the_sid_it_stands_for():
    """The built-in Administrator's DACL reads back as "LA", not its SID string."""
    resolve = {"LA": ADMIN}.get
    assert trustees("D:PAI(A;OICI;FA;;;LA)", resolve) == [ADMIN]
    assert trustees("D:PAI(A;OICI;FA;;;s-1-5-21-9)", resolve) == ["S-1-5-21-9"]


def test_an_alias_for_another_principal_is_not_the_user():
    resolve = {"LA": ADMIN, "BA": "S-1-5-32-544"}.get
    assert trustees("D:PAI(A;OICI;FA;;;BA)", resolve) != [ADMIN]
    assert trustees("D:PAI(A;OICI;FA;;;LA)(A;OICI;FA;;;BA)", resolve) != [ADMIN]


@pytest.mark.skipif(os.name != "nt", reason="the real Win32 calls; Windows only")
def test_windows_resolves_a_well_known_alias():
    # Control: BA is the well-known Administrators group on every Windows machine.
    assert windows_sid("BA") == "S-1-5-32-544"
    assert trustees("D:P(A;;FA;;;BA)") == ["S-1-5-32-544"]
