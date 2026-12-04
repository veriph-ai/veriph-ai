"""T3: a side the R-PC stop refuses ABSTAINs when every brief word meets the printed head; it never CLEARs.

Pre-registered: N1-N7 must still flag, P1-P3 must abstain, R1 a pinned residual.
The headers are CONSTRUCTED: one federal district-court header with the government
party printed on side 2, the shape of every real dev pair T3 reaches (a side-1
line carrying `department` is dropped by R-PC's court-line filter, pinned below as
residual R2). Driven through the real emission site, as `test_printed_caption_rescue.py` is.
"""

from __future__ import annotations

import pytest

from beacon.schema import Determination
from test_printed_caption_rescue import _run


def _head(party: str, *, side: int = 2) -> str:
    one, two = ("ACME CORP.", party) if side == 2 else (party, "ACME CORP.")
    return ("UNITED STATES DISTRICT COURT\n                            FOR THE DISTRICT OF NOWHERE\n\n\n"
            f" {one},\n\n        Plaintiff,\n\n                v.\n\n {two},\n\n"
            "        Defendant.\n\n\n                                  MEMORANDUM OPINION")


def _case(party: str, *, side: int = 2):
    record = "Acme Corp. v. Smith" if side == 2 else "Smith v. Acme Corp."
    return ("1 F. Supp. 3d 1", record, _head(party, side=side))


def _brief(name: str, *, side: int = 2) -> str:
    return f"Acme Corp. v. {name}" if side == 2 else f"{name} v. Acme Corp."


def _abstains(f) -> bool:
    return (f.determination is Determination.VERIFIED and f.name_mismatch is None
            and "was NOT compared" in f.basis and "cannot be confirmed from a caption" in f.basis)


@pytest.mark.parametrize(("brief", "printed"), [
    ("United States", "STATE OF TEXAS"),                                   # N1
    ("Texas", "STATE OF OKLAHOMA"),                                        # N2
    ("U.S. Dep't of Labor", "UNITED STATES DEPARTMENT OF AGRICULTURE"),    # N3
    ("People", "JOHN DOE"),                                                # N4
    ("Commonwealth", "BOARD OF PROBATION AND PAROLE"),                     # N5
    ("N.Y. State Dep't of Corr.", "STATE OF NEW JERSEY"),                  # N6
    ("District of Columbia", "UNITED STATES"),                             # N7
])
def test_must_still_flag(brief, printed):
    f, _ = _run(_case(printed), _brief(brief))
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH
    assert f.name_mismatch is not None


@pytest.mark.parametrize(("brief", "printed"), [
    ("Texas", "STATE OF TEXAS"),                                           # P1
    ("United States", "UNITED STATES OF AMERICA"),                         # P2
    ("U.S. Dep't of Agric.", "UNITED STATES DEPARTMENT OF AGRICULTURE"),   # P3 (table expansions)
])
def test_controls_abstain(brief, printed):
    f, gt = _run(_case(printed), _brief(brief))
    assert _abstains(f), (f.determination, f.basis)
    assert gt.reads == 1


def test_r1_residual_a_correct_name_the_table_lacks_still_flags():
    """Pinned residual R1: the product's abbreviation table has no expansion for `Just.`, so the FLAG stands."""
    f, _ = _run(_case("UNITED STATES DEPARTMENT OF JUSTICE"), _brief("U.S. Dep't of Just."))
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH


@pytest.mark.parametrize(("brief", "printed"), [
    ("Texas", "STATE OF TEXAS"), ("United States", "UNITED STATES OF AMERICA"),
    ("United States", "STATE OF TEXAS"), ("People", "JOHN DOE"),
])
def test_a_stopped_side_never_clears(brief, printed):
    """Whatever the caption says, a stopped side is FLAG or the withheld ABSTAIN, never a clean CLEAR."""
    f, _ = _run(_case(printed), _brief(brief))
    clean_clear = f.determination is Determination.VERIFIED and "was NOT compared" not in f.basis
    assert not clean_clear


def test_an_unstopped_side_is_the_rescues_not_t3s():
    """A side without a government or court word is unchanged: no T3 note either way."""
    f, _ = _run(_case("JOHN DOE"), _brief("Doe"))
    assert "cannot be confirmed from a caption" not in f.basis


def test_r2_residual_a_department_printed_on_side_1_is_never_read():
    """Pinned residual R2 (pre-existing): side 1's `department` line is a court-line drop, so the FLAG stands."""
    f, _ = _run(_case("UNITED STATES DEPARTMENT OF AGRICULTURE", side=1), _brief("U.S. Dep't of Agric.", side=1))
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH


def test_side_1_without_a_court_line_word_abstains():
    f, _ = _run(_case("STATE OF TEXAS", side=1), _brief("Texas", side=1))
    assert _abstains(f), f.basis
