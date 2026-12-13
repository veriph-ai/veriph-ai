"""The reporter-series check says what it did, in every place a reader sees it.

1. The NOT RUN row is listed in the record's `checks_not_run`, although it does not
   block and a brief with no other problem still reads PASSED (ruled 2026-12-12).
2. The Word comment and the coverage statement never say a series "does not exist":
   the list is closed at a date. The Word summary carries the NOT RUN line.
3. One run decides once whether the list is stale, so a run that crosses midnight on
   the last day cannot both block on a series and say the check did not run.
4. A stale run carries the NOT RUN row in place of the row of the check's limits, not
   beside it.
5. A blank installed version is said in words, and with no reporter list on the
   machine the check says it did not run, never that series "were checked".
"""

from __future__ import annotations

import datetime as _dt

import pytest

import beacon.annotate as AN
import beacon.reporter_universe as ru
from beacon.coverage import COVERAGE
from beacon.schema import CheckClass, Determination, GateStatus, Severity
from test_reporter_series_wording_and_expiry import (
    FIRST_STALE_DAY,
    LAST_DAY,
    TEXT,
    _blocking,
    _clock,
    _not_run,
    _passing_brief,
    _run,
)

pytestmark = pytest.mark.anyio


def _rows(verdict):
    return [f for f in verdict.findings if f.check is CheckClass.FABRICATED_REPORTER_SERIES]


def _summary(verdict, text):
    p = AN.plan(verdict, text, first_paragraph=(0, len(text)), comment_on=AN.parse_comment_on("all"),
                colour=False, label_lines=[])
    return [x for x in p.summary.lines([], []) if isinstance(x, str)]


# 1 ─ the record


async def test_a_stale_run_lists_the_check_as_not_run_and_still_reads_passed(tmp_path, monkeypatch):
    _clock(monkeypatch, FIRST_STALE_DAY)
    verdict = await _run(tmp_path, _passing_brief())
    assert verdict.status is GateStatus.PASSED
    assert CheckClass.FABRICATED_REPORTER_SERIES in verdict.checks_not_run


async def test_a_run_inside_the_limit_does_not_list_the_check(tmp_path, monkeypatch):
    _clock(monkeypatch, LAST_DAY)
    verdict = await _run(tmp_path, _passing_brief())
    assert CheckClass.FABRICATED_REPORTER_SERIES not in verdict.checks_not_run


# 2 ─ the words


async def test_the_word_comment_does_not_say_the_series_does_not_exist(tmp_path, monkeypatch):
    _clock(monkeypatch, LAST_DAY)
    row = _blocking(await _run(tmp_path))[0]
    line = AN.statement(row)
    assert "does not exist" not in line.lower(), line
    assert "F.6th" in line and "not in the reporter list" in line, line


def test_the_coverage_statement_does_not_say_the_series_does_not_exist():
    claim = next(c for c in COVERAGE if c.subject == "Fabricated reporter series")
    assert "does not exist" not in claim.statement
    assert "not in its reporter list" in claim.statement


async def test_the_word_summary_carries_the_not_run_line(tmp_path, monkeypatch):
    _clock(monkeypatch, FIRST_STALE_DAY)
    verdict = await _run(tmp_path)
    lines = _summary(verdict, TEXT)
    assert any(x.startswith("Reporter-series check NOT RUN") for x in lines), lines


async def test_the_word_summary_has_no_not_run_line_inside_the_limit(tmp_path, monkeypatch):
    _clock(monkeypatch, LAST_DAY)
    lines = _summary(await _run(tmp_path), TEXT)
    assert not any("NOT RUN" in x for x in lines), lines


# 3 ─ midnight


def _crossing(monkeypatch, first_reads: int) -> None:
    """The clock reads the last day `first_reads` times, then the first stale day."""
    reads = {"n": 0}

    class _Midnight(_dt.date):
        @classmethod
        def today(cls):
            reads["n"] += 1
            return LAST_DAY if reads["n"] <= first_reads else FIRST_STALE_DAY

    monkeypatch.setattr(ru, "date", _Midnight)


@pytest.mark.parametrize("first_reads", [1, 2, 3, 4])
async def test_a_run_across_midnight_gives_one_answer(tmp_path, monkeypatch, first_reads):
    _crossing(monkeypatch, first_reads)
    verdict = await _run(tmp_path)
    blocks, not_run = _blocking(verdict), _not_run(verdict)
    assert bool(blocks) != bool(not_run), ([f.summary for f in blocks], [f.summary for f in not_run])
    inactive = ["INACTIVE" in (f.basis or "") for f in _rows(verdict)]
    assert all(inactive) or not any(inactive), inactive


# 4 ─ one row, not two


async def test_a_stale_run_has_no_limits_row_beside_the_not_run_row(tmp_path, monkeypatch):
    _clock(monkeypatch, FIRST_STALE_DAY)
    rows = _rows(await _run(tmp_path, _passing_brief()))
    assert len(rows) == 1, [f.summary for f in rows]
    assert rows[0].summary.startswith("Reporter-series check NOT RUN")


async def test_a_run_inside_the_limit_keeps_the_limits_row(tmp_path, monkeypatch):
    _clock(monkeypatch, LAST_DAY)
    rows = _rows(await _run(tmp_path, _passing_brief()))
    assert [f.summary.split(" ")[0] for f in rows] == ["Reporter-series"]
    assert "does not reach short-form citations" in rows[0].summary


# 5 ─ version and a missing list


@pytest.mark.parametrize("found", ["", "   ", "\t\n"])
def test_a_blank_installed_version_is_said_in_words(monkeypatch, found):
    import importlib.metadata

    monkeypatch.setattr(importlib.metadata, "version", lambda name: found)
    assert ru.installed_version() == "reporters_db (its installed version could not be read)"


def test_a_padded_installed_version_is_trimmed(monkeypatch):
    import importlib.metadata

    monkeypatch.setattr(importlib.metadata, "version", lambda name: " 3.2.69\n")
    assert ru.installed_version() == "reporters_db 3.2.69"


def _no_list(monkeypatch):
    ru._enumeration.cache_clear()
    monkeypatch.setattr(ru, "_enumeration", lambda: None)


async def test_with_no_reporter_list_the_check_says_it_did_not_run(tmp_path, monkeypatch):
    _clock(monkeypatch, LAST_DAY)
    _no_list(monkeypatch)
    verdict = await _run(tmp_path)
    assert _blocking(verdict) == []
    rows = _rows(verdict)
    assert len(rows) == 1, [f.summary for f in rows]
    row = rows[0]
    assert row.summary.startswith("Reporter-series check NOT RUN"), row.summary
    assert row.reached is False and row.determination is Determination.NOT_APPLICABLE
    assert row.severity is not Severity.BLOCKING
    assert "were checked" not in row.basis
    assert CheckClass.FABRICATED_REPORTER_SERIES in verdict.checks_not_run


def test_with_no_reporter_list_the_note_never_says_series_were_checked(monkeypatch):
    _no_list(monkeypatch)
    note = ru.coverage_note(today=LAST_DAY)
    assert "were checked" not in note
    assert "NOT RUN" in note
