"""The eyecite party repair — two signatures, nothing else.

eyecite's `find_case_name` reassembles the plaintiff and defendant from its own
token stream, and that stream loses two things the source text has:

    the tail after an apostrophe   `Nat'l Lime Ass'n` -> `Nat' Lime Ass'`
    connectives                    `Estate of Smith`  -> `Estate  Smith`

Both leave a SIGNATURE — a bare trailing apostrophe, a double space — and the
citation's `full_span()` still covers the raw text. So the repair reads the
signature, looks up the raw word, and replaces only that token.

Measured 2026-09-01 across 799 citations: 46 parties repaired (23 connective,
18 apostrophe, 5 both), 753 untouched, ZERO changed that carried neither
signature. The classes were 22 of 635 names BEFORE this repair existed, so
they predate everything else this week and are production-relevant: they come
from eyecite on clean text, not from any corpus artifact.
"""

from __future__ import annotations

import pytest

from beacon.extract import _repair_eyecite_party, extract_citations

RAW = "Nat'l Lime Ass'n v. EPA"


class TestTheTwoSignatures:
    @pytest.mark.parametrize(
        "mangled,raw,expected",
        [
            ("Nat' Lime Ass'", "Nat'l Lime Ass'n v. EPA", "Nat'l Lime Ass'n"),
            ("Friedman' Inc.", "Friedman's Inc. v. Dunlap", "Friedman's Inc."),
            ("Int’ Internship Program", "Int’l Internship Program v. Napolitano", "Int’l Internship Program"),
        ],
    )
    def test_a_dangling_apostrophe_is_restored_from_the_raw_span(self, mangled, raw, expected):
        assert _repair_eyecite_party(mangled, raw) == expected

    @pytest.mark.parametrize(
        "mangled,raw,expected",
        [
            ("Estate  Smith", "Estate of Smith v. Heckler", "Estate of Smith"),
            ("Mayor  Baltimore", "Mayor of Baltimore v. Porter", "Mayor of Baltimore"),
        ],
    )
    def test_a_double_space_restores_the_dropped_connective(self, mangled, raw, expected):
        assert _repair_eyecite_party(mangled, raw) == expected

    def test_two_connectives_in_one_gap(self):
        """`of the` — the gap holds more than one dropped word. ⚠️ First draft
        of this case was filed under connective-only with the apostrophe
        unrepaired in its expected value; the code repaired both, which is
        correct, and the test was wrong. Recorded rather than silently fixed."""
        assert (
            _repair_eyecite_party(
                "Soc’  Holy Transfiguration Monastery",
                "Soc’y of the Holy Transfiguration Monastery, Inc. v. Archbishop",
            )
            == "Soc’y of the Holy Transfiguration Monastery"
        )

    def test_both_signatures_in_one_party(self):
        assert (
            _repair_eyecite_party("Dep’  Justice", "Dep’t of Justice v. Tax Analysts")
            == "Dep’t of Justice"
        )


class TestNothingElseMoves:
    """🔑 The collateral guard. A repair that fires on a shape it does not name
    is a list in disguise, and the whole point of the signature design is that
    a clean party passes through byte-identical."""

    @pytest.mark.parametrize(
        "party",
        [
            "United States",
            "Peter Pan Bus Lines, Inc.",
            "O'Reilly",                      # an apostrophe that is NOT dangling
            "Wal-Mart Stores, Inc.",
            "Chevron U.S.A. Inc.",
        ],
    )
    def test_a_clean_party_is_byte_identical(self, party):
        assert _repair_eyecite_party(party, f"{party} v. Somebody") == party

    def test_an_empty_raw_span_changes_nothing(self):
        assert _repair_eyecite_party("Nat' Lime Ass'", "") == "Nat' Lime Ass'"

    def test_a_dangling_apostrophe_with_no_match_in_raw_is_left_alone(self):
        """Declared absence over a guess: if the raw span does not carry the
        full word, the token is left as eyecite gave it rather than invented."""
        assert _repair_eyecite_party("Ass'", "Something Unrelated v. Other") == "Ass'"


class TestItIsWiredIntoExtraction:
    """The positive control at the integration boundary. Without this, every
    unit test above passes against a helper nothing calls."""

    def test_extract_citations_emits_the_repaired_name(self):
        text = "See Nat'l Lime Ass'n v. EPA, 627 F.2d 416 (D.C. Cir. 1980)."
        names = [a.case_name for a in extract_citations(text) if a.case_name]
        assert names == ["Nat'l Lime Ass'n v. EPA"], names

    def test_a_dropped_connective_comes_back_through_extraction(self):
        text = "In Estate of Smith v. Heckler, 747 F.2d 583 (9th Cir. 1984), the court held."
        names = [a.case_name for a in extract_citations(text) if a.case_name]
        assert names and names[0].startswith("Estate of Smith v."), names
