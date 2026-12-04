"""`extract_quotations` — the guards, and the report that says they ran.

The guards themselves are pinned by `test_verify_article_quote_pairing.py`, which
predates this module and now exercises the shared implementation. What is pinned
here is the part that was added on 2026-09-14: the drop counts. A guard that
discards most of its input without saying so is the defect class the library's own
`strip_court_filing_furniture` docstring warns about, and it cost four days when a
call site bound that report to `_`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from beacon.textutil import (  # noqa: E402
    MAX_QUOTE_CHARS,
    MIN_QUOTE_CHARS,
    extract_quotations,
)

LONG = "a passage comfortably above the twenty-five character floor"


def test_span_crossing_a_paragraph_break_is_dropped_and_counted() -> None:
    text = f'He wrote "{LONG}\n\nIn re Killmer, 501 B.R. 208 (Bankr. 2013) ... 22" today.'
    quotes, report = extract_quotations(text)
    assert quotes == []
    assert report["dropped_paragraph_break"] == 1
    assert report["kept"] == 0


def test_a_real_quotation_survives_every_guard() -> None:
    quotes, report = extract_quotations(f'The court wrote "{LONG}" and stopped.')
    assert quotes == [LONG]
    assert report["dropped_paragraph_break"] == 0
    assert report["dropped_length"] == 0


def test_a_term_of_art_below_the_floor_is_dropped_and_counted() -> None:
    """🔴 THIS TEST CHANGED MEANING ON 2026-09-22 AND THE REASON IS THE FINDING.

    Its fixture was `"participation rights"` — a real term of art, and exactly
    20 characters. At floor 25 it was dropped. When the ruling moved the
    floor to 20 it became ADMITTED (the bound is `MIN_QUOTE_CHARS <= len`), and
    this test failed. It was the only consumer the enumeration missed, because
    a LITERAL fixture straddling the floor is invisible to a grep for the
    constant's name.

    ⚠️ Carried because it is a real cost the ruling's evidence did not cover:
    the 8-span 20–25 band was judged 1 suspect / 7 probable real on the
    CITATION corpus. A 20-character term of art in quotation marks is a third
    category — quoted text that is not a quotation *claim* — and the floor no
    longer excludes it. Not a reason to revert; a reason the number is not
    free, and it is now on the record rather than absorbed into a green suite.

    The fixture is now floor-RELATIVE so it cannot drift silently again.
    """
    below = "x" * (MIN_QUOTE_CHARS - 1)
    quotes, report = extract_quotations(f'the "{below}" at issue')
    assert quotes == []
    assert report["dropped_length"] == 1


def test_the_floor_boundary_is_inclusive_and_stated_relative_to_the_constant() -> None:
    """The sibling in test_verify_article_quote_pairing.py already did this.
    Doing it here too is what would have caught the change above by design
    rather than by a fixture happening to sit on the boundary."""
    at = "y" * MIN_QUOTE_CHARS
    below = "y" * (MIN_QUOTE_CHARS - 1)
    assert extract_quotations(f'he said "{at}" ok')[0] == [at]
    assert extract_quotations(f'he said "{below}" ok')[0] == []


def test_the_admitted_term_of_art_is_recorded_not_merely_fixed() -> None:
    """Pins the INSTANCE, so the cost stays visible while the floor is 20."""
    term = "participation rights"
    assert len(term) == 20
    admitted = extract_quotations(f'the "{term}" at issue')[0]
    assert admitted == ([term] if MIN_QUOTE_CHARS <= 20 else [])


def test_repeated_quotation_counted_once_and_the_repeat_reported() -> None:
    text = f'He said "{LONG}" and later "{LONG}" again.'
    quotes, report = extract_quotations(text)
    assert quotes == [LONG]
    assert report["dropped_duplicate"] == 1


def test_every_span_is_accounted_for_in_the_report() -> None:
    """The counts must reconcile: nothing may vanish unexplained."""
    text = (
        f'He said "{LONG}" and "{LONG}" and "short" and '
        f'"{LONG}\n\nwith a break".'
    )
    _quotes, r = extract_quotations(text)
    assert r["spans"] == (
        r["kept"]
        + r["dropped_paragraph_break"]
        + r["dropped_length"]
        + r["dropped_duplicate"]
    )


def test_bounds_are_the_shared_ones() -> None:
    # 25 -> 20 on 2026-09-22, after the masking count was re-run at 20 and the
    # zero held. This pin is what makes any further move visible; see
    # textutil.py for the evidence.
    assert (MIN_QUOTE_CHARS, MAX_QUOTE_CHARS) == (20, 600)
