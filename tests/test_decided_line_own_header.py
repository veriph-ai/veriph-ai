"""D, the opinion's own decided year, must not come from a precedent it cites.

Outside audit, 2026-12-12: Grok 2 = AG 1.12a, reproduced at function level by
two screeners on 8e8fcfa. `decided_year_from_texts` took the year of
the first U.S. Reports cite in the first 300 characters, so an opinion that opens by
citing Iqbal or Brown got that precedent's year as its own. D governs the year grade
(citation_date.py), so a brief giving the precedent's year VERIFIED and a brief giving
the true year was FLAGGED.

The fix narrows: the U.S. cite year is used only when the cite closes its line (a
header line, not a sentence), and not at all when the head holds a Filed or Decided
word that the anchored readers could not parse. A case the rule cannot settle gives
None, and the grade then falls back to the other sources or stays unverified.
"""

from __future__ import annotations

import pytest

from beacon.decided_line import decided_year_from_texts as dy

BROWN = "Brown v. Board of Education, 347 U.S. 483 (1954)"


class TestGrok2AG112aACitedPrecedentIsNotTheOpinionsYear:
    @pytest.mark.parametrize("text", [
        "Applying Ashcroft v. Iqbal, 556 U.S. 662 (2009), we affirm.",
        "DECIDED: JUNE 15, 2023\nApplying Ashcroft v. Iqbal, 556 U.S. 662 (2009), we affirm.",
        f"FILED March 15, 2019\nThe court, citing {BROWN}, holds.",
        f"FILED March 15, 2019\n{BROWN}\n",
        f"FILED\nMarch 15, 2019\n{BROWN}\n",
    ])
    def test_the_screeners_inputs_give_no_year(self, text):
        assert dy([text]) is None


class TestTheOpinionsOwnHeaderIsStillRead:
    @pytest.mark.parametrize("text, year", [
        (f"U.S. Supreme Court\n{BROWN}\nArgued December 9, 1952\nDecided May 17, 1954\n", 1954),
        (f"U.S. Supreme Court\n{BROWN}\nBrown v. Board of Education\nNo. 1\n", 1954),
        ("347 U.S. 483 (1954)\nBROWN ET AL. v. BOARD OF EDUCATION\n", 1954),
        ("347 U.S. 483 (1954).\n", 1954),
        ("Decided May 17, 1954\n", 1954),
        ("FILED MAR 15, 2019\n", 2019),
    ])
    def test_an_own_header_or_an_anchored_line_is_read(self, text, year):
        assert dy([text]) == year

    def test_two_anchored_years_still_disagree(self):
        assert dy([f"FILED MAR 15, 2019\n{BROWN}\n"]) is None


class TestCOST:
    """What now gives no year that gave one before. Incidence is not measured."""

    def test_an_own_header_cite_sharing_its_line_with_more_text(self):
        assert dy(["347 U.S. 483 (1954) BROWN ET AL. v. BOARD OF EDUCATION\n"]) is None

    def test_an_own_header_cite_beside_an_unparsed_filed_word(self):
        assert dy([f"{BROWN}\nFiled\n"]) is None
