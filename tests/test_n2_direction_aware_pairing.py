"""N2: straight quotation marks are paired by DIRECTION, and a mark that cannot be typed
pairs with nothing.

Before this, `textutil.quoted_spans` paired straight marks by position — `zip(marks[0::2],
marks[1::2])` — so one lost mark re-phased every pair after it and WELDED unrelated
passages into one span that appears in no source: a false accusation against a brief
that quoted correctly. Two lost marks leave an EVEN count, so no parity check catches it.
That masking was declared and pinned, and the mechanism fix was released
on 2026-09-28.

The pin's module said: if its weld test fails because the pairing was fixed, delete the
module rather than repair the fixture. It is deleted; its weld fixture is kept here,
asserting the opposite, and its classifier validation moved here verbatim.
"""

from __future__ import annotations

import re

import pytest

from beacon.datapaths import data_root_if_set
from beacon.textutil import quoted_spans, straight_mark_kind

#: A 1.2 MB OCR'd exhibit dump holding 79% of every straight mark in the corpus. It is
#: not argument text; pooling it makes every rate a statement about OCR noise.
_OCR_DUMP = "gov.uscourts.ohnd.291638.1.2.txt"

_DATA_ROOT = data_root_if_set()
_CORPUS = (
    (_DATA_ROOT / "briefs_ia", _DATA_ROOT / "briefs") if _DATA_ROOT is not None else ()
)


def _inner(text: str) -> list[str]:
    return [inner for _, _, inner in quoted_spans(text)]


def _corpus_texts() -> list[tuple[str, str]]:
    out = []
    for d in _CORPUS:
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.txt")):
            if p.name == _OCR_DUMP:
                continue
            out.append((p.name, p.read_text(encoding="utf-8", errors="replace")))
    return out


A, B, C = "alpha beta gamma delta", "kappa lambda mu nu", "upsilon phi chi psi"


class TestTheWeld:
    def test_the_pins_weld_fixture_no_longer_welds(self) -> None:
        """The pin's fixture: three intended quotations, two marks lost, an even count."""
        welded = f'The court said "{A} and the brief argued "{B}" while noting {C}" in reply.'
        assert welded.count('"') % 2 == 0
        spans = _inner(welded)
        assert not any("the brief argued" in s or "while noting" in s for s in spans), spans
        # The one pair its marks support: an opening mark, then a closing one.
        assert spans == [B]

    def test_a_lost_opening_mark_costs_only_its_own_pair(self) -> None:
        text = f'He said "{A}" and then {B}" and later "{C}" too.'
        assert _inner(text) == [A, C]

    def test_a_lost_closing_mark_costs_only_its_own_pair(self) -> None:
        text = f'He said "{A}" and then "{B} and later "{C}" too.'
        assert _inner(text) == [A, C]

    def test_the_closing_mark_of_one_never_opens_the_next(self) -> None:
        """The prose BETWEEN two quotations is never a span (the shipped splice bug)."""
        text = f'The rule is "{A}." The court added "{B}."'
        assert _inner(text) == [f"{A}.", f"{B}."]


class TestAbstention:
    def test_a_mark_that_cannot_be_typed_pairs_with_nothing(self) -> None:
        # Letters on both sides: neither opening nor closing.
        assert straight_mark_kind('a"b', 1) == "?"
        assert _inner(f'x"{A}" and "{B}" end') == [B]

    def test_an_inch_mark_does_not_open_a_quotation(self) -> None:
        assert straight_mark_kind('a 5" pipe', 3) == "C"
        assert _inner(f'a 5" pipe and "{A}" here') == [A]


class TestAQuotationWithinAQuotation:
    """A straight double mark beside a straight SINGLE mark typed as '?', so a
    quotation that quotes a quotation was dropped without
    trace — 44 eligible rows in the population. The first validation flattened curly
    doubles only; the inner singles stayed curly and the shape never occurred in it."""

    def test_an_inner_quote_opening_right_after_the_opening_mark(self) -> None:
        text = f"The court held \"'{A}' is the rule,\" and moved on."
        assert _inner(text) == [f"'{A}' is the rule,"]

    def test_an_inner_quote_closing_right_before_the_closing_mark(self) -> None:
        text = f"The court held \"the rule is '{A}.'\" It moved on."
        assert _inner(text) == [f"the rule is '{A}.'"]

    def test_an_outer_single_quote_opening_before_the_double(self) -> None:
        text = f"He wrote '\"{A}\" is enough' in the margin."
        assert _inner(text) == [A]

    def test_an_outer_single_quote_closing_after_the_double(self) -> None:
        text = f"He wrote 'the court said \"{A}\"' in the margin."
        assert _inner(text) == [A]

    def test_a_possessive_before_a_closing_mark_closes(self) -> None:
        text = f"The rule protects \"{A} of the plaintiffs'\" and nothing more."
        assert _inner(text) == [f"{A} of the plaintiffs'"]

    def test_a_page_break_before_an_opening_mark(self) -> None:
        text = f"The court held\f\"{A},\" and moved on."
        assert _inner(text) == [f"{A},"]

    def test_the_weld_fixture_is_still_refused_with_straight_singles_about(self) -> None:
        welded = f"The court said \"{A} and the brief's reply \"{B}\" while noting {C}\" in reply."
        spans = _inner(welded)
        assert not any("reply" in s or "while noting" in s for s in spans), spans


class TestUnchanged:
    def test_balanced_straight_quotations_pair_as_before(self) -> None:
        text = f'The court held "{A}," (citation) and that "{B}" (citation); see "{C}."'
        assert _inner(text) == [f"{A},", B, f"{C}."]

    def test_curly_spans_are_unchanged(self) -> None:
        text = f"The court held “{A}” and “{B}.”"
        assert _inner(text) == [A, f"{B}."]

    def test_a_straight_pair_bracketing_a_curly_one_keeps_the_first_opened(self) -> None:
        text = f'Counsel wrote "the court said “{A}” here" today.'
        spans = quoted_spans(text)
        assert len(spans) == 1 and spans[0][0] == text.index('"')


@pytest.mark.parametrize("singles", [False, True], ids=["doubles", "doubles_and_singles"])
def test_the_classifier_never_types_a_mark_backwards(singles: bool) -> None:
    """Curly marks are directional by definition — free labelled ground truth. With
    `singles`, curly single marks are flattened too: the straight-typed brief, where a
    straight ' stands beside a straight "."""
    texts = _corpus_texts()
    if not texts:
        pytest.skip(
            "$BEACON_DATA_ROOT is not set: the direction classifier is UNVALIDATED on this machine"
            if _DATA_ROOT is None
            else "brief corpus absent: the direction classifier is UNVALIDATED on this machine"
        )
    labelled = correct = wrong = 0
    for _name, t in texts:
        truth = {m.start(): ("O" if m.group() == "“" else "C")
                 for m in re.finditer(r"[“”]", t)}
        if not truth:
            continue
        flat = "".join('"' if ch in "“”" else ("'" if singles and ch in "‘’" else ch)
                       for ch in t)
        for i, gold in truth.items():
            labelled += 1
            got = straight_mark_kind(flat, i)
            if got == gold:
                correct += 1
            elif got != "?":
                wrong += 1
    assert labelled > 1_000, (
        f"only {labelled} labelled marks — the ground truth is too thin to "
        "validate anything, which is a vacuous pass rather than a result"
    )
    assert wrong == 0, (
        f"{wrong} of {labelled} marks typed BACKWARDS. quoted_spans pairs on this "
        "classifier, so a typing error there is a mis-paired quotation."
    )
