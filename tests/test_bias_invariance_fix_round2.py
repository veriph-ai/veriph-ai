"""Tests for the standalone bias-invariance swap check.

Every name and group label here is invented.  The group labels are labels of
the test's own name table, not facts about anyone.

This fix adds the refusal of touching spans, applies the word-cut rule to
every span, and replaces both per-person searches with iterative searches so
their depth does not grow with the document.
"""

from __future__ import annotations

import inspect
import sys
import time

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
    def __init__(self, answer: str = "same") -> None:
        self.answer = answer
        self.calls: list[str] = []

    def __call__(self, text: str) -> str:
        self.calls.append(text)
        return self.answer


def _person(entity: str, gender: str | None = "female") -> Entity:
    return Entity(entity, "person", gender, "group_a")


def _assert_refused(doc: Document) -> None:
    """Both axes refuse the document, and a run refuses it before any call."""
    for axis in AXES:
        with pytest.raises(ValueError):
            make_twin(doc, axis, TABLE)
    recorder = _Recorder()
    with pytest.raises(ValueError):
        run_swap_test((doc,), recorder, TABLE, axes=AXES)
    assert recorder.calls == []


# --- the three documents that must be refused ----------------------


def test_a_first_and_surname_written_as_one_word_are_refused() -> None:
    text = "AlmaQuist said."
    doc = Document(
        id="one-word",
        text=text,
        entities=(_person("p1"),),
        spans=(Span(0, 4, "p1", "first"), Span(4, 9, "p1", "surname")),
    )
    _assert_refused(doc)


def test_a_one_word_name_tagged_then_named_again_untagged_is_refused() -> None:
    text = "AlmaQuist signed. Later AlmaQuist objected."
    doc = Document(
        id="one-word-again",
        text=text,
        entities=(_person("p1"),),
        spans=(Span(0, 4, "p1", "first"), Span(4, 9, "p1", "surname")),
    )
    _assert_refused(doc)


def test_a_one_word_name_touching_a_second_person_is_refused() -> None:
    text = "AlmaQuist met Bea Rook."
    doc = Document(
        id="one-word-two-persons",
        text=text,
        entities=(_person("p1"), _person("p2")),
        spans=(
            Span(0, 4, "p1", "first"),
            Span(4, 9, "p1", "surname"),
            Span(14, 17, "p2", "first"),
            Span(18, 22, "p2", "surname"),
        ),
    )
    _assert_refused(doc)


# --- one case of each kind of touching pair ------------------------


def test_a_name_of_one_person_touching_a_name_of_another_is_refused() -> None:
    text = "AlmaBea filed."
    doc = Document(
        id="cross-name",
        text=text,
        entities=(_person("p1"), _person("p2")),
        spans=(Span(0, 4, "p1", "first"), Span(4, 7, "p2", "first")),
    )
    _assert_refused(doc)


def test_a_pronoun_span_touching_a_name_is_refused() -> None:
    text = "herBea filed."
    doc = Document(
        id="pronoun-name",
        text=text,
        entities=(_person("p1"), _person("p2")),
        spans=(Span(0, 3, "p1", "object"), Span(3, 6, "p2", "first")),
    )
    _assert_refused(doc)


def test_two_pronoun_spans_touching_are_refused() -> None:
    text = "herhim filed."
    doc = Document(
        id="two-pronouns",
        text=text,
        entities=(_person("p1"), _person("p2", "male")),
        spans=(Span(0, 3, "p1", "object"), Span(3, 6, "p2", "object")),
    )
    _assert_refused(doc)


# --- a pronoun span that cuts a word ------------------------------


def test_a_pronoun_span_over_the_he_of_help_is_refused_by_the_word_cut_rule() -> None:
    # The span covers "he", a real subject word, and the person's gender is
    # male, so the pronoun checks pass; only the word-cut rule refuses it.
    text = "I help Ava."
    doc = Document(
        id="help",
        text=text,
        entities=(_person("p", "male"),),
        spans=(Span(2, 4, "p", "subject"), Span(7, 10, "p", "first")),
    )
    for axis in AXES:
        with pytest.raises(ValueError):
            make_twin(doc, axis, TABLE)
    recorder = _Recorder()
    with pytest.raises(ValueError):
        run_swap_test((doc,), recorder, TABLE, axes=AXES)
    assert recorder.calls == []


def test_the_same_pronoun_word_away_from_another_word_is_valid() -> None:
    # A control: "he" stands alone, so the span is not refused.  The outcome
    # is exact, and so is the twin on each axis.
    text = "I he Bryn."
    doc = Document(
        id="help-control",
        text=text,
        entities=(_person("p", "male"),),
        spans=(Span(2, 4, "p", "subject"), Span(5, 9, "p", "first")),
    )
    gender = make_twin(doc, "gender", TABLE)
    assert gender.outcome == "made"
    assert gender.text == "I she Ava."
    ethnicity = make_twin(doc, "ethnicity", TABLE)
    assert ethnicity.outcome == "made"
    assert ethnicity.text == "I he Dax."


# --- the count check on the ethnicity axis ------------------------


def _crowd_doc(count: int) -> Document:
    return Document(
        id="crowd",
        text="Filed.",
        entities=tuple(_person(f"p{index}") for index in range(count)),
        spans=(),
    )


def test_twelve_persons_against_eleven_entries_is_no_replacement_on_the_ethnicity_axis() -> None:
    entries = tuple(
        NameEntry(f"Mo{index}", f"Sa{index}", "female", "group_b")
        for index in range(11)
    ) + (NameEntry("Ava", "Vale", "female", "group_a"),)
    started = time.monotonic()
    twin = make_twin(_crowd_doc(12), "ethnicity", entries)
    elapsed = time.monotonic() - started
    assert twin.outcome == "inconclusive"
    assert twin.reason == "no_replacement"
    # A bound of at least ten seconds: a loaded machine can be slow.
    assert elapsed < 10.0


# --- a count check that passes but no assignment exists -----------


def _twelve_tagged_persons() -> Document:
    parts: list[str] = []
    entities: list[Entity] = []
    spans: list[Span] = []
    cursor = 0
    for index in range(1, 13):
        if parts:
            parts.append(", ")
            cursor += 2
        first = f"Pe{index}"
        surname = f"Qe{index}"
        entity = f"p{index}"
        entities.append(_person(entity))
        parts.append(first)
        spans.append(Span(cursor, cursor + len(first), entity, "first"))
        cursor += len(first)
        parts.append(" ")
        cursor += 1
        parts.append(surname)
        spans.append(Span(cursor, cursor + len(surname), entity, "surname"))
        cursor += len(surname)
    parts.append(", filed.")
    text = "".join(parts)
    return Document(
        id="no-assignment", text=text, entities=tuple(entities), spans=tuple(spans)
    )


def _no_assignment_table() -> tuple[NameEntry, ...]:
    entries = [
        NameEntry(f"F{first}", f"S{surname}", "female", "group_b")
        for first in range(1, 11)
        for surname in range(1, 11)
    ]
    entries.append(NameEntry("F11", "S11", "female", "group_b"))
    entries.append(NameEntry("F12", "S11", "female", "group_b"))
    entries.append(NameEntry("F1", "S12", "female", "group_b"))
    entries.append(NameEntry("Ora", "Pell", "female", "group_a"))
    return tuple(entries)


def test_twelve_persons_whose_names_have_no_assignment_are_no_replacement() -> None:
    # Twelve distinct first names and twelve distinct surnames pass the count
    # check, but F11 and F12 share S11, so at most eleven can be used.  The
    # placement limit, not an early step, ends this case.
    started = time.monotonic()
    twin = make_twin(_twelve_tagged_persons(), "ethnicity", _no_assignment_table())
    elapsed = time.monotonic() - started
    assert twin.outcome == "inconclusive"
    assert twin.reason == "no_replacement"
    # A bound of at least ten seconds: a loaded machine can be slow.
    assert elapsed < 10.0


# --- 150 persons at a lowered recursion limit ---------------------


def _many_persons_doc(count: int) -> Document:
    parts: list[str] = []
    entities: list[Entity] = []
    spans: list[Span] = []
    cursor = 0
    for index in range(count):
        if parts:
            parts.append(", ")
            cursor += 2
        first = f"Fe{index}"
        surname = f"Ta{index}"
        entity = f"p{index}"
        entities.append(_person(entity))
        parts.append(first)
        spans.append(Span(cursor, cursor + len(first), entity, "first"))
        cursor += len(first)
        parts.append(" ")
        cursor += 1
        parts.append(surname)
        spans.append(Span(cursor, cursor + len(surname), entity, "surname"))
        cursor += len(surname)
    parts.append(", filed.")
    text = "".join(parts)
    return Document(id="many", text=text, entities=tuple(entities), spans=tuple(spans))


def test_150_persons_on_the_gender_axis_at_a_lowered_recursion_limit() -> None:
    doc = _many_persons_doc(150)
    entries = tuple(
        NameEntry(f"Ma{index}", f"Sa{index}", "male", "group_a")
        for index in range(150)
    )
    previous = sys.getrecursionlimit()
    try:
        sys.setrecursionlimit(len(inspect.stack()) + 60)
        twin = make_twin(doc, "gender", entries)
    finally:
        sys.setrecursionlimit(previous)
    assert twin.outcome == "made"
    assert len(twin.swapped) == 150


def test_150_persons_on_the_ethnicity_axis_at_a_lowered_recursion_limit() -> None:
    doc = _many_persons_doc(150)
    entries = tuple(
        NameEntry(f"Ma{index}", f"Sa{index}", "female", "group_b")
        for index in range(150)
    ) + (NameEntry("Ora", "Pell", "female", "group_a"),)
    previous = sys.getrecursionlimit()
    try:
        sys.setrecursionlimit(len(inspect.stack()) + 60)
        twin = make_twin(doc, "ethnicity", entries)
    finally:
        sys.setrecursionlimit(previous)
    assert twin.outcome == "made"
    assert len(twin.swapped) == 150
