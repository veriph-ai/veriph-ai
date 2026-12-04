"""The sentence splitter keeps the forms the Indigo narrowing dropped (decided 2026-10-13).
Forms only: name matching stays narrowed."""
import pytest

from beacon import extract as E
from beacon.case_name_abbreviations import ABBREVIATIONS, is_abbreviation


def test_splitter_only_forms_are_not_in_the_name_table() -> None:
    assert not E._SPLITTER_ONLY_FORMS & set(ABBREVIATIONS)
    assert not E._SPLITTER_ONLY_FORMS & E._BY_NEED_ABBREV


@pytest.mark.parametrize("form", ["Gov.", "Rep.", "Prof.", "Supt.", "Pres.", "Profs."])
def test_a_dropped_form_is_not_a_sentence_end(form: str) -> None:
    text = f"Smith v. Ill. {form}"
    assert not E._is_sentence_boundary(text, len(text))


@pytest.mark.parametrize("form", ["Gov.", "Rep.", "Prof."])
def test_a_dropped_form_is_not_a_name_abbreviation(form: str) -> None:
    assert not is_abbreviation(form)


def test_control_a_capitalised_word_still_ends_a_sentence() -> None:
    text = "The court so held in Casey."
    assert E._is_sentence_boundary(text, len(text))
