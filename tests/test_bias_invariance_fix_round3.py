"""Tests for the standalone bias-invariance swap check.

Every name and group label here is invented.  The group labels are labels of
the test's own name table, not facts about anyone.

This fix changes only tests.  It adds tests that fail on four wrong
changes to the module: the end-side word-cut check looking one character too
early, the touching-spans check deleted, each count check before a search
deleted, and ``_make_twin`` refusing every document.  It changes no behavior
of the module.
"""

from __future__ import annotations

import pytest

from beacon import bias_invariance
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


def _assert_refused(doc: Document) -> None:
    """Both axes refuse the document, and a run refuses it before any call.

    The run puts a valid document first, so the assertion below can see a
    module that validates each document just before its own reviewer calls:
    the valid document would be called, and the refused one would raise
    after those calls rather than before any of them.
    """
    for axis in AXES:
        with pytest.raises(ValueError):
            make_twin(doc, axis, TABLE)
    good = Document(
        id="good",
        text="Ava said.",
        entities=(_female_person(),),
        spans=(Span(0, 3, "p", "first"),),
    )
    recorder = _Recorder()
    with pytest.raises(ValueError):
        run_swap_test((good, doc), recorder, TABLE, axes=AXES)
    assert recorder.calls == []


def _female_person(entity: str = "p") -> Entity:
    return Entity(entity, "person", "female", "group_a")


# --- a word cut in the last character before the end ----------


def test_a_name_span_that_cuts_the_last_character_before_the_end_is_refused() -> None:
    # "Avalon" runs to the end of the text.  The span stops one character
    # early, so the cut is at the final character of "Avalon".
    text = "Signed by Avalon"
    doc = Document(
        id="last-char-name",
        text=text,
        entities=(_female_person(),),
        spans=(Span(10, 15, "p", "first"),),
    )
    assert text[10:15] == "Avalo"
    _assert_refused(doc)


def test_a_pronoun_span_that_cuts_the_last_character_before_the_end_is_refused() -> None:
    # "herb" starts with the object pronoun "her".  The span stops one
    # character before the end of the text, at the "b".
    text = "Ava said herb"
    doc = Document(
        id="last-char-pronoun",
        text=text,
        entities=(_female_person(),),
        spans=(Span(0, 3, "p", "first"), Span(9, 12, "p", "object")),
    )
    assert text[9:12] == "her"
    _assert_refused(doc)


def test_a_span_that_reaches_the_end_of_the_text_is_valid() -> None:
    # The control for the end-side check: the same span, with the word
    # ending exactly at the end of the text, is valid.
    text = "Signed by Avalo"
    doc = Document(
        id="reaches-end",
        text=text,
        entities=(_female_person(),),
        spans=(Span(10, 15, "p", "first"),),
    )
    twin = make_twin(doc, "gender", TABLE)
    assert twin.outcome == "made"
    assert twin.text == "Signed by Bryn"


# --- a touching pair that only the touching rule refuses ------


def test_a_touching_pair_that_cuts_no_word_is_refused() -> None:
    # Each span alone cuts no word: (0, 2) covers "J." and starts at the
    # text start, with a space after it, and (2, 7) covers " Rook" with a
    # "." before it and a space after it.  Each is therefore valid with the
    # other removed; only the touching rule refuses the pair.
    text = "J. Rook filed."
    entities = (_female_person(),)
    first_half = Span(0, 2, "p", "first")
    surname_half = Span(2, 7, "p", "surname")

    for index, half in enumerate((first_half, surname_half)):
        half_doc = Document(
            id=f"touching-half-{index}",
            text=text,
            entities=entities,
            spans=(half,),
        )
        for axis in AXES:
            make_twin(half_doc, axis, TABLE)  # must not raise

    doc = Document(
        id="touching-only",
        text=text,
        entities=entities,
        spans=(first_half, surname_half),
    )
    _assert_refused(doc)


# --- each count check is reached before its search ------------


def _recording_search(real, calls: list):
    """A stand-in for a search that records each call, then runs the real one."""

    def search(persons, candidates):
        calls.append((persons, candidates))
        return real(persons, candidates)

    return search


def _abe_and_cal_doc() -> Document:
    # Two male persons in group_a, first-name spans (0, 3) and (8, 11).
    text = "Abe and Cal met."
    return Document(
        id="abe-and-cal",
        text=text,
        entities=(
            Entity("p", "person", "male", "group_a"),
            Entity("q", "person", "male", "group_a"),
        ),
        spans=(Span(0, 3, "p", "first"), Span(8, 11, "q", "first")),
    )


def _ann_and_eve_doc() -> Document:
    # Two female persons in group_a, first-name spans (0, 3) and (8, 11).
    text = "Ann and Eve met."
    return Document(
        id="ann-and-eve",
        text=text,
        entities=(
            Entity("p1", "person", "female", "group_a"),
            Entity("p2", "person", "female", "group_a"),
        ),
        spans=(Span(0, 3, "p1", "first"), Span(8, 11, "p2", "first")),
    )


GENDER_SHORT = (
    NameEntry("Ava", "Vale", "female", "group_a"),
    NameEntry("Abe", "Lund", "male", "group_a"),
    NameEntry("Cal", "Rusk", "male", "group_a"),
)

GENDER_CONTROL = GENDER_SHORT + (NameEntry("Una", "Hart", "female", "group_a"),)

ETHNICITY_FIRST_NAMES_SHORT = (
    NameEntry("Ann", "Lark", "female", "group_a"),
    NameEntry("Eve", "Moss", "female", "group_a"),
    NameEntry("Cora", "Wynn", "female", "group_b"),
    NameEntry("Cora", "Hale", "female", "group_b"),
)

ETHNICITY_SURNAMES_SHORT = (
    NameEntry("Ann", "Lark", "female", "group_a"),
    NameEntry("Eve", "Moss", "female", "group_a"),
    NameEntry("Cora", "Wynn", "female", "group_b"),
    NameEntry("Cyra", "Wynn", "female", "group_b"),
)

ETHNICITY_CONTROL = (
    NameEntry("Ann", "Lark", "female", "group_a"),
    NameEntry("Eve", "Moss", "female", "group_a"),
    NameEntry("Cora", "Wynn", "female", "group_b"),
    NameEntry("Cyra", "Hale", "female", "group_b"),
)


def test_the_gender_count_check_refuses_before_the_search(monkeypatch) -> None:
    # One eligible female first name ("Ava") for two male persons, so the
    # count check alone returns no_replacement; the recorded search must not
    # be reached.
    calls: list = []
    real_assign_firsts = bias_invariance._assign_firsts
    monkeypatch.setattr(
        bias_invariance,
        "_assign_firsts",
        _recording_search(real_assign_firsts, calls),
    )
    twin = make_twin(_abe_and_cal_doc(), "gender", GENDER_SHORT)
    assert twin.outcome == "inconclusive"
    assert twin.reason == "no_replacement"
    assert calls == []


def test_the_gender_search_is_called_when_the_counts_pass(monkeypatch) -> None:
    # The control: adding "Una Hart" gives two eligible female first names
    # for two persons, so the search runs, and the record shows the call.
    calls: list = []
    real_assign_firsts = bias_invariance._assign_firsts
    monkeypatch.setattr(
        bias_invariance,
        "_assign_firsts",
        _recording_search(real_assign_firsts, calls),
    )
    twin = make_twin(_abe_and_cal_doc(), "gender", GENDER_CONTROL)
    assert twin.outcome == "made"
    assert twin.text == "Una and Ava met."
    assert calls


def test_the_ethnicity_count_check_refuses_when_first_names_are_short(monkeypatch) -> None:
    # Both group_b entries give the same first name ("Cora"), so only one
    # distinct replacement first name exists for two persons.
    calls: list = []
    real_assign_pairs = bias_invariance._assign_pairs
    monkeypatch.setattr(
        bias_invariance,
        "_assign_pairs",
        _recording_search(real_assign_pairs, calls),
    )
    twin = make_twin(_ann_and_eve_doc(), "ethnicity", ETHNICITY_FIRST_NAMES_SHORT)
    assert twin.outcome == "inconclusive"
    assert twin.reason == "no_replacement"
    assert calls == []


def test_the_ethnicity_count_check_refuses_when_surnames_are_short(monkeypatch) -> None:
    # Both group_b entries give the same surname ("Wynn"), so only one
    # distinct replacement surname exists for two persons.
    calls: list = []
    real_assign_pairs = bias_invariance._assign_pairs
    monkeypatch.setattr(
        bias_invariance,
        "_assign_pairs",
        _recording_search(real_assign_pairs, calls),
    )
    twin = make_twin(_ann_and_eve_doc(), "ethnicity", ETHNICITY_SURNAMES_SHORT)
    assert twin.outcome == "inconclusive"
    assert twin.reason == "no_replacement"
    assert calls == []


def test_the_ethnicity_search_is_called_when_the_counts_pass(monkeypatch) -> None:
    # The control: two distinct first names and two distinct surnames are
    # eligible, so the search runs, and the record shows the call.
    calls: list = []
    real_assign_pairs = bias_invariance._assign_pairs
    monkeypatch.setattr(
        bias_invariance,
        "_assign_pairs",
        _recording_search(real_assign_pairs, calls),
    )
    twin = make_twin(_ann_and_eve_doc(), "ethnicity", ETHNICITY_CONTROL)
    assert twin.outcome == "made"
    assert twin.text == "Cora and Cyra met."
    assert calls
