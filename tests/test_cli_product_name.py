"""The doctor and command-line lines name the product veriph.ai, not its internal name.

`veriph-ai doctor` opened with "Beacon — credential check" and called the Anthropic key
"Beacon's own". Users read these lines, and the product they installed is veriph.ai.
"""

from __future__ import annotations

import asyncio

import pytest

from beacon import cli, datapaths
from test_token_command import _stub_doctor_lookups


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    for name in ("BEACON_LOCAL_STORE", "BEACON_DATA_ROOT", "COURTLISTENER_API_TOKEN",
                 "BEACON_VERIFIER_API_KEY", "BEACON_CLOUD_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    yield tmp_path


def test_doctor_opens_with_the_product_name(isolated, monkeypatch, capsys):
    monkeypatch.setenv("BEACON_NETWORK", "off")
    cli.main(["doctor"])
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "veriph.ai — credential check", out[:200]


def test_doctor_calls_the_anthropic_key_the_product_own_key(isolated, monkeypatch, capsys):
    monkeypatch.setenv("BEACON_NETWORK", "on")
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    _stub_doctor_lookups(monkeypatch)
    asyncio.run(cli.doctor())
    out = capsys.readouterr().out
    assert "BEACON_VERIFIER_API_KEY is veriph.ai's own Anthropic key" in out, out
    assert "Beacon's own" not in out


def test_the_holding_line_names_the_product():
    from types import SimpleNamespace

    from beacon.gate import NOT_CHECKED_THIS_RELEASE, not_checked_this_release_summary

    check = next(iter(NOT_CHECKED_THIS_RELEASE))
    finding = SimpleNamespace(check=check, summary=not_checked_this_release_summary(check))
    line = cli.not_checked_this_release_line(SimpleNamespace(findings=[finding]))
    assert line is not None
    assert line.endswith("— veriph.ai does not judge how a brief states a cited case's holding."), line


def test_the_data_root_messages_name_the_product():
    assert datapaths._UNSET.endswith("the folder that holds veriph.ai's local data")
    assert datapaths._EMPTY.endswith("the folder that holds veriph.ai's local data")
