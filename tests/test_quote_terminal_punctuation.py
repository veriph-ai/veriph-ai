"""The mark closing a quotation is typesetting where the source's words also end there.

Two correctly attributed quotations, present verbatim in the cited opinion, were
flagged. Both carry a line break, and the line break is not the cause, since
`normalise_for_comparison` collapses it. The cause is the mark American style sets inside
the closing quotation mark. The finding was pre-registered.
"""
from __future__ import annotations

import pytest

from beacon.checks.quote_integrity import MatchTier, match_quote

#: The two opinions at the point quoted, verbatim from the local store.
HARRIS = ("improper procedures in making the determination,\n\nor makes findings of "
          "fact that are clearly erroneous.” Cordoba v. DIRECTV, LLC")
COLTEC = ("5)'s threshold requirement, then the Rule's\nrequirement of \"prospective "
          "application\" would be\nmeaningless.")


@pytest.mark.parametrize(("quote", "source"), [
    ("makes\nfindings of fact that are clearly erroneous,", HARRIS),
    ("prospective\napplication.", COLTEC),
], ids=["comma-inside-closing-quote", "period-inside-closing-quote"])
def test_the_two_rows_are_found(quote, source):
    assert match_quote(quote, source)[0] is MatchTier.NORMALISED


@pytest.mark.parametrize(("quote", "source"), [
    # the source sentence runs on: a period on a truncated sentence is NOT set aside
    ("the rule applies to every claim.", "the rule applies to every claim filed after 1990"),
    ("the rule applies to every claim,", "the rule applies to every claim filed after 1990"),
    # a question mark changes what is asserted
    ("was the finding clearly erroneous?", "the finding was not clearly erroneous."),
    ("is the rule settled?", "whether the rule is settled. is the rule settled"),
    # a changed word is still a changed word
    ("findings of fact that are clearly wrong,", HARRIS),
    # a hyphen may join a compound
    ("the court,", "the court-appointed receiver"),
    # a possessive runs on: typographic apostrophes normalize to a quotation mark
    ("the judgment of the court,", "reversed the judgment of the court\u2019s panel below"),
], ids=["period_on_truncation", "comma_on_truncation", "question_mark",
        "question_mark_bare", "changed_word", "hyphen_compound", "possessive"])
def test_what_is_not_set_aside(quote, source):
    assert match_quote(quote, source)[0] is not MatchTier.NORMALISED
