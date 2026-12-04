"""The coverage channel: a check that skips something SAYS so, on the record,
and the gate carries it to the verdict — instead of a downstream party
reconstructing "did this run?" from the shape of the findings. That inference
reported a check which had returned a FLAG as never having run.

Built 2026-09-03; routed with the callable layer because the same files carry
both."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from test_gate import REAL_CITE, StubGroundTruth, _claim

from beacon.checks.base import Check, CheckRegistry, CheckResult
from beacon.gate import SubmissionGate
from beacon.provenance import AuditLog
from beacon.schema import CheckClass, CoverageNote, VerificationRequest
from beacon.verifier.base import StubVerifier


def _note(examined: int, reached: int) -> CoverageNote:
    return CoverageNote(
        check=CheckClass.CITATION_DATE, examined=examined, reached=reached, summary="s", basis="b"
    )


def test_a_note_cannot_reach_more_than_it_examined():
    with pytest.raises(ValidationError):
        _note(examined=2, reached=3)
    assert _note(examined=3, reached=3).complete, "the bound is reached <= examined, not <"


def test_missed_and_complete_are_derived_not_asserted():
    assert _note(5, 3).missed == 2
    assert not _note(5, 3).complete
    assert not _note(0, 0).complete, "examining nothing is not complete coverage"


class _SkipsOne(Check):
    """A check that examines every claim and reaches all but one."""

    check_class = CheckClass.CITATION_DATE

    async def run(self, claims, ctx) -> CheckResult:
        n = len(claims)
        return CheckResult.of([], coverage=[_note(examined=n, reached=n - 1)])


def _gate_with(tmp_path, *checks: Check) -> SubmissionGate:
    registry = CheckRegistry()
    for check in checks:
        registry.register(check)
    return SubmissionGate(
        registry=registry,
        ground_truth=StubGroundTruth(),
        verifier=StubVerifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"),
    )


def _request(*checks: CheckClass) -> VerificationRequest:
    return VerificationRequest(
        output_text="X. Brown v. Board of Education, 347 U.S. 483.",
        claims=[_claim("X.", REAL_CITE)],
        checks=list(checks),
    )


async def test_the_gate_carries_a_checks_note_to_the_verdict(tmp_path):
    verdict = await _gate_with(tmp_path, _SkipsOne()).verify(_request(CheckClass.CITATION_DATE))
    [note] = verdict.coverage_log
    assert note.check is CheckClass.CITATION_DATE
    assert (note.examined, note.reached, note.missed) == (1, 0, 1)
    assert verdict.checks_not_run == [], "every requested check had an implementation"


async def test_a_requested_check_with_no_implementation_is_recorded_as_not_run(tmp_path):
    verdict = await _gate_with(tmp_path, _SkipsOne()).verify(
        _request(CheckClass.CITATION_DATE, CheckClass.HOLDING_MISREPRESENTATION)
    )
    assert verdict.checks_not_run == [CheckClass.HOLDING_MISREPRESENTATION]
    assert [n.check for n in verdict.coverage_log] == [CheckClass.CITATION_DATE]
