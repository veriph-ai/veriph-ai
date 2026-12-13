"""CourtListener's reply wait is 60 s by default, a user may set it from 5 to 300 s, any other
value stops the run before any lookup (as an invalid BEACON_NETWORK does), and the connect wait
stays short. Decisions 2026-12-06, "Product CourtListener timeout: 60 s default,
user-configurable": a lookups-on Word run lost two citations to read timeouts at 20 s.

Nothing here reaches CourtListener.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

import conftest
from beacon import cli, mcp_server, netpolicy
from beacon.groundtruth import courtlistener as CL
from beacon.groundtruth.courtlistener import CourtListenerSource

ENV = "BEACON_COURTLISTENER_TIMEOUT"


def _client_timeout() -> httpx.Timeout:
    src = CourtListenerSource(api_token="t")
    try:
        return src._get_client().timeout
    finally:
        asyncio.run(src.aclose())


def test_the_default_reply_wait_is_60_seconds_and_connect_10(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    t = _client_timeout()
    assert (t.read, t.connect) == (60.0, 10.0), t


def test_a_user_setting_inside_the_bounds_is_used(monkeypatch):
    monkeypatch.setenv(ENV, "120")
    t = _client_timeout()
    assert (t.read, t.connect) == (120.0, 10.0), t


def test_a_low_setting_also_caps_the_connect_wait(monkeypatch):
    monkeypatch.setenv(ENV, "5")
    t = _client_timeout()
    assert (t.read, t.connect) == (5.0, 5.0), t


OUT_OF_RANGE = ["4.9", "301", "-60", "0"]
NOT_A_NUMBER = ["abc", "nan", "60s", "inf"]
INVALID = OUT_OF_RANGE + NOT_A_NUMBER


def _message(raw: str) -> str:
    return f"BEACON_COURTLISTENER_TIMEOUT must be a number of seconds from 5 to 300 (unset means 60); got {raw!r}"


@pytest.mark.parametrize("raw", INVALID)
def test_an_out_of_range_or_non_numeric_setting_raises_the_network_setting_error(monkeypatch, raw):
    monkeypatch.setenv(ENV, raw)
    with pytest.raises(CL.TimeoutSettingInvalid) as excinfo:
        CL.read_timeout_setting()
    assert str(excinfo.value) == _message(raw)
    # The invalid-BEACON_NETWORK error, so every place that stops a run for it stops it for this.
    assert isinstance(excinfo.value, netpolicy.NetworkSettingInvalid)


@pytest.mark.parametrize("raw", ["301", "abc"])
def test_check_refuses_an_invalid_timeout_with_one_line_before_anything_is_sent(monkeypatch, tmp_path, capsys, raw):
    brief = tmp_path / "brief.md"
    brief.write_text("See Alder v. Birch, 512 F.3d 101 (9th Cir. 2008).", encoding="utf-8")
    monkeypatch.setenv("BEACON_NETWORK", "on")
    monkeypatch.setenv(ENV, raw)
    built: list = []
    monkeypatch.setattr(CourtListenerSource, "_get_client", lambda self: built.append(1))
    before = len(conftest.ATTEMPTS)
    assert cli.main(["check", str(brief)]) == 2
    err = capsys.readouterr().err.strip()
    assert err == f"refusing to run: {_message(raw)}", err
    assert len(conftest.ATTEMPTS) == before and built == []


@pytest.mark.parametrize("raw", ["0", "60s"])
def test_doctor_refuses_an_invalid_timeout_with_one_line_before_anything_is_sent(monkeypatch, capsys, raw):
    monkeypatch.setenv("BEACON_NETWORK", "on")
    monkeypatch.setenv(ENV, raw)
    before = len(conftest.ATTEMPTS)
    assert cli.main(["doctor"]) == 2
    err = capsys.readouterr().err.strip()
    assert err == f"refusing to run: {_message(raw)}", err
    assert len(conftest.ATTEMPTS) == before


@pytest.mark.parametrize("raw", ["4.9", "inf"])
def test_the_mcp_gate_refuses_an_invalid_timeout_at_the_first_tool_call(monkeypatch, raw):
    monkeypatch.setenv(ENV, raw)
    monkeypatch.setattr(mcp_server, "_gate", None)
    monkeypatch.setattr(mcp_server, "_audit", None)
    before = len(conftest.ATTEMPTS)
    with pytest.raises(netpolicy.NetworkSettingInvalid) as excinfo:
        mcp_server._get_gate()
    assert str(excinfo.value) == _message(raw)
    assert len(conftest.ATTEMPTS) == before


def test_the_bounds_are_inclusive(monkeypatch):
    for raw, want in (("5", 5.0), ("300", 300.0)):
        monkeypatch.setenv(ENV, raw)
        assert CL.read_timeout_setting() == (want, "environment")


def test_the_doctor_probe_uses_the_same_timeout(monkeypatch):
    monkeypatch.setenv("BEACON_NETWORK", "on")
    monkeypatch.setenv(ENV, "90")
    seen: list = []

    class Client:
        def __init__(self, *a, timeout=None, **k):
            seen.append(timeout)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **k):
            raise httpx.ConnectError("no network in tests", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "AsyncClient", Client)
    asyncio.run(cli._probe_courtlistener("t"))
    assert len(seen) == 1 and isinstance(seen[0], httpx.Timeout) and seen[0].read == 90.0, seen


@pytest.mark.parametrize("raw,words", [
    (None, "CourtListener timeout: 60 s (the default; set BEACON_COURTLISTENER_TIMEOUT to change it)"),
    ("45", "CourtListener timeout: 45 s (from BEACON_COURTLISTENER_TIMEOUT)"),
])
def test_doctor_shows_the_timeout_and_its_source(monkeypatch, capsys, raw, words):
    monkeypatch.setenv("BEACON_NETWORK", "off")
    if raw is None:
        monkeypatch.delenv(ENV, raising=False)
    else:
        monkeypatch.setenv(ENV, raw)

    def shipped(api_token=None):
        return CourtListenerSource(api_token=api_token), {}

    async def close(source):
        await source.aclose()

    monkeypatch.setattr(cli, "shipped_source", shipped)
    monkeypatch.setattr(cli, "close_shipped_source", close)
    asyncio.run(cli.doctor())
    out = capsys.readouterr().out
    line = next(x for x in out.splitlines() if "CourtListener timeout:" in x)
    assert words in line and cli.OK in line, line
