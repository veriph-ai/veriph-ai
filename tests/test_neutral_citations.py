"""Public-domain citations — a whole class the product could not see.

Found 2026-08-21: the claim that "the fix covers LA, ND, ME, OK, WI, NM"
was challenged when only Louisiana had been exercised. Five fresh items scored 0/5.
Two separate links were broken, and fixing only the first left them ABSTAINing:

  1. extract_citations had no pattern for them   -> invisible
  2. normalize_citation returned None for them   -> "does not parse as a reporter
     citation, so no existence check applies" — the statutory disclaimer, applied
     to a class that is checkable and already sitting in the corpus.
"""

import pytest

from beacon.extract import extract_citations, normalize_citation

NEUTRAL = [
    "2007 ND 20", "2011 ME 51", "2019 OK 28", "2017 WI 17", "2016 WI App 5",
    "2013-NMSC-020", "2019-Ohio-1234", "2019 UT App 33", "2018 VT 12",
    "2016 MT 90", "2019 CO 45", "2019 IL 123456", "2018 Ark. 200",
]


@pytest.mark.parametrize("cite", NEUTRAL)
def test_neutral_citation_extracts(cite):
    assert cite in [a.citation for a in extract_citations(f"See A v. B, {cite}.")]


@pytest.mark.parametrize("cite", NEUTRAL)
def test_neutral_citation_normalises_to_itself(cite):
    """A neutral cite has no pincite to strip — paragraph pincites sit outside
    the span. Returning None here is what made the gate abstain."""
    assert normalize_citation(cite) == (cite, False)


def test_paragraph_pincite_does_not_break_normalisation():
    assert normalize_citation("2007 ND 20, ¶ 12") == ("2007 ND 20", False)


@pytest.mark.parametrize("text", [
    "In 2019 the court ruled.",
    "About 2019 employees left the firm.",
    "The court met or 2018 held otherwise.",
])
def test_prose_is_not_a_neutral_citation(text):
    """The other direction. A pattern this loose could match ordinary years.

    🔴 "Filed 2019 U.S. Dist. LEXIS 5." was REMOVED from this list 2026-08-28.
    It is not prose: "2019 U.S. Dist. LEXIS 5" is a well-formed LEXIS citation
    that the pre-eyecite extractor could not see, so its absence was recorded
    here as correct behavior. The remaining three are genuine prose and still
    yield nothing. See tests/test_state_reporters.py for the positive assertion
    that the LEXIS form now extracts — a case moved out of a negative list
    belongs in a positive one, or the coverage silently shrinks.
    """
    assert extract_citations(text) == []


def test_reporter_and_short_forms_are_unaffected():
    assert normalize_citation("853 F. Supp. 2d 86, 97 (D.D.C. 2012)") == ("853 F. Supp. 2d 86", False)
    assert normalize_citation("492 F.3d at 466") == (None, True)
    assert normalize_citation("2024 WL 1514294") == ("2024 WL 1514294", False)
