"""The credential is read by EXACT NAME, from an `export NAME=` line or a bare
one, and the ledger keeps a per-UTC-day tally that survives the 24-hour prune.

From the 2026-09-04 patch, reviewed and reduced: the name override it
introduced was withdrawn by its requester (one token per account, no caller);
what lands is the export-tolerant exact match, which the old substring test got
wrong, and the daily tally, which is what lets the account page be checked
against the ledger by date.
"""
from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest

NAME = "COURTLISTENER_API_TOKEN"


def _load(monkeypatch, env_file, **env):
    for k in (NAME, "BEACON_CL_LEDGER"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BEACON_ENV_FILE", str(env_file))
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    import beacon.groundtruth.courtlistener_quota as q
    return importlib.reload(q)


def test_from_the_environment_first(monkeypatch, tmp_path):
    q = _load(monkeypatch, tmp_path / "none.env", **{NAME: "a" * 40})
    assert q._token() == "a" * 40


def test_from_an_EXPORT_line_in_the_env_file(monkeypatch, tmp_path):
    """🔴 THE SHAPE THE REAL .env HAS — three export lines, zero bare ones,
    counted without printing a value. A prefix test that required the line to
    START with the name stopped finding the default credential in the file."""
    f = tmp_path / "b.env"; f.write_text(f'export OTHER=x\nexport {NAME}="{"b" * 40}"\n')
    assert _load(monkeypatch, f)._token() == "b" * 40


def test_from_a_bare_name_line_too(monkeypatch, tmp_path):
    """Both forms must work — the export strip is optional, not required."""
    f = tmp_path / "c.env"; f.write_text(f"{NAME}={'c' * 40}\n")
    assert _load(monkeypatch, f)._token() == "c" * 40


def test_the_exact_name_and_never_a_substring(monkeypatch, tmp_path):
    """What the old substring test got wrong: `COURTLISTENER_API_TOKEN_OLD=` read
    as the token."""
    f = tmp_path / "d.env"; f.write_text(f"{NAME}_OLD={'d' * 40}\nexport NOT_{NAME}=z\n")
    q = _load(monkeypatch, f)   # one load: a reload mints a new QuotaStop the first cannot catch
    with pytest.raises(q.QuotaStop) as ex:
        q._token()
    assert "d" * 40 not in str(ex.value)


def test_missing_everywhere_names_the_variable_and_the_file_never_a_value(monkeypatch, tmp_path):
    q = _load(monkeypatch, tmp_path / "none.env")
    with pytest.raises(q.QuotaStop) as ex:
        q._token()
    assert NAME in str(ex.value) and "none.env" in str(ex.value)


# ------------------------------------------------------- per-UTC-day tally

def test_each_slot_increments_todays_utc_tally_beside_history(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    ledger = tmp_path / "ledger.json"
    q = _load(monkeypatch, tmp_path / "none.env", BEACON_CL_LEDGER=str(ledger), **{NAME: "e" * 40})
    saved = q.TIER1["spacing"]; q.TIER1["spacing"] = 0.0
    try:
        q.account(); q.account()
    finally:
        q.TIER1["spacing"] = saved
    led = json.loads(ledger.read_text())
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    assert led["daily"] == {today: 2}
    assert len(led["history"]) == 2, "the tally is BESIDE history, not instead of it"
