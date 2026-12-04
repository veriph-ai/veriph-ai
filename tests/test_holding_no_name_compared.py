"""An ADVERSE holding verdict is withheld when no case name was compared.

`name_confirmed` None means no asserted name was supplied, or the resolved cluster
carries none: the identity is UNKNOWN, so text of a possibly different case cannot support an
accusation. K1 already withholds the nameless cite on a multi-decision key; this is the rest.

Both directions: the planted adverse verdict with no name compared is withheld, and the
same verdict with the name confirmed still accuses. A supporting verdict still clears
(the 2026-09-01 asymmetry), and the False and K1 withholds keep their own wording.
"""

from __future__ import annotations

import asyncio

import pytest

from test_nameless_identity_ambiguous import (
    CITATION,
    LONG,
    Authority,
    Claim,
    Determination,
    _ctx,
    _dated,
    _Verifier,
)

from beacon.checks.holding import HoldingMisrepresentationCheck

ADVERSE = ("CONTRADICTED", "OVERSTATED", "NOT_ADDRESSED")


def _holding(answer: str, name_confirmed, *, ambiguous: bool = False):
    r = _dated(ambiguous)
    r.name_confirmed = name_confirmed
    r.full_text = LONG
    r.opinion_type = "010combined"
    claim = Claim(claim_id="c1", text="The court held X.", cited_authorities=[Authority(citation=CITATION)])
    return asyncio.run(HoldingMisrepresentationCheck()._adjudicate(
        claim, claim.cited_authorities[0], r, _ctx(r, _Verifier(answer))))


@pytest.mark.parametrize("answer", ADVERSE)
def test_an_adverse_verdict_with_no_name_compared_is_withheld(answer) -> None:
    f = _holding(answer, None)
    assert f.determination is Determination.UNVERIFIED
    assert "NO CASE NAME COULD BE COMPARED" in f.basis
    assert "the case identity is not confirmed" in f.summary
    assert answer in (f.model_notes or "")  # the verdict stays in the machine record only
    assert answer not in f.basis


@pytest.mark.parametrize("answer", ADVERSE)
def test_control_the_same_verdict_with_the_name_confirmed_still_accuses(answer) -> None:
    assert _holding(answer, True).determination is Determination.FLAGGED


def test_a_supporting_verdict_with_no_name_compared_still_clears() -> None:
    assert _holding("SUPPORTED", None).determination is Determination.VERIFIED


def test_a_half_compared_caption_keeps_its_own_wording() -> None:
    f = _holding("CONTRADICTED", False)
    assert f.determination is Determination.UNVERIFIED
    assert "ONLY ONE PARTY OF THE CAPTION COULD BE COMPARED" in f.basis


def test_k1_keeps_its_own_wording_on_a_multi_decision_key() -> None:
    f = _holding("CONTRADICTED", None, ambiguous=True)
    assert f.determination is Determination.UNVERIFIED
    assert "GIVES NO CASE NAME" in f.basis
    assert "NO CASE NAME COULD BE COMPARED" not in f.basis
