"""The reporter-series finding says what the code knows, and its expiry is visible.

1. The blocking finding says the series is not in the reference list as of the
   verification date. It never says the series "does not exist": the list is closed
   at a date and new series appear.
2. The finding names the reporters_db the run actually read (the installed one),
   and the release the list of impossible series was verified against. If the
   installed version cannot be read, it says so in words.
3. Past the list's age limit the check answers nothing, and the result carries one
   visible NOT RUN line naming the check and the reason. It never blocks. The overall
   result is left as it is, so a brief with no other problem still reads PASSED, with
   the NOT RUN line beside it (ruled 2026-12-12). The edge: the check still runs on
   2027-08-31 and stops on 2027-09-01.
"""

from __future__ import annotations

import datetime as _dt

import pytest

import beacon.reporter_universe as ru
from beacon.checks.base import CheckRegistry
from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.gate import SubmissionGate
from beacon.provenance import AuditLog
from beacon.schema import (
    CheckClass,
    Determination,
    GateStatus,
    Severity,
    VerificationRequest,
)
from beacon.verifier.base import StubVerifier
from test_gate import REAL_CITE, StubGroundTruth, _claim

pytestmark = pytest.mark.anyio

TEXT = "See Fakeman v. Nobody, 475 F.6th 972, 975 (2d Cir. 2024)."
LAST_DAY = _dt.date(2027, 8, 31)
FIRST_STALE_DAY = _dt.date(2027, 9, 1)


def _clock(monkeypatch, day: _dt.date) -> None:
    class _Fixed(_dt.date):
        @classmethod
        def today(cls):
            return day

    monkeypatch.setattr(ru, "date", _Fixed)


async def _run(tmp_path, request: VerificationRequest | None = None):
    registry = CheckRegistry()
    registry.register(CitationExistenceCheck())
    gate = SubmissionGate(
        registry=registry,
        ground_truth=StubGroundTruth(),
        verifier=StubVerifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"),
    )
    return await gate.verify(request or VerificationRequest(output_text=TEXT, checks=[]))


def _passing_brief() -> VerificationRequest:
    """A brief with no problem: a real citation the stub confirms."""
    return VerificationRequest(
        output_text="See Brown v. Board of Education, 347 U.S. 483.",
        claims=[_claim("Segregation is unlawful.", REAL_CITE)],
        checks=[CheckClass.CITATION_EXISTENCE],
    )


def _blocking(verdict):
    return [
        f for f in verdict.findings
        if f.check is CheckClass.FABRICATED_REPORTER_SERIES and f.severity is Severity.BLOCKING
    ]


def _not_run(verdict):
    return [
        f for f in verdict.findings
        if f.check is CheckClass.FABRICATED_REPORTER_SERIES and f.summary.startswith("Reporter-series check NOT RUN")
    ]


async def test_the_blocking_finding_says_not_in_the_list_as_of_the_date(tmp_path, monkeypatch):
    _clock(monkeypatch, LAST_DAY)
    rows = _blocking(await _run(tmp_path))
    assert len(rows) == 1, rows
    text = f"{rows[0].summary} {rows[0].basis}".lower()
    assert "does not exist" not in text
    assert "recorded as existing" not in text
    assert "not in the reference list of American reporters as of 2026-08-31" in rows[0].summary


async def test_the_finding_names_the_installed_version_and_the_verified_one(tmp_path, monkeypatch):
    _clock(monkeypatch, LAST_DAY)
    monkeypatch.setattr(ru, "installed_version", lambda: "reporters_db 9.9.9")
    import beacon.gate as gate_mod
    monkeypatch.setattr(gate_mod, "reporter_installed_version", lambda: "reporters_db 9.9.9")
    basis = _blocking(await _run(tmp_path))[0].basis
    assert "installed reporters_db 9.9.9" in basis
    assert f"against reporters_db {ru.PINNED_VERSION}" in basis


def test_an_unreadable_installed_version_is_said_in_words(monkeypatch):
    import importlib.metadata

    def _fail(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", _fail)
    assert ru.installed_version() == "reporters_db (its installed version could not be read)"
    assert "could not be read" in ru.coverage_note(today=LAST_DAY)


def test_the_installed_version_is_read_from_the_install():
    import importlib.metadata

    assert ru.installed_version() == f"reporters_db {importlib.metadata.version('reporters-db')}"


async def test_on_the_last_day_a_passing_brief_reads_passed_with_no_not_run_line(tmp_path, monkeypatch):
    _clock(monkeypatch, LAST_DAY)
    verdict = await _run(tmp_path, _passing_brief())
    assert verdict.status is GateStatus.PASSED, verdict.status
    assert _not_run(verdict) == []


async def test_on_the_last_day_the_impossible_series_still_blocks(tmp_path, monkeypatch):
    _clock(monkeypatch, LAST_DAY)
    verdict = await _run(tmp_path)
    assert len(_blocking(verdict)) == 1
    assert _not_run(verdict) == []


async def test_the_day_after_a_passing_brief_still_reads_passed_with_one_not_run_line(tmp_path, monkeypatch):
    _clock(monkeypatch, FIRST_STALE_DAY)
    verdict = await _run(tmp_path, _passing_brief())
    assert verdict.status is GateStatus.PASSED, verdict.status
    rows = _not_run(verdict)
    assert len(rows) == 1, [f.summary for f in verdict.findings]
    row = rows[0]
    assert row.determination is Determination.NOT_APPLICABLE
    assert row.reached is False
    assert "2026-08-31" in row.summary and "more than 365 days ago" in row.summary
    assert "INACTIVE" in row.basis


async def test_the_day_after_the_impossible_series_no_longer_blocks(tmp_path, monkeypatch):
    _clock(monkeypatch, FIRST_STALE_DAY)
    verdict = await _run(tmp_path)
    assert _blocking(verdict) == []
    assert len(_not_run(verdict)) == 1
    assert verdict.status is not GateStatus.BLOCKED
