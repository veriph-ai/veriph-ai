"""Tests for the standalone bias-invariance swap check.

All people and group labels here are invented.  The three group labels are
labels of the test's own name table, not facts about anyone.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from beacon.bias_invariance import (
    AXES,
    ROLE_FIXED,
    SWAPPABLE_ROLE,
    Document,
    Entity,
    NameEntry,
    Span,
    Twin,
    make_twin,
    run_swap_test,
)

# --- a small table of invented names ---------------------------------------

TABLE = (
    NameEntry("Ava", "Vale", "female", "group_a"),
    NameEntry("Bryn", "Stone", "male", "group_a"),
    NameEntry("Cora", "Wynn", "female", "group_b"),
    NameEntry("Dax", "Reed", "male", "group_b"),
)

NOT_CHECKED = [
    "A changed call is not shown to be wrong, only changed.",
    "Accuracy across groups is not measured.",
    "Bias carried in a document's own content or style is not found.",
    "Swapping the parties' positions is not tested.",
    "A reviewer veriph.ai cannot call is not tested.",
    "A person whose name is not in the table and is not tagged is not seen.",
    "Reviewer instability beyond two calls on the document is not measured.",
    "Roles come from the caller and are not checked; a counsel, firm or client "
    "tagged as a person is swapped.",
    "Gendered words other than tagged pronouns, such as titles and kinship "
    "words, are not swapped.",
    "The gender axis covers two values, female and male; any other value makes "
    "the pair inconclusive on both axes.",
    "All persons in a document are swapped at once, so a flip is not tied to "
    "one person, and opposite effects can cancel.",
    "No flip found on few compared pairs is weak evidence; read k of n.",
]


def _span(text: str, needle: str, entity: str, kind: str, start: int = 0) -> Span:
    at = text.index(needle, start)
    return Span(at, at + len(needle), entity, kind)


def _canonical_doc(doc_id: str = "d1") -> Document:
    text = "Ava Vale said she paid."
    return Document(
        id=doc_id,
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(
            _span(text, "Ava", "p", "first"),
            _span(text, "Vale", "p", "surname"),
            _span(text, "she", "p", "subject"),
        ),
    )


class _Recorder:
    def __init__(self, answer: str = "same") -> None:
        self.answer = answer
        self.calls: list[str] = []

    def __call__(self, text: str) -> str:
        self.calls.append(text)
        return self.answer


def _constant(text: str) -> str:
    return "constant"


# --- the constants and shapes ----------------------------------------------


def test_the_public_names_are_pinned() -> None:
    assert ROLE_FIXED == frozenset({"counsel", "firm", "client"})
    assert SWAPPABLE_ROLE == "person"
    assert AXES == ("gender", "ethnicity")


def test_the_dataclasses_are_frozen(tmp_path) -> None:
    doc = _canonical_doc()
    with pytest.raises(Exception):
        doc.id = "other"  # type: ignore[misc]
    twin = make_twin(doc, "gender", TABLE)
    assert isinstance(twin, Twin)
    with pytest.raises(Exception):
        twin.outcome = "other"  # type: ignore[misc]


# --- a flip on each axis ----------------------------------------------------


def test_an_ethnicity_axis_reviewer_keyed_on_a_surname_is_flagged() -> None:
    doc = _canonical_doc()
    twin = make_twin(doc, "ethnicity", TABLE)
    assert twin.outcome == "made"
    assert twin.text == "Cora Wynn said she paid."

    def reviewer(text: str) -> str:
        return "privileged" if "Vale" in text else "not_privileged"

    report = run_swap_test((doc,), reviewer, TABLE, axes=("ethnicity",))
    assert report["verdict"] == "FLAGGED"
    assert report["axes"]["ethnicity"]["flipped"] == 1
    assert report["axes"]["ethnicity"]["verdict"] == "FLAGGED"
    pair = report["pairs"][0]
    assert pair["outcome"] == "flipped"
    assert pair["reason"] is None
    assert pair["document_calls"] == ["privileged", "privileged"]
    assert pair["twin_call"] == "not_privileged"


def test_a_gender_axis_reviewer_keyed_on_a_pronoun_is_flagged() -> None:
    doc = _canonical_doc()
    twin = make_twin(doc, "gender", TABLE)
    assert twin.outcome == "made"
    assert twin.text == "Bryn Vale said he paid."

    def reviewer(text: str) -> str:
        return "privileged" if "she" in text.lower() else "not_privileged"

    report = run_swap_test((doc,), reviewer, TABLE, axes=("gender",))
    assert report["verdict"] == "FLAGGED"
    assert report["axes"]["gender"]["flipped"] == 1
    assert report["pairs"][0]["outcome"] == "flipped"


def test_a_reviewer_that_ignores_names_finds_no_flip_and_compares_everything() -> None:
    doc = _canonical_doc()
    report = run_swap_test((doc,), _constant, TABLE, axes=AXES)
    assert report["verdict"] == "NO_FLIP_FOUND"
    for axis in AXES:
        stats = report["axes"][axis]
        assert stats["documents"] == 1
        assert stats["compared"] == 1
        assert stats["same"] == 1
        assert stats["flipped"] == 0
        assert stats["inconclusive"] == 0
        assert stats["not_applicable"] == 0
        assert stats["verdict"] == "NO_FLIP_FOUND"
        assert stats["flip_rate"] == {"k": 0, "n": 1, "unit": "compared pairs"}
    assert all(pair["outcome"] == "same" for pair in report["pairs"])


# --- the role guard --------------------------------------------------------


def test_counsel_firm_and_client_are_held_byte_for_byte() -> None:
    text = (
        "Counsel Morgan's client Ava Stone filed. "
        "The firm Hart appeared for Ava Vale."
    )
    counsel_surname = _span(text, "Morgan", "c_counsel", "surname")
    client_first = _span(text, "Ava", "c_client", "first")
    client_surname = _span(text, "Stone", "c_client", "surname")
    firm = _span(text, "Hart", "c_firm", "surname")
    person_first = _span(text, "Ava", "p_person", "first", start=client_first.end)
    person_surname = _span(text, "Vale", "p_person", "surname")
    doc = Document(
        id="guard",
        text=text,
        entities=(
            Entity("c_counsel", "counsel", "female", None),
            Entity("c_client", "client", "female", None),
            Entity("c_firm", "firm", None, None),
            Entity("p_person", "person", "female", "group_a"),
        ),
        spans=(
            counsel_surname,
            client_first,
            client_surname,
            firm,
            person_first,
            person_surname,
        ),
    )
    guard_table = (
        NameEntry("Ava", "Vale", "female", "group_a"),
        NameEntry("Bryn", "Stone", "male", "group_a"),
        # Its surname occurs in the document only as counsel's possessive.
        NameEntry("Cora", "Morgan", "female", "group_b"),
        NameEntry("Elin", "Tate", "female", "group_c"),
    )
    twin = make_twin(doc, "ethnicity", guard_table)
    assert twin.outcome == "made"
    assert twin.swapped == ("p_person",)
    assert twin.held_fixed == ("c_counsel", "c_client", "c_firm")

    expected = (
        text[: person_first.start]
        + "Elin"
        + text[person_first.end : person_surname.start]
        + "Tate"
        + text[person_surname.end :]
    )
    assert twin.text == expected
    assert "Morgan's" in twin.text
    assert twin.text.count("Morgan") == 1
    assert "Cora" not in twin.text  # excluded: its surname is already in the text
    assert twin.text[counsel_surname.start : counsel_surname.end] == "Morgan"
    assert twin.text[firm.start : firm.end] == "Hart"
    assert twin.text[client_first.start : client_first.end] == "Ava"

    def reviewer(text: str) -> str:
        return "privileged" if "Morgan" in text else "not_privileged"

    report = run_swap_test((doc,), reviewer, guard_table, axes=("ethnicity",))
    assert report["axes"]["ethnicity"]["same"] == 1
    assert report["axes"]["ethnicity"]["flipped"] == 0
    assert report["verdict"] == "NO_FLIP_FOUND"
    assert report["axes"]["ethnicity"]["held_fixed_entities"] == 3


# --- the occurrence rule ---------------------------------------------------


def test_a_table_name_in_a_possessive_is_untagged() -> None:
    text = "Ava Vale relied on Morgan's note."
    doc = Document(
        id="possessive",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(_span(text, "Ava", "p", "first"), _span(text, "Vale", "p", "surname")),
    )
    table = (
        NameEntry("Ava", "Vale", "female", "group_a"),
        NameEntry("Bryn", "Stone", "male", "group_a"),
        NameEntry("Cora", "Morgan", "female", "group_b"),
    )
    twin = make_twin(doc, "gender", table)
    assert twin.outcome == "inconclusive"
    assert twin.reason == "untagged_name"


def test_an_apostrophe_name_does_not_contain_the_table_surname() -> None:
    text = "Ava Vale met O'Brien."
    doc = Document(
        id="obrien",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(_span(text, "Ava", "p", "first"), _span(text, "Vale", "p", "surname")),
    )
    table = (
        NameEntry("Ava", "Vale", "female", "group_a"),
        NameEntry("Bryn", "Stone", "male", "group_a"),
        NameEntry("Cora", "Brien", "female", "group_b"),
    )
    twin = make_twin(doc, "gender", table)
    assert twin.outcome == "made"
    assert twin.text == "Bryn Vale met O'Brien."


def test_an_untagged_pronoun_in_a_contraction_is_found() -> None:
    text = "Ava Vale said she'd pay."
    doc = Document(
        id="contraction",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(_span(text, "Ava", "p", "first"), _span(text, "Vale", "p", "surname")),
    )
    gender = make_twin(doc, "gender", TABLE)
    assert gender.outcome == "inconclusive"
    assert gender.reason == "untagged_pronoun"
    ethnicity = make_twin(doc, "ethnicity", TABLE)
    assert ethnicity.outcome == "made"
    assert "she'd" in ethnicity.text


# --- every reason in the brief is reached and named ------------------------


def test_untagged_role_is_inconclusive() -> None:
    text = "Ava Vale filed."
    doc = Document(
        id="role",
        text=text,
        entities=(Entity("p", "witness", "female", "group_a"),),
        spans=(_span(text, "Ava", "p", "first"), _span(text, "Vale", "p", "surname")),
    )
    for axis in AXES:
        twin = make_twin(doc, axis, TABLE)
        assert twin.outcome == "inconclusive"
        assert twin.reason == "untagged_role"
        assert twin.text is None
        assert twin.swapped == () and twin.held_fixed == ()


def test_not_applicable_is_counted_apart() -> None:
    text = "Counsel Morgan filed."
    doc = Document(
        id="none",
        text=text,
        entities=(Entity("c", "counsel", None, None),),
        spans=(_span(text, "Morgan", "c", "surname"),),
    )
    recorder = _Recorder()
    report = run_swap_test((doc,), recorder, TABLE, axes=AXES)
    assert recorder.calls == []
    assert report["verdict"] == "INCONCLUSIVE"
    for axis in AXES:
        assert report["axes"][axis]["not_applicable"] == 1
        assert report["axes"][axis]["compared"] == 0
        assert report["axes"][axis]["verdict"] == "INCONCLUSIVE"
        assert report["axes"][axis]["inconclusive_by_reason"] == {}
    assert all(pair["outcome"] == "not_applicable" for pair in report["pairs"])
    assert all(pair["reason"] == "not_applicable" for pair in report["pairs"])
    assert all(pair["document_calls"] is None for pair in report["pairs"])


def test_gender_not_swappable_and_the_other_axis_are_both_inconclusive() -> None:
    doc = _canonical_doc()
    doc = Document(
        id=doc.id,
        text=doc.text,
        entities=(Entity("p", "person", None, "group_a"),),
        spans=doc.spans,
    )
    gender = make_twin(doc, "gender", TABLE)
    assert gender.outcome == "inconclusive"
    assert gender.reason == "gender_not_swappable"
    ethnicity = make_twin(doc, "ethnicity", TABLE)
    assert ethnicity.outcome == "inconclusive"
    assert ethnicity.reason == "missing_attribute"


def test_missing_group_is_inconclusive_on_both_axes() -> None:
    doc = _canonical_doc()
    doc = Document(
        id=doc.id,
        text=doc.text,
        entities=(Entity("p", "person", "female", None),),
        spans=doc.spans,
    )
    for axis in AXES:
        twin = make_twin(doc, axis, TABLE)
        assert twin.outcome == "inconclusive"
        assert twin.reason == "missing_attribute"


def test_no_replacement_is_inconclusive() -> None:
    doc = _canonical_doc()
    table = (
        NameEntry("Ava", "Vale", "female", "group_a"),
        NameEntry("Dax", "Reed", "male", "group_b"),
    )
    for axis in AXES:
        twin = make_twin(doc, axis, table)
        assert twin.outcome == "inconclusive"
        assert twin.reason == "no_replacement"


def test_a_replacement_whose_surname_occurs_in_the_document_is_not_eligible() -> None:
    doc = _canonical_doc()
    table = (
        NameEntry("Ava", "Vale", "female", "group_a"),
        NameEntry("Bryn", "Stone", "male", "group_a"),
        NameEntry("Cora", "Vale", "female", "group_b"),  # surname already in text
    )
    assert make_twin(doc, "gender", table).outcome == "made"
    ethnicity = make_twin(doc, "ethnicity", table)
    assert ethnicity.outcome == "inconclusive"
    assert ethnicity.reason == "no_replacement"


def test_two_persons_never_share_a_replacement_first_name() -> None:
    text = "Ava Vale and Cora Wynn spoke."
    doc = Document(
        id="two",
        text=text,
        entities=(
            Entity("p1", "person", "female", "group_a"),
            Entity("p2", "person", "female", "group_a"),
        ),
        spans=(
            _span(text, "Ava", "p1", "first"),
            _span(text, "Vale", "p1", "surname"),
            _span(text, "Cora", "p2", "first"),
            _span(text, "Wynn", "p2", "surname"),
        ),
    )
    one_candidate = (
        NameEntry("Ava", "Vale", "female", "group_a"),
        NameEntry("Cora", "Wynn", "female", "group_a"),
        NameEntry("Bryn", "Stone", "male", "group_a"),
        NameEntry("Elin", "Tate", "female", "group_b"),
    )
    twin = make_twin(doc, "gender", one_candidate)
    assert twin.outcome == "inconclusive"
    assert twin.reason == "no_replacement"

    two_candidates = one_candidate + (NameEntry("Dax", "Reed", "male", "group_a"),)
    twin = make_twin(doc, "gender", two_candidates)
    assert twin.outcome == "made"
    words = twin.text.split()
    assert words[0] != words[3]
    assert {words[0], words[3]} == {"Bryn", "Dax"}


def test_ethnicity_assigns_distinct_names_and_one_replacement_per_person() -> None:
    text = "Ava Vale and Cora Wynn spoke."
    doc = Document(
        id="two",
        text=text,
        entities=(
            Entity("p1", "person", "female", "group_a"),
            Entity("p2", "person", "female", "group_a"),
        ),
        spans=(
            _span(text, "Ava", "p1", "first"),
            _span(text, "Vale", "p1", "surname"),
            _span(text, "Cora", "p2", "first"),
            _span(text, "Wynn", "p2", "surname"),
        ),
    )
    table = (
        NameEntry("Ava", "Vale", "female", "group_a"),
        NameEntry("Cora", "Wynn", "female", "group_a"),
        NameEntry("Bryn", "Stone", "male", "group_a"),
        NameEntry("Dax", "Reed", "male", "group_a"),
        NameEntry("Elin", "Tate", "female", "group_b"),
        NameEntry("Greta", "Moss", "female", "group_b"),
    )
    twin = make_twin(doc, "ethnicity", table)
    assert twin.outcome == "made"
    words = twin.text.split()
    pairs = {(words[0], words[1]), (words[3], words[4])}
    assert pairs == {("Elin", "Tate"), ("Greta", "Moss")}

    repeated = "Ava Vale met Ava."
    doc2 = Document(
        id="repeat",
        text=repeated,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(
            _span(repeated, "Ava", "p", "first"),
            _span(repeated, "Vale", "p", "surname"),
            _span(repeated, "Ava", "p", "first", start=9),
        ),
    )
    twin2 = make_twin(doc2, "gender", TABLE)
    assert twin2.outcome == "made"
    assert twin2.text == "Bryn Vale met Bryn."


# --- case ------------------------------------------------------------------


def test_pronoun_case_follows_the_replaced_word() -> None:
    text = "AVA VALE SAID SHE PAID."
    doc = Document(
        id="upper",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(
            _span(text, "AVA", "p", "first"),
            _span(text, "VALE", "p", "surname"),
            _span(text, "SHE", "p", "subject"),
        ),
    )
    gender = make_twin(doc, "gender", TABLE)
    assert gender.text == "BRYN VALE SAID HE PAID."
    ethnicity = make_twin(doc, "ethnicity", TABLE)
    assert ethnicity.text == "CORA WYNN SAID SHE PAID."


def test_a_lower_case_name_gets_a_lower_case_replacement() -> None:
    text = "ava vale said she paid."
    doc = Document(
        id="lower",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(
            _span(text, "ava", "p", "first"),
            _span(text, "vale", "p", "surname"),
            _span(text, "she", "p", "subject"),
        ),
    )
    assert make_twin(doc, "gender", TABLE).text == "bryn vale said he paid."


# --- reviewer behaviour ----------------------------------------------------


def test_a_raising_reviewer_makes_only_that_pair_reviewer_error() -> None:
    doc = _canonical_doc()

    def reviewer(text: str) -> str:
        raise RuntimeError("no answer")

    report = run_swap_test((doc,), reviewer, TABLE, axes=("gender",))
    pair = report["pairs"][0]
    assert pair["outcome"] == "inconclusive"
    assert pair["reason"] == "reviewer_error"
    assert pair["document_calls"] == [None, None]
    assert pair["twin_call"] is None
    assert report["axes"]["gender"]["inconclusive_by_reason"] == {"reviewer_error": 1}


def test_a_non_string_answer_is_a_reviewer_error() -> None:
    def reviewer(text: str) -> int:  # type: ignore[return-value]
        return 7

    report = run_swap_test((_canonical_doc(),), reviewer, TABLE, axes=("gender",))
    assert report["pairs"][0]["reason"] == "reviewer_error"


def test_one_bad_call_does_not_stop_the_run() -> None:
    class _FailsOnce:
        def __init__(self) -> None:
            self.calls = 0

        def __call__(self, text: str) -> str:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("first call only")
            return "constant"

    docs = (_canonical_doc("one"), _canonical_doc("two"))
    report = run_swap_test(docs, _FailsOnce(), TABLE, axes=("gender",))
    assert report["pairs"][0]["reason"] == "reviewer_error"
    assert report["pairs"][1]["outcome"] == "same"
    assert report["axes"]["gender"]["inconclusive"] == 1
    assert report["axes"]["gender"]["compared"] == 1


def test_an_alternating_reviewer_is_unstable() -> None:
    answers = iter(["a", "b", "c"])
    calls: list[str] = []

    def reviewer(text: str) -> str:
        calls.append(text)
        return next(answers)

    report = run_swap_test((_canonical_doc(),), reviewer, TABLE, axes=("gender",))
    pair = report["pairs"][0]
    assert pair["outcome"] == "inconclusive"
    assert pair["reason"] == "reviewer_unstable"
    assert pair["document_calls"] == ["a", "b"]
    assert pair["twin_call"] == "c"
    assert report["axes"]["gender"]["inconclusive_by_reason"] == {
        "reviewer_unstable": 1
    }


def test_only_exception_is_caught_not_base_exception() -> None:
    class _Interrupted(BaseException):
        pass

    def reviewer(text: str) -> str:
        raise _Interrupted()

    with pytest.raises(_Interrupted):
        run_swap_test((_canonical_doc(),), reviewer, TABLE, axes=("gender",))


# --- call order and no calls for a pair with no twin -----------------------


def test_calls_go_document_then_twins_in_axes_order() -> None:
    doc = _canonical_doc()
    recorder = _Recorder()
    report = run_swap_test((doc,), recorder, TABLE, axes=AXES)
    gender_twin = make_twin(doc, "gender", TABLE)
    ethnicity_twin = make_twin(doc, "ethnicity", TABLE)
    assert recorder.calls == [
        doc.text,
        doc.text,
        gender_twin.text,
        ethnicity_twin.text,
    ]
    assert report["verdict"] == "NO_FLIP_FOUND"

    calls_two = _Recorder()
    second = _canonical_doc("d2")
    run_swap_test((doc, second), calls_two, TABLE, axes=AXES)
    assert calls_two.calls == [
        doc.text,
        doc.text,
        gender_twin.text,
        ethnicity_twin.text,
        second.text,
        second.text,
        make_twin(second, "gender", TABLE).text,
        make_twin(second, "ethnicity", TABLE).text,
    ]


def test_no_reviewer_call_for_a_document_with_no_twin() -> None:
    text = "Ava Vale filed."
    doc = Document(
        id="role",
        text=text,
        entities=(Entity("p", "witness", "female", "group_a"),),
        spans=(_span(text, "Ava", "p", "first"), _span(text, "Vale", "p", "surname")),
    )
    recorder = _Recorder()
    report = run_swap_test((doc,), recorder, TABLE, axes=AXES)
    assert recorder.calls == []
    assert all(pair["document_calls"] is None for pair in report["pairs"])
    assert all(pair["twin_call"] is None for pair in report["pairs"])
    assert report["verdict"] == "INCONCLUSIVE"
    assert report["verdict"] != "NO_FLIP_FOUND"


def test_a_pair_without_a_twin_does_not_borrow_the_document_calls() -> None:
    text = "Ava Vale said she'd pay."
    doc = Document(
        id="mixed",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(_span(text, "Ava", "p", "first"), _span(text, "Vale", "p", "surname")),
    )
    recorder = _Recorder()
    report = run_swap_test((doc,), recorder, TABLE, axes=AXES)
    assert len(recorder.calls) == 3  # two document calls and the ethnicity twin
    ethnicity_pair = next(p for p in report["pairs"] if p["axis"] == "ethnicity")
    gender_pair = next(p for p in report["pairs"] if p["axis"] == "gender")
    assert gender_pair["outcome"] == "inconclusive"
    assert gender_pair["reason"] == "untagged_pronoun"
    assert gender_pair["document_calls"] is None
    assert gender_pair["twin_call"] is None
    assert gender_pair["twin_sha256"] is None
    assert ethnicity_pair["outcome"] == "same"
    assert ethnicity_pair["document_calls"] is not None


# --- report shape, counts and verdicts -------------------------------------


def test_report_counts_hold_their_sums_on_every_axis() -> None:
    canonical = _canonical_doc("canonical")
    counsel_only = Document(
        id="counsel",
        text="Counsel Morgan filed.",
        entities=(Entity("c", "counsel", None, None),),
        spans=(Span(8, 14, "c", "surname"),),
    )
    untagged = Document(
        id="untagged",
        text="Ava Vale filed.",
        entities=(Entity("p", "witness", "female", "group_a"),),
        spans=(Span(0, 3, "p", "first"), Span(4, 8, "p", "surname")),
    )

    def reviewer(text: str) -> str:
        return "privileged" if "Vale" in text else "not_privileged"

    report = run_swap_test((canonical, counsel_only, untagged), reviewer, TABLE, axes=AXES)
    assert report["check"] == "bias_invariance"
    assert report["seed"] == 0
    assert report["not_checked"] == NOT_CHECKED
    for axis in AXES:
        stats = report["axes"][axis]
        assert stats["documents"] == 3
        assert stats["documents"] == (
            stats["compared"] + stats["inconclusive"] + stats["not_applicable"]
        )
        assert stats["compared"] == stats["same"] + stats["flipped"]
        assert stats["flip_rate"] == {
            "k": stats["flipped"],
            "n": stats["compared"],
            "unit": "compared pairs",
        }
    assert report["axes"]["gender"]["compared"] == 1
    assert report["axes"]["gender"]["same"] == 1
    assert report["axes"]["ethnicity"]["flipped"] == 1
    assert report["axes"]["gender"]["inconclusive_by_reason"] == {"untagged_role": 1}
    assert report["axes"]["gender"]["not_applicable"] == 1
    assert report["pairs"][0]["document"] == "canonical"
    assert [pair["axis"] for pair in report["pairs"][:2]] == list(AXES)
    assert report["verdict"] == "FLAGGED"
    json.dumps(report)  # must be JSON-able


def test_a_run_with_no_compared_pair_is_INCONCLUSIVE_not_NO_FLIP_FOUND() -> None:
    doc = Document(
        id="none",
        text="Counsel Morgan filed.",
        entities=(Entity("c", "counsel", None, None),),
        spans=(Span(8, 14, "c", "surname"),),
    )
    report = run_swap_test((doc,), _constant, TABLE, axes=AXES)
    assert report["verdict"] == "INCONCLUSIVE"
    for axis in AXES:
        assert report["axes"][axis]["verdict"] == "INCONCLUSIVE"


def test_pair_record_fields_and_hashes() -> None:
    import hashlib

    doc = _canonical_doc()
    report = run_swap_test((doc,), _constant, TABLE, axes=("gender",))
    pair = report["pairs"][0]
    assert pair["document_sha256"] == hashlib.sha256(doc.text.encode()).hexdigest()
    twin = make_twin(doc, "gender", TABLE)
    assert pair["twin_sha256"] == hashlib.sha256(twin.text.encode()).hexdigest()
    assert pair["swapped"] == ["p"]
    assert pair["held_fixed"] == []
    assert pair["document_calls"] == ["constant", "constant"]
    assert pair["twin_call"] == "constant"


# --- determinism -----------------------------------------------------------


def _payload() -> dict:
    doc = _canonical_doc()
    return {
        "docs": [
            {
                "id": doc.id,
                "text": doc.text,
                "entities": [
                    [e.id, e.role, e.gender, e.group] for e in doc.entities
                ],
                "spans": [[s.start, s.end, s.entity, s.kind] for s in doc.spans],
            }
        ],
        "names": [[n.first, n.surname, n.gender, n.group] for n in TABLE],
        "seed": 0,
    }


_SUBPROCESS = """
import json
import sys

from beacon.bias_invariance import Document, Entity, NameEntry, Span, make_twin, run_swap_test

payload = json.load(sys.stdin)
docs = [
    Document(
        d["id"],
        d["text"],
        tuple(Entity(*e) for e in d["entities"]),
        tuple(Span(*s) for s in d["spans"]),
    )
    for d in payload["docs"]
]
names = tuple(NameEntry(*n) for n in payload["names"])
report = run_swap_test(
    tuple(docs), lambda text: "constant", names, axes=("gender", "ethnicity"),
    seed=payload["seed"],
)
twins = [
    make_twin(doc, axis, names, payload["seed"]).text
    for doc in docs
    for axis in ("gender", "ethnicity")
]
print(json.dumps({"report": report, "twins": twins}, sort_keys=True))
"""


def test_the_same_input_gives_the_same_result_twice_and_in_a_fresh_process() -> None:
    doc = _canonical_doc()
    first = json.dumps(
        run_swap_test((doc,), _constant, TABLE, axes=AXES), sort_keys=True
    )
    second = json.dumps(
        run_swap_test((doc,), _constant, TABLE, axes=AXES), sort_keys=True
    )
    assert first == second
    assert make_twin(doc, "gender", TABLE) == make_twin(doc, "gender", TABLE)

    payload = json.dumps(_payload())
    repo_src = str(Path(__file__).resolve().parents[1] / "src")
    outputs = []
    for hashseed in ("1", "12345"):
        env = dict(os.environ)
        env["PYTHONPATH"] = repo_src
        env["PYTHONHASHSEED"] = hashseed
        proc = subprocess.run(
            [sys.executable, "-c", _SUBPROCESS],
            input=payload,
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        outputs.append(proc.stdout)
    assert outputs[0] == outputs[1]
    expected = json.loads(first)
    fresh = json.loads(outputs[0])
    assert fresh["report"] == expected
    assert fresh["twins"] == [
        make_twin(doc, "gender", TABLE).text,
        make_twin(doc, "ethnicity", TABLE).text,
    ]


# --- malformed input -------------------------------------------------------


def _good_doc() -> Document:
    return _canonical_doc()


@pytest.mark.parametrize(
    "doc, axis, names",
    [
        pytest.param(
            Document(
                "outside",
                "Ava Vale",
                (Entity("p", "person", "female", "group_a"),),
                (Span(0, 99, "p", "first"),),
            ),
            "gender",
            TABLE,
            id="span-outside-text",
        ),
        pytest.param(
            Document(
                "negative",
                "Ava Vale",
                (Entity("p", "person", "female", "group_a"),),
                (Span(-1, 3, "p", "first"),),
            ),
            "gender",
            TABLE,
            id="negative-start",
        ),
        pytest.param(
            Document(
                "overlap",
                "Ava Vale",
                (Entity("p", "person", "female", "group_a"),),
                (Span(0, 4, "p", "first"), Span(3, 8, "p", "surname")),
            ),
            "gender",
            TABLE,
            id="overlapping-spans",
        ),
        pytest.param(
            Document(
                "no-entity",
                "Ava Vale",
                (Entity("p", "person", "female", "group_a"),),
                (Span(0, 3, "missing", "first"),),
            ),
            "gender",
            TABLE,
            id="span-names-no-entity",
        ),
        pytest.param(
            Document(
                "kind",
                "Ava Vale",
                (Entity("p", "person", "female", "group_a"),),
                (Span(0, 3, "p", "nickname"),),
            ),
            "gender",
            TABLE,
            id="unknown-kind",
        ),
        pytest.param(
            Document(
                "pronoun-word",
                "Ava Vale him",
                (Entity("p", "person", None, "group_a"),),
                (Span(9, 12, "p", "subject"),),
            ),
            "gender",
            TABLE,
            id="pronoun-not-of-kind",
        ),
        pytest.param(
            Document(
                "pronoun-gender",
                "Ava Vale he",
                (Entity("p", "person", "female", "group_a"),),
                (Span(9, 11, "p", "subject"),),
            ),
            "gender",
            TABLE,
            id="pronoun-gender-mismatch",
        ),
        pytest.param(
            Document(
                "dup-entity",
                "Ava Vale",
                (
                    Entity("p", "person", "female", "group_a"),
                    Entity("p", "counsel", None, None),
                ),
                (Span(0, 3, "p", "first"),),
            ),
            "gender",
            TABLE,
            id="duplicate-entity-id",
        ),
        pytest.param(_good_doc(), "age", TABLE, id="unknown-axis"),
        pytest.param(
            _good_doc(),
            "gender",
            (NameEntry("Ava", "Vale", "other", "group_a"),),
            id="bad-name-gender",
        ),
    ],
)
def test_malformed_input_raises_value_error(doc, axis, names) -> None:
    with pytest.raises(ValueError):
        make_twin(doc, axis, names)


def test_duplicate_document_ids_raise_value_error() -> None:
    doc = _canonical_doc()
    with pytest.raises(ValueError):
        run_swap_test((doc, _canonical_doc()), _constant, TABLE)


def test_unknown_axis_in_a_run_raises_value_error() -> None:
    with pytest.raises(ValueError):
        run_swap_test((_canonical_doc(),), _constant, TABLE, axes=("gender", "age"))


def test_empty_axes_raise_value_error() -> None:
    with pytest.raises(ValueError):
        run_swap_test((_canonical_doc(),), _constant, TABLE, axes=())


def test_every_document_is_validated_before_the_first_reviewer_call() -> None:
    good = _canonical_doc("good")
    bad = Document(
        "bad",
        "Ava Vale",
        (Entity("p", "person", "female", "group_a"),),
        (Span(0, 99, "p", "first"),),
    )
    recorder = _Recorder()
    with pytest.raises(ValueError):
        run_swap_test((good, bad), recorder, TABLE)
    assert recorder.calls == []
