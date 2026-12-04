"""Regression tests for the adversarial-audit findings.

Originally these were characterization tests asserting the DEFECTIVE behavior.
The defects are now fixed, and each test asserts the corrected, fail-closed
behavior:

  - holding._parse_verdict must never read a negated, hedged, or multi-token
    reply ("NOT SUPPORTED", "SUPPORTED in part but OVERSTATED") as a verdict —
    an unparseable reply is UNVERIFIED, not a pass.
  - The gate reports NOTHING_VERIFIED when zero checks actually examine
    anything; "passed" is reserved for "checked and clean".
  - Two AuditLog handles on one file (== two processes) serialize via flock
    and re-read the tip, extending one chain instead of forking it.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from beacon.checks.holding import HoldingMisrepresentationCheck
from beacon.gate import SubmissionGate, default_registry
from beacon.groundtruth.courtlistener import CourtListenerSource
from beacon.provenance import AuditLog, EventType
from beacon.schema import GateStatus, VerificationRequest
from beacon.verifier.base import StubVerifier

# ---------------------------------------------------------------------------

def test_holding_parser_rejects_negated_and_ambiguous_verdicts() -> None:
    """The three audit inputs must not parse to a passing verdict."""
    parse = HoldingMisrepresentationCheck._parse_verdict
    # "NOT SUPPORTED" is a natural phrasing of a contradiction. It contains the
    # token SUPPORTED but does not begin with it: not a verdict.
    assert parse("NOT SUPPORTED") is None
    assert parse("not supported by the cited page") is None
    # A reply that opens with SUPPORTED but also carries a second verdict token
    # is ambiguous: not a verdict, never a pass.
    assert parse("SUPPORTED in part but OVERSTATED") is None
    assert parse("SUPPORTED in part, though OVERSTATED as to scope") is None


def test_holding_parser_accepts_unambiguous_verdicts() -> None:
    parse = HoldingMisrepresentationCheck._parse_verdict
    assert parse("SUPPORTED") == "SUPPORTED"
    assert parse("SUPPORTED — the holding is stated at the right breadth") == "SUPPORTED"
    assert parse("OVERSTATED. The rule is conditioned on C.") == "OVERSTATED"
    assert parse("CONTRADICTED") == "CONTRADICTED"
    assert parse("NOT_ADDRESSED") == "NOT_ADDRESSED"
    # The one benign space-for-underscore variant is normalized, not rejected.
    assert parse("NOT ADDRESSED") == "NOT_ADDRESSED"


# ---------------------------------------------------------------------------

def test_gate_reports_nothing_verified_when_no_check_runs() -> None:
    async def run() -> GateStatus:
        with tempfile.TemporaryDirectory() as d:
            gate = SubmissionGate(
                registry=default_registry(),
                ground_truth=CourtListenerSource(),
                verifier=StubVerifier(),
                audit=AuditLog(Path(d) / "a.jsonl"),
            )
            verdict = await gate.verify(
                VerificationRequest(output_text="Grant the motion.", checks=[])
            )
            return verdict.status

    status = asyncio.run(run())
    # 🔴 CHANGED 2026-09-11, and the
    # change is a CONSEQUENCE OF THE DECISION rather than of the implementation.
    #
    # The split, in one sentence: a run where every dimension declares a LEGITIMATE
    # NOTHING is NOTHING_VERIFIED; a run where a dimension says NOTHING AT ALL is
    # WARNING. `checks=[]` is the second. The gate hears from nothing because nothing
    # was asked — which is silence, not a legitimate nothing, and is precisely the
    # case the decision says must fail closed.
    #
    # ⚠️ NOTHING_VERIFIED is NOT orphaned by this, and that was checked rather than
    # assumed: a document with nothing to examine, under a covered jurisdiction, still
    # returns it — see
    # `test_absence_is_not_a_legal_state.py::test_a_run_of_only_legitimate_nothings_is_NOTHING_VERIFIED`.
    assert status is GateStatus.WARNING
    assert status is not GateStatus.PASSED
    assert status is not GateStatus.NOTHING_VERIFIED


# ---------------------------------------------------------------------------

def test_concurrent_handles_extend_one_chain() -> None:
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "audit.jsonl"
        a = AuditLog(p)
        b = AuditLog(p)  # a second process re-reads the on-disk tip under flock
        a.append(EventType.VERIFICATION_REQUESTED, "corrA")
        b.append(EventType.VERIFICATION_REQUESTED, "corrB")
        a.append(EventType.VERIFICATION_COMPLETED, "corrA")
        breaks = AuditLog(p).verify_chain()
        records = list(AuditLog(p))
    # A legitimate concurrent append is a normal continuation of the chain.
    assert breaks == []
    assert [r.correlation_id for r in records] == ["corrA", "corrB", "corrA"]
