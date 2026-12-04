"""A quotation NOT FOUND in unconfirmed text must not accuse the brief.

The other half of the ruling: `_apply_name_confirmation` keeps
the text and sets `name_confirmed=False` when only one party could be compared;
this asserts the quotation check actually READS that.

    🔴 It did not before. `name_confirmed` was SET IN TWO PLACES AND READ BY
    NONE — a control written and never consulted. The only enforcement was
    nulling `full_text`, which is why the choice was all the text or none.
"""

from __future__ import annotations

import asyncio

from beacon.caption_grade import grade_captions
from beacon.checks.base import CheckContext
from beacon.checks.quote_integrity import QuoteIntegrityCheck
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Claim, Determination, MatterContext, Severity

#: ⚠️ `opinion_type` MUST be a court opinion and the text MUST clear
#: MIN_TEXT_FOR_ABSENCE_CLAIM (1,000 chars). The first draft of this fixture set
#: neither, so an EARLIER guard returned UNVERIFIED and the accusation path was
#: never reached — the suppression assertion would have passed for a reason
#: unrelated to what it tests. The POSITIVE CONTROL below is what exposed it: a
#: confirmed identity also failed to accuse, which is impossible if the fixture
#: reaches the branch.
ABSENT = "the defendants could not tell which claims applied to them"
PRESENT = "the court considered the pleading at length"
OPINION = "The court considered the pleading at length. " * 60


class _Identity:
    def attest(self) -> str:
        return "none/none [test] test direct"


class _Verifier:
    identity = _Identity()

    def assert_independent(self) -> None:
        return None


class _Audit:
    def append(self, *a, **k) -> str:
        return "no-audit"


class _Source:
    name = "test"

    def __init__(self, r: Resolution) -> None:
        self._r = r

    def corpus_version(self):
        return {"snapshot": "test"}

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return self._r

    async def search(self, q, *, jurisdiction=None, limit=10):
        return []


def _run(*, confirmed: bool | None, quote: str):
    r = Resolution(
        found=True,
        # `retrieved_from` is what makes an Authority GROUNDED, and VERIFIED
        # requires one. Without it the asymmetry test below fails on schema
        # validation rather than on behavior — a fixture defect that looks
        # exactly like the change having broken the FOUND path.
        authority=Authority(
            citation="630 F.3d 952",
            case_name="Kola, Inc. v. United States",
            retrieved_from="courtlistener",
        ),
        full_text=OPINION,
        opinion_type="010combined",
    )
    r.name_confirmed = confirmed
    r.caption_grade = grade_captions(
        "Inc. v. United States", "Kola, Inc. v. United States"
    )
    ctx = CheckContext(
        ground_truth=_Source(r),
        verifier=_Verifier(),
        audit=_Audit(),
        correlation_id="t",
        context=MatterContext(jurisdiction="ca9"),
        content_digest="t",
    )
    claim = Claim(
        claim_id="c1",
        text=f'The court said "{quote}".',
        cited_authorities=[
            Authority(citation="630 F.3d 952", case_name="Inc. v. United States")
        ],
        quoted_texts=[quote],
    )
    # 🔑 COVERAGE EVIDENCE, added 2026-09-14 with the abstention policy. Condition 1
    # accuses only where ANOTHER quotation of the same citation in the same document
    # matched our text — so a one-claim document abstains no matter what this file is
    # testing, and the name-confirmation asymmetry below would have gone green for a
    # reason that has nothing to do with name confirmation.
    #
    # ⚠️ This is the shape rule 2 warns about arriving as a PASS: the
    # positive control here (`test_the_same_absence_with_a_CONFIRMED_identity_still_
    # accuses`) is what caught it, exactly as it caught the original fixture defect
    # recorded at the top of this file.
    covering = Claim(
        claim_id="coverage",
        text=f'Earlier the panel wrote "{PRESENT}".',
        cited_authorities=[
            Authority(citation="630 F.3d 952", case_name="Inc. v. United States")
        ],
        quoted_texts=[PRESENT],
    )
    findings = asyncio.run(QuoteIntegrityCheck(accuse=True).run([claim, covering], ctx)).findings
    # Only the claim under test, so an index into the result still means what it meant.
    return [f for f in findings if f.claim_id == "c1"]


class TestTheAccusationIsWithheld:
    def test_absent_quote_with_unconfirmed_identity_is_UNVERIFIED_not_FLAGGED(self):
        f = _run(confirmed=False, quote=ABSENT)[0]
        assert f.determination is Determination.UNVERIFIED
        assert f.severity is not Severity.BLOCKING
        assert "not confirmed" in f.summary

    def test_and_it_says_WHY_rather_than_going_quiet(self):
        """Rule 1: a check that did not run must not read as one that passed."""
        f = _run(confirmed=False, quote=ABSENT)[0]
        assert "ONLY ONE PARTY" in f.basis
        assert "many-to-one" in f.basis

    def test_the_same_absence_with_a_CONFIRMED_identity_still_accuses(self):
        """🔑 THE POSITIVE CONTROL. Without it, the suppression above is
        indistinguishable from a check that stopped working."""
        f = _run(confirmed=True, quote=ABSENT)[0]
        assert f.determination is Determination.FLAGGED
        assert f.severity is Severity.BLOCKING

    def test_no_asserted_name_keeps_its_accusation(self):
        """`None` is not `False`. No name was asserted, so nothing was left
        unconfirmed — the citation stands on its own."""
        f = _run(confirmed=None, quote=ABSENT)[0]
        assert f.determination is Determination.FLAGGED


class TestTheASYMMETRYIsRealAndNotJustSuppression:
    def test_a_FOUND_quote_still_verifies_under_an_unconfirmed_identity(self):
        """⭐ The whole reason the text is kept rather than withheld.

        Finding the language IS evidence it appears at this citation. Only the
        NEGATIVE is uninformative. If this ever returns UNVERIFIED the change
        has become a blanket suppression and has thrown away the 4.3% of
        coverage it was designed to preserve.
        """
        dets = [f.determination for f in _run(confirmed=False, quote=PRESENT)]
        assert Determination.UNVERIFIED not in dets
        assert Determination.VERIFIED in dets


# ── The same withholding in the HOLDING check ────────────────────────────────
#
# "X is mischaracterised" is an accusation read OUT OF the opinion text, so it
# carries the identical defect: the text may belong to a different case at the
# same many-to-one volume-page key.

import pytest  # noqa: E402

from beacon.checks.holding import HoldingMisrepresentationCheck  # noqa: E402
from beacon.schema import MatterContext as _MC  # noqa: E402

#: ⚠️ MUST read as REASONING, not a disposition. The first draft of this fixture
#: was "The judgment is affirmed and the rule is narrow." repeated, and
#: `holding_claim_support` correctly refused it — a text that says what the court
#: did but not why cannot support a characterization verdict. That is the
#: StubGroundTruth defect this repo already carries in its incident record, and
#: the POSITIVE CONTROL is what exposed it: a CONFIRMED identity also failed to
#: accuse, which is impossible if the fixture reaches the adjudication branch.
_HOLDING_TEXT = (
    "We hold that the statute requires notice because the purpose of the "
    "provision is to ensure that affected parties can respond. The reasoning "
    "in Mathews controls: where the private interest is substantial and the "
    "risk of erroneous deprivation is high, additional process is due. We "
    "therefore conclude that the district court erred in reading the "
    "requirement narrowly, and we explain why that reading cannot stand. "
) * 12


class _Adjudication:
    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.reasoning = "the opinion says something narrower"
        self.confidence = 0.9


def _holding_findings(*, confirmed: bool | None, answer: str = "CONTRADICTED"):
    class _Id:
        def attest(self):
            return "none/none [test] test direct"

    class _V:
        identity = _Id()

        def assert_independent(self):
            return None

        async def adjudicate(self, *a, **k):
            return _Adjudication(answer)

    class _A:
        def append(self, *a, **k):
            return "x"

    class _S:
        name = "test"

        def corpus_version(self):
            return {"snapshot": "t"}

        async def resolve(self, citation, *, need_text=False, asserted_name=None):
            r = Resolution(
                found=True,
                full_text=_HOLDING_TEXT,
                opinion_type="020lead",
                authority=Authority(citation="347 U.S. 483", retrieved_from="test"),
            )
            r.name_confirmed = confirmed
            r.caption_grade = grade_captions(
                "Inc. v. United States", "Kola, Inc. v. United States"
            )
            return r

        async def search(self, q, **k):
            return []

    ctx = CheckContext(
        ground_truth=_S(),
        verifier=_V(),
        audit=_A(),
        correlation_id="t",
        context=_MC(jurisdiction="ca9"),
        content_digest="t",
    )
    claim = Claim(
        claim_id="c1",
        text="X is always required.",
        cited_authorities=[
            Authority(citation="347 U.S. 483", case_name="Inc. v. United States")
        ],
    )
    return asyncio.run(HoldingMisrepresentationCheck().run([claim], ctx)).findings


class TestHoldingWithholdsItsAccusationToo:
    def test_mischaracterisation_is_not_asserted_against_unconfirmed_text(self):
        f = _holding_findings(confirmed=False)[0]
        assert f.determination is Determination.UNVERIFIED
        assert "not confirmed" in f.summary

    def test_positive_control_a_confirmed_identity_still_accuses(self):
        """Without this, the suppression is indistinguishable from the holding
        check having stopped adjudicating at all."""
        f = _holding_findings(confirmed=True)[0]
        assert f.determination is Determination.FLAGGED
        # The review prompt replaced the accusing headline (schema 0.3.0).
        assert f.is_for_review and f.summary.startswith("Worth a second look")

    def test_a_SUPPORTED_verdict_survives_an_unconfirmed_identity(self):
        """⭐ The asymmetry again: support read from the text is still evidence.
        Only the adverse verdict is uninformative."""
        f = _holding_findings(confirmed=False, answer="SUPPORTED")[0]
        assert f.determination is Determination.VERIFIED
