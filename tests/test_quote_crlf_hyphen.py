"""A word hyphenated at a line end is set aside whether the line ends in LF or CRLF.

1.1 confirmed "inher-" CR LF "ently" as "inherently". In 1.2 the hyphen rule allowed only
spaces and tabs before the newline, so the CR left the site to the line-break join, and a
correctly copied quotation read unverified (joined_across_line_break). The LF cases are
pinned beside the CRLF ones, and the join that reversed the source ("now" / "here" read as
"nowhere") must stay unverified with CRLF line ends too.
"""

import pytest

from beacon.checks.quote_integrity import MatchTier, match_quote
from beacon.textutil import normalise_for_comparison, rejoin_line_breaks_sites

QUOTE = "the rule is inherently limited to pending claims"


@pytest.mark.parametrize(
    "eol",
    ["\n", "\r\n", " \r\n", "\t\r\n ", "\r\n\t"],
    ids=["LF", "CRLF", "space CRLF", "tab CRLF space", "CRLF tab"],
)
def test_a_hyphen_at_a_line_end_is_set_aside(eol):
    source = f"Here the rule is inher-{eol}ently limited to pending claims in this court."
    assert normalise_for_comparison(f"inher-{eol}ently") == "inherently"
    assert rejoin_line_breaks_sites(QUOTE, source)[1] == []
    tier, why = match_quote(QUOTE, source)
    assert tier is MatchTier.NORMALISED, (tier, why)


@pytest.mark.parametrize("eol", ["\n", "\r\n"], ids=["LF", "CRLF"])
def test_the_now_here_join_stays_unverified(eol):
    source = f"The governing rule applies now{eol}here in this district to all pending claims."
    quote = "The governing rule applies nowhere in this district to all pending claims."
    tier, why = match_quote(quote, source)
    assert tier is MatchTier.JOINED_ACROSS_LINE_BREAK, (tier, why)
    assert "“now” and “here” as “nowhere”" in why


@pytest.mark.parametrize("eol", ["\n\n", "\r\n\r\n"], ids=["LF blank line", "CRLF blank line"])
def test_a_hyphen_before_a_blank_line_is_still_a_join(eol):
    # A page break, not a line end: still the line-break join, unverified, naming the words.
    source = f"Here the rule is inher-{eol}ently limited to pending claims in this court."
    tier, why = match_quote(QUOTE, source)
    assert tier is MatchTier.JOINED_ACROSS_LINE_BREAK, (tier, why)


def test_a_bare_cr_is_not_a_hyphen_line_end():
    # The rule needs a newline; a lone CR (old Mac line ends) is not widened into it.
    assert normalise_for_comparison("inher-\rently") == "inher- ently"


def test_a_spaced_dash_at_a_crlf_line_end_is_not_joined():
    # The rule needs a word character right before the hyphen, as for LF.
    assert normalise_for_comparison("the rule -\r\nthe court") == "the rule - the court"
