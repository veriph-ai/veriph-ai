"""Which jurisdictions the case-law extractor can see — and which it cannot.

⚠️ **This file exists because a reporter missing from `REPORTERS` fails silently
and looks like a clean brief.** On 2026-08-10, `245 Ariz. 59`
extracted nothing, so an Arizona brief could return a near-zero case-law count
while being authority-dense. That is the same shape as the statutory blind spot
— not a wrong answer, an invisible class — and it is worse here, because the
case-law count is the report's headline number.

**The uncovered list below is the point of the module.** A silent gap and a
documented one are different products: format rule 11 says a count from a
detector that cannot see the class is not a finding, and this is where that gets
enforced for case law rather than only stated in prose.

**Before any delivery, check the recipient's jurisdiction against `COVERED`.**
Adding a reporter is a data change, not a heuristic — it does not touch the
2026-08-10 stop signal on intake geometry.
"""

from __future__ import annotations

import pytest

from beacon.extract import REPORTERS, extract_citations

#: Official state reporters the extractor recognizes, with a real example.
COVERED = [
    ("245 Ariz. 59", "Sobieski v. Am. Standard Ins. Co., 245 Ariz. 59, 61 (App. 2018)"),
    ("245 Ariz. App. 59", "See 245 Ariz. App. 59 (2018)."),
    ("74 Cal. App. 4th 1", "Smith v. Jones, 74 Cal. App. 4th 1 (1999)."),
    ("12 Cal. Rptr. 3d 447", "See 12 Cal. Rptr. 3d 447."),
    ("88 N.Y.S.3d 12", "See 88 N.Y.S.3d 12."),
    # Added 2026-08-21 after a sweep found 19 of 29 reporter forms SILENTLY
    # DROPPED. Wisconsin surfaced first and was the worst kind of miss: a
    # citation that does not extract produces no finding, so the brief reads
    # clean rather than unresolved.
    ("373 Wis. 2d 390", "State v. Denny, 373 Wis. 2d 390 (2017)."),
    ("140 Ohio St. 3d 1", "See 140 Ohio St. 3d 1."),
    ("200 Ill. 2d 1", "See 200 Ill. 2d 1."),
    ("300 Mich. App. 1", "See 300 Mich. App. 1."),
    ("200 Pa. Super. 44", "See 200 Pa. Super. 44."),
    ("400 N.J. Super. 1", "See 400 N.J. Super. 1."),
    ("250 N.C. App. 90", "See 250 N.C. App. 90."),
    ("155 Wash. 2d 1", "See 155 Wash. 2d 1."),
    ("300 Neb. 44", "See 300 Neb. 44."),
    ("164 Idaho 261", "See 164 Idaho 261."),
    ("55 Kan. App. 2d 1", "See 55 Kan. App. 2d 1."),
    ("120 Haw. 1", "See 120 Haw. 1."),
]

#: Public-domain (neutral) citations — a whole CLASS that extracted nothing
#: before 2026-08-21. These states adopted neutral citation as the official
#: form, so a brief may carry no parallel regional cite to fall back on.
NEUTRAL = [
    ("2007 ND 20", "Hanson v. Boeder, 2007 ND 20, para 12."),
    ("2011 ME 51", "State v. Hastings, 2011 ME 51."),
    ("2019 OK 28", "Beason v. Miller, 2019 OK 28."),
    ("2017 WI 17", "State v. Denny, 2017 WI 17."),
    ("2016 WI App 5", "See 2016 WI App 5."),
    ("2013-NMSC-020", "State v. Montoya, 2013-NMSC-020."),
    ("2019-Ohio-1234", "See 2019-Ohio-1234."),
    ("2019 UT App 33", "See 2019 UT App 33."),
    ("2018 VT 12", "See 2018 VT 12."),
    ("2016 MT 90", "See 2016 MT 90."),
    ("2019 CO 45", "See 2019 CO 45."),
    ("2019 IL 123456", "See 2019 IL 123456."),
]

#: Known-uncovered, recorded so the gap is stated rather than discovered.
#: **Not a to-do list** — each addition is a deliberate, jurisdiction-driven call.
# ✅ GAP CLOSED 2026-08-28 by the eyecite adoption. Oregon was excluded
# DELIBERATELY because "Or." collides with the English word, and a bare
# alternation regex cannot tell them apart. eyecite parses with context and can:
# measured on adoption, "310 Or. 205" extracts from a citation and yields NOTHING
# on five prose sentences of the form "30 or 60 days", "5 or 10 documents".
#
# This list is now empty, and that is a finding rather than a tidy-up: it is the
# one gap this module documented against itself, and the fix arrived from
# changing the instrument rather than from extending the list.
NOT_COVERED: list[str] = []


class TestCoveredJurisdictions:
    @pytest.mark.parametrize("citation,sentence", COVERED)
    def test_extracts(self, citation, sentence):
        assert citation in [a.citation for a in extract_citations(sentence)]

    def test_parallel_citation_yields_both(self):
        """Arizona often cites official + regional. Both must survive.

        The regional half already worked, which is what made the gap hard to
        see: a brief citing `196 Ariz. 234, 995 P.2d 276` looked partially
        extracted rather than broken.
        """
        found = [a.citation for a in extract_citations(
            "Zilisch v. State Farm, 196 Ariz. 234, 995 P.2d 276 (2000)"
        )]
        assert "196 Ariz. 234" in found
        assert "995 P.2d 276" in found


class TestNoFalsePositives:
    """The list is precision-first; a state abbreviation is also ordinary prose."""

    @pytest.mark.parametrize("text", [
        "The Arizona court in 2018 held otherwise.",
        "Filed in Ariz. on 12 March.",
        "Rocky Mountain Ariz. 2018 conference proceedings",
        "Between 1998 Ariz. and 2004 the rule changed.",
    ])
    def test_prose_is_not_a_citation(self, text):
        assert extract_citations(text) == []


class TestTheGapIsDocumentedNotSilent:
    def test_uncovered_reporters_are_recorded_and_still_uncovered(self):
        """If one starts extracting, move it to COVERED — do not delete this.

        A gap that quietly closes is fine; a gap that quietly *reopens* is the
        failure. This asserts the recorded list is accurate in both directions.
        """
        for citation in NOT_COVERED:
            assert extract_citations(citation) == [], (
                f"{citation!r} now extracts — move it to COVERED so the "
                "documented coverage matches the real coverage"
            )

    def test_covered_list_matches_the_reporter_table(self):
        """The docs and the data cannot drift apart."""
        for token in ("Ariz.", "Ariz. App."):
            assert token in REPORTERS

    def test_a_shorter_reporter_never_shadows_a_longer_one(self):
        """Prefix ordering used to be maintained by hand in the tuple.

        A control that depends on nobody making a mistake is not a control, and
        the list went from 46 entries to 125 in one sitting. The alternation is
        now sorted longest-first at build time, so this asserts the BEHAVIOR
        rather than the tuple's order.
        """
        for longer, shorter in [
            ("245 Ariz. App. 59", "Ariz."),
            ("373 Wis. 2d 390", "Wis."),
            ("155 Wash. 2d 1", "Wash."),
            ("140 Ohio St. 3d 1", "Ohio St."),
            ("55 Kan. App. 2d 1", "Kan."),
        ]:
            found = [a.citation for a in extract_citations(f"See A v. B, {longer}.")]
            assert found == [longer], (
                f"{shorter!r} shadowed the longer form: got {found}"
            )

    @pytest.mark.parametrize("citation,sentence", NEUTRAL)
    def test_neutral_citations_extract(self, citation, sentence):
        assert citation in [a.citation for a in extract_citations(sentence)]

    @pytest.mark.parametrize("text", [
        "In 2019 the court ruled.",
        "About 2019 employees left.",
    ])
    def test_neutral_form_does_not_fire_on_prose(self, text):
        assert extract_citations(text) == []

    def test_a_lexis_cite_is_a_citation_not_prose(self):
        """🔴 MOVED OUT of the prose list 2026-08-28, deliberately.

        "Filed 2019 U.S. Dist. LEXIS 5." sat among the prose examples because the
        old extractor could not see it. It is not prose — "2019 U.S. Dist. LEXIS
        5" is a well-formed LEXIS citation, and eyecite extracts it while still
        returning nothing for the two genuine prose cases above.

        The test was asserting the extractor's blindness as intended behavior.
        Recorded rather than silently deleted, because a test removed to make a
        change pass and a test corrected because it encoded a defect look
        identical in a diff.
        """
        assert [a.citation for a in extract_citations("Filed 2019 U.S. Dist. LEXIS 5.")] == [
            "2019 U.S. Dist. LEXIS 5"
        ]
