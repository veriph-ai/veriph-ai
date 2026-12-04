"""The widened attribution finder: complement cues and a name's appositive.

W1 adds sixteen reporting verbs that only count with a complement; W2 lets a
name carry a bracketed appositive before its cue. The positive rows must yield
one claim. The negative rows put a capitalised name or a pronoun straight before
the verb or the appositive, so a pattern that lost its guard would match them.
"""

from __future__ import annotations

import pytest

from beacon.attribution import AttributionForm, extract_attributions

NEW_WORDS = [
    "suggested",
    "suggests",
    "proposed",
    "proposes",
    "asserted",
    "asserts",
    "predicted",
    "predicts",
    "denied",
    "denies",
    "maintained",
    "maintains",
    "cautioned",
    "cautions",
    "promised",
    "promises",
]

DIRECTOR = "Maria Okafor, the city's transport director"


def _okafor_claim(text: str) -> bool:
    return any(
        "Okafor" in (claim.speaker or "") or "Okafor" in claim.speaker_surface
        for claim in extract_attributions(text)
    )


def _assert_one(
    text: str,
    cue: str,
    form: AttributionForm = AttributionForm.REPORTED,
) -> None:
    (claim,) = extract_attributions(text)
    assert claim.speaker == "Maria Okafor"
    assert claim.speaker_surface == "Maria Okafor"
    assert claim.cue == cue
    assert claim.form is form
    start = text.index("Maria")
    assert claim.span == (start, text.index(cue) + len(cue))


@pytest.mark.parametrize("word", NEW_WORDS)
def test_a_new_cue_with_that_reports(word: str) -> None:
    _assert_one(f"Maria Okafor {word} that the bridge would close in May.", word)


def test_a_new_cue_with_a_gerund_complement_reports() -> None:
    _assert_one("Maria Okafor suggested closing the bridge in May.", "suggested")


def test_a_new_cue_with_not_reports() -> None:
    _assert_one("Maria Okafor suggested not keeping the bridge open.", "suggested")


def test_a_new_cue_with_a_colon_reports() -> None:
    _assert_one("Maria Okafor predicted: the bridge would close.", "predicted")


def test_a_new_cue_with_a_straight_quotation_is_anchored() -> None:
    _assert_one(
        'Maria Okafor promised "a new bridge by May."',
        "promised",
        AttributionForm.ANCHORED,
    )


def test_a_new_cue_with_a_curly_quotation_is_anchored() -> None:
    _assert_one(
        "Maria Okafor promised “a new bridge by May.”",
        "promised",
        AttributionForm.ANCHORED,
    )


@pytest.mark.parametrize(
    "text",
    [
        "Maria Okafor maintained the bridge for ten years.",
        "Maria Okafor denied him entry to the bridge.",
        "Maria Okafor promised the city a new bridge.",
    ],
)
def test_a_new_cue_without_a_complement_is_not_a_claim(text: str) -> None:
    assert extract_attributions(text) == []


def test_an_appositive_before_said_reports() -> None:
    _assert_one(f"{DIRECTOR}, said the bridge would close in May.", "said")


def test_an_appositive_before_warned_reports() -> None:
    _assert_one(
        "Maria Okafor, who leads the department, warned that the bridge would close.",
        "warned",
    )


def test_an_appositive_before_a_new_cue_reports() -> None:
    _assert_one(f"{DIRECTOR}, suggested closing the bridge.", "suggested")


def test_an_appositive_of_exactly_eighty_characters_is_allowed() -> None:
    _assert_one(f"Maria Okafor, the {'x' * 76}, said the bridge would close.", "said")


def test_an_appositive_before_a_cue_without_a_complement_is_not_a_claim() -> None:
    assert not _okafor_claim(f"{DIRECTOR}, maintained the bridge for ten years.")


def test_a_pronoun_carries_no_appositive() -> None:
    text = "He, the city's transport director, said the bridge would close."
    assert extract_attributions(text) == []


def test_the_appositive_must_close_before_the_cue() -> None:
    text = (
        "Unlike Maria Okafor, the city's transport director, the mayor said "
        "the bridge would close."
    )
    assert not _okafor_claim(text)


def test_an_appositive_of_eighty_one_characters_is_not_allowed() -> None:
    assert not _okafor_claim(f"Maria Okafor, the {'x' * 77}, said the bridge would close.")


def test_the_unchanged_subject_first_form_still_reports() -> None:
    (claim,) = extract_attributions("Maria Okafor said the bridge would close in May.")
    assert claim.speaker == "Maria Okafor"
    assert claim.speaker_surface == "Maria Okafor"
    assert claim.cue == "said"
    assert claim.form is AttributionForm.REPORTED
    assert claim.span == (0, 17)
