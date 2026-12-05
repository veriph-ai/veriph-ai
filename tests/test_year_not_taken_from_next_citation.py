"""A citation with no year of its own does not take the next citation's year.

1.0.0 read a citation's year from the 60 characters after it. When a citation
had no parenthetical and another case's citation followed within 60
characters, it took that case's year. On the eyecite path, eyecite's own year
was the fallback, and eyecite walks to the next parenthetical too. Two false
date flags on the development set came from this (beacon-roadmap, 2026-12-02).

The year window now stops where the next citation of ANOTHER case starts. A
parallel citation of the same case (separated only by commas, pin cites and
spaces) does not stop it, so "304 U.S. 64, 58 S.Ct. 817, 82 L.Ed. 1188 (1938)"
still gives all three 1938. eyecite's year is used only when that same year is
printed in a parenthetical before the next case's citation.
"""

from __future__ import annotations

import pytest

from beacon import extract as extract_module
from beacon.extract import extract_citations

CARRY = "See A v. B, 100 F.3d 1, and C v. D, 200 F.3d 2 (2d Cir. 1999)."
CARRY_FAR = (
    "See Alpha Corp. v. Beta Inc., 101 F.3d 11; see also Gamma LLC v. Delta Co., "
    "202 F.3d 22 (2d Cir. 1998)."
)


def _years(text: str) -> dict[str, int | None]:
    return {a.citation: a.year for a in extract_citations(text)}


def test_a_yearless_citation_does_not_take_the_next_case_year():
    y = _years(CARRY)
    assert y["200 F.3d 2"] == 1999, y
    assert y["100 F.3d 1"] is None, y


def test_a_yearless_citation_does_not_take_a_year_from_eyecite_either():
    y = _years(CARRY_FAR)
    assert y["202 F.3d 22"] == 1998, y
    assert y["101 F.3d 11"] is None, y


@pytest.mark.parametrize("text", [CARRY, CARRY_FAR])
def test_the_regex_path_alone_does_not_carry_the_year(monkeypatch, text):
    """With eyecite switched off, the hand-written matcher must not carry it either."""
    monkeypatch.setattr(extract_module, "_eyecite_matches", lambda _text: [])
    years = list(_years(text).values())
    assert len(years) == 2, years
    assert years[0] is None and years[1] in (1998, 1999), years


def test_parallel_citations_still_share_the_trailing_year():
    """The control: commas, pin cites and spaces between two cites of one case."""
    y = _years("Erie R. Co. v. Tompkins, 304 U.S. 64, 78, 58 S.Ct. 817, 82 L.Ed. 1188 (1938).")
    assert y["304 U.S. 64"] == 1938, y
    assert y["58 S.Ct. 817"] == 1938, y
    assert y["82 L.Ed. 1188"] == 1938, y


def test_a_citation_with_its_own_year_keeps_it():
    y = _years("See A v. B, 100 F.3d 1 (2d Cir. 1990), and C v. D, 200 F.3d 2 (2d Cir. 1999).")
    assert y["100 F.3d 1"] == 1990, y
    assert y["200 F.3d 2"] == 1999, y
