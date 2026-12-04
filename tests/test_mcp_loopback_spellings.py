"""`is_loopback`'s IPv6 spellings: bare long forms are loopback, bracketed are not.

`::1` has many bare spellings and `ipaddress` accepts them all, so
`is_loopback` treats them as loopback. It matches the bracketed form by exact
text, so only `[::1]` is accepted; `[0::1]` and `[0:0:0:0:0:0:0:1]` are
refused. `tests/test_mcp_small_items.py`'s `_LOOPBACK_ANSWERS` table is not
edited.
"""

from __future__ import annotations

from beacon.mcp_auth import is_loopback


def test_bare_long_spellings_of_loopback_are_loopback():
    assert is_loopback("0::1") is True
    assert is_loopback("0:0:0:0:0:0:0:1") is True


def test_bracketed_long_spellings_of_loopback_are_not_loopback():
    assert is_loopback("[0::1]") is False
    assert is_loopback("[0:0:0:0:0:0:0:1]") is False
