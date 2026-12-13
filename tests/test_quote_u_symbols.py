"""Rule U clears punctuation, capitals and articles; a changed or dropped symbol is not
punctuation.

U compares word tokens, which drop every symbol, so "+5%" cleared for "-5%" and "> 100"
for "< 100" as differing "only in punctuation".
"""
import pytest

from beacon.checks.quote_integrity import _VERIFIED_TIERS, MatchTier, _best_match

RATE = "The court found that the rate fell by -5% during the class period alleged in the complaint."
LOSS = "The court held that relief is available only where the loss is < 100 dollars per claimant."
FEE = "The court held that a fee of $5 million was reasonable in light of the results obtained here."
RULE = "The court held that the well-settled rule applies to every contract made in the state."
SECTION = "The statute provides that under § 1983 a plaintiff may recover damages for every deprivation."


def _tier(quote, source):
    return _best_match(quote, [(source, None)])[0]


@pytest.mark.parametrize("quote,source", [
    ("the rate fell by +5% during the class period alleged in a complaint", RATE),
    ("relief is available only where the loss is > 100 dollars per claimant", LOSS),
    ("a fee of 5 million was reasonable in light of the results obtained", FEE),
    ("under 1983 a plaintiff may recover damages for every deprivation", SECTION),
], ids=["sign flipped", "comparison flipped", "currency dropped", "section mark dropped"])
def test_a_changed_symbol_is_not_cleared(quote, source):
    assert _tier(quote, source) not in _VERIFIED_TIERS


@pytest.mark.parametrize("quote,source", [
    ("the rate fell by -5% during the class period alleged in a complaint", RATE),
    ("relief is available only where a loss is < 100 dollars per claimant", LOSS),
    ("a fee of $5 million was reasonable in light of a results obtained", FEE),
    ("the well settled rule applies to every contract made in a state", RULE),
    ("the rate fell, by -5%, during the class period alleged in the complaint", RATE),
], ids=["same sign", "same comparison", "same currency", "hyphen as a space", "commas only"])
def test_the_same_symbols_still_clear(quote, source):
    assert _tier(quote, source) is MatchTier.NORMALISED


def test_a_changed_number_stays_a_near_miss():
    quote = "the rate fell by -7% during the class period alleged in a complaint"
    assert _tier(quote, RATE) is MatchTier.NEAR_MISS
