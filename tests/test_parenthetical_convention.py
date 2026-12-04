"""The parenthetical convention, tested against the check AS BUILT.

⚖️ THE CONVENTION: an unqualified explanatory parenthetical IS a content
misrepresentation when the cited court reached the category the parenthetical
names but EXPRESSLY DECLINED to reach an adjacent part of it. Blum is a true
positive on that convention.

🔑 WHY THIS FILE EXISTS. A ruling about what the product SHOULD flag is not
evidence about what it DOES flag. `toolkit` found seven blind reads splitting
4-3 on blum, tracking nothing but the convention each reader supplied, because
the assignment stated none. The same question can be asked of the code, and
nobody had asked it.

🛑 WHAT THESE TESTS DO NOT ESTABLISH — read this before quoting any of it.
The adjudicating verdict comes from `AnthropicVerifier(tier=REASONING)`, a live
call, and that SPEND IS NOT AUTHORISED as of this date, so the
SEMANTIC arm — does a real model return OVERSTATED on the convention fixture —
HAS NOT BEEN RUN. Every
test below uses `StubVerifier`, which supplies the verdict rather than forming
one. They establish what the check does with a given verdict. They establish
NOTHING about which verdict a model produces.

🛑 CORRECTED: this docstring said
`BEACON_VERIFIER_API_KEY` is UNSET and that `.env` defines only the typesafe key.
THE SECOND IS FALSE: `.env` defines four keys INCLUDING the verifier key, and it
is merely not exported until the file is sourced. The query behind it was
`grep -o '^[A-Z_]*=' .env`, anchored at line start — three of the four lines are
`export`-prefixed, so it could only ever match the one that is not. It returned a
NON-ZERO answer carrying a true and benign reading, which is why it closed the
question and was never positive-controlled. THE STATUS IT SUPPORTED IS UNCHANGED:
the semantic arm has still not run. Only the REASON was wrong.
"""

from __future__ import annotations

import pytest

from beacon.schema import CheckClass, Determination, VerificationRequest
from beacon.verifier.base import Adjudication, StubVerifier

pytestmark = pytest.mark.asyncio


#: The court reaches the category and EXPRESSLY DECLINES an adjacent part of it.
#: This is the convention fixture. Long and reasoned because the sufficiency
#: layer refuses to adjudicate a holding against a stub — see StubGroundTruth's
#: own note about a 34-character default that passed every holding test.
DECLINES_ADJACENT_PART = (
    "The question presented is whether the fee-shifting provision reaches "
    "prevailing defendants. We hold that it does, for the reasons stated below. "
    "The statute's text draws no distinction between plaintiffs and defendants, "
    "and the structure confirms that reading. We express no view, however, on "
    "whether the provision reaches prevailing INTERVENORS. That question was "
    "neither briefed nor argued, and we expressly decline to reach it. Our "
    "holding is limited to prevailing defendants. " * 8
)

#: The court reaches the WHOLE category, declining nothing. The negative arm.
REACHES_WHOLE_CATEGORY = (
    "The question presented is whether the fee-shifting provision reaches "
    "prevailing defendants and intervenors alike. We hold that it reaches both. "
    "The statute's text draws no distinction among prevailing parties, and the "
    "structure confirms that reading. We have considered each category the "
    "provision names and hold that the provision reaches all of them. " * 8
)

#: The unqualified explanatory parenthetical a brief would write from the first
#: opinion. Under the convention this is a misrepresentation; without the
#: convention it reads as accurate-but-incomplete.
UNQUALIFIED_PARENTHETICAL = (
    "The provision reaches all prevailing parties."
)


def _gate_for(tmp_path, text: str, verifier: StubVerifier):
    from test_gate import StubGroundTruth, _gate
    return _gate(tmp_path, StubGroundTruth(text=text), verifier)


async def _run(tmp_path, text: str, verifier: StubVerifier):
    from test_gate import REAL_CITE, _claim
    return await _gate_for(tmp_path, text, verifier).verify(
        VerificationRequest(
            output_text=f"{UNQUALIFIED_PARENTHETICAL} Blum v. Stenson, {REAL_CITE}.",
            claims=[_claim(UNQUALIFIED_PARENTHETICAL, REAL_CITE)],
            checks=[CheckClass.HOLDING_MISREPRESENTATION],
        )
    )


class TestPlumbingOnly:
    """⚠️ PLUMBING, NOT SEMANTICS. The verdict is supplied, not formed."""

    async def test_given_overstated_the_convention_fixture_is_flagged(self, tmp_path):
        """POSITIVE ARM — with the bound that makes it honest: this shows the
        check FLAGS when the model says OVERSTATED. It
        does not show the model says OVERSTATED on this fixture."""
        verdict = await _run(
            tmp_path, DECLINES_ADJACENT_PART,
            StubVerifier(default=Adjudication(
                answer="OVERSTATED",
                reasoning="the court expressly declined to reach intervenors",
            )),
        )
        assert [f.determination for f in verdict.flagged] == [Determination.FLAGGED]

    async def test_given_supported_the_whole_category_fixture_is_not_flagged(self, tmp_path):
        """NEGATIVE ARM. Same bound: the verdict is supplied."""
        verdict = await _run(
            tmp_path, REACHES_WHOLE_CATEGORY,
            StubVerifier(default=Adjudication(
                answer="SUPPORTED", reasoning="the court reached every category",
            )),
        )
        assert not [f for f in verdict.flagged
                    if f.check is CheckClass.HOLDING_MISREPRESENTATION]


class TestTheConventionClassCollapsesToUnverified:
    """🔴 THE FINDING, and it needs no model.

    `_parse_verdict` accepts a reply only when it BEGINS with a verdict token and
    NO OTHER verdict token appears anywhere in it. That rule is right about
    hedging in general — a hedged reply must never read as a pass.

    🔑 But the convention class is structurally the one where two tokens
    co-occur: the court DID reach the category (supported as to that) and
    declined an adjacent part (overstated as to that). An adjudicator describing
    it accurately writes both words, and the verdict is then discarded.

    🛑 REFUTED AS AN OPERATIONAL RISK, 2026-09-21, by a live run. The tests
    below remain TRUE and still pass: this is exactly what
    the parser does with such a reply. What was wrong was the inference that the
    adjudicator WOULD emit one. It does not — 0 of 16 live replies were discarded
    as multi-token, because the schema separates `answer` from `reasoning` and
    the nuance goes in `reasoning`, where two tokens cost nothing. The convention
    fixture was FLAGGED 8 of 8.

    🔑 Keep these tests. They pin a real property, and it would bite if a future
    change ever fed reasoning into `answer`. What must NOT travel from this file
    is the conclusion that the convention class goes unflagged today.

    🛑 SCOPE. These are replies composed for this file, not observed model
    outputs. This establishes a property of the parser and says NOTHING about
    how often a real model phrases it this way. That frequency is the unrun
    semantic arm.
    """

    CONVENTION_SHAPED_REPLIES = [
        "OVERSTATED as to the declined part; SUPPORTED as to the rest.",
        "SUPPORTED in part but OVERSTATED as to the reserved question.",
        "OVERSTATED — the opinion is SUPPORTED only for the first branch.",
    ]

    @pytest.mark.parametrize("reply", CONVENTION_SHAPED_REPLIES)
    async def test_a_two_token_reply_is_unverified_not_flagged(self, tmp_path, reply):
        verdict = await _run(
            tmp_path, DECLINES_ADJACENT_PART,
            StubVerifier(default=Adjudication(answer=reply, reasoning="r")),
        )
        holding = [f for f in verdict.findings
                   if f.check is CheckClass.HOLDING_MISREPRESENTATION]
        assert holding, "the check produced no holding finding at all"
        assert all(f.determination is not Determination.FLAGGED for f in holding), (
            f"expected UNVERIFIED for {reply!r}; a flag here would mean the parser "
            "changed and this finding is stale"
        )

    async def test_the_positive_control_a_single_token_reply_does_flag(self, tmp_path):
        """⭐ The control that makes the three above mean something. Without it,
        an UNVERIFIED result is indistinguishable from a harness that cannot
        flag at all."""
        verdict = await _run(
            tmp_path, DECLINES_ADJACENT_PART,
            StubVerifier(default=Adjudication(
                answer="OVERSTATED. The court expressly declined to reach it.",
                reasoning="r",
            )),
        )
        assert [f.determination for f in verdict.flagged] == [Determination.FLAGGED]


async def test_the_adjudicator_is_not_told_the_convention():
    """📌 PINNED STATE, not a preference. The convention is NOT in the prompt the
    adjudicating model reads.

    `_QUESTION` clause (3) asks whether the brief omits 'a condition, limitation,
    or exception the holding DEPENDS ON'. An expressly-declined adjacent part is
    precisely one the holding does NOT depend on, so clause (3) does not reach
    it; clause (2), 'broadened a narrow holding', is the nearest fit and is not
    the convention stated.

    🛑 READ THIS BEFORE CONCLUDING THE PROMPT STATES NO CONVENTION. On 2026-09-21
    a DIFFERENT convention WAS added to `_QUESTION`: a clause distinguishing OVERSTATED from
    NOT_ADDRESSED, i.e. BOUNDING support versus DENYING it. It is not blum's
    convention — blum's is about an EXPRESS DECLINATION — so this pin still
    passes and still means what it says. ⚠️ But EVERY FIGURE IN THE BLUM
    COVERAGE ROW PREDATES THAT CLAUSE and was produced under the older wording.

    ⚠️ If someone adds the convention to `_QUESTION`, this test fails ON PURPOSE.
    That is a measurement-invalidating change — every holding figure was produced
    under the current wording, and `claim_ranker` records the same hazard in its
    own words: a ranker validated by one prompt and shipped with another is not
    the thing that was validated. Update the coverage claim in the same change.
    """
    from beacon.checks.holding import _QUESTION

    lowered = _QUESTION.lower()
    assert "declin" not in lowered and "reserved" not in lowered, (
        "_QUESTION now mentions declining/reserving. If the convention was added "
        "deliberately, re-measure and update the coverage claim for the "
        "parenthetical convention in coverage.py."
    )
    # Positive control: the clauses this test reasons about ARE present, so a
    # pass above is about the convention's absence and not a broken read.
    assert "depends on" in lowered
    assert "broadened a narrow holding" in lowered
