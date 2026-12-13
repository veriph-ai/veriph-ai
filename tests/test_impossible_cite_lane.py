"""The impossible-series extraction lane. Offline.

⚠️ THE LANE IS NOT WIRED. These tests exercise a module nothing imports, and that
is deliberate: gate two passing is a precondition for wiring, not the decision.

Per rule 2, the negative controls carry the weight. A lane that flagged everything
would pass every positive test here, so the tests that matter are the ones
asserting real citations, real prose, and real non-case legal citations produce
NOTHING.
"""

from __future__ import annotations

import pytest

from beacon.impossible_cite_lane import LaneVerdict, scan


def _hits(text: str) -> list[str]:
    return [h.citation for h in scan(text)]


class TestItCatchesFabricatedSeries:
    @pytest.mark.parametrize(
        "text,expected",
        [
            ("See Smith v. Jones, 982 N.E.4th 701, 702 (1st Cir. 1981).", "982 N.E.4th 701"),
            ("Accord 475 F.6th 972, 1010 (8th Cir. 1983).", "475 F.6th 972"),
            ("But see 3 S.E.4th 887 (7th Cir. 2020).", "3 S.E.4th 887"),
            ("See 753 S.W.4th 605 (Cal. Ct. App. 1981).", "753 S.W.4th 605"),
            ("See 936 F. Supp. 5th 413 (9th Cir. 2008).", "936 F. Supp. 5th 413"),
        ],
    )
    def test_an_impossible_series_with_a_court_parenthetical(self, text, expected):
        assert expected in _hits(text)

    def test_the_verdict_is_never_anything_but_impossible_series(self):
        """Gate one, asserted rather than assumed. The lane has no third state,
        and in particular no 'does not exist in the corpus' — that question
        belongs to the existence check, which this lane must never feed."""
        for h in scan("See Smith v. Jones, 982 N.E.4th 701 (1st Cir. 1981)."):
            assert h.verdict is LaneVerdict.IMPOSSIBLE_SERIES


class TestCourtImpliedReporters:
    """🔑 The highest-consequence class: a court token is absent from Supreme
    Court cites BY CONVENTION, so requiring one excluded exactly the citations
    most damaging to fabricate."""

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("See Roe v. Wade, 982 U.S.9th 701 (1981).", "982 U.S.9th 701"),
            ("See 135 S. Ct. 3d 831 (2015).", "135 S. Ct. 3d 831"),
        ],
    )
    def test_an_impossible_extension_needs_no_court_token(self, text, expected):
        assert expected in _hits(text)

    @pytest.mark.parametrize(
        "text",
        [
            "Roe v. Wade, 410 U.S. 113 (1973).",
            "See 93 L. Ed. 2d 649 (1986).",
            "See 135 S. Ct. 2347 (2014).",
        ],
    )
    def test_the_REAL_court_implied_reporters_are_untouched(self, text):
        """The enumeration is consulted first, so a real reporter never reaches
        the ordinal-stripping path. Without this, 'L. Ed. 2d' would be read as an
        impossible extension of 'L. Ed.'"""
        assert _hits(text) == []


class TestItStaysSilentOnEverythingElse:
    """⭐ THE ARM THAT DECIDES. Measured on 390 real briefs: 0 false candidates.

    Each case below is a real thing a lawyer wrote that the FIRST version of this
    lane flagged — before positive case-citation identification was added. They
    are regression cases, not hypotheticals.
    """

    @pytest.mark.parametrize(
        "text",
        [
            "As shown at 6 ROA 129, the party objected.",          # record cite
            "See 90 Cal. L. Rev. 1889 (2002).",                    # law review
            "See 84 Oregon Law Review 227 (2005).",                # law review
            "See 62 Bus. Law. 1233 (2007).",                       # journal
            "See 5 Moore's Federal Practice 23 (3d ed. 2020).",    # treatise
            "See 2013 Tr. 39 for the colloquy.",                   # transcript
            "Under 28 U.S.C.A. 1361 the court may act.",           # statute
            "See 75 FR 32 (Jan. 4, 2010).",                        # regulation
            "See 1990 U.S.C.C.A.N. 3336.",                         # legislative
        ],
    )
    def test_non_case_legal_citations_produce_nothing(self, text):
        assert _hits(text) == []

    @pytest.mark.parametrize(
        "text",
        [
            "The party may appeal 30 or 60 days later.",
            "Whether 5 or 10 documents were produced is disputed.",
            "Located at 110 N. College Avenue Suite 700.",
            "Claim 107 Patent depend from Claim 1.",
        ],
    )
    def test_ordinary_prose_produces_nothing(self, text):
        assert _hits(text) == []

    @pytest.mark.parametrize(
        "text",
        [
            "Alice Corp. v. CLS Bank, 134 S. Ct. 2347 (2014).",
            "Bryan v. MacPherson, 630 F.3d 805 (9th Cir. 2010).",
            "See 853 F. Supp. 2d 86, 97 (D.D.C. 2012).",
            "State v. Smith, 310 Or. 205 (1990).",
        ],
    )
    def test_REAL_case_citations_produce_nothing(self, text):
        """The lane exists to find series that cannot exist. A real citation
        reaching it would be a false accusation about genuine authority."""
        assert _hits(text) == []


class TestWhatThisLaneCannotDo:
    """Rule 5 — publish what the control does not cover, as executable statements
    rather than prose, so the limits cannot drift from the behavior."""

    def test_a_bare_year_NON_court_implied_fabrication_is_MISSED(self):
        """🔴 DECLARED GAP. An impossible series that is neither court-implied nor
        carries a court parenthetical is not detected.

        This is the residue of the court-token requirement. It is asserted here so
        the gap is a fact in the suite rather than a sentence in a docstring — if
        someone widens the lane, this test tells them what changed.
        """
        assert _hits("See 982 N.E.4th 701 (1981).") == []

    def test_a_short_form_fabrication_is_MISSED(self):
        """DECLARED GAP. Short cites carry no volume-reporter-page triple."""
        assert _hits("See 982 N.E.4th at 705.") == []

    def test_a_fabrication_WRAPPED_across_a_line_break_is_MISSED(self):
        """🔴 DECLARED GAP, R1. This cost is accepted: a match never
        crosses a line break, because line breaks are where the false BLOCKs on full
        briefs came from. A join rule needs its own pre-registration."""
        assert _hits("See 512\nF.7th 233 (9th Cir. 2019).") == []
        assert _hits("See 512 F.7th\n233 (9th Cir. 2019).") == []
        assert _hits("See 512 F.\n7th 233 (9th Cir. 2019).") == []


# The lane has four restrictions, added after it BLOCKED 125 of 684 dev briefs.
# Each restriction has a NEGATIVE test (the false shape is
# gone) and a POSITIVE one in the inverse direction (the fabrication it sits next to is
# still caught), because a restriction is exactly the change a recall-only spec misses.
_PLANT = "512 F.7th 233 (9th Cir. 2019)"


class TestR1NoMatchCrossesALineBreak:
    def test_a_table_of_authorities_page_number_is_not_a_volume(self):
        toa = ("Doe v. Roe, 41 F.3d 7 (5th Cir. 1994) .......... 12\n"
               "Poe v. Moe 45 (5th Cir. 1994) .......... 14\n")
        assert _hits(toa) == []

    def test_a_fabrication_INSIDE_a_table_of_authorities_line_is_still_caught(self):
        toa = (f"Doe v. Roe, {_PLANT} .......... 12\n"
               "Poe v. Moe, 41 F.3d 7 (5th Cir. 1994) .......... 14\n")
        assert _hits(toa) == ["512 F.7th 233"]

    def test_tabs_and_no_break_spaces_still_separate(self):
        assert _hits("See 512\tF.7th 233 (9th Cir. 2019).") == ["512 F.7th 233"]


    def test_a_dropped_match_is_never_re_matched(self):
        """R1 is a FILTER: the cross-line match "4 Xyz\n512" is dropped and its
        text stays consumed, exactly as the scanner without R1 consumed it. The first
        version of R1 put it in the pattern, and the scan then found "512 F.7th 233"
        afresh: a hit the scanner without R1 never had. The miss here is a cost the
        scanner without R1 already had, not one R1 adds."""
        assert _hits("4 Xyz\n512 F.7th 233 (9th Cir. 2019)") == []

    def test_every_line_break_character_drops_the_match(self):
        for br in ["\n", "\r", "\f", "\v", "\u2028", "\u2029"]:
            assert _hits(f"See 512 F.7th{br}233 (9th Cir. 2019).") == [], repr(br)

class TestR2ASeriesTokenIsNeverABareNumber:
    def test_a_real_series_with_a_pin_and_note_is_not_a_series(self):
        assert _hits("Smith, 123 F.3d 456 n. 7 (5th Cir. 1997).") == []

    @pytest.mark.parametrize("text", [
        f"Doe, 512 F.7th 233 n. 4 (9th Cir. 2019).",
        f"Doe, 512 F.7th 233, 235 n.4 (9th Cir. 2019).",
    ])
    def test_a_fabrication_with_a_pin_and_note_is_still_caught(self, text):
        assert _hits(text) == ["512 F.7th 233"]


class TestR3VIsNeverASeriesToken:
    @pytest.mark.parametrize("sep", ["v.", "v", "vs.", "VS.", "V."])
    def test_a_case_name_is_not_a_series(self, sep):
        assert _hits(f"at 12 Doe {sep} Roe 45 (5th Cir. 1994)") == []

    def test_a_series_token_that_merely_starts_with_v_is_kept(self):
        """"Va." is a real reporter abbreviation; R3 must match the whole token only."""
        assert _hits("See 512 Va.9th 233 (Va. Ct. App. 2019).") == ["512 Va.9th 233"]


class TestR4OrdinalVariantSpelling:
    @pytest.mark.parametrize("text", [
        "41 F.3rd 7 (5th Cir. 1994)", "41 F. Supp. 2nd 7 (D. Mass. 1999)", "41 N.E.2ND 7 (Ill. App. Ct. 1999)",
    ])
    def test_a_variant_spelling_of_a_real_series_is_not_impossible(self, text):
        assert _hits(text) == []

    def test_a_fabricated_series_in_variant_spelling_is_still_caught(self):
        assert _hits("512 F.7nd 233 (9th Cir. 2019)") == ["512 F.7nd 233"]

    def test_only_nd_and_rd_are_rewritten(self):
        """"7th" must NOT become "7d": that would test the wrong series."""
        assert _hits(_PLANT) == ["512 F.7th 233"]

    @pytest.mark.parametrize("series", ["F.3th", "N.E.2st", "So. 2th"])
    def test_a_fabricated_th_or_st_ordinal_is_not_rewritten_to_a_real_series(self, series):
        """Over-rewriting would turn "F.3th" into "F.3d" and CLEAR a fabrication. Only the
        Non-standard variants "2nd"/"3rd" are rewritten."""
        assert _hits(f"512 {series} 233 (9th Cir. 2019)") == [f"512 {series} 233"]


class TestAG11aACapitalizedProseWordIsNotASeries:
    """AG 1.1a (outside audit 2026-12-12, reproduced end to end): a
    prose sentence before a real citation was BLOCKED as an impossible series.

    "2020 Plaintiff filed 2" passed `_is_reporterish` only because its first letter is
    a capital, against the function's own comment ("Smith" is not a series). The next
    sentence's "(2d Cir. 1997)" then sat inside the 60-character window.
    """

    def test_the_screeners_input_produces_nothing(self):
        assert _hits(
            "In 2020 Plaintiff filed 2 motions. Smith v. Jones, 123 F.3d 456 (2d Cir. 1997)."
        ) == []

    def test_the_real_citation_after_it_is_still_silent(self):
        assert _hits("The rule is settled. Smith v. Jones, 123 F.3d 456 (2d Cir. 1997).") == []

    def test_a_fabricated_series_after_the_same_sentence_is_still_caught(self):
        assert _hits(
            "In 2020 Plaintiff filed 2 motions. Smith v. Jones, 123 F.9th 456 (2d Cir. 1997)."
        ) == ["123 F.9th 456"]

    def test_COST_a_one_word_series_with_no_period_or_inner_capital_is_MISSED(self):
        """The cost of the fix, pinned so it cannot drift silently: a fabricated series
        written as one capitalized word with no period ("Fake") no longer reaches the
        enumeration. Every recorded reporter abbreviation carries a period or an inner
        capital; incidence of the missed form in real briefs is not measured."""
        assert _hits("Smith v. Jones, 123 Fake 456 (2d Cir. 1997).") == []


class TestAG11cAnAnnotatedCodeCiteIsNotACaseCite:
    """AG 1.1c (outside audit 2026-12-12, reproduced end to end):
    "See 28 U.S.C.A. 1361 (AMENDED 2020)." was BLOCKED on series 'U.S.C.A.'.

    Two causes, each fixed and each tested alone: the annotated codes were missing
    from `_NOT_A_REPORTER` (the 08-31 measurement had recorded "28 U.S.C.A. 1361" as a
    false candidate), and the court token "D" matched the last letter of "AMENDED"
    because the token had no leading word boundary.
    """

    def test_the_screeners_input_produces_nothing(self):
        assert _hits("See 28 U.S.C.A. 1361 (AMENDED 2020).") == []

    @pytest.mark.parametrize("code", ["U.S.C.A.", "USCA", "U.S.C.S.", "USCS"])
    def test_an_annotated_code_is_never_a_series(self, code):
        assert _hits(f"See 28 {code} 1361 (D. Mass. 2020).") == []

    @pytest.mark.parametrize("paren", ["(AMENDED 2020)", "(REVISED 2019)", "(HUD 2019)", "(DOD 2018)"])
    def test_a_word_ending_in_D_is_not_a_court(self, paren):
        assert _hits(f"See 123 F.9th 456 {paren}.") == []

    @pytest.mark.parametrize("paren", [
        "(D. Mass. 2020)", "(D.D.C. 2010)", "(N.D. Cal. 2019)", "(S.D.N.Y. 2020)",
        "(Bankr. D. Del. 2015)", "(N.D.Ill. 2011)", "(2d Cir. 1997)",
    ])
    def test_a_real_court_parenthetical_still_identifies_a_fabrication(self, paren):
        assert _hits(f"See 123 F.9th 456 {paren}.") == ["123 F.9th 456"]


class TestAG11cFollowUpAGluedOrdinalStillNamesACourt:
    """Found in review, 2026-12-12: after AG 1.1c a leading word boundary on EVERY court
    token meant "(5thCir. 2020)" no longer named a court, so a fabrication before it
    was missed. Only the D-type tokens need the boundary (the D of AMENDED)."""

    def test_a_fabrication_before_a_glued_ordinal_circuit_is_caught(self):
        assert _hits("See 123 F.9th 456 (5thCir. 2020).") == ["123 F.9th 456"]

    @pytest.mark.parametrize("paren", ["(AMENDED 2020)", "(HUD 2019)"])
    def test_a_word_ending_in_D_is_still_not_a_court(self, paren):
        assert _hits(f"See 123 F.9th 456 {paren}.") == []

    @pytest.mark.parametrize("paren", ["(N.D.Ill. 2011)", "(D. Mass. 2020)", "(5th Cir. 2020)"])
    def test_the_real_courts_still_identify_a_fabrication(self, paren):
        assert _hits(f"See 123 F.9th 456 {paren}.") == ["123 F.9th 456"]
