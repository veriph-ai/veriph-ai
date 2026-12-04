"""Description grounding — the refusals are the product, so they are tested first.

🔑 SPECIFICATION. This check asks whether a privilege-log description is
CONTRADICTED by the document it describes. It never asks whether the description
is supported, because absence of support over an incomplete extraction is
indistinguishable from a description that is genuinely unsupported — and a check
that flags on absence concentrates its false accusations on documents that OCR'd
badly, which is a bias with a direction.

⚠️ The cost is asymmetric in a way cite-check's is not. Telling a lawyer their
log entry misdescribes a document is an assertion about professional conduct.
Every test below exists to keep the flag path narrow.
"""

from __future__ import annotations

import pytest

from beacon.checks.description_grounding import (
    AbstainCode, Assertion, AssertionClass, Grounding, GroundingInput,
    adjudicate, classify_assertion, finding_text, refuse,
)
from beacon.verifier.base import (
    Adjudication, ModelTier, Verifier, VerifierIdentity,
)

pytestmark = pytest.mark.anyio

DOC = "The settlement agreement was circulated to the board on Tuesday."


def _item(**kw) -> GroundingInput:
    base = dict(control_number="DOC-0001", description="d", document_text=DOC)
    base.update(kw)
    return GroundingInput(**base)


def _assert(text: str) -> Assertion:
    return Assertion(text, classify_assertion(text))


class _Scripted(Verifier):
    def __init__(self, answer: str, reasoning: str = "r"):
        self._a, self._r = answer, reasoning
        self.calls = 0

    @property
    def identity(self):
        return VerifierIdentity(provider="t", model="t", tier=ModelTier.REASONING)

    async def adjudicate(self, *, question, source_material, claim, max_tokens=512, **kw):
        self.calls += 1
        return Adjudication(answer=self._a, reasoning=self._r)


# --- every abstain code must be reachable ----------------------------------

@pytest.mark.parametrize("code,item,text", [
    (AbstainCode.CATEGORICAL_ENTRY, _item(is_categorical=True), "discussing the agreement"),
    (AbstainCode.DOCUMENT_UNAVAILABLE, _item(document_text=None), "discussing the agreement"),
    (AbstainCode.LEGAL_CONCLUSION, _item(), "reflecting legal advice"),
    (AbstainCode.METADATA_ASSERTION, _item(), "Email from J. Smith dated 3 March 2021"),
    (AbstainCode.NEGATIVE_ASSERTION, _item(), "does not discuss the merger"),
    (AbstainCode.FAMILY_REFERENT, _item(), "attaching the draft agreement"),
    (AbstainCode.AMBIGUOUS_REFERENT, _item(), "discussing strategy with counsel"),
    (AbstainCode.EXTRACTION_EMPTY, _item(document_text="   "), "discussing the agreement"),
    (AbstainCode.EXTRACTION_PARTIAL, _item(text_truncated=True), "discussing the agreement"),
    (AbstainCode.REDACTED_REGION, _item(redaction_markers=2), "discussing the agreement"),
])
def test_each_abstain_code_fires(code, item, text):
    """POSITIVE STRATUM for the refusal layer. A taxonomy whose codes have never
    fired is documentation, not a control — and ten unreachable enum members
    would look identical to ten working ones."""
    r = refuse(item, _assert(text))
    assert r is not None and r.code is code, (r.code if r else None)


def test_the_clean_path_reaches_adjudication():
    """The negative direction. If every input refused, the abstain tests above
    would pass while the check did nothing at all."""
    assert refuse(_item(), _assert("discussing the draft settlement agreement")) is None


# --- the three assertion classes -------------------------------------------

def test_metadata_assertions_are_not_grounded_against_body_text():
    """🔴 'Email from J. Smith, 3 March 2021' states facts drawn from the LOAD
    FILE. Checking them against body text would flag every correctly-logged
    email in the production."""
    assert classify_assertion("Email from J. Smith dated 3 March 2021") is AssertionClass.METADATA


def test_a_legal_conclusion_outranks_a_date_in_the_same_sentence():
    """ADJACENT INPUT. A description mixing both is still unfalsifiable by the
    document: the conclusion is the part no text can contradict, so classifying
    it as metadata would send it to a check that cannot answer it either."""
    mixed = "Email dated 3 March 2021 reflecting legal advice"
    assert classify_assertion(mixed) is AssertionClass.LEGAL_CONCLUSION


# --- the flag path stays narrow --------------------------------------------

async def test_silence_is_not_a_flag():
    """🔑 THE CENTRAL GUARD. A document that simply does not address the
    assertion must never produce a finding."""
    v = _Scripted("NOT_CONTRADICTED")
    g = await adjudicate(_item(), _assert("discussing the draft settlement agreement"), v)
    assert g.contradicted is False and g.refusal is None
    assert "no contradiction found" in finding_text(g)


async def test_a_positive_contradiction_flags():
    v = _Scripted("CONTRADICTED", "The document says the agreement was never circulated.")
    g = await adjudicate(_item(), _assert("discussing the draft settlement agreement"), v)
    assert g.contradicted is True


async def test_an_unparseable_verdict_fails_closed():
    """A verdict we could not read is not a clearance. On this check a wrong
    clearance is cheap and a wrong flag accuses a lawyer."""
    g = await adjudicate(_item(), _assert("discussing the draft settlement agreement"),
                         _Scripted("MAYBE?"))
    assert g.refusal is not None and g.contradicted is None


async def test_not_contradicted_is_never_read_as_contradicted():
    """Substring hazard: CONTRADICTED is contained in NOT_CONTRADICTED."""
    g = await adjudicate(_item(), _assert("discussing the draft settlement agreement"),
                         _Scripted("NOT_CONTRADICTED"))
    assert g.contradicted is False


async def test_a_refused_assertion_never_reaches_the_model():
    """⭐ Refusals are not a post-filter. A model asked a question it cannot
    answer will answer it anyway, and paying for that answer is how a refusal
    becomes advisory."""
    v = _Scripted("CONTRADICTED")
    g = await adjudicate(_item(), _assert("reflecting legal advice"), v)
    assert v.calls == 0 and g.refusal.code is AbstainCode.LEGAL_CONCLUSION


# --- wording is binding -----------------------------------------------------

@pytest.mark.parametrize("g", [
    Grounding("D", "a", contradicted=True),
    Grounding("D", "a", contradicted=False),
])
def test_output_never_accuses_the_lawyer(g):
    """'not supported by the text we could read' is about our search.
    'misdescribes' is about their conduct, and it is the sentence opposing
    counsel would most like to quote."""
    text = finding_text(g).lower()
    for forbidden in ("misdescrib", "false", "inaccurate", "misleading", "improper"):
        assert forbidden not in text, forbidden


def test_grounding_has_no_truth_value():
    """A refusal is not a pass and not a flag; `if grounding:` would collapse
    three states into two — the defect this module was designed backwards from."""
    with pytest.raises(TypeError, match="no truth value"):
        bool(Grounding("D", "a"))
