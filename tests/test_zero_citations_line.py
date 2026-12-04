"""The "0 citations were extracted from this text." line.

A text with no citation in it reads NOTHING_VERIFIED since 2026-12-01: the release row for the
holding check is marked not_performed and no longer holds the run at WARNING. The CLI and every
record still say "0 citations", so the reason is printed, not only implied by the status.

The count is carried on the verdict, counted where the gate extracts, never inferred from the
shape of NOT_APPLICABLE findings. Pinned in both directions: 0 says it, any citation (case OR
statute) does not, and an unrecorded count (None) is never read as zero.

Nothing here reaches a network: every check's `run` is replaced and the ground truth refuses.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from beacon import cli
from beacon.checks.base import CheckResult
from beacon.gate import SubmissionGate, default_registry
from beacon.groundtruth.courtlistener import GroundTruthSource
from beacon.provenance import AuditLog
from beacon.schema import Determination, Finding, GateStatus, VerificationRequest, VerificationVerdict
from beacon.verification_record import ZERO_CITATIONS, zero_citations_line
from beacon.verifier.base import StubVerifier

STAMPS = "ABC000123\n\fABC000124\n\fABC000125 Page 3 of 3\n"
CASE = "The rule is settled. See Jones v. Buchanan, 325 F.3d 520, 527 (4th Cir. 2003)."
STATUTE = "The claim arises under 42 U.S.C. § 1983 and nothing else."


class _NoGroundTruth(GroundTruthSource):
    name = "test-placeholder"

    async def resolve(self, citation, **kwargs):
        raise AssertionError("no check should resolve in this test")


def _verdict(text: str) -> VerificationVerdict:
    registry = default_registry()
    for check in registry.all():
        async def run(claims, ctx, _cls=check.check_class):
            return CheckResult.of([Finding(check=_cls, determination=Determination.NOT_APPLICABLE,
                                           summary="stub", basis="test stub")])
        check.run = run

    async def go():
        with tempfile.TemporaryDirectory() as d:
            gate = SubmissionGate(registry=registry, ground_truth=_NoGroundTruth(),
                                  verifier=StubVerifier(), audit=AuditLog(Path(d) / "a.jsonl"))
            return await gate.verify(VerificationRequest(output_text=text))

    return asyncio.run(go())


def test_a_text_with_no_citation_counts_zero_and_says_so():
    v = _verdict(STAMPS)
    assert v.citations_extracted == 0
    assert zero_citations_line(v) == ZERO_CITATIONS


def test_a_case_citation_counts_and_the_line_is_absent():
    v = _verdict(CASE)
    assert v.citations_extracted >= 1
    assert zero_citations_line(v) is None


def test_a_statute_alone_counts_so_the_line_does_not_misstate_it():
    v = _verdict(STATUTE)
    assert v.citations_extracted >= 1
    assert zero_citations_line(v) is None


def test_an_unrecorded_count_is_never_read_as_zero():
    v = VerificationVerdict(status=GateStatus.WARNING, audit_event_id="e")
    assert v.citations_extracted is None and zero_citations_line(v) is None


def test_the_cli_prints_the_line_beside_the_status(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("BEACON_VERIFIER_API_KEY", raising=False)
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "a.jsonl"))
    doc = tmp_path / "d.txt"
    doc.write_text(STAMPS, encoding="utf-8")

    async def fixed(self, request):
        return VerificationVerdict(status=GateStatus.WARNING, citations_extracted=0, audit_event_id="e")

    monkeypatch.setattr(SubmissionGate, "verify", fixed)
    monkeypatch.setattr(cli, "shipped_source", lambda *a, **k: (_NoGroundTruth(), {"statement": ""}))
    asyncio.run(cli.check(doc, None, None))
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "STATUS: WARNING" and out[2].strip() == ZERO_CITATIONS  # out[1]: the reason

    async def some(self, request):
        return VerificationVerdict(status=GateStatus.WARNING, citations_extracted=2, audit_event_id="e")

    monkeypatch.setattr(SubmissionGate, "verify", some)
    asyncio.run(cli.check(doc, None, None))
    assert ZERO_CITATIONS not in capsys.readouterr().out
