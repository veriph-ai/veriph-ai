"""The trustees of an SDDL DACL, as SID strings.

SDDL writes some SIDs as two-letter aliases: the machine's own Administrator (RID 500)
is written "LA", not "S-1-5-21-...-500". A test that compares the SDDL text with the
user's SID string fails when the user is that account. Here an alias is resolved by
Windows itself, through ConvertStringSidToSidW, so the test does not rely on the
product's own alias table.
"""
import re


def trustees(sddl: str, resolve=None) -> list[str]:
    """Each entry's trustee, in S-1-... form and upper case, in order."""
    resolve = resolve or windows_sid
    return [(who if who.upper().startswith("S-") else resolve(who)).upper()
            for who in re.findall(r";([^;()]*)\)", sddl)]


def windows_sid(alias: str) -> str:
    """The SID string Windows gives for an SDDL SID string or alias, such as "LA" or "BA"."""
    import ctypes
    from ctypes import wintypes

    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    adv.ConvertStringSidToSidW.restype = wintypes.BOOL
    adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    adv.ConvertSidToStringSidW.restype = wintypes.BOOL
    k32.LocalFree.argtypes = [ctypes.c_void_p]
    k32.LocalFree.restype = ctypes.c_void_p
    psid = ctypes.c_void_p()
    if not adv.ConvertStringSidToSidW(alias, ctypes.byref(psid)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        text = ctypes.c_void_p()
        if not adv.ConvertSidToStringSidW(psid, ctypes.byref(text)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.wstring_at(text.value)
        finally:
            k32.LocalFree(text)
    finally:
        k32.LocalFree(psid)
