"""End-to-end Submission Gate behavior, with stubbed ground truth and verifier.

The scenarios are drawn from the failure modes that created this category: a
fabricated citation (S&C), a real citation whose holding is misstated, and a
citator that is simply unreachable.
"""

from __future__ import annotations

from beacon.checks.base import CheckRegistry
from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.checks.holding import HoldingMisrepresentationCheck
from beacon.gate import SubmissionGate
from beacon.groundtruth.courtlistener import GroundTruthSource, Resolution
from beacon.provenance import AuditLog, EventType
from beacon.schema import (
    Authority,
    CheckClass,
    Claim,
    GateStatus,
    MatterContext,
    VerificationRequest,
)
from beacon.verifier.base import Adjudication, StubVerifier

REAL_CITE = "347 U.S. 483"
FAKE_CITE = "999 F.3d 1234"


#: Distinguishes "caller passed nothing" from "caller passed None deliberately".
_UNSET = "<unset>"


class StubGroundTruth(GroundTruthSource):
    """Ground truth with a fixed, known corpus."""

    name = "stub"

    #: A reasoned opinion, not a one-line stub.
    #:
    #: ⚠️ This default was `"The Court held that X is required."` — 34 characters —
    #: and every holding test adjudicated a brief's characterization against it and
    #: passed. The suite had the same defect as the product: a confident verdict
    #: from text that could not support one. `holding_claim_support` now refuses
    #: such a source, which is what surfaced this.
    DEFAULT_TEXT = (
        "The question presented is whether X is required. We hold that it is, "
        "because the statute's text admits no other reading and the legislative "
        "history confirms it. The court below reasoned that condition C must "
        "obtain before the requirement attaches, and we agree. Accordingly, X is "
        "required only where condition C is satisfied. " * 8
    )

    def __init__(self, *, text: str | None = _UNSET,
                 unreachable: bool = False) -> None:
        # `text=None` must keep meaning "no text was retrieved" — a distinct case
        # from "caller did not specify". Collapsing them made the
        # no-source-text test silently exercise the default instead.
        if text is _UNSET:
            text = self.DEFAULT_TEXT
        self._text = text
        self._unreachable = unreachable

    async def resolve(self, citation: str, *, need_text: bool = False, asserted_name: str | None = None) -> Resolution:
        if self._unreachable:
            return Resolution(
                found=False, unavailable_reason="ground truth unreachable: ConnectError"
            )
        if citation != REAL_CITE:
            return Resolution(
                found=False,
                unavailable_reason=f"no opinion matched citation {citation!r}",
            )
        authority = Authority(
            citation=REAL_CITE,
            case_name="Brown v. Board of Education",
            court="Supreme Court of the United States",
            year=1954,
            retrieved_from="stub",
        )
        return Resolution(
            found=True,
            authority=authority,
            full_text=self._text if need_text else None,
            # This stub models a source whose caption was compared and agrees. A
            # holding verdict with NO name compared is withheld, and is tested on
            # its own in test_holding_no_name_compared.py.
            name_confirmed=True,
        )


def _gate(tmp_path, ground_truth: GroundTruthSource, verifier: StubVerifier) -> SubmissionGate:
    registry = CheckRegistry()
    registry.register(CitationExistenceCheck())
    registry.register(HoldingMisrepresentationCheck())
    # Tests the holding check as built. The release does not run it (launch
    # scope); tests/test_holding_not_checked_this_release.py pins that.
    return SubmissionGate(
        registry=registry,
        ground_truth=ground_truth,
        verifier=verifier,
        audit=AuditLog(tmp_path / "audit.jsonl"),
        not_checked=frozenset(),
    )


def _claim(text: str, citation: str) -> Claim:
    return Claim(
        claim_id="c1", text=text, cited_authorities=[Authority(citation=citation)]
    )


async def test_fabricated_citation_blocks(tmp_path) -> None:
    """The S&C failure mode: a well-formed citation to an opinion that does not exist."""
    gate = _gate(tmp_path, StubGroundTruth(), StubVerifier())
    verdict = await gate.verify(
        VerificationRequest(
            output_text="Segregation is unlawful. See Smith v. Jones, 999 F.3d 1234.",
            claims=[_claim("Segregation is unlawful.", FAKE_CITE)],
            checks=[CheckClass.CITATION_EXISTENCE],
        )
    )

    assert verdict.status is GateStatus.BLOCKED
    assert len(verdict.blocking) == 1
    finding = verdict.blocking[0]
    assert finding.check is CheckClass.CITATION_EXISTENCE
    assert FAKE_CITE in finding.summary
    assert "must not be filed" in finding.basis


async def test_real_citation_passes_existence(tmp_path) -> None:
    gate = _gate(tmp_path, StubGroundTruth(), StubVerifier())
    verdict = await gate.verify(
        VerificationRequest(
            output_text="See Brown v. Board of Education, 347 U.S. 483.",
            claims=[_claim("Segregation is unlawful.", REAL_CITE)],
            checks=[CheckClass.CITATION_EXISTENCE],
        )
    )
    assert verdict.status is GateStatus.PASSED
    assert len(verdict.verified) == 1
    assert verdict.verified[0].checked_against[0].is_grounded


async def test_unreachable_ground_truth_never_passes(tmp_path) -> None:
    """A citator that is down produces UNVERIFIED, not an accusation and not a pass."""
    gate = _gate(tmp_path, StubGroundTruth(unreachable=True), StubVerifier())
    verdict = await gate.verify(
        VerificationRequest(
            output_text="See Brown v. Board of Education, 347 U.S. 483.",
            claims=[_claim("Segregation is unlawful.", REAL_CITE)],
            checks=[CheckClass.CITATION_EXISTENCE],
        )
    )
    assert verdict.status is GateStatus.WARNING
    assert len(verdict.unverified) == 1
    assert not verdict.flagged, "an unreachable source must not produce a fabrication flag"


async def test_misrepresented_holding_is_marked_for_review(tmp_path) -> None:
    """The wedge: the citation is real and good law, and still misused. Since
    schema 0.3.0 a model's OVERSTATED is a review prompt, not a block: the run
    reads NOT_FLAGGED, the prompt is
    counted apart, and the model's reasoning leaves the basis for model_notes."""
    verifier = StubVerifier(
        default=Adjudication(
            answer="OVERSTATED",
            reasoning=(
                "The opinion holds X is required only where condition C obtains. "
                "The brief states the rule without that condition."
            ),
        )
    )
    gate = _gate(tmp_path, StubGroundTruth(), verifier)
    verdict = await gate.verify(
        VerificationRequest(
            output_text="X is always required. Brown v. Board of Education, 347 U.S. 483.",
            claims=[_claim("X is always required.", REAL_CITE)],
            checks=[CheckClass.HOLDING_MISREPRESENTATION],
        )
    )

    assert verdict.status is GateStatus.NOT_FLAGGED
    assert not verdict.blocking
    [finding] = verdict.for_review
    assert finding.check is CheckClass.HOLDING_MISREPRESENTATION
    assert finding.summary.startswith("Worth a second look")
    assert "condition C" not in finding.basis
    assert "condition C" in finding.model_notes
    assert "OVERSTATED" in finding.model_notes


async def test_holding_check_without_source_text_is_unverified(tmp_path) -> None:
    """Existence must never be allowed to imply accurate characterization.

    This is the inference the whole layer exists to prevent, so it gets its own
    test: the citation resolves, the text does not, and the verdict is explicit
    that the characterization was not checked.
    """
    gate = _gate(tmp_path, StubGroundTruth(text=None), StubVerifier())
    verdict = await gate.verify(
        VerificationRequest(
            output_text="X is always required. 347 U.S. 483.",
            claims=[_claim("X is always required.", REAL_CITE)],
            checks=[CheckClass.HOLDING_MISREPRESENTATION],
        )
    )

    assert verdict.status is GateStatus.WARNING
    assert len(verdict.unverified) == 1
    assert "NOT verified" in verdict.unverified[0].summary


async def test_unregistered_check_is_reported_not_dropped(tmp_path) -> None:
    """Asking for a check Beacon cannot run must not yield a silent pass."""
    gate = _gate(tmp_path, StubGroundTruth(), StubVerifier())
    verdict = await gate.verify(
        VerificationRequest(
            output_text="Some assertion about the law.",
            claims=[_claim("Some assertion.", REAL_CITE)],
            checks=[CheckClass.PRIVILEGE_CALL],  # not registered here
        )
    )
    assert verdict.status is GateStatus.WARNING
    assert any(f.check is CheckClass.PRIVILEGE_CALL for f in verdict.unverified)


async def test_failing_check_does_not_pass(tmp_path) -> None:
    """A check that raises is reported as unverified, never omitted."""

    class ExplodingCheck(CitationExistenceCheck):
        async def run(self, claims, ctx):
            raise RuntimeError("upstream parser blew up")

    registry = CheckRegistry()
    registry.register(ExplodingCheck())
    gate = SubmissionGate(
        registry=registry,
        ground_truth=StubGroundTruth(),
        verifier=StubVerifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"),
    )
    verdict = await gate.verify(
        VerificationRequest(
            output_text="Assertion.", claims=[_claim("Assertion.", REAL_CITE)]
        )
    )
    assert verdict.status is GateStatus.WARNING
    assert "failed to complete" in verdict.unverified[0].summary


async def test_audit_trail_is_complete_and_intact(tmp_path) -> None:
    audit_path = tmp_path / "audit.jsonl"
    registry = CheckRegistry()
    registry.register(CitationExistenceCheck())
    audit = AuditLog(audit_path)
    gate = SubmissionGate(
        registry=registry,
        ground_truth=StubGroundTruth(),
        verifier=StubVerifier(),
        audit=audit,
    )
    verdict = await gate.verify(
        VerificationRequest(
            output_text="See 347 U.S. 483.",
            claims=[_claim("Segregation is unlawful.", REAL_CITE)],
            context=MatterContext(jurisdiction="scotus"),
        )
    )

    assert audit.verify_chain() == []
    completion = next(
        r for r in audit if r.event_id == verdict.audit_event_id
    )
    trail = audit.records_for(completion.correlation_id)
    kinds = {r.event_type for r in trail}
    assert EventType.VERIFICATION_REQUESTED in kinds
    assert EventType.CHECK_EXECUTED in kinds
    assert EventType.VERIFICATION_COMPLETED in kinds
    # The verifier used is attested in the trail, so independence is auditable.
    requested = next(r for r in trail if r.event_type is EventType.VERIFICATION_REQUESTED)
    assert "stub/stub-v0" in requested.payload["verifier"]


async def test_claims_are_extracted_when_not_supplied(tmp_path) -> None:
    gate = _gate(tmp_path, StubGroundTruth(), StubVerifier())
    verdict = await gate.verify(
        VerificationRequest(
            output_text=(
                "The Court held that separate educational facilities are inherently "
                "unequal. Brown v. Board of Education, 347 U.S. 483 (1954). "
                "The doctrine of separate but equal has no place in public education."
            ),
            checks=[CheckClass.CITATION_EXISTENCE],
        )
    )
    assert verdict.findings, "extraction should have produced at least one claim to check"
    assert verdict.status is GateStatus.PASSED
