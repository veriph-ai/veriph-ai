"""Westlaw citations must be seen, and a miss must not read as fabrication.

Found 2026-08-10 running the gate over a real filed brief (*Gamez v. County of
Fresno*, ECF 12). The court enumerated three non-existent cases; **all three were
cited as `YYYY WL NNNNNNN` and all three were invisible** — not flagged, not
abstained, never extracted. `CITATION_RE` matches a fixed reporter list, and WL is
a database identifier rather than a reporter.

This is the format that most needs seeing: unpublished decisions have no reporter
volume to check against, which makes them the easiest thing to fabricate.

TWO FIXES WERE NEEDED, AND THE FIRST ALONE DID NOTHING.
`normalize_citation` normalizes a citation already in hand; `extract_citations`
is what finds them in text. After fixing only the former, the three cites were
still invisible. Both are pinned below.

THE VERDICT MATTERS AS MUCH AS THE DETECTION.
The corpus holds ~1.27M WL entries against a far larger universe of unpublished
decisions, so a miss is weak evidence. Unpublished decisions are simultaneously
where fabrication is most likely and where the index is least complete —
conflating those is the Princeton false-accusation error, measured at 24–66%.
An unresolved WL cite therefore resolves to UNVERIFIED, never FLAGGED.
"""

from __future__ import annotations

import pytest

from beacon.extract import extract_citations, is_wl_citation, normalize_citation
from beacon.groundtruth.courtlistener import CourtListenerSource

#: The three fabricated cases, exactly as the brief cites them.
GAMEZ_FABRICATED = ["2023 WL 2760322", "2021 WL 5033507", "2016 WL 3648961"]


class TestExtraction:
    @pytest.mark.parametrize("citation", GAMEZ_FABRICATED)
    def test_normalises(self, citation):
        base, short = normalize_citation(citation)
        assert base == citation
        assert short is False

    def test_pincite_is_stripped(self):
        base, _ = normalize_citation("2021 WL 5033507, at *2")
        assert base == "2021 WL 5033507"

    def test_scanner_finds_them_in_prose(self):
        """The fix that actually mattered — normalize alone left them invisible."""
        text = (
            "Similarly, in Griffin v. Cnty. of Humboldt, 2023 WL 2760322, at *2 "
            "(N.D. Cal. Apr. 3, 2023), the court emphasized that Rule 12(e) is "
            "intended to remedy unintelligible pleadings."
        )
        found = {a.citation for a in extract_citations(text)}
        assert "2023 WL 2760322" in found

    def test_reporter_and_wl_coexist_in_one_passage(self):
        text = (
            "See Destfino v. Reiswig, 630 F.3d 952, 958 (9th Cir. 2011); "
            "Holmes v. City of San Diego, 2016 WL 3648961, at *3 (S.D. Cal. 2016)."
        )
        found = {a.citation for a in extract_citations(text)}
        assert "630 F.3d 952" in found
        assert "2016 WL 3648961" in found

    @pytest.mark.parametrize(
        "not_wl", ["630 F.3d 952", "347 U.S. 483", "Id. at 12", "492 F.3d at 466"]
    )
    def test_reporter_citations_are_not_diverted(self, not_wl):
        assert is_wl_citation(not_wl) is False


@pytest.mark.live
class TestVerdict:
    """⚠️ Live CourtListener. Deselected by default — see pyproject addopts.

    These assert the same properties as `test_resolution_path_parity.py`, but
    against the real service rather than a stub, so they catch a change in
    CourtListener's own behavior that a stub would hide. Keep both: the offline
    suite guards the code, this one guards the assumption about the corpus.
    """

    @pytest.fixture
    def source(self):
        return CourtListenerSource(local_authoritative=True)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("citation", GAMEZ_FABRICATED)
    async def test_unresolved_wl_is_a_coverage_gap_not_a_fabrication(
        self, source, citation
    ):
        """Court-confirmed fabrications, and still not FLAGGED.

        This looks like under-detection and is deliberate. The same evidence — a
        WL cite absent from a partial index — is produced by a fabricated case and
        by a real unpublished decision the corpus does not carry. Asserting
        fabrication on it would accuse real citations at scale.
        """
        resolution = await source.resolve(citation)

        assert resolution.found is False
        assert resolution.coverage_gap is True
        assert resolution.not_applicable is False

    @pytest.mark.asyncio
    async def test_reason_names_the_coverage_and_asks_for_verification(self, source):
        resolution = await source.resolve("2023 WL 2760322")
        reason = resolution.unavailable_reason or ""

        assert "unpublished" in reason.lower()
        assert "does not establish fabrication" in reason
        # The user must be told to go look, since the tool cannot settle it.
        assert "verify this citation" in reason.lower()
