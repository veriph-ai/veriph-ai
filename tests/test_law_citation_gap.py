"""Statutory and regulatory citations are uncheckable, and must say so.

Beacon's ground truth is CourtListener — case law. Measured 2026-08-06 against
the loaded corpus: **zero `U.S.C.` and zero `C.F.R.` entries in the citation
index.** A statutory citation is therefore not merely unfound, it is outside the
corpus by construction.

Before this, such a citation fell through to "does not parse as a reporter
citation", which is true and useless: it reads as a malformed case cite rather
than as a whole class of authority going unchecked. The failure mode it invites
is the one the Princeton benchmark measured — treating absence from CourtListener
as evidence about the citation, at false-flag rates of 24–66%.

These tests pin two things: a code citation is never reported as fabricated, and
the reason says the check did not run.
"""

from __future__ import annotations

import pytest

from beacon.extract import law_citation_kind
from beacon.groundtruth.courtlistener import CourtListenerSource


class TestLawCitationDetection:
    @pytest.mark.parametrize(
        "citation,expected",
        [
            ("42 U.S.C. § 1983", "federal statute (U.S.C.)"),
            ("29 C.F.R. § 1910.1200", "federal regulation (C.F.R.)"),
            ("Fed. R. Civ. P. 26(b)(5)(A)", "court rule"),
            ("124 Stat. 1376", "session law (Stat.)"),
            ("Cal. Civ. Code § 1542", "code or rule"),
        ],
    )
    def test_code_citations_are_named(self, citation, expected):
        assert law_citation_kind(citation) == expected

    @pytest.mark.parametrize(
        "citation",
        ["347 U.S. 483", "992 F.3d 1104", "Id. at 12", "853 F. Supp. 2d 86"],
    )
    def test_case_citations_are_not_law_citations(self, citation):
        """A reporter citation must not be diverted into the statutory path."""
        assert law_citation_kind(citation) is None


class TestResolverReportsTheGap:
    """The determination must be UNVERIFIED, never FLAGGED."""

    @pytest.fixture
    def source(self):
        return CourtListenerSource(local_authoritative=True)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "citation", ["42 U.S.C. § 1983", "29 C.F.R. § 1910.1200"]
    )
    async def test_statutory_citation_is_a_coverage_gap(self, source, citation):
        resolution = await source.resolve(citation)

        assert resolution.found is False
        # coverage_gap routes to UNVERIFIED downstream. not_applicable would say
        # "no check applies", which is wrong — a check *would* apply if the
        # corpus held statutes. The distinction is the whole point.
        assert resolution.coverage_gap is True
        assert resolution.not_applicable is False

    @pytest.mark.asyncio
    async def test_reason_states_the_check_did_not_run(self, source):
        resolution = await source.resolve("29 C.F.R. § 1910.1200")
        reason = resolution.unavailable_reason or ""

        assert "NOT CHECKED" in reason
        assert "case law only" in reason
        # It must attribute the absence to the corpus, not to the citation.
        assert "property of the corpus" in reason

    @pytest.mark.asyncio
    async def test_malformed_reporter_cite_is_not_routed_to_the_statute_path(self, source):
        """The statutory path must not swallow genuinely unparseable input.

        🔴 ASSERTION CHANGED 2026-08-31, deliberately. This asserted
        `not_applicable is True`, which was incidental to the property it names:
        the guard is against misrouting into the STATUTE branch, not against any
        particular non-statute outcome.

        `F.9d` is now recognized as a reporter series that does not appear in
        reporters_db, so it reports as unresolvable rather than as
        "no existence check applies". A citation to a series that does not exist
        must not be filed whether it is a fabrication or a typo, and the practical
        instruction is identical either way — which is why it shares the existing
        fabrication path rather than getting a softer one.

        The original property is asserted directly below, so the guard the test
        was written for is stronger than before rather than weakened.
        """
        resolution = await source.resolve("999 F.9d 999")

        # The property this test exists for: NOT treated as a statute.
        assert resolution.coverage_gap is False
        assert "case law only" not in (resolution.unavailable_reason or "")
        # And the new behavior, stated rather than implied.
        assert resolution.found is False
        assert resolution.not_applicable is False
        assert "reporters_db" in (resolution.unavailable_reason or "")

    @pytest.mark.asyncio
    async def test_a_REAL_but_unparsed_reporter_still_abstains(self, source):
        """🔑 The other direction, and the reason the check is not simply inverted.

        "55 Ind. App. 455" is real antique authority. If the impossible-series
        check ever reports it as non-existent, it has stopped distinguishing
        "a reporter we do not know" from "a reporter that is not in the
        enumeration" — and it will accuse briefs citing old state authority.
        """
        resolution = await source.resolve("55 Ind. App. 455")
        assert "reporters_db" not in (resolution.unavailable_reason or ""), (
            "a REAL reporter was reported as absent from the enumeration"
        )
