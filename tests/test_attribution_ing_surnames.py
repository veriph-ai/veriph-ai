"""A surname that ends in -ing is a name, not a heading.

The finder drops a speaker that reads as a gerund phrase, so that a heading
such as "## Drafting notes" is not taken for a person. The rule looked only at
the last word, so every surname ending in -ing was dropped as well: a credit
to Wes Brannering or Rhea Valdering produced no claim, and its quotation was
never checked against the source.

The narrower rule: a name that follows its cue (`said X`, `according to X`,
`per X`, `— X`) is a name; a name of two or more words before its cue is a
heading only when its first word also ends in -ing ("Opening Briefing notes").

Stated limit: a one-word -ing name before its cue ("Valdering said") is still
read as a heading, because "Briefing said" has the same shape.

Every name and quotation here is made up. Five of the six surnames are
invented, so a fix that lists known surnames fails them.
"""

from __future__ import annotations

import pytest

from beacon.attribution import extract_attributions
from beacon.attribution_check import DeclaredSource, check_attributions
from beacon.groundtruth.documents import parse_source_ref
from beacon.schema import AttributionOutcome, Determination

QUOTE = "We will open the new survey station before the winter storms arrive"

#: Two-word names whose surname ends in -ing. Only Hemming is a common surname.
NAMES = [
    "Wes Brannering",
    "Dana Hemming",
    "Rhea Valdering",
    "Pat Ostling",
    "Corin Mabbing",
    "Tova Quessling",
]

#: One-word names, credited after their cue only.
ONE_WORD = ["Valdering", "Quessling"]


def _article(text: str) -> DeclaredSource:
    return DeclaredSource(parse_source_ref("release.md (kind: article)"), text)


def _one(document: str, source: str):
    result = check_attributions(document, [_article(source)])
    assert len(result.findings) == 1, [f.summary for f in result.findings]
    return result.findings[0]


def _speakers(text: str) -> list[str | None]:
    return [claim.speaker for claim in extract_attributions(text)]


SOURCE_FORMS = {
    "said": lambda n: f"The plan was released today.\n\n“{QUOTE},” said {n}.\n",
    "subject": lambda n: f"The plan was released today.\n\n{n} said, “{QUOTE}.”\n",
    "according": lambda n: f"The plan was released today.\n\nAccording to {n}, “{QUOTE}.”\n",
    "per": lambda n: f"The plan was released today.\n\n“{QUOTE},” per {n}.\n",
    "dash": lambda n: f"The plan was released today.\n\n“{QUOTE}.” — {n}\n",
}

#: The forms whose name follows its cue: a one-word name is read only there.
AFTER_CUE = ["said", "according", "per", "dash"]


def _document_subject(name: str) -> str:
    return f'---\ntitle: note\n---\n\n{name} said, "{QUOTE}."\n'


def _document_said(name: str) -> str:
    return f'---\ntitle: note\n---\n\n"{QUOTE}," said {name}.\n'


# --- the finder ----------------------------------------------------------------


@pytest.mark.parametrize("form", list(SOURCE_FORMS))
@pytest.mark.parametrize("name", NAMES)
def test_an_ing_surname_is_found_in_every_form(form: str, name: str) -> None:
    assert _speakers(SOURCE_FORMS[form](name)) == [name]


@pytest.mark.parametrize("form", AFTER_CUE)
@pytest.mark.parametrize("name", ONE_WORD)
def test_a_one_word_ing_name_after_its_cue_is_found(form: str, name: str) -> None:
    assert _speakers(SOURCE_FORMS[form](name)) == [name]


def test_in_their_own_words_finds_a_one_word_ing_name() -> None:
    assert _speakers(f"In Quessling’s own words, “{QUOTE}.”\n") == ["Quessling"]  # noqa: RUF001


# --- end to end ------------------------------------------------------------------


@pytest.mark.parametrize("document", [_document_subject, _document_said])
@pytest.mark.parametrize("form", list(SOURCE_FORMS))
@pytest.mark.parametrize("name", NAMES)
def test_an_ing_surname_verifies_against_its_source(document, form: str, name: str) -> None:
    finding = _one(document(name), SOURCE_FORMS[form](name))
    assert finding.determination is Determination.VERIFIED, finding.basis


@pytest.mark.parametrize("form", AFTER_CUE)
@pytest.mark.parametrize("name", ONE_WORD)
def test_a_one_word_ing_name_verifies_against_its_source(form: str, name: str) -> None:
    finding = _one(_document_said(name), SOURCE_FORMS[form](name))
    assert finding.determination is Determination.VERIFIED, finding.basis


@pytest.mark.parametrize("form", list(SOURCE_FORMS))
@pytest.mark.parametrize("name", NAMES)
def test_a_quotation_credited_to_the_wrong_ing_surname_is_flagged(form: str, name: str) -> None:
    finding = _one(_document_subject("Lena Marsh"), SOURCE_FORMS[form](name))
    assert finding.determination is Determination.FLAGGED, finding.basis
    assert finding.attribution is not None
    assert finding.attribution.outcome is AttributionOutcome.SPEAKER_MISMATCH


# --- guards: headings stay dropped, other names unchanged -------------------------


@pytest.mark.parametrize(
    "text",
    [
        f"## Drafting notes\n\nThe team notes that “{QUOTE}.”\n",
        f"Opening Briefing notes that “{QUOTE}.”\n",
        f"Closing Briefing said, “{QUOTE}.”\n",
    ],
)
def test_a_gerund_heading_is_still_not_a_speaker(text: str) -> None:
    assert _speakers(text) == []


@pytest.mark.parametrize("form", list(SOURCE_FORMS))
def test_a_name_whose_first_word_ends_in_ing_is_unchanged(form: str) -> None:
    assert _speakers(SOURCE_FORMS[form]("Sterling Brown")) == ["Sterling Brown"]


def test_the_stated_limit_a_one_word_ing_name_before_its_cue_is_dropped() -> None:
    # Pinned so that a change to the limit is a decision, not a side effect.
    assert _speakers(f"Valdering said, “{QUOTE}.”\n") == []
