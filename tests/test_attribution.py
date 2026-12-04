"""Attribution-claim enumeration, scored against the five documented failures.

Tier 1.5 finds claims and classifies their form. It does not adjudicate them, so
these tests assert on *recall of the claim* and *correctness of the form*, which
is what determines whether a human ever gets shown the thing.

The five cases are real misattributions from this vault. Case 5 is the one that
matters most for design: it carries no quotation marks, so no quotation-shaped
check can see it, and it is the reason enumeration ships before adjudication.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from beacon.attribution import AttributionForm, extract_attributions, inventory

FIXTURES = Path(__file__).resolve().parent.parent / "evals" / "attribution_fixtures"


def _speakers(text: str) -> set[str]:
    return {c.speaker for c in extract_attributions(text) if c.speaker}


# --- the five documented failures ------------------------------------------


def test_case_1_mccormack_wrong_speaker_is_found_and_anchored():
    text = '"You can show your work," McCormack said, describing what an adjudicator expects.'
    (claim,) = extract_attributions(text)
    assert claim.speaker == "McCormack"
    assert claim.form is AttributionForm.ANCHORED
    assert claim.content == "You can show your work,"
    assert claim.checkable


def test_case_2_ramanathan_absent_content_is_found_and_anchored():
    text = (
        '"we consider ourselves not to be a pure content company… We are a '
        'technology company," Ramanathan said.'
    )
    (claim,) = extract_attributions(text)
    assert claim.speaker == "Ramanathan"
    assert claim.form is AttributionForm.ANCHORED
    assert "pure content company" in claim.content


def test_case_3_weinberg_inverted_clause_is_found():
    text = (
        'Winston Weinberg said the productivity layer "is not going to get '
        'commoditized," which is the bet the application layer is making.'
    )
    claims = extract_attributions(text)
    assert "Winston Weinberg" in {c.speaker for c in claims}
    assert any(c.form is AttributionForm.ANCHORED for c in claims)


def test_case_4_levy_paraphrase_as_verbatim_is_found():
    text = 'According to Levy, the hiring market now resembles "an NBA draft" for legal talent.'
    claims = extract_attributions(text)
    assert "Levy" in {c.speaker for c in claims}
    assert any(c.cue == "according to" for c in claims)


def test_case_5_fox_reported_speech_is_found_despite_having_no_quotation_marks():
    """The motivating defect. No quotation marks anywhere in the sentence."""
    text = (
        "Irving keeps the AI and deletes the firm: its tooling, Fox says, "
        "performs at the level of a strong senior associate, and the model is "
        "built to ship that output with almost no one beneath it."
    )
    (claim,) = extract_attributions(text)
    assert claim.speaker == "Fox"
    assert claim.form is AttributionForm.REPORTED
    assert "performs at the level of a strong senior associate" in claim.content
    # Honest about its own limits: reported speech is inventoried, not checkable.
    assert not claim.checkable


# --- precision --------------------------------------------------------------


def test_sentence_openers_are_not_speakers():
    text = (
        "The report says nothing about coverage. This said more about the market "
        "than about the product. But that was later revised."
    )
    assert _speakers(text) == set()


def test_multi_token_phrase_beginning_with_an_opener_keeps_the_rest():
    text = "The Financial Times reported that the build will run three to four years."
    assert _speakers(text) == {"Financial Times"}


def test_bare_capitalised_subject_after_said_is_not_read_as_a_speaker():
    """`said Beacon should ship` is a reported clause, not an inversion."""
    text = "The analyst said Beacon should ship the verification layer first."
    assert _speakers(text) == set()


def test_inversion_after_a_quotation_is_a_speaker():
    text = '"The costs and limitations now demand more people be added," said Cutter.'
    assert _speakers(text) == {"Cutter"}


def test_pronoun_subject_is_inventoried_but_unresolved():
    text = "He said the productivity layer would hold its margin for another year."
    (claim,) = extract_attributions(text)
    assert claim.speaker is None
    assert claim.speaker_surface == "He"
    assert not claim.resolved
    assert not claim.checkable


def test_dash_attribution_after_a_blockquote():
    text = '> "I hope I have one more revolution left in me." — David Fox'
    assert "David Fox" in _speakers(text)


def test_in_speakers_own_words():
    text = 'In Junestrand\'s words, "the lawyer becomes a work reviewer rather than a work doer."'
    claims = extract_attributions(text)
    assert "Junestrand" in {c.speaker for c in claims}
    assert any(c.form is AttributionForm.ANCHORED for c in claims)


def test_cue_inside_a_quotation_does_not_attribute_that_quotation_to_itself():
    text = 'The opinion reads: "the witness said the door was locked at all times."'
    claims = extract_attributions(text)
    assert all(c.speaker != "The" for c in claims)


# --- inventory --------------------------------------------------------------


def test_inventory_separates_checkable_from_merely_listed():
    text = (
        '"You can show your work," McCormack said. Its tooling, Fox says, '
        "performs at senior-associate level."
    )
    inv = inventory(text)
    assert inv.speakers == ["Fox", "McCormack"]
    assert len(inv.anchored) == 1
    assert len(inv.reported) == 1


def test_five_case_fixture_file_yields_every_named_speaker():
    if not FIXTURES.parent.is_dir():
        pytest.skip("evals/ is not in this tree (a release)")
    text = (FIXTURES / "five-cases.md").read_text(encoding="utf-8")
    found = _speakers(text)
    for expected in ("McCormack", "Ramanathan", "Weinberg", "Levy", "Fox"):
        assert any(expected in name for name in found), f"missed {expected}"


def test_five_case_fixture_file_finds_the_unquoted_fox_claim():
    if not FIXTURES.parent.is_dir():
        pytest.skip("evals/ is not in this tree (a release)")
    text = (FIXTURES / "five-cases.md").read_text(encoding="utf-8")
    fox = [c for c in extract_attributions(text) if c.speaker == "Fox"]
    assert any(c.form is AttributionForm.REPORTED for c in fox)
