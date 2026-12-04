"""Release 1 scope (S2): the intake hidden-text notice is off, and the record names it.

Ruled 2026-11-27 (the owner's ruling): the notice does not run in release 1. With the switch
at its default, intake neither builds the notice row nor runs the check, the row is
fixed, and the summary and the record print W1. An intake.json written before the
switch, in any of the four states, renders as it did.
"""
from __future__ import annotations

import json
import os

import pytest

from beacon import cli, hidden_text, intake as I
from beacon.provenance import AuditLog
from beacon.record_log import choose_log
from beacon.verification_record import INTAKE_LABELS

from test_intake import F, _mk, _write, env, isolated, poppler, pytestmark  # noqa: F401  (fixtures)
from test_record_cli import snap_store, wal_store  # noqa: F401  (fixtures: a corpus identity for the record)
from test_verification_record_export import INTAKE, _render

W1 = "Hidden-text notice: not run. It is not in release 1."
OFF_ROW = {"state": "off", "text": W1, "detail": None}
IDS = ["--filing", "Opening Brief", "--caption", "Doe v. Roe, No. 26-1", "--forum", "9th Cir."]


def _never(*_a, **_k):
    raise AssertionError("the hidden-text check ran with the notice off")


def test_the_notice_is_off_by_default():
    assert I.HIDDEN_TEXT_NOTICE is False


def test_an_intake_with_the_notice_off_runs_no_check_and_prints_w1(env, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(hidden_text, "check", _never)
    monkeypatch.setattr(hidden_text, "notice_row", _never)
    text_path, rec = I.run_intake(_write(tmp_path / "one.pdf", F.brief(1)), _mk(tmp_path / "o"))
    assert text_path is not None
    assert rec["hidden_text_notice"] == OFF_ROW
    assert f"        {W1}" in I.summary_lines(rec)


def test_the_record_of_an_intake_with_the_notice_off_holds_w1_once(env, snap_store, tmp_path, monkeypatch):
    monkeypatch.setattr(hidden_text, "check", _never)
    pdf = _write(tmp_path / "one.pdf", F.brief(1))
    out, rec_path = tmp_path / "out", tmp_path / "record.md"
    rc = cli.main(["intake", str(pdf), "--out", str(out), "--record", str(rec_path), *IDS])
    assert rc in cli.EXIT_CODES.values()
    assert json.loads((out / I.RECORD_NAME).read_text())["hidden_text_notice"] == OFF_ROW
    rendered = rec_path.read_text(encoding="utf-8")
    assert rendered.count(f"| {INTAKE_LABELS['notice']} | {W1} |") == 1
    log = choose_log(rec_path, os.environ.get("BEACON_AUDIT_LOG"))
    assert log.exists()
    assert AuditLog(log).verify_chain() == []


@pytest.mark.parametrize("row", [
    {"state": "noticed", "text": hidden_text.NOTICE_W1.format(pages="2")},
    {"state": "not_noticed", "text": hidden_text.NOT_NOTICED},
    {"state": "not_noticed_partial",
     "text": f"{hidden_text.NOT_NOTICED} The off-page part was not checked on pages 3."},
    {"state": "not_checked", "text": hidden_text.NOT_CHECKED.format(why="render: forced")},
], ids=lambda r: r["state"])
def test_an_older_intake_json_in_each_state_renders_its_own_row(tmp_path, row):
    """verification_record.py did not change: the row's text is printed as it stands."""
    section = _render(tmp_path, intake={**INTAKE, "hidden_text_notice": row}).split(
        "## Document verified", 1)[1].split("## 1.", 1)[0]
    assert section.count(f"| {INTAKE_LABELS['notice']} | {row['text']} |") == 1
    assert W1 not in section
