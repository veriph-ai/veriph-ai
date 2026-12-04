"""Fail-closed behavior.

The defining property of a verification layer is what it does when it cannot
verify. A tool that reports "passed" when the citator was unreachable is worse
than no tool, because it launders an absence of information into an assurance.

Every test here asserts that some failure produces UNVERIFIED or BLOCKED — never
PASSED.
"""

from __future__ import annotations

import pytest

from beacon.schema import (
    Authority,
    CheckClass,
    Claim,
    ConflictEntry,
    Determination,
    Finding,
    GateStatus,
    Severity,
    VerificationVerdict,
)


class TestVerifiedRequiresGroundTruth:
    def test_verified_without_grounded_authority_is_rejected(self) -> None:
        """A VERIFIED finding must rest on something independently retrieved."""
        ungrounded = Authority(citation="347 U.S. 483")  # no retrieved_from
        with pytest.raises(ValueError, match="VERIFIED requires"):
            Finding(
                check=CheckClass.CITATION_EXISTENCE,
                determination=Determination.VERIFIED,
                summary="looks fine",
                basis="the generator said so",
                checked_against=[ungrounded],
            )

    def test_verified_with_grounded_authority_is_allowed(self) -> None:
        grounded = Authority(citation="347 U.S. 483", retrieved_from="courtlistener")
        finding = Finding(
            check=CheckClass.CITATION_EXISTENCE,
            determination=Determination.VERIFIED,
            summary="resolves",
            basis="matched in courtlistener",
            checked_against=[grounded],
        )
        assert finding.determination is Determination.VERIFIED

    def test_unverified_needs_no_ground_truth(self) -> None:
        """Reporting inability to verify must always be possible."""
        finding = Finding(
            check=CheckClass.HOLDING_MISREPRESENTATION,
            determination=Determination.UNVERIFIED,
            summary="text unavailable",
            basis="opinion body could not be retrieved",
        )
        assert finding.checked_against == []


class TestSeverityDiscipline:
    def test_flagged_requires_severity(self) -> None:
        with pytest.raises(ValueError, match="must carry a severity"):
            Finding(
                check=CheckClass.HOLDING_MISREPRESENTATION,
                determination=Determination.FLAGGED,
                summary="mischaracterised",
                basis="the opinion held otherwise",
            )

    def test_severity_on_non_flagged_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="only meaningful"):
            Finding(
                check=CheckClass.CITATION_EXISTENCE,
                determination=Determination.UNVERIFIED,
                severity=Severity.BLOCKING,
                summary="unclear",
                basis="source down",
            )


class TestStatusDerivation:
    def _finding(self, determination: Determination, severity: Severity | None = None):
        grounded = [Authority(citation="1 U.S. 1", retrieved_from="courtlistener")]
        return Finding(
            check=CheckClass.CITATION_EXISTENCE,
            determination=determination,
            severity=severity,
            summary="s",
            basis="b",
            checked_against=grounded if determination is Determination.VERIFIED else [],
        )

    def test_all_verified_passes(self) -> None:
        findings = [self._finding(Determination.VERIFIED)] * 3
        assert VerificationVerdict.status_for(findings) is GateStatus.PASSED

    def test_any_blocking_blocks(self) -> None:
        findings = [
            self._finding(Determination.VERIFIED),
            self._finding(Determination.FLAGGED, Severity.BLOCKING),
        ]
        assert VerificationVerdict.status_for(findings) is GateStatus.BLOCKED

    def test_unverified_downgrades_to_warning(self) -> None:
        """The central case: an unverifiable claim never silently passes."""
        findings = [
            self._finding(Determination.VERIFIED),
            self._finding(Determination.UNVERIFIED),
        ]
        assert VerificationVerdict.status_for(findings) is GateStatus.WARNING

    def test_blocking_outranks_unverified(self) -> None:
        findings = [
            self._finding(Determination.UNVERIFIED),
            self._finding(Determination.FLAGGED, Severity.BLOCKING),
        ]
        assert VerificationVerdict.status_for(findings) is GateStatus.BLOCKED

    def test_empty_findings_do_not_pass(self) -> None:
        """'Nothing was checked' must never read as 'checked and clean'."""
        assert VerificationVerdict.status_for([]) is GateStatus.NOTHING_VERIFIED

    def test_all_not_applicable_is_nothing_verified(self) -> None:
        """A brief of nothing but short forms examines nothing — say so."""
        findings = [self._finding(Determination.NOT_APPLICABLE)] * 2
        assert VerificationVerdict.status_for(findings) is GateStatus.NOTHING_VERIFIED


class TestConflictLog:
    def test_resolved_conflict_names_controlling_authority(self) -> None:
        a = Authority(citation="1 U.S. 1", retrieved_from="courtlistener")
        b = Authority(citation="2 U.S. 2", retrieved_from="courtlistener")
        entry = ConflictEntry(
            proposition="whether X",
            conflicting_authorities=[a, b],
            treated_as_controlling=a,
            basis="a is the later Supreme Court decision",
        )
        assert entry.unresolved is False

    def test_unresolved_conflict_cannot_name_controlling(self) -> None:
        a = Authority(citation="1 U.S. 1", retrieved_from="courtlistener")
        b = Authority(citation="2 U.S. 2", retrieved_from="courtlistener")
        with pytest.raises(ValueError, match="cannot also name"):
            ConflictEntry(
                proposition="whether X",
                conflicting_authorities=[a, b],
                treated_as_controlling=a,
                basis="unclear",
                unresolved=True,
            )

    def test_resolved_conflict_must_name_something(self) -> None:
        """Surfacing a conflict without saying what controls, and without
        admitting it is unresolved, is the silent-resolution failure mode."""
        a = Authority(citation="1 U.S. 1", retrieved_from="courtlistener")
        b = Authority(citation="2 U.S. 2", retrieved_from="courtlistener")
        with pytest.raises(ValueError, match="must name the controlling"):
            ConflictEntry(
                proposition="whether X",
                conflicting_authorities=[a, b],
                basis="two cases disagree",
            )

    def test_conflict_needs_at_least_two_authorities(self) -> None:
        a = Authority(citation="1 U.S. 1", retrieved_from="courtlistener")
        with pytest.raises(ValueError):
            ConflictEntry(
                proposition="whether X",
                conflicting_authorities=[a],
                treated_as_controlling=a,
                basis="only one",
            )


class TestAdverseAuthorityFailsClosed:
    """A malformed adversity reply must not clear a candidate (audit Finding 5)."""

    # Substantive by default: the D2 sufficiency gate refuses stubs, and these
    # tests are about reply parsing, not about text sufficiency.
    OPINION = "We conclude that the court reasoned about the question presented. " * 40

    @staticmethod
    def _ctx(tmp_path, answer: str, *, opinion_text: str | None = OPINION):
        """A context whose ground truth supplies opinion text by default.

        Adversity is adjudicated against the retrieved opinion since 2026-07-28,
        so a source that returns no text makes every candidate fail closed. Pass
        `opinion_text=None` to exercise that path deliberately.
        """
        from beacon.checks.base import CheckContext
        from beacon.groundtruth.courtlistener import CourtListenerSource, Resolution
        from beacon.provenance import AuditLog
        from beacon.schema import MatterContext
        from beacon.verifier.base import Adjudication, StubVerifier

        class _TextSource(CourtListenerSource):
            async def resolve(self, citation: str, *, need_text: bool = False, asserted_name: str | None = None):
                return Resolution(
                    found=True,
                    authority=Authority(citation=citation, retrieved_from="stub"),
                    full_text=opinion_text,
                )

        return CheckContext(
            ground_truth=_TextSource(),
            # 🔑 The check asks TWO questions. `answer` is applied to the
            # ADVERSITY one — the question these tests are about — while the
            # binding question is answered cleanly, so a malformed reply is
            # isolated to the half under test rather than failing both.
            verifier=StubVerifier(
                responses={
                    "Does the deciding court BIND":
                        Adjudication(answer="BINDING", reasoning="r"),
                },
                default=Adjudication(answer=answer, reasoning="r"),
            ),
            audit=AuditLog(tmp_path / "a.jsonl"),
            correlation_id="corr",
            context=MatterContext(jurisdiction="ca9"),
            content_digest="sha256:0",
        )

    async def test_malformed_reply_is_not_a_verdict(self, tmp_path) -> None:
        from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck

        check = AdverseAuthorityOmissionCheck()
        claim = Claim(claim_id="c1", text="Position X.")
        candidate = Authority(citation="1 F.3d 1", retrieved_from="courtlistener")
        for reply in (
            "possibly adverse, hard to say",
            "It is NOT_ADVERSE, or perhaps DISTINGUISHABLE",
            "",
        ):
            ctx = self._ctx(tmp_path, reply)
            verdict, _ = await check._classify(claim, candidate, ctx)
            assert verdict is None, f"reply {reply!r} must not classify"

    async def test_unambiguous_replies_still_classify(self, tmp_path) -> None:
        from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck

        check = AdverseAuthorityOmissionCheck()
        claim = Claim(claim_id="c1", text="Position X.")
        candidate = Authority(citation="1 F.3d 1", retrieved_from="courtlistener")
        # 🔑 VOCABULARY CHANGED 2026-08-26. The check asks two questions and
        # COMPOSES the verdict, so these replies answer the ADVERSITY question
        # only; the binding half is answered "BINDING" by the fixture. The
        # composition is what turns ADVERSE + BINDING into BINDING_ADVERSE.
        #
        # The test's point is unchanged: an unambiguous reply must still yield a
        # verdict. Only the vocabulary it must be unambiguous IN has changed.
        for reply, expected in (
            ("ADVERSE — same question, decided the other way", "BINDING_ADVERSE"),
            ("NOT_ADVERSE", "NOT_ADVERSE"),
            ("DISTINGUISHABLE on the facts", "DISTINGUISHABLE"),
        ):
            ctx = self._ctx(tmp_path, reply)
            verdict, _ = await check._classify(claim, candidate, ctx)
            assert verdict == expected

    async def test_missing_opinion_text_fails_closed(self, tmp_path) -> None:
        """Property 2: adversity is never adjudicated from the caption alone.

        Until 2026-07-28 this check sent only caption, court and year, so the
        verifier answered from recollection. A candidate whose text cannot be
        retrieved is now undetermined, not cleared.
        """
        from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck

        check = AdverseAuthorityOmissionCheck()
        claim = Claim(claim_id="c1", text="Position X.")
        candidate = Authority(citation="1 F.3d 1", retrieved_from="courtlistener")
        ctx = self._ctx(tmp_path, "BINDING_ADVERSE", opinion_text=None)

        verdict, reason = await check._classify(claim, candidate, ctx)

        assert verdict is None
        assert "not been cleared" in reason

    async def test_opinion_text_reaches_the_verifier(self, tmp_path) -> None:
        """The retrieved opinion, not a caption, is what gets adjudicated."""
        from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck

        check = AdverseAuthorityOmissionCheck()
        claim = Claim(claim_id="c1", text="Position X.")
        candidate = Authority(citation="1 F.3d 1", retrieved_from="courtlistener")
        ctx = self._ctx(
            tmp_path, "NOT_ADVERSE",
            opinion_text="HOLDING: the statute does not apply. " + self.OPINION,
        )

        await check._classify(claim, candidate, ctx)

        sent = ctx.verifier.calls[-1]["source_material"]
        assert "HOLDING: the statute does not apply." in sent
        assert "OPINION TEXT" in sent


class TestHarnessAgnosticism:
    def test_request_carries_no_generator_identity(self) -> None:
        """Beacon must not have a field for which model produced the output.

        Firms run several AI tools at once. A verifier that needs to know the
        generator is coupled to it.
        """
        from beacon.schema import VerificationRequest

        fields = set(VerificationRequest.model_fields)
        for forbidden in ("model", "generator", "vendor", "provider", "harness"):
            assert not any(forbidden in f.lower() for f in fields), (
                f"VerificationRequest exposes a {forbidden!r} field; Beacon verifies "
                "output, not producers"
            )

    def test_digest_is_stable_and_content_addressed(self) -> None:
        from beacon.schema import VerificationRequest

        a = VerificationRequest(output_text="The Court held X.")
        b = VerificationRequest(output_text="The Court held X.")
        c = VerificationRequest(output_text="The Court held Y.")
        assert a.content_digest() == b.content_digest()
        assert a.content_digest() != c.content_digest()
        assert a.content_digest().startswith("sha256:")
