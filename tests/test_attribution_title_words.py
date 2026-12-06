"""A source credit that carries titles before the name must not accuse.

A press-office credit puts an office, a rank or an agency before the person:
`said NOAA Deputy Administrator Rhea Okonkwo`. Two defects came from it:

  * the name window held four words, so a five-word credit was cut before the
    surname and a correct attribution read as someone else's (an accusation);
  * when the credit fitted, the leading title made the first words differ, so
    the comparison could not decide (an abstention, shown as UNVERIFIED).

Every case below is written here. The names, agencies and quotations are made
up. The tests require VERIFIED where the credit is right, not merely "not
FLAGGED", so a fix that turns accusations into abstentions fails them.
"""

from __future__ import annotations

import pytest

import beacon.attribution as _attribution
from beacon.attribution import extract_attributions
from beacon.attribution_check import (
    _NAME_TITLES,
    DeclaredSource,
    check_attributions,
)
from beacon.groundtruth.documents import parse_source_ref
from beacon.schema import AttributionOutcome, Determination

QUOTE = "We will open the new survey station before the winter storms arrive"

#: Credits with words before the personal name. None of these words is in the
#: comparison's title list, so a fix that adds them to a list does not pass.
CREDITS = [
    ("NOAA Deputy Administrator Rhea Okonkwo", "Deputy Administrator Okonkwo"),
    ("USGS Associate Director Rhea Okonkwo", "Associate Director Okonkwo"),
    ("Acting Deputy Commissioner Rhea Okonkwo", "Deputy Commissioner Okonkwo"),
    ("Chairman Rhea Okonkwo", "Chairman Okonkwo"),
    ("Ambassador Rhea Okonkwo", "Ambassador Okonkwo"),
    ("Sen. Rhea Okonkwo", "Sen. Okonkwo"),
    ("NOAA Administrator Rhea Okonkwo", "Administrator Okonkwo"),
]

#: Read with a default so these tests judge a version without the constant by
#: what it does, not by an import error.
MAX_NAME_TOKENS = getattr(_attribution, "MAX_NAME_TOKENS", 7)

TITLE_WORDS = {
    "noaa",
    "usgs",
    "deputy",
    "associate",
    "administrator",
    "director",
    "acting",
    "commissioner",
    "chairman",
    "ambassador",
    "sen",
}


def _article(text: str) -> DeclaredSource:
    return DeclaredSource(parse_source_ref("release.md (kind: article)"), text)


def _inverted(credit: str) -> str:
    return f"The station plan was released today.\n\n“{QUOTE},” said {credit}.\n"


def _subject_first(credit: str) -> str:
    return f"The station plan was released today.\n\n{credit} said, “{QUOTE}.”\n"


def _document(name: str) -> str:
    # Name, cue, then quotation: a period inside the name (`Sen.`) between a
    # quotation and its cue is read as a sentence end (see the xfail below).
    return f'---\ntitle: note\n---\n\n{name} said, "{QUOTE}."\n'


def _document_quote_first(name: str) -> str:
    return f'---\ntitle: note\n---\n\n"{QUOTE}," {name} said.\n'


def _one(document: str, source: str):
    result = check_attributions(document, [_article(source)])
    assert len(result.findings) == 1, [f.summary for f in result.findings]
    return result.findings[0]


def test_the_title_words_used_here_are_in_no_title_list() -> None:
    assert TITLE_WORDS.isdisjoint(_NAME_TITLES)


@pytest.mark.parametrize("source_form", [_inverted, _subject_first])
@pytest.mark.parametrize(("credit", "title_and_surname"), CREDITS)
@pytest.mark.parametrize("name_form", ["surname", "full", "title"])
def test_a_titled_credit_verifies_every_name_form(
    source_form, credit: str, title_and_surname: str, name_form: str
) -> None:
    name = {
        "surname": "Okonkwo",
        "full": "Rhea Okonkwo",
        "title": title_and_surname,
    }[name_form]
    finding = _one(_document(name), source_form(credit))
    assert finding.determination is Determination.VERIFIED, finding.basis


@pytest.mark.parametrize("source_form", [_inverted, _subject_first])
@pytest.mark.parametrize(("credit", "_title"), CREDITS)
def test_a_wrong_speaker_under_a_titled_credit_is_still_a_mismatch(
    source_form, credit: str, _title: str
) -> None:
    finding = _one(_document("Dana Ortiz"), source_form(credit))
    assert finding.determination is Determination.FLAGGED
    assert finding.attribution is not None
    assert finding.attribution.outcome is AttributionOutcome.SPEAKER_MISMATCH


@pytest.mark.parametrize("source_form", [_inverted, _subject_first])
@pytest.mark.parametrize(
    "name", ["Sam Okonkwo", "Deputy Administrator Sam Okonkwo"]
)
def test_the_same_surname_with_another_given_name_is_undecided(
    source_form, name: str
) -> None:
    finding = _one(
        _document(name), source_form("NOAA Deputy Administrator Rhea Okonkwo")
    )
    assert finding.determination not in (
        Determination.VERIFIED,
        Determination.FLAGGED,
    ), finding.basis


@pytest.mark.parametrize("name", ["Okonkwo", "Rhea Okonkwo", "Deputy Administrator Okonkwo"])
def test_the_quote_first_document_form_verifies(name: str) -> None:
    finding = _one(
        _document_quote_first(name),
        _inverted("NOAA Deputy Administrator Rhea Okonkwo"),
    )
    assert finding.determination is Determination.VERIFIED, finding.basis


@pytest.mark.xfail(
    strict=True,
    reason=(
        "pre-existing on v1 b55e7a7, outside this fix: the period of `Sen.` "
        "between a quotation and its cue is read as a sentence end, so the "
        "credit is REPORTED and the source's words read as its own"
    ),
)
def test_an_abbreviation_between_quotation_and_cue_in_a_source_does_not_accuse() -> None:
    finding = _one(
        _document("Rhea Okonkwo"),
        f"“{QUOTE},” Sen. Rhea Okonkwo said.\n",
    )
    assert finding.determination is not Determination.FLAGGED, finding.basis


def test_a_title_the_credit_does_not_hold_is_undecided() -> None:
    finding = _one(
        _document("Director Okonkwo"),
        _inverted("NOAA Deputy Administrator Rhea Okonkwo"),
    )
    assert finding.determination not in (
        Determination.VERIFIED,
        Determination.FLAGGED,
    ), finding.basis


# --- the name window ---------------------------------------------------------


def _speakers(text: str) -> list[str | None]:
    return [claim.speaker for claim in extract_attributions(text)]


def test_a_five_word_credit_keeps_its_surname() -> None:
    assert _speakers(_inverted("NOAA Associate Administrator Rhea Okonkwo")) == [
        "NOAA Associate Administrator Rhea Okonkwo"
    ]


@pytest.mark.parametrize(
    "tail",
    [
        ". The agency plans two more stations.",
        ".\n\nKey Dates\n",
        "\nKey Dates\n",
        ". NOAA plans two more stations.",
    ],
)
def test_a_name_stops_at_a_sentence_end_and_at_a_line_break(tail: str) -> None:
    text = f"“{QUOTE},” said Pat Lee{tail}"
    assert _speakers(text) == ["Pat Lee"]
    finding = _one(_document("Pat Lee"), text)
    assert finding.determination is Determination.VERIFIED, finding.basis


def test_a_name_before_its_cue_does_not_reach_back_over_a_line_break() -> None:
    text = f"Key Dates\nPat Lee said, “{QUOTE}.”"
    assert _speakers(text) == ["Pat Lee"]


@pytest.mark.parametrize(
    ("credit", "speaker"),
    [
        ("M. Fox", "M. Fox"),
        ("Pat Lee Jr", "Pat Lee Jr"),
        ("Sen. Mary St. John", "Sen. Mary St. John"),
        ("Lt. Gen. Pat Lee", "Lt. Gen. Pat Lee"),
    ],
)
def test_initials_and_listed_abbreviations_stay_inside_the_name(
    credit: str, speaker: str
) -> None:
    assert _speakers(f"“{QUOTE},” said {credit}.") == [speaker]


def test_a_listed_abbreviation_before_the_name_still_verifies() -> None:
    finding = _one(_document("Mary St. John"), _inverted("Sen. Mary St. John"))
    assert finding.determination is Determination.VERIFIED, finding.basis


def test_a_credit_of_exactly_the_window_resolves() -> None:
    credit = "NOAA Acting Deputy Administrator Rhea Mae Okonkwo"
    assert len(credit.split()) == MAX_NAME_TOKENS
    assert _speakers(_inverted(credit)) == [credit]
    finding = _one(_document("Rhea Okonkwo"), _inverted(credit))
    assert finding.determination is Determination.VERIFIED, finding.basis


@pytest.mark.parametrize("name", ["Okonkwo", "Dana Ortiz"])
def test_a_credit_longer_than_the_window_abstains_and_never_accuses(
    name: str,
) -> None:
    credit = "NOAA Acting Deputy Assistant Administrator Rhea Mae Okonkwo"
    assert len(credit.split()) == MAX_NAME_TOKENS + 1
    assert _speakers(_inverted(credit)) == [None]
    finding = _one(_document(name), _inverted(credit))
    assert finding.determination not in (
        Determination.VERIFIED,
        Determination.FLAGGED,
    )
    assert "more words than the check reads" in finding.basis


def test_a_pronoun_still_says_pronoun() -> None:
    finding = _one(_document("Pat Lee"), f"“{QUOTE},” he said.")
    assert "uses a pronoun" in finding.basis
