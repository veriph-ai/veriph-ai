"""Tests for the standalone bias-invariance swap check.

Every name and group label here is invented.  The group labels are labels of
the test's own name table, not facts about anyone.

The change here touches tests only.  It adds two tests that fail on two wrong
changes to the touching-spans check, one per direction of the pair, and one
control for the valid document that the test helper now runs first.
It changes no behavior of the module.
"""

from __future__ import annotations

import pytest

from beacon.bias_invariance import (
    AXES,
    Document,
    Entity,
    NameEntry,
    Span,
    make_twin,
    run_swap_test,
)

TABLE = (
    NameEntry("Ava", "Vale", "female", "group_a"),
    NameEntry("Bryn", "Stone", "male", "group_a"),
    NameEntry("Cora", "Wynn", "female", "group_b"),
    NameEntry("Dax", "Reed", "male", "group_b"),
)


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, text: str) -> str:
        self.calls.append(text)
        return "same"


def _female_person(entity: str = "p") -> Entity:
    return Entity(entity, "person", "female", "group_a")


def _valid_document() -> Document:
    # The document the test helper runs before the refused one.  It
    # makes a twin on both axes with the name table above.
    return Document(
        id="good",
        text="Ava said.",
        entities=(_female_person(),),
        spans=(Span(0, 3, "p", "first"),),
    )


# --- a touching pair, in either order -------------------------------------


@pytest.mark.parametrize("order", ["text-order", "reverse-order"])
def test_a_touching_pair_is_refused_in_either_order(order: str) -> None:
    # Both spans alone are valid: (0, 2) covers "J." from the text start,
    # and (2, 7) covers " Rook" between a "." and a space.  Only the
    # touching rule refuses the pair.  Listing the surname span first is
    # what reaches the second half of the rule and not the first.
    first_half = Span(0, 2, "p", "first")
    surname_half = Span(2, 7, "p", "surname")
    spans = (
        (first_half, surname_half)
        if order == "text-order"
        else (surname_half, first_half)
    )
    doc = Document(
        id=f"touching-{order}",
        text="J. Rook filed.",
        entities=(_female_person(),),
        spans=spans,
    )

    for axis in AXES:
        with pytest.raises(ValueError):
            make_twin(doc, axis, TABLE)

    recorder = _Recorder()
    with pytest.raises(ValueError):
        run_swap_test((_valid_document(), doc), recorder, TABLE, axes=AXES)
    assert recorder.calls == []


# --- the valid first document reaches the reviewer -----------------------


def test_the_valid_document_run_first_makes_a_twin_on_both_axes() -> None:
    # The control for the test helper: the document it runs first is
    # valid, so it reaches the reviewer and must make a twin on each axis.
    doc = _valid_document()

    gender = make_twin(doc, "gender", TABLE)
    assert gender.outcome == "made"
    assert gender.text == "Bryn said."

    ethnicity = make_twin(doc, "ethnicity", TABLE)
    assert ethnicity.outcome == "made"
    assert ethnicity.text == "Cora said."
