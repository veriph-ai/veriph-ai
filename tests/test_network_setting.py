"""`BEACON_NETWORK`: one setting, off by default, read at every call.

The rule is deliberately narrow: unset and exactly `off` are
off; exactly `on` is on; anything else is invalid and raises rather than being
read as one state or the other. The environment is read per call, never at
import, so a process that changes it between requests sees the change.

Nothing here reaches the network: the CLI refuses an invalid setting before it
builds a source, and `doctor` refuses before it probes.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

import conftest
from beacon import cli, mcp_server, netpolicy


INVALID = ["", "ON", "Off", " on", "on ", "1", "true", "yes", "off\n"]

README = Path(__file__).resolve().parents[1] / "README.md"


def _invalid_message(value: str) -> str:
    return (
        f'BEACON_NETWORK must be "on" or "off" (unset means off); got {value!r}'
    )


# --- the rule ------------------------------------------------------------------


@pytest.mark.parametrize("value", [None, "off"])
def test_unset_and_off_are_off(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(netpolicy.NETWORK_ENV, raising=False)
    else:
        monkeypatch.setenv(netpolicy.NETWORK_ENV, value)
    assert netpolicy.network_enabled() is False


def test_exactly_on_is_on(monkeypatch):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "on")
    assert netpolicy.network_enabled() is True


@pytest.mark.parametrize("value", INVALID)
def test_every_other_value_is_invalid_and_raises(monkeypatch, value):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, value)
    with pytest.raises(netpolicy.NetworkSettingInvalid) as excinfo:
        netpolicy.network_enabled()
    assert str(excinfo.value) == _invalid_message(value)
    assert isinstance(excinfo.value, ValueError)


def test_the_setting_is_read_at_every_call_not_at_import(monkeypatch):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "off")
    assert netpolicy.network_enabled() is False
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "on")
    assert netpolicy.network_enabled() is True
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "off")
    assert netpolicy.network_enabled() is False


def test_importing_with_an_invalid_value_does_not_raise(monkeypatch):
    """Import must not read the setting; only a call does."""
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "not-a-setting")
    importlib.reload(netpolicy)  # would raise here if import read the value
    with pytest.raises(netpolicy.NetworkSettingInvalid):
        netpolicy.network_enabled()


def test_user_agent_is_the_package_version():
    import beacon

    assert netpolicy.user_agent() == f"veriph-ai/{beacon.__version__}"
    assert netpolicy.user_agent().startswith("veriph-ai/")


# --- an invalid setting stops the shipped surfaces -----------------------------


def test_check_refuses_an_invalid_setting_before_anything_is_sent(monkeypatch, tmp_path, capsys):
    brief = tmp_path / "brief.md"
    brief.write_text("The rule is settled.", encoding="utf-8")
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "maybe")
    before = len(conftest.ATTEMPTS)

    assert cli.main(["check", str(brief)]) == 2

    assert capsys.readouterr().err.strip() == f"refusing to run: {_invalid_message('maybe')}"
    assert len(conftest.ATTEMPTS) == before


def test_doctor_refuses_an_invalid_setting_before_anything_is_sent(monkeypatch, capsys):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "maybe")
    before = len(conftest.ATTEMPTS)

    assert cli.main(["doctor"]) == 2

    assert capsys.readouterr().err.strip() == f"refusing to run: {_invalid_message('maybe')}"
    assert len(conftest.ATTEMPTS) == before


def test_the_mcp_gate_raises_at_the_first_tool_call(monkeypatch):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "maybe")
    # An earlier test's cached gate must not hide the refusal.
    monkeypatch.setattr(mcp_server, "_gate", None)
    monkeypatch.setattr(mcp_server, "_audit", None)
    before = len(conftest.ATTEMPTS)

    with pytest.raises(netpolicy.NetworkSettingInvalid) as excinfo:
        mcp_server._get_gate()

    assert str(excinfo.value) == _invalid_message("maybe")
    assert len(conftest.ATTEMPTS) == before


# --- the README states the boundary -------------------------------------------


def test_readme_has_the_section_and_names_every_covered_path():
    text = README.read_text(encoding="utf-8")
    assert "## What leaves this machine" in text
    assert "BEACON_NETWORK" in text
    for path in (
        "citation lookups",
        "opinion text",
        "the adverse search",
        "the document fetcher",
        "`doctor` command's token check",
        "the quota tool",
        "the cloud model verifier",
    ):
        assert path in text, path


def test_readme_carries_both_sentences():
    text = README.read_text(encoding="utf-8")
    assert (
        "After the CourtListener API refuses a request with HTTP 429 on its last retry"
    ) in text
    assert "BEACON_NETWORK does not cover:" in text
