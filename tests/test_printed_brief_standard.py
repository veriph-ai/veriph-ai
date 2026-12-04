"""The printed brief is the standard.

Four of seven residual name failures were text-shaped: `uBID` read
as `BID, Inc.`, `eBay` as `Bay Inc.`, `I-Iibbs` for `Hibbs`. The corpus is
born-digital and the PDF prints the right text, so what the extractor emits is
measured against what the brief PRINTS, and a dropped first word is a checker
defect against a stated standard, not noise. One fixture per shape, in both
directions: the shape is repaired, and names without the shape are untouched.
"""

from __future__ import annotations

import pytest

from beacon.extract import _recover_camel_case_party, extract_citations


def _name(sentence: str) -> str | None:
    cites = extract_citations(sentence)
    assert cites, sentence
    return cites[0].case_name


# ------------------------------------------------------------ shapes repaired


def test_a_camel_case_plaintiff_keeps_its_first_word():
    assert _name("The court in uBID, Inc. v. GoDaddy Group, Inc., 623 F.3d 421, 425 (7th Cir. 2010), held otherwise.") == "uBID, Inc. v. GoDaddy Group, Inc."
    assert _name("See eBay Inc. v. MercExchange, L.L.C., 547 U.S. 388, 391 (2006).") == "eBay Inc. v. MercExchange, L.L.C."


def test_a_camel_case_defendant_keeps_its_first_word_and_the_plaintiff_is_read_back():
    """eyecite finds NO plaintiff here — its scan stops at `eBay` — so the
    plaintiff is recovered from before ` v. `, minus the leading prose word."""
    assert _name("In MercExchange, L.L.C. v. eBay Inc., 401 F.3d 1323 (Fed. Cir. 2005), the court said.") == "MercExchange, L.L.C. v. eBay Inc."


def test_the_recovery_is_by_signature_and_fires_on_nothing_else():
    """Positive control on the helper itself, then the negatives: a lowercase
    prose word carries no capital and cannot match; a capitalized prose word
    is not the token before eyecite's span in the plaintiff shape."""
    assert _recover_camel_case_party("see uBID, Inc. v. X", len("see uBID, "), "Inc.", "X") == ("uBID, Inc.", "X")
    assert _recover_camel_case_party("see in Inc. v. X", len("see in "), "Inc.", "X") == ("Inc.", "X")
    assert _recover_camel_case_party("See Inc. v. X", len("See "), "Inc.", "X") == ("Inc.", "X")
    assert _recover_camel_case_party("", 0, "Smith", "Jones") == ("Smith", "Jones")


@pytest.mark.parametrize(
    "sentence, expected",
    [
        ("As in Smith v. Jones, 542 U.S. 88 (2004), the Court considered it.", "Smith v. Jones"),
        ("See Nat'l Lime Ass'n v. EPA, 627 F.2d 416 (D.C. Cir. 1980).", "Nat'l Lime Ass'n v. EPA"),
        ("In re Estate of Smith, 100 F.3d 1 (9th Cir. 1996), controls.", None),  # no ` v. `: unchanged behavior
    ],
)
def test_names_without_the_shape_pass_through_unchanged(sentence, expected):
    assert _name(sentence) == expected


# ------------------------------------------------------------ shapes declared, not repaired


@pytest.mark.parametrize(
    "sentence, emitted",
    [
        ("In I-Iibbs v. Winn, 542 U.S. 88 (2004), the Court considered it.", "I-Iibbs v. Winn"),
        ("See Mc Guinnis v. State, 500 So. 2d 10 (Fla. 1987).", "Mc Guinnis v. State"),
    ],
)
def test_text_layer_artefacts_are_emitted_as_the_text_layer_gives_them(sentence, emitted):
    """🔑 DECLARED, NOT FIXED. It was measured (2026-09-02, 50 hand-read rows)
    that `I-Iibbs`, `Benita v. WQ` and `Mc Guinnis` are in the PDF's own text
    layer — printed correctly, corrupted identically under pdftotext and
    PyMuPDF — so no extractor working from text can see the printed form.
    Measured against the printed brief these are checker misses; the coverage
    statement says so. This test pins the current behavior so a repair, when
    one exists, has to update the claim in the same change."""
    assert _name(sentence) == emitted


def test_the_coverage_statement_declares_text_layer_artefacts():
    from beacon.coverage import COVERAGE, CoverageStatus

    claim = next(c for c in COVERAGE if c.subject == "Text-layer artifacts in party names")
    assert claim.status is CoverageStatus.NOT_CHECKED
    assert "printed" in claim.statement and "text layer" in claim.statement
