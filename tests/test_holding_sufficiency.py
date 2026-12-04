"""A holding verdict needs the court's REASONING, not merely retrievable text.

⚠️ **`holding.py` gated on `can_support_representational_check` — `found and
bool(full_text)`.** It would adjudicate a brief's characterization against a
516-character procedural order and report the verdict with an honest provenance
line. *The honest provenance made it worse: the check really did read that
sub-opinion, so nothing in the output looked wrong.*

**The interim rule, recorded so the behavior is a choice rather than an accident**:

> **A false UNVERIFIED costs coverage. A confident wrong verdict costs
> credibility. Set the gate conservatively high and be wrong in the direction that
> is visible and correctable.**

**And the test is structural, not a length threshold**: *does the retrieved text
contain reasoning at all, or only a disposition?* Length is kept only as a
backstop — it happens to catch the same case, while the category test explains it.
"""

from __future__ import annotations

import pytest

from beacon.groundtruth.courtlistener import (
    MIN_TEXT_FOR_HOLDING_CLAIM,
    Resolution,
)

DISPOSITION = "The judgment of the district court is affirmed. " * 12
REASONED = (
    "The question presented is whether the statute reaches this conduct. "
    "We hold that it does, because the text is unambiguous and the structure "
    "confirms it. Accordingly the judgment is affirmed. " * 20
)


class TestADispositionCannotSupportAHoldingVerdict:
    def test_a_short_order_is_refused(self):
        r = Resolution(found=True, full_text=DISPOSITION, opinion_type="020lead")
        assert len(r.full_text) < MIN_TEXT_FOR_HOLDING_CLAIM
        assert r.holding_claim_support is not None

    def test_a_long_text_without_reasoning_is_still_refused(self):
        """The category test, isolated from the length backstop."""
        padded = "The judgment is affirmed. " * 200
        assert len(padded) >= MIN_TEXT_FOR_HOLDING_CLAIM
        r = Resolution(found=True, full_text=padded, opinion_type="020lead")
        assert r.holding_claim_support is not None
        assert "disposition without reasoning" in r.holding_claim_support

    def test_a_reasoned_opinion_is_accepted(self):
        r = Resolution(found=True, full_text=REASONED, opinion_type="010combined")
        assert r.holding_claim_support is None


class TestItReadsTheReasonedSubOpinionNotTheRankedOne:
    """The amended *Thai v. Ashcroft* shape: a stub outranks the real opinion."""

    def test_the_stub_does_not_decide_sufficiency(self):
        r = Resolution(
            found=True,
            full_text=DISPOSITION,
            opinion_type="020lead",
            sub_opinions=[(DISPOSITION, "020lead"), (REASONED, "010combined")],
        )
        assert r.holding_claim_support is None, (
            "the type-rank stub decided sufficiency for the whole case"
        )
        assert r.best_reasoning_text == REASONED

    def test_with_only_a_stub_it_still_refuses(self):
        r = Resolution(
            found=True,
            full_text=DISPOSITION,
            opinion_type="020lead",
            sub_opinions=[(DISPOSITION, "020lead")],
        )
        assert r.holding_claim_support is not None


class TestTheThresholdIsStricterThanForAbsence:
    def test_holding_needs_more_text_than_a_quotation_absence_claim(self):
        """The two questions are different and the design says so.

        'Long enough that a missing quotation means something' is not 'long
        enough to judge how a case was characterized'.
        """
        from beacon.groundtruth.courtlistener import MIN_TEXT_FOR_ABSENCE_CLAIM

        assert MIN_TEXT_FOR_HOLDING_CLAIM > MIN_TEXT_FOR_ABSENCE_CLAIM

    def test_a_text_can_clear_absence_and_fail_holding(self):
        """The band between the two gates is the point of having two."""
        middling = "The judgment is affirmed. " * 60
        r = Resolution(found=True, full_text=middling, opinion_type="010combined")
        assert r.absence_claim_support is None
        assert r.holding_claim_support is not None


@pytest.mark.asyncio
async def test_the_check_abstains_rather_than_adjudicating_a_stub(tmp_path):
    """End to end: an unfounded verdict must not reach the report."""
    from beacon.checks.base import CheckContext
    from beacon.checks.holding import HoldingMisrepresentationCheck
    from beacon.schema import Authority, Claim, Determination, MatterContext

    class _Id:
        def attest(self): return "none/none [test] test direct"

    class _V:
        identity = _Id()
        def assert_independent(self): return None
        async def adjudicate(self, *a, **k):
            raise AssertionError("a verdict was adjudicated against a stub")

    class _A:
        def append(self, *a, **k): return "x"

    class _S:
        name = "test"
        def corpus_version(self): return {"snapshot": "t"}
        async def resolve(self, citation, *, need_text=False, asserted_name=None):
            return Resolution(
                found=True,
                full_text=DISPOSITION,
                opinion_type="020lead",
                authority=Authority(citation="347 U.S. 483", retrieved_from="test"),
            )
        async def search(self, q, **k): return []

    ctx = CheckContext(
        ground_truth=_S(), verifier=_V(), audit=_A(), correlation_id="t",
        context=MatterContext(jurisdiction="ca9"), content_digest="t",
    )
    claim = Claim(
        claim_id="c1", text="X is always required.",
        cited_authorities=[Authority(citation="347 U.S. 483")],
    )
    result = await HoldingMisrepresentationCheck().run([claim], ctx)
    assert all(f.determination is Determination.UNVERIFIED for f in result.findings)
    assert any("NOT checked" in f.basis for f in result.findings)
