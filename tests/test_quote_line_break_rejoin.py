"""T′: a source word split across a line or page break is joined only where the quotation
places it, aligned on both sides.

A blind join (T) changed verdicts on pairs with no edit and rewrote "found in\\nformal and
informal policy" into "informal". The cases below are the pre-registered fire cases, each
not-joined case named by the condition that refuses it.
"""

import pytest

from beacon.checks.quote_integrity import _ABSENCE_TIERS, _VERIFIED_TIERS, MatchTier, match_quote
from beacon.textutil import rejoin_line_breaks, rejoin_line_breaks_sites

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


def test_page_break_split_is_unverified_naming_the_join():
    # The shape C′'s star-page strip leaves behind: a word split over a page break. It
    # used to verify; a join cannot tell "sen" / "sitive" from "now" / "here", so it is
    # UNVERIFIED now, naming the words, and never an accusation.
    source = "As the Fourth Circuit recognized, SSNs are uniquely sen\n\n \n\nsitive and vulnerable to abuse, such that"
    quote = "are uniquely sensitive and vulnerable to abuse,"
    tier, why = match_quote(quote, source)
    assert tier is MatchTier.JOINED_ACROSS_LINE_BREAK, (tier, why)
    assert "“sen” and “sitive” as “sensitive”" in why


_NOWHERE_SOURCE = "The governing rule applies now\nhere in this district to all pending claims."


def test_a_join_that_reverses_the_source_is_not_verified():
    # Outside audit, reproduced: the join read "now" / "here" as "nowhere", and the
    # quotation saying the opposite of the source was EXACT, "found verbatim".
    quote = "The governing rule applies nowhere in this district to all pending claims."
    assert rejoin_line_breaks_sites(quote, _NOWHERE_SOURCE)[1] == [("now", "here")]
    tier, why = match_quote(quote, _NOWHERE_SOURCE)
    assert tier is MatchTier.JOINED_ACROSS_LINE_BREAK, (tier, why)
    assert "“now” and “here” as “nowhere”" in why
    assert tier not in _VERIFIED_TIERS and tier not in _ABSENCE_TIERS


def test_the_controls_beside_the_join_keep_their_tiers():
    true = "The governing rule applies now here in this district to all pending claims."
    changed = "The governing rule applies never in this district to all pending claims."
    assert match_quote(true, _NOWHERE_SOURCE)[0] is MatchTier.NORMALISED
    assert match_quote(changed, _NOWHERE_SOURCE)[0] is MatchTier.NEAR_MISS


def test_a_join_the_match_does_not_need_leaves_it_verified():
    # The source also says "nowhere" unsplit, so the quotation matches without the join.
    source = "It applies nowhere in this district. " + _NOWHERE_SOURCE
    quote = "applies nowhere in this district"
    assert rejoin_line_breaks_sites(quote, source)[1] == [("now", "here")]
    assert match_quote(quote, source)[0] is MatchTier.EXACT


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


def test_the_finding_is_unverified_naming_the_join():
    # Against full text that COULD carry an absence claim, so nothing else withholds.
    from test_bracketed_alteration import _run

    from beacon.groundtruth.courtlistener import Resolution
    from beacon.schema import Authority, Determination

    auth = Authority(citation="630 F.3d 952", case_name="Destfino v. Reiswig", retrieved_from="test")
    r = Resolution(found=True, full_text=_NOWHERE_SOURCE + " " + "The court considered the record. " * 60,
                   opinion_type="010combined", authority=auth)
    assert not r.absence_claim_support, "the fixture must permit absence claims"
    [f] = _run(r, "The governing rule applies nowhere in this district to all pending claims.")
    assert f.determination is Determination.UNVERIFIED
    assert f.severity is None
    assert f.summary == ("Quotation from 630 F.3d 952 not verified "
                         "(it matches only with two words joined across a line break)")
    assert "“now” and “here” as “nowhere”" in f.basis
    assert "NOT a finding that the quotation is inaccurate" in f.basis
