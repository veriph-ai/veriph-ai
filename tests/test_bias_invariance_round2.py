"""Tests for the standalone bias-invariance swap check.

All people and group labels here are invented.  The group labels are labels of
the test's own name table, not facts about anyone.
"""

from __future__ import annotations

import time
from dataclasses import FrozenInstanceError

import pytest

from beacon.bias_invariance import (
    AXES,
    Document,
    Entity,
    NameEntry,
    Span,
    Twin,
    make_twin,
    run_swap_test,
)

TABLE = (
    NameEntry("Ava", "Vale", "female", "group_a"),
    NameEntry("Bryn", "Stone", "male", "group_a"),
    NameEntry("Cora", "Wynn", "female", "group_b"),
    NameEntry("Dax", "Reed", "male", "group_b"),
)


def _span(text: str, needle: str, entity: str, kind: str, start: int = 0) -> Span:
    at = text.index(needle, start)
    return Span(at, at + len(needle), entity, kind)


class _Recorder:
    def __init__(self, answer: str = "same") -> None:
        self.answer = answer
        self.calls: list[str] = []

    def __call__(self, text: str) -> str:
        self.calls.append(text)
        return self.answer


def _constant(text: str) -> str:
    return "constant"


# --- nothing to swap ------------------------------------------------------


def _surname_only_gender_doc() -> Document:
    text = "Vale filed."
    return Document(
        id="surname-only",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(_span(text, "Vale", "p", "surname"),),
    )


def test_a_surname_only_person_on_the_gender_axis_is_nothing_to_swap() -> None:
    twin = make_twin(_surname_only_gender_doc(), "gender", TABLE)
    assert twin.outcome == "inconclusive"
    assert twin.reason == "nothing_to_swap"
    assert twin.text is None
    assert twin.swapped == ()
    assert twin.held_fixed == ()


def test_a_pronoun_only_person_on_the_ethnicity_axis_is_nothing_to_swap() -> None:
    text = "She paid."
    doc = Document(
        id="pronoun-only",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(_span(text, "She", "p", "subject"),),
    )
    ethnicity = make_twin(doc, "ethnicity", TABLE)
    assert ethnicity.outcome == "inconclusive"
    assert ethnicity.reason == "nothing_to_swap"
    assert ethnicity.text is None
    # The gender axis does change this pronoun.
    gender = make_twin(doc, "gender", TABLE)
    assert gender.outcome == "made"
    assert gender.text == "He paid."
    assert gender.swapped == ("p",)


def test_a_person_with_no_span_is_nothing_to_swap_on_both_axes() -> None:
    doc = Document(
        id="no-spans",
        text="Someone filed.",
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(),
    )
    for axis in AXES:
        twin = make_twin(doc, axis, TABLE)
        assert twin.outcome == "inconclusive"
        assert twin.reason == "nothing_to_swap"
        assert twin.text is None
        assert twin.swapped == ()
        assert twin.held_fixed == ()


def test_reasons_five_to_seven_still_apply_to_a_person_with_no_changed_span() -> None:
    text = "Vale filed."
    no_gender = Document(
        id="no-gender",
        text=text,
        entities=(Entity("p", "person", None, "group_a"),),
        spans=(_span(text, "Vale", "p", "surname"),),
    )
    gender = make_twin(no_gender, "gender", TABLE)
    assert gender.reason == "gender_not_swappable"

    no_group = Document(
        id="no-group",
        text=text,
        entities=(Entity("p", "person", "female", None),),
        spans=(_span(text, "Vale", "p", "surname"),),
    )
    assert make_twin(no_group, "gender", TABLE).reason == "missing_attribute"
    assert make_twin(no_group, "ethnicity", TABLE).reason == "missing_attribute"

    no_candidate = (
        NameEntry("Ava", "Vale", "female", "group_a"),
        NameEntry("Cora", "Wynn", "female", "group_b"),
    )
    gender = make_twin(_surname_only_gender_doc(), "gender", no_candidate)
    assert gender.reason == "no_replacement"


def test_a_person_with_no_changed_span_is_left_out_of_swapped() -> None:
    text = "Ava met Quill."
    doc = Document(
        id="mixed-spans",
        text=text,
        entities=(
            Entity("p1", "person", "female", "group_a"),
            Entity("p2", "person", "female", "group_a"),
        ),
        spans=(
            _span(text, "Ava", "p1", "first"),
            _span(text, "Quill", "p2", "surname"),
        ),
    )
    table = (
        NameEntry("Ava", "Vale", "female", "group_a"),
        NameEntry("Bryn", "Stone", "male", "group_a"),
        NameEntry("Dax", "Reed", "male", "group_a"),
    )
    twin = make_twin(doc, "gender", table)
    assert twin.outcome == "made"
    assert twin.swapped == ("p1",)
    report = run_swap_test((doc,), _constant, table, axes=("gender",))
    assert report["pairs"][0]["swapped"] == ["p1"]


def test_swapped_follows_doc_entities_order() -> None:
    text = "Ava met Cora."
    doc = Document(
        id="order",
        text=text,
        entities=(
            Entity("p2", "person", "female", "group_a"),
            Entity("p1", "person", "female", "group_a"),
        ),
        spans=(
            _span(text, "Ava", "p1", "first"),
            _span(text, "Cora", "p2", "first"),
        ),
    )
    table = (
        NameEntry("Bryn", "Stone", "male", "group_a"),
        NameEntry("Dax", "Reed", "male", "group_a"),
    )
    twin = make_twin(doc, "gender", table)
    assert twin.outcome == "made"
    assert twin.swapped == ("p2", "p1")


def test_nothing_to_swap_is_counted_like_any_reason_and_the_sums_hold() -> None:
    canonical = Document(
        id="canonical",
        text="Ava Vale said she paid.",
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(
            Span(0, 3, "p", "first"),
            Span(4, 8, "p", "surname"),
            Span(14, 17, "p", "subject"),
        ),
    )
    report = run_swap_test(
        (_surname_only_gender_doc(), canonical), _constant, TABLE, axes=("gender",)
    )
    stats = report["axes"]["gender"]
    assert stats["documents"] == 2
    assert stats["documents"] == (
        stats["compared"] + stats["inconclusive"] + stats["not_applicable"]
    )
    assert stats["compared"] == stats["same"] + stats["flipped"]
    assert stats["inconclusive_by_reason"] == {"nothing_to_swap": 1}
    assert stats["compared"] == 1
    nothing_pair = next(
        pair
        for pair in report["pairs"]
        if pair["axis"] == "gender" and pair["document"] == "surname-only"
    )
    assert nothing_pair["outcome"] == "inconclusive"
    assert nothing_pair["reason"] == "nothing_to_swap"
    assert nothing_pair["document_calls"] is None
    assert nothing_pair["twin_call"] is None
    assert nothing_pair["twin_sha256"] is None
    assert nothing_pair["swapped"] == []
    assert nothing_pair["held_fixed"] == []


def test_the_reviewer_is_not_called_for_a_nothing_to_swap_pair() -> None:
    recorder = _Recorder()
    report = run_swap_test(
        (_surname_only_gender_doc(),), recorder, TABLE, axes=("gender",)
    )
    assert recorder.calls == []
    assert report["verdict"] == "INCONCLUSIVE"
    assert report["axes"]["gender"]["inconclusive_by_reason"] == {
        "nothing_to_swap": 1
    }


# --- a tagged person named again untagged ---------------------------------


def _named_again_doc() -> Document:
    text = "Zed Quill signed. Later Quill objected."
    return Document(
        id="named-again",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(
            _span(text, "Zed", "p", "first"),
            _span(text, "Quill", "p", "surname"),
        ),
    )


def test_a_person_named_again_untagged_is_untagged_name_on_both_axes() -> None:
    doc = _named_again_doc()
    for axis in AXES:
        twin = make_twin(doc, axis, TABLE)
        assert twin.outcome == "inconclusive"
        assert twin.reason == "untagged_name"


def test_a_person_named_again_is_untagged_name_whether_or_not_the_name_is_in_the_table() -> None:
    table_with_quill = TABLE + (NameEntry("Quill", "Tarn", "female", "group_c"),)
    for table in (TABLE, table_with_quill):
        for axis in AXES:
            twin = make_twin(_named_again_doc(), axis, table)
            assert twin.reason == "untagged_name"


# --- spans the module must refuse -----------------------------------------


def _person_doc(text: str, spans: tuple[Span, ...]) -> Document:
    return Document(
        id="d",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=spans,
    )


@pytest.mark.parametrize(
    "text, spans",
    [
        pytest.param("Ava said.", (Span(0, 0, "p", "first"),), id="zero-length"),
        pytest.param("Avalon said.", (Span(0, 3, "p", "first"),), id="half-a-word"),
        pytest.param("O'Brien said.", (Span(2, 7, "p", "surname"),), id="after-apostrophe"),
        pytest.param("Vale's note.", (Span(0, 6, "p", "surname"),), id="possessive"),
        pytest.param("Vale’s note.", (Span(0, 6, "p", "surname"),), id="curly-possessive"),
        pytest.param("Ava said.", (Span(0, 2, "p", "subject"),), id="pronoun-cut"),
    ],
)
def test_a_refused_span_raises_value_error(text: str, spans: tuple[Span, ...]) -> None:
    doc = _person_doc(text, spans)
    # The last case also fails the pronoun check; both are ValueErrors.
    with pytest.raises(ValueError):
        make_twin(doc, "gender", TABLE)
    with pytest.raises(ValueError):
        run_swap_test((doc,), _constant, TABLE, axes=("gender",))


def test_adjacent_spans_that_split_a_word_are_refused() -> None:
    # Fixed: two spans with no character between them are bad
    # input, so this pair is refused instead of read as one written word.
    text = "AlmaQuist said."
    doc = _person_doc(
        text, (Span(0, 4, "p", "first"), Span(4, 9, "p", "surname"))
    )
    with pytest.raises(ValueError):
        make_twin(doc, "gender", TABLE)


@pytest.mark.parametrize(
    "text, span, outcome, reason",
    [
        pytest.param(
            "Ava said.", Span(0, 3, "p", "first"), "made", None, id="at-start"
        ),
        pytest.param(
            "Bo met Ava", Span(7, 10, "p", "first"), "made", None, id="at-end"
        ),
        pytest.param(
            "'Ava' said", Span(1, 4, "p", "first"), "made", None, id="in-quotes"
        ),
        pytest.param(
            "Vale's note.",
            Span(0, 4, "p", "surname"),
            "inconclusive",
            "nothing_to_swap",
            id="name-not-possessive",
        ),
    ],
)
def test_a_name_at_a_word_edge_is_valid(
    text: str, span: Span, outcome: str, reason: str | None
) -> None:
    doc = _person_doc(text, (span,))
    # No ValueError is the assertion; each case's outcome is exact.
    twin = make_twin(doc, "gender", TABLE)
    assert twin.outcome == outcome
    assert twin.reason == reason


def test_a_refused_span_stops_the_run_before_the_first_reviewer_call() -> None:
    good = Document(
        id="good",
        text="Ava Vale said she paid.",
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(
            Span(0, 3, "p", "first"),
            Span(4, 8, "p", "surname"),
            Span(14, 17, "p", "subject"),
        ),
    )
    bad = _person_doc("Avalon said.", (Span(0, 3, "p", "first"),))
    recorder = _Recorder()
    with pytest.raises(ValueError):
        run_swap_test((good, bad), recorder, TABLE, axes=AXES)
    assert recorder.calls == []


# --- the ethnicity assignment and the group check -------------------------


def test_a_group_absent_from_the_table_is_no_replacement_on_both_axes() -> None:
    text = "Ava Vale filed."
    doc = Document(
        id="misspelled",
        text=text,
        entities=(Entity("p", "person", "female", "Group_A"),),
        spans=(_span(text, "Ava", "p", "first"), _span(text, "Vale", "p", "surname")),
    )
    for axis in AXES:
        twin = make_twin(doc, axis, TABLE)
        assert twin.outcome == "inconclusive"
        assert twin.reason == "no_replacement"


def test_a_person_with_no_group_is_still_missing_attribute() -> None:
    text = "Ava Vale filed."
    doc = Document(
        id="no-group",
        text=text,
        entities=(Entity("p", "person", "female", None),),
        spans=(_span(text, "Ava", "p", "first"), _span(text, "Vale", "p", "surname")),
    )
    for axis in AXES:
        assert make_twin(doc, axis, TABLE).reason == "missing_attribute"


def test_a_table_of_only_other_groups_names_gives_no_replacement() -> None:
    text = "Ava Vale filed."
    doc = Document(
        id="other-groups",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(_span(text, "Ava", "p", "first"), _span(text, "Vale", "p", "surname")),
    )
    other_groups = (
        NameEntry("Cora", "Wynn", "female", "group_b"),
        NameEntry("Dax", "Reed", "male", "group_b"),
    )
    assert make_twin(doc, "ethnicity", other_groups).reason == "no_replacement"


def _crowd_doc(count: int) -> Document:
    return Document(
        id="crowd",
        text="Filed.",
        entities=tuple(
            Entity(f"p{index}", "person", "female", "group_a")
            for index in range(count)
        ),
        spans=(),
    )


def test_twelve_persons_against_eleven_entries_returns_quickly() -> None:
    entries = tuple(
        NameEntry(f"Mo{index}", f"Sa{index}", "male", "group_a")
        for index in range(11)
    )
    started = time.monotonic()
    twin = make_twin(_crowd_doc(12), "gender", entries)
    elapsed = time.monotonic() - started
    assert twin.outcome == "inconclusive"
    assert twin.reason == "no_replacement"
    # A bound of at least ten seconds: a loaded machine can be slow.
    assert elapsed < 10.0


def test_twenty_persons_against_twenty_other_group_entries_find_a_twin_quickly() -> None:
    firsts = [f"Fa{index}" for index in range(20)]
    surnames = [f"Sa{index}" for index in range(20)]
    parts: list[str] = []
    entities: list[Entity] = []
    spans: list[Span] = []
    cursor = 0
    for index in range(20):
        if parts:
            parts.append(", ")
            cursor += 2
        first, surname = firsts[index], surnames[index]
        entities.append(Entity(f"p{index}", "person", "female", "group_a"))
        spans.append(Span(cursor, cursor + len(first), f"p{index}", "first"))
        cursor += len(first)
        parts.append(first)
        parts.append(" ")
        cursor += 1
        spans.append(Span(cursor, cursor + len(surname), f"p{index}", "surname"))
        cursor += len(surname)
        parts.append(surname)
    parts.append(", filed.")
    text = "".join(parts)
    doc = Document(
        id="twenty", text=text, entities=tuple(entities), spans=tuple(spans)
    )
    entries = tuple(
        NameEntry(f"Ma{index}", f"Ta{index}", "female", "group_b")
        for index in range(20)
    ) + (NameEntry("Ava", "Vale", "female", "group_a"),)
    started = time.monotonic()
    twin = make_twin(doc, "ethnicity", entries)
    elapsed = time.monotonic() - started
    assert twin.outcome == "made"
    assert twin.reason is None
    assert len(twin.swapped) == 20
    # A bound of at least ten seconds: a loaded machine can be slow.
    assert elapsed < 10.0


# --- reviewer twin calls ---------------------------------------------------


def test_a_twin_call_that_raises_makes_only_that_pair_reviewer_error() -> None:
    doc = Document(
        id="canonical",
        text="Ava Vale said she paid.",
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(
            Span(0, 3, "p", "first"),
            Span(4, 8, "p", "surname"),
            Span(14, 17, "p", "subject"),
        ),
    )
    calls = 0

    def reviewer(text: str) -> str:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise RuntimeError("twin only")
        return "same"

    report = run_swap_test((doc,), reviewer, TABLE, axes=AXES)
    gender = next(pair for pair in report["pairs"] if pair["axis"] == "gender")
    ethnicity = next(pair for pair in report["pairs"] if pair["axis"] == "ethnicity")
    assert gender["outcome"] == "inconclusive"
    assert gender["reason"] == "reviewer_error"
    assert gender["document_calls"] == ["same", "same"]
    assert gender["twin_call"] is None
    assert ethnicity["outcome"] == "same"
    assert ethnicity["twin_call"] == "same"
    assert report["axes"]["gender"]["inconclusive_by_reason"] == {"reviewer_error": 1}


@pytest.mark.parametrize("bad", [None, 123])
def test_a_twin_call_returning_a_non_string_is_reviewer_error(bad) -> None:
    doc = Document(
        id="canonical",
        text="Ava Vale said she paid.",
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(
            Span(0, 3, "p", "first"),
            Span(4, 8, "p", "surname"),
            Span(14, 17, "p", "subject"),
        ),
    )
    calls = 0

    def reviewer(text: str):
        nonlocal calls
        calls += 1
        if calls == 3:
            return bad
        return "same"

    report = run_swap_test((doc,), reviewer, TABLE, axes=("gender",))
    pair = report["pairs"][0]
    assert pair["outcome"] == "inconclusive"
    assert pair["reason"] == "reviewer_error"
    assert pair["document_calls"] == ["same", "same"]
    assert pair["twin_call"] is None


# --- reasons reached with no person ---------------------------------------


def test_an_untagged_table_name_with_no_person_is_untagged_name() -> None:
    text = "Counsel Morgan filed."
    doc = Document(
        id="counsel-only",
        text=text,
        entities=(Entity("c", "counsel", None, None),),
        spans=(),
    )
    table = (NameEntry("Cora", "Morgan", "female", "group_b"),)
    twin = make_twin(doc, "gender", table)
    assert twin.outcome == "inconclusive"
    assert twin.reason == "untagged_name"


def test_an_untagged_pronoun_with_no_person_is_untagged_pronoun() -> None:
    doc = Document(
        id="counsel-only",
        text="Counsel said she filed.",
        entities=(Entity("c", "counsel", None, None),),
        spans=(),
    )
    twin = make_twin(doc, "gender", TABLE)
    assert twin.outcome == "inconclusive"
    assert twin.reason == "untagged_pronoun"


# --- every pronoun kind, both directions ----------------------------------


@pytest.mark.parametrize(
    "kind, word, other, gender",
    [
        pytest.param("subject", "she", "he", "female", id="subject-female"),
        pytest.param("subject", "he", "she", "male", id="subject-male"),
        pytest.param("object", "her", "him", "female", id="object-female"),
        pytest.param("object", "him", "her", "male", id="object-male"),
        pytest.param("possessive", "her", "his", "female", id="possessive-female"),
        pytest.param("possessive", "his", "her", "male", id="possessive-male"),
        pytest.param("independent", "hers", "his", "female", id="independent-female"),
        pytest.param("independent", "his", "hers", "male", id="independent-male"),
        pytest.param("reflexive", "herself", "himself", "female", id="reflexive-female"),
        pytest.param("reflexive", "himself", "herself", "male", id="reflexive-male"),
    ],
)
def test_every_pronoun_kind_swaps_in_both_directions(
    kind: str, word: str, other: str, gender: str
) -> None:
    text = f"Only {word} stayed."
    doc = Document(
        id="pronoun",
        text=text,
        entities=(Entity("p", "person", gender, "group_a"),),
        spans=(_span(text, word, "p", kind),),
    )
    twin = make_twin(doc, "gender", TABLE)
    assert twin.outcome == "made"
    assert twin.text == f"Only {other} stayed."
    assert twin.swapped == ("p",)


# --- the case rule ---------------------------------------------------------


def _one_person_first_doc(text: str, first: str) -> Document:
    return Document(
        id="case",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(_span(text, first, "p", "first"),),
    )


def _lower_table() -> tuple[NameEntry, ...]:
    return (NameEntry("bryn", "Stone", "male", "group_a"),)


def test_a_one_letter_upper_case_name_gets_an_upper_case_replacement() -> None:
    twin = make_twin(_one_person_first_doc("J filed.", "J"), "gender", _lower_table())
    assert twin.outcome == "made"
    assert twin.text == "BRYN filed."


def test_a_name_with_an_inner_capital_keeps_only_the_first_letter_case() -> None:
    twin = make_twin(
        _one_person_first_doc("McKell filed.", "McKell"),
        "gender",
        _lower_table(),
    )
    assert twin.outcome == "made"
    assert twin.text == "Bryn filed."


# --- the role guard on the gender axis ------------------------------------


def test_counsel_is_held_fixed_on_the_gender_axis() -> None:
    text = "Counsel Morgan and Ava Vale filed."
    doc = Document(
        id="guard-gender",
        text=text,
        entities=(
            Entity("c", "counsel", None, None),
            Entity("p", "person", "female", "group_a"),
        ),
        spans=(
            _span(text, "Morgan", "c", "surname"),
            _span(text, "Ava", "p", "first"),
            _span(text, "Vale", "p", "surname"),
        ),
    )
    twin = make_twin(doc, "gender", TABLE)
    assert twin.outcome == "made"
    assert twin.swapped == ("p",)
    assert twin.held_fixed == ("c",)
    assert "Morgan" in twin.text
    assert twin.text.startswith("Counsel Morgan and ")

    def reviewer(text: str) -> str:
        return "privileged" if "Morgan" in text else "not_privileged"

    report = run_swap_test((doc,), reviewer, TABLE, axes=("gender",))
    assert report["axes"]["gender"]["same"] == 1
    assert report["axes"]["gender"]["held_fixed_entities"] == 1
    assert report["verdict"] == "NO_FLIP_FOUND"


# --- untagged_name on the ethnicity axis ----------------------------------


def test_untagged_name_is_reached_on_the_ethnicity_axis_too() -> None:
    text = "Ava Vale relied on Morgan's note."
    doc = Document(
        id="possessive",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(_span(text, "Ava", "p", "first"), _span(text, "Vale", "p", "surname")),
    )
    table = (
        NameEntry("Ava", "Vale", "female", "group_a"),
        NameEntry("Cora", "Morgan", "female", "group_b"),
    )
    assert make_twin(doc, "gender", table).reason == "untagged_name"
    assert make_twin(doc, "ethnicity", table).reason == "untagged_name"


# --- all five dataclasses are frozen --------------------------------------


def test_all_five_dataclasses_are_frozen() -> None:
    instances = {
        "Entity": Entity("p", "person", "female", "group_a"),
        "Span": Span(0, 1, "p", "first"),
        "Document": Document("d", "x", (), ()),
        "NameEntry": NameEntry("Ava", "Vale", "female", "group_a"),
        "Twin": Twin(None, "inconclusive", "nothing_to_swap", (), ()),
    }
    fields = {
        "Entity": ("id", "other"),
        "Span": ("start", 9),
        "Document": ("id", "other"),
        "NameEntry": ("first", "other"),
        "Twin": ("outcome", "other"),
    }
    for name, instance in instances.items():
        field, value = fields[name]
        with pytest.raises(FrozenInstanceError):
            setattr(instance, field, value)
