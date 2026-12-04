"""T′: a source word split across a line or page break is joined only where the quotation
places it, aligned on both sides.

A blind join (T) changed verdicts on pairs with no edit and rewrote "found in\\nformal and
informal policy" into "informal". The cases below are the pre-registered fire cases, each
not-joined case named by the condition that refuses it.
"""

import pytest

from beacon.checks.quote_integrity import MatchTier, match_quote
from beacon.textutil import rejoin_line_breaks

CASES = [  # (name, source, quote, want source after T′)
    ("left edge, right context only", "or\n ganization of the state", "organization of the state",
     "organization of the state"),
    ("both sides", "was shown by evi\ndence that it", "shown by evidence that it", "was shown by evidence that it"),
    ("neighboring split", "the dis\ntrict court\ns imposition of a stay", "the district courts imposition of a stay",
     "the district courts imposition of a stay"),
    ("9838 shape: left context refuses", "may be found in\nformal and informal policy", "formal and informal policy",
     "may be found in\nformal and informal policy"),
    ("left context differs", "under the in\nformal rule of law", "an informal rule of law", "under the in\nformal rule of law"),
    ("right context differs", "the in\nformal rule of law", "the informal rule of war", "the in\nformal rule of law"),
    ("K_MIN: 3-token fragment", "or\nganization of the", "organization of the", "or\nganization of the"),
    ("K_MIN: no context", "evi\ndence", "evidence", "evi\ndence"),
    ("T(i): joined word not in the quotation", "evi\ndence of fraud in the record", "evident fraud in the record",
     "evi\ndence of fraud in the record"),
    ("T(i): or/the", "or\nthe", "or the", "or\nthe"),
    ("T(ii): the halves are quoted as words", "went in\nto the house", "went in to the house and into the room",
     "went in\nto the house"),
    ("not a site: capital right half", "Smith\nJones", "smithjones", "Smith\nJones"),
]


@pytest.mark.parametrize("name,source,quote,want", CASES, ids=[c[0] for c in CASES])
def test_fire_cases(name, source, quote, want):
    assert rejoin_line_breaks(quote, source) == want


def test_page_break_split_verifies():
    # The shape C′'s star-page strip leaves behind: a word split over a page break.
    source = "As the Fourth Circuit recognized, SSNs are uniquely sen\n\n \n\nsitive and vulnerable to abuse, such that"
    quote = "are uniquely sensitive and vulnerable to abuse,"
    assert match_quote(quote, source)[0] in (MatchTier.EXACT, MatchTier.NORMALISED)


def test_hyphen_rule_sites_are_left_to_it():
    # "-\n" with only spaces/tabs around it is the existing hyphen rule's; T′ does not touch it.
    assert rejoin_line_breaks("inherently unfair to the party", "inher-\nently unfair to the party") == \
        "inher-\nently unfair to the party"


def test_missed_hyphen_with_blank_line_joins():
    source = "the most probative evidence of non-\n\nobviousness in the record"
    assert rejoin_line_breaks("probative evidence of nonobviousness in the record", source) == \
        "the most probative evidence of nonobviousness in the record"


def test_9838_still_verifies_unjoined():
    # T′ refuses "in\nformal" on left context, and the quotation verifies against the
    # source as printed, as it did before T′.
    source = "That policy may be found in\nformal and informal policy statements of the agency."
    assert rejoin_line_breaks("formal and informal policy", source) == source
    assert match_quote("formal and informal policy", source)[0] in (MatchTier.EXACT, MatchTier.NORMALISED)


def test_empty_source():
    assert rejoin_line_breaks("anything", "") == ""
