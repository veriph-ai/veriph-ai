"""One verification run reads one date for the reporter list, on every path.

The gate's own lane read the date once, but a source that resolves citations
(CourtListenerSource, through `_precheck`) and the ordinal check read it again.
A run that crossed midnight on the list's last day could then block on a series
in the source and also print the NOT RUN line. Every reader in one run now gets
the date the run started with.
"""

from __future__ import annotations

import datetime as _dt

import pytest

import beacon.reporter_universe as ru
from beacon.checks.base import CheckRegistry
from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.gate import SubmissionGate
from beacon.groundtruth.courtlistener import CourtListenerSource
from beacon.provenance import AuditLog
from beacon.schema import CheckClass, VerificationRequest
from beacon.verifier.base import StubVerifier
from test_gate import REAL_CITE, StubGroundTruth, _claim

pytestmark = pytest.mark.anyio

LAST_DAY = _dt.date(2027, 8, 31)
FIRST_STALE_DAY = _dt.date(2027, 9, 1)


def _crossing(monkeypatch, first_reads: int) -> None:
    reads = {"n": 0}

    class _Midnight(_dt.date):
        @classmethod
        def today(cls):
            reads["n"] += 1
            return LAST_DAY if reads["n"] <= first_reads else FIRST_STALE_DAY

    monkeypatch.setattr(ru, "date", _Midnight)


class _RecordingSource(StubGroundTruth):
    """Records what the reporter list says, as a resolving source sees it mid-run."""

    def __init__(self):
        super().__init__()
        self.seen: list[bool] = []

    async def resolve(self, citation, *args, **kwargs):
        self.seen.append(ru.pin_is_stale())
        return await super().resolve(citation, *args, **kwargs)


@pytest.mark.parametrize("first_reads", [1, 2])
async def test_a_source_sees_the_date_the_run_started_with(tmp_path, monkeypatch, first_reads):
    _crossing(monkeypatch, first_reads)
    source = _RecordingSource()
    registry = CheckRegistry()
    registry.register(CitationExistenceCheck())
    gate = SubmissionGate(registry=registry, ground_truth=source, verifier=StubVerifier(),
                          audit=AuditLog(tmp_path / "audit.jsonl"))
    verdict = await gate.verify(VerificationRequest(
        output_text="See Brown v. Board of Education, 347 U.S. 483.",
        claims=[_claim("Segregation is unlawful.", REAL_CITE)],
        checks=[CheckClass.CITATION_EXISTENCE],
    ))
    assert source.seen, "the source was not asked"
    lane_not_run = any(f.check is CheckClass.FABRICATED_REPORTER_SERIES and f.reached is False
                       for f in verdict.findings)
    assert set(source.seen) == {lane_not_run}, (source.seen, lane_not_run)


def test_precheck_reads_the_run_date_across_midnight(monkeypatch):
    _crossing(monkeypatch, 1)
    with ru.one_run_date():
        assert ru.pin_is_stale() is False  # the run started on the last day
        early, _ = CourtListenerSource(api_token=None)._precheck("475 F.6th 972")
    assert early is not None and early.not_applicable is not True, early
    assert "F.6th" in (early.unavailable_reason or "") and "not in the installed" in early.unavailable_reason


def test_outside_a_run_each_read_takes_the_clock(monkeypatch):
    _crossing(monkeypatch, 1)
    assert ru.pin_is_stale() is False
    assert ru.pin_is_stale() is True


def test_a_nested_run_keeps_the_outer_date(monkeypatch):
    _crossing(monkeypatch, 1)
    with ru.one_run_date():
        with ru.one_run_date():
            assert ru.run_date() == LAST_DAY
        assert ru.run_date() == LAST_DAY
