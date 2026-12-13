"""On a pleading-paper page, a statute or reporter volume of 1 to 28 is kept.

The clean-up deletes a stray line number (1 to 28) that lands between words, unless a reporter
citation follows it. Its guard knew only one-word reporters ("10 F.4th 117"), so before a statute
("28 U.S.C. § 99999") or a reporter of more than one word ("18 F. Supp. 3d 999") the volume was
deleted and the citation was never read, real or made up. An outside audit found it (Antigravity
2.5), and it was reproduced on 8e8fcfa.

The port itself is a measurement tool's code and stays byte for byte (tests/test_corpus_text_port.py
pins it). Intake runs an amended copy with a wider guard, and its record says so. Every citation
here is made up.
"""
from __future__ import annotations

import pytest

from beacon import corpus_text as C
from beacon import extract as E


def _page(sentence: str, at: int = 12) -> str:
    """A 28-line numbered pleading page with `sentence` as line `at`'s text."""
    return "\n".join(f"{i}  {sentence if i == at else f'Filler text on line {i}.'}" for i in range(1, 29))


@pytest.mark.parametrize("cite", [
    "28 U.S.C. § 99999",
    "17 C.F.R. § 999.10",
    "18 F. Supp. 3d 999",
    "20 S. Ct. 9999",
    "10 L. Ed. 2d 999",
    "15 F. App'x 999",
    "12 Fed. Appx. 999",
    "26 Cal. Rptr. 3d 999",
])
def test_the_volume_is_kept(cite):
    page = _page(f"The claim arises under {cite} as pleaded.")
    assert f"under {cite} as pleaded." in C.clean_intake_text(page)


@pytest.mark.parametrize("cite", ["28 U.S.C. § 99999", "18 F. Supp. 3d 999"])
def test_the_port_itself_still_deletes_it(cite):
    # The twin: the verbatim port is unchanged, so the difference is the amendment's.
    page = _page(f"The claim arises under {cite} as pleaded.")
    assert f"under {cite.split(' ', 1)[1]} as pleaded." in C.clean_text(page)


def test_the_audit_input():
    page = _page("Under 28 U.S.C. § 99999 and 18 F. Supp. 3d 999 (S.D.N.Y. 2014).")
    assert "Under 28 U.S.C. § 99999 and 18 F. Supp. 3d 999 (S.D.N.Y. 2014)." in C.clean_intake_text(page)
    assert "Under U.S.C. § 99999 and F. Supp. 3d 999 (S.D.N.Y. 2014)." in C.clean_text(page)


def test_the_reporter_citation_is_then_extracted():
    text = C.clean_intake_text(_page("See Alder v. Birch, 18 F. Supp. 3d 999 (S.D.N.Y. 2014)."))
    assert "18 F. Supp. 3d 999" in [a.citation for a in E.extract_citations(text)]


# --- controls: what does not change --------------------------------------------------------------

def test_a_one_word_reporter_is_kept_by_both():
    page = _page("The court held so in 28 F.3d 999 (2d Cir. 1994).")
    assert "in 28 F.3d 999" in C.clean_text(page)
    assert "in 28 F.3d 999" in C.clean_intake_text(page)


@pytest.mark.parametrize("line", [
    "the court held 12 The motion is denied.",
    "as stated, 7 Counsel then argued.",
    "the judge ruled. 3 Plaintiff appealed the order.",
])
def test_a_stray_line_number_before_a_word_is_still_deleted(line):
    page = _page(line)
    assert C.clean_intake_text(page) == C.clean_text(page)
    assert not any(f" {n} " in C.clean_intake_text(page).split("\n")[11] for n in (3, 7, 12))


def test_a_page_without_numbers_is_unchanged_by_both():
    page = "See 18 F. Supp. 3d 999.\nUnder 28 U.S.C. § 1331."
    assert C.clean_intake_text(page) == C.clean_text(page) == page


@pytest.mark.parametrize("line", [
    "Plain text with no citation at all.",
    "See Smith v. Jones, 410 U.S. 113 (1973).",
    "the court held 12 The motion is denied.",
    "Under 29 U.S.C. § 99999 the claim fails.",
])
def test_the_amendment_only_ever_keeps_more(line):
    # The amended guard matches everything the port's guard matches, so it deletes a subset.
    page = _page(line)
    port, amended = C.clean_text(page).split(), C.clean_intake_text(page).split()
    rest = iter(amended)
    assert all(word in rest for word in port)   # the port's words, in order, are all in the amended text


def test_intake_runs_the_amended_copy_and_its_record_says_so():
    import inspect

    from beacon import intake as I
    src = inspect.getsource(I.run_intake)
    assert "corpus_text.clean_intake_text(" in src and "corpus_text.clean_text(" not in src
    assert '"name": corpus_text.INTAKE_CLEANING_NAME' in src and '"amendment": corpus_text.INTAKE_AMENDMENT' in src
    assert "amended" in C.INTAKE_CLEANING_NAME
