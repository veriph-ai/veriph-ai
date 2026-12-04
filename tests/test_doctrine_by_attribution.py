"""Doctrine-by-attribution, tested against the check AS BUILT.

⚖️ THE CONVENTION: a citing court's parenthetical is
SUPPORTED only if the cited opinion states the proposition in substance or
necessarily decides it at the level of generality asserted. A proposition a
reader must abstract UPWARD from the court's application of a reasoning step to
one instrument's particular clauses is real support with the boundary widened —
NARROWER_THAN_STATED, not NOT_SUPPORTED.

🔑 WHY THIS FILE EXISTS. A ruling about what the product SHOULD flag is not
evidence about what it DOES flag — the clause for blum, unchanged. Three
independent readers returned NOT_SUPPORTED, SUPPORTED and NARROWER_THAN_STATED on
this item, each under a convention they supplied themselves, because the
assignment stated none. The same question can be asked of the code.

🔑 HOW THIS DIFFERS FROM blum, which matters because the two findings INVERT.
For blum (`tests/test_parenthetical_convention.py`) the adjudicating prompt does
NOT state the convention: clause (3) reaches only a limitation the holding
DEPENDS ON, and an expressly-declined adjacent part is not one. For THIS class
the prompt DOES reach it — clause (2), "has the brief stated the rule at the
right breadth, or broadened a narrow holding", is upward abstraction in terms,
and `OVERSTATED` is glossed "the opinion supports a narrower proposition than the
brief asserts", which is the ruled verdict in the product's own vocabulary.
`TestThePromptDoesReachThisClass` pins that.

🛑 WHAT THESE TESTS DO NOT ESTABLISH — read this before quoting any of it.
The adjudicating verdict comes from `AnthropicVerifier(tier=REASONING)`, a live
model call, and that SPEND IS NOT AUTHORISED for this class as of this date, so
the SEMANTIC arm — does a real model return OVERSTATED on THIS fixture — HAS NOT
BEEN RUN. Every test below uses `StubVerifier`, which SUPPLIES the verdict rather
than forming one. They establish what the check does with a given verdict, and
NOTHING about which verdict a model produces. No rate for this class is claimed
and none may be quoted from these tests.

📌 The composed replies in `TestTheTwoTokenTrap` are ones I WROTE, not observed
model outputs. They establish a property of the parser, not a frequency.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from beacon.checks.holding import _QUESTION, _VERDICTS, HoldingMisrepresentationCheck
from beacon.groundtruth.courtlistener import GroundTruthSource, Resolution
from beacon.schema import Authority, CheckClass, Determination, VerificationRequest
from beacon.verifier.base import Adjudication, StubVerifier

pytestmark = pytest.mark.asyncio

#: The opinion itself, committed as a fixture so this test is self-contained and
#: reproducible by someone with no local corpus. Byte-identical to the extract,
#: which `LocalOpinionStore.resolve` produced from cluster 7253847, `020lead`.
OPINION_PATH = Path(__file__).parent / "data" / "opinion-52-so-487.txt"
TERREBONNE_TEXT = OPINION_PATH.read_text(encoding="utf-8")

TERREBONNE_CITE = "52 So. 487"

#: The later court's explanatory parenthetical — the proposition under test.
CITING_PARENTHETICAL = (
    "a contract cannot be interpreted to defeat the main purpose indicated by "
    "its provisions taken as a whole or impute use of language without meaning "
    "or effect"
)


class TerrebonneGroundTruth(GroundTruthSource):
    """Resolves the real citation with its REAL provenance.

    🔑 Deliberately not `StubGroundTruth`, which hardcodes Brown v. Board's
    metadata and leaves `opinion_type` unset. Both would matter here: the
    residual for blum is that with DEGRADED PROVENANCE the model can express
    uncertainty as an OVERSTATED accusation, so a fixture carrying the real text
    under Brown's caption would confound exactly the thing this file measures.
    `020lead` is what the corpus records for cluster 7253847.
    """

    name = "terrebonne-fixture"

    def __init__(self, *, text: str = TERREBONNE_TEXT) -> None:
        self._text = text

    async def resolve(self, citation: str, *, need_text: bool = False,
                      asserted_name: str | None = None) -> Resolution:
        if citation != TERREBONNE_CITE:
            return Resolution(
                found=False,
                unavailable_reason=f"no opinion matched citation {citation!r}",
            )
        return Resolution(
            found=True,
            authority=Authority(
                citation=TERREBONNE_CITE,
                case_name="Lower Terrebonne Refining & Mfg. Co. v. Barrow",
                court="Supreme Court of Louisiana",
                year=1910,
                retrieved_from="test-fixture",
            ),
            full_text=self._text if need_text else None,
            cluster_id=7253847,
            opinion_type="020lead",
            # The caption is compared and agrees, as the real source would
            # confirm it; no-name-compared is tested on its own.
            name_confirmed=True,
        )


def _gate(tmp_path, verifier: StubVerifier, *, text: str = TERREBONNE_TEXT):
    from test_gate import _gate as _build
    return _build(tmp_path, TerrebonneGroundTruth(text=text), verifier)


async def _run(tmp_path, verifier: StubVerifier, *, text: str = TERREBONNE_TEXT):
    from test_gate import _claim
    return await _gate(tmp_path, verifier, text=text).verify(
        VerificationRequest(
            output_text=(
                f"It is settled that {CITING_PARENTHETICAL}. "
                f"Lower Terrebonne Refining & Mfg. Co. v. Barrow, {TERREBONNE_CITE}."
            ),
            claims=[_claim(CITING_PARENTHETICAL, TERREBONNE_CITE)],
            checks=[CheckClass.HOLDING_MISREPRESENTATION],
        )
    )


def _occurrences(needle: str, haystack: str = TERREBONNE_TEXT) -> int:
    """Count OCCURRENCES, across line breaks, not matching lines.

    ⚠️ `grep -oc` returns a LINE count and silently ignores `-o`; measuring this
    census that way is the documented 8h trap. Whitespace is flattened because
    the extract wraps mid-phrase.
    """
    return len(re.findall(re.escape(needle), re.sub(r"\s+", " ", haystack), re.I))


class TestTheFixtureIsWhatItClaimsToBe:
    """Assert the ground before asserting anything about it."""

    async def test_the_fixture_is_the_real_opinion_and_is_not_truncated(self, tmp_path):
        # 25,066 CHARACTERS and 25,267 BYTES -- the file carries curly quotes, so
        # the two differ by 201. Both units named deliberately: the byte count is
        # what `wc -c` and the sha256 refer to, the char count is what the check
        # truncates on. Asserting one against the other is how this test first
        # failed.
        assert len(TERREBONNE_TEXT) == 25_066, len(TERREBONNE_TEXT)
        assert OPINION_PATH.stat().st_size == 25_267
        # If the check truncated, its basis would carry a caveat and every
        # verdict below would be about a prefix rather than the opinion.
        assert len(TERREBONNE_TEXT) < HoldingMisrepresentationCheck().max_source_chars

    async def test_the_opinion_never_states_the_rule_at_the_asserted_generality(self):
        """🔑 THE GROUND OF THE RULING, made checkable rather than asserted.

        Every phrase the citing court's parenthetical uses is ABSENT. What the
        opinion contains is the application of a reasoning step to one contract's
        four sections — and the nearest thing to the whole-contract half appears
        once, inside a QUOTED passage of the district court's opinion about THIS
        contract.
        """
        for phrase in ("surplusage", "meaning or effect", "as a whole",
                       "main purpose", "without effect"):
            assert _occurrences(phrase) == 0, phrase
        assert _occurrences("letter and spirit") == 1
        # POSITIVE CONTROL: the census can find something, so the zeros above are
        # a search that worked rather than a broken query.
        assert _occurrences("contract") == 59


class TestPlumbingOnly:
    """⚠️ PLUMBING, NOT SEMANTICS. The verdict is supplied, not formed."""

    async def test_positive_control_given_overstated_this_fixture_flags(self, tmp_path):
        """Without this arm an UNVERIFIED result below is indistinguishable from
        a harness that cannot flag at all."""
        verdict = await _run(tmp_path, StubVerifier(default=Adjudication(
            answer="OVERSTATED",
            reasoning="the opinion applies a reasoning step to one contract; it "
                      "never states the general rule",
        )))
        assert [f.determination for f in verdict.flagged] == [Determination.FLAGGED]

    async def test_negative_arm_given_supported_it_does_not_flag(self, tmp_path):
        verdict = await _run(tmp_path, StubVerifier(default=Adjudication(
            answer="SUPPORTED", reasoning="stated in substance",
        )))
        assert not [f for f in verdict.flagged
                    if f.check is CheckClass.HOLDING_MISREPRESENTATION]


class TestThePromptDoesReachThisClass:
    """⭐ The prompt does reach this class, which inverts blum's finding.

    Pinned by a test that fails on purpose if someone rewrites clause (2),
    because that is a measurement-invalidating change.
    """

    async def test_clause_2_is_upward_abstraction_in_terms(self):
        assert "broadened a narrow holding" in _QUESTION
        assert "stated the rule at the right breadth" in _QUESTION

    async def test_overstated_is_the_ruled_verdict_in_the_products_vocabulary(self):
        is_problem, _severity, gloss = _VERDICTS["OVERSTATED"]
        assert is_problem
        assert gloss == "the opinion supports a narrower proposition than the brief asserts"

    async def test_positive_control_the_other_clauses_are_present_too(self):
        """So the two assertions above are a read that worked, not a lucky match."""
        assert "does the brief omit a condition, limitation, or exception" in _QUESTION
        assert "drawn from a dissent or concurrence" in _QUESTION

    async def test_the_prompt_restricts_NOT_ADDRESSED_and_names_upward_abstraction(self):
        """⚖️ The prompt restricts NOT_ADDRESSED, as amended after the first wording
        was measured to be a regression.

        WHAT SURVIVES is the half that worked: NOT_ADDRESSED restricted to the case
        where nothing in the opinion bears on the proposition, and OVERSTATED named
        for upward abstraction. Measured effect of the restriction:
        NOT_ADDRESSED 5 of 8 -> 0 of 8.
        """
        low = _QUESTION.lower()
        assert "distinguish overstated from not_addressed" in low
        assert "answer not_addressed only when nothing in the" in low
        assert "a general rule the opinion never states in terms" in low

    async def test_the_STILL_SUPPORT_licence_does_NOT_come_back(self):
        """🔴 A REGRESSION GUARD WITH A MEASUREMENT BEHIND IT, not a style rule.

        The prompt briefly carried: "Support that must be generalised upward to
        reach the brief's proposition is still support, and bounding it is not the
        same as denying it."

        🛑 MEASURED: with that sentence the ruled Terrebonne item went FLAGGED
        8/8 -> 4/8, and THREE of eight replies CLEARED the brief — each QUOTING
        the sentence back as its reason. Written to stop the model DENYING
        support, it read to the model as licence to FIND support. It was cut.

        ⚠️ Fisher exact on 8/8 vs 4/8 is p = 0.0769 — NOT significant at n=8, as the
        pre-registered power table said it could not be. This guard rests on the
        quoted mechanism, not on the frequency. If someone re-adds the sentence
        believing the null, that is the reading this docstring exists to prevent.
        """
        low = _QUESTION.lower()
        assert "still support" not in low
        assert "still counts as support" not in low
        assert "bounding it is not the same as denying it" not in low
        # POSITIVE CONTROL: the surrounding clause IS present, so these absences are
        # a read that worked rather than a prompt that lost the whole section.
        assert "answer not_addressed only when nothing in the" in low

    async def test_the_blum_convention_is_STILL_not_in_the_prompt(self):
        """📌 The clause added above is a DIFFERENT convention from blum's.

        Blum's is about an EXPRESS DECLINATION; this one is about DENYING versus
        BOUNDING support. `tests/test_parenthetical_convention.py` pins blum's
        absence, and that pin must keep passing — asserted here too so the two
        files cannot drift apart silently.
        """
        low = _QUESTION.lower()
        assert "declin" not in low and "reserved" not in low


class TestTheTwoTokenTrap:
    """🔴 The same parser rule blum hit, reached by a different route, and
    CONDITIONAL rather than structural.

    `_parse_verdict` accepts a reply only when it begins with a verdict token and
    NO OTHER verdict token appears anywhere in it. That rule is right about
    hedging in general. The hazard HERE is that the ruled convention defines this
    class as "real support with the boundary widened" — so the word "supported"
    is the natural word for an adjudicator describing it faithfully, and using it
    costs the verdict.

    ⚠️ It is NOT forced: "supports" is not "SUPPORTED", so a faithful reply can
    also survive. Both arms are below, and the discrimination is the finding.
    """

    async def test_a_faithful_reply_saying_supported_is_DISCARDED(self, tmp_path):
        verdict = await _run(tmp_path, StubVerifier(default=Adjudication(
            answer="OVERSTATED. The proposition is SUPPORTED only at a narrower "
                   "level of generality than the citing court asserts.",
            reasoning="composed, not observed",
        )))
        holding = [f for f in verdict.findings
                   if f.check is CheckClass.HOLDING_MISREPRESENTATION]
        assert [f.determination for f in holding] == [Determination.UNVERIFIED]

    async def test_the_same_reading_saying_supports_SURVIVES(self, tmp_path):
        """The discriminator: one word apart, opposite outcomes."""
        verdict = await _run(tmp_path, StubVerifier(default=Adjudication(
            answer="OVERSTATED. The opinion supports this reading only as applied "
                   "to the particular clauses before it.",
            reasoning="composed, not observed",
        )))
        assert [f.determination for f in verdict.flagged] == [Determination.FLAGGED]

    async def test_not_addressed_also_flags_but_on_a_different_ground(self, tmp_path):
        """📌 An adjudicator may read this class as NOT_ADDRESSED — the opinion
        never addresses the general rule. That FLAGS too, so the gate outcome is
        the same, but the gloss a drafter reads is a different claim from the
        ruled one. Recorded because the live arm should look for it."""
        verdict = await _run(tmp_path, StubVerifier(default=Adjudication(
            answer="NOT_ADDRESSED", reasoning="composed, not observed",
        )))
        assert [f.determination for f in verdict.flagged] == [Determination.FLAGGED]
