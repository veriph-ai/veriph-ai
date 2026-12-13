"""An apostrophe, or a hyphen after a negating prefix, joins one word: a quotation that
stops there stops inside a source word.

Both were read as word edges, so "plaintiffs can ... recover" verified against "plaintiffs
can't recover", and "binding on the parties" verified inside "non-binding on the parties".
"""
import pytest

from beacon.checks.quote_integrity import _VERIFIED_TIERS, MatchTier, _best_match

CANT = "The court found that plaintiffs can't recover damages for emotional distress in this action."
CANNOT = "The court found that plaintiffs cannot recover damages for emotional distress in this action."
NON_BINDING = "The settlement terms are non-binding on the parties until the court approves them."
UNBINDING = "The settlement terms are unbinding on the parties until the court approves them."
CURLY = "The court found that plaintiffs can\u2019t recover damages for emotional distress in this action."
POSSESSIVE = "The court rejected the plaintiff's claim of reliance on the statement in the offering."
EM_DASH = "The statute\u2014properly read\u2014applies to every contract made in the state."
WELL_SETTLED = "It is well-settled law that a party may not recover twice for the same injury."


def _match(quote, source):
    return _best_match(quote, [(source, None)])


@pytest.mark.parametrize("quote,source,word", [
    ("plaintiffs can ... recover damages for emotional distress", CANT, "can't"),
    ("plaintiffs can ... recover damages for emotional distress", CURLY, "can't"),
    ("binding on the parties until the court approves them", NON_BINDING, "non-binding"),
    ("The court rejected the plaintiff", POSSESSIVE, "plaintiff's"),
], ids=["elision over can't", "curly apostrophe", "inside non-binding", "a cut possessive"])
def test_a_quotation_stopping_at_the_mark_is_inside_the_word(quote, source, word):
    tier, explanation, _ = _match(quote, source)
    assert tier is MatchTier.EDGE_INSIDE_WORD
    assert tier not in _VERIFIED_TIERS
    assert word in explanation


@pytest.mark.parametrize("quote,source,tier", [
    ("binding on the parties until the court approves them", UNBINDING, MatchTier.EDGE_INSIDE_WORD),
    ("plaintiffs can ... recover damages for emotional distress", CANNOT, MatchTier.EDGE_INSIDE_WORD),
    ("plaintiffs can't recover damages for emotional distress", CANT, MatchTier.EXACT),
    ("non-binding on the parties until the court approves them", NON_BINDING, MatchTier.EXACT),
    ("rejected the plaintiff's claim of reliance on the statement", POSSESSIVE, MatchTier.EXACT),
], ids=["unbinding", "elision over cannot", "whole can't", "whole non-binding", "whole possessive"])
def test_the_controls_keep_their_tiers(quote, source, tier):
    assert _match(quote, source)[0] is tier


@pytest.mark.parametrize("quote,source", [
    ("properly read\u2014applies to every contract made in the state", EM_DASH),
    ("The statute\u2014properly read", EM_DASH),
    ("settled law that a party may not recover twice", WELL_SETTLED),
], ids=["after an em-dash", "before an em-dash", "after a non-negating hyphen"])
def test_an_em_dash_or_other_hyphen_is_still_a_word_edge(quote, source):
    assert _match(quote, source)[0] is MatchTier.EXACT
