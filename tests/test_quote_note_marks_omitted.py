"""The C′ note `marks_omitted_unnoted`, and the disclosure that suppresses it.

The note is a NOTE, never a flag; it is suppressed by the
citing passage's own disclosure, "internal quotation marks omitted", widened
2026-10-02 to "cleaned up" and every "quotation(s) /
quotation marks ... omitted" form. The widened forms below were measured on real briefs:
without them the note told a lawyer the passage lacked a disclosure it carried, on 215 of
574 pairs.
"""

import pytest

from beacon.checks.quote_integrity import _marks_omitted_note
from beacon.schema import QuoteNote

SOURCE = (
    "We have said before that the statute requires “fair notice of what is prohibited” "
    "before a penalty may attach, and we adhere to that rule today without exception."
)
TEXTS = [(SOURCE, None)]
# The brief drops the source's own marks: matches only once C′ drops marks.
QUOTE = "the statute requires fair notice of what is prohibited before a penalty may attach"
PASSAGE = "Due process demands as much. Smith v. Jones, 123 U.S. 456, 460 (1990)."


def test_note_fires_when_marks_are_dropped_and_not_disclosed():
    assert _marks_omitted_note(QUOTE, TEXTS, PASSAGE) is QuoteNote.MARKS_OMITTED_UNNOTED


def test_no_note_when_the_quote_keeps_the_marks():
    kept = "the statute requires “fair notice of what is prohibited” before a penalty may attach"
    assert _marks_omitted_note(kept, TEXTS, PASSAGE) is None


@pytest.mark.parametrize(
    "disclosure",
    [
        "(internal quotation marks omitted)",
        "(cleaned up)",
        "(quotation marks omitted)",
        "(quotation omitted)",
        "(quotations omitted)",
        "(internal quotations omitted)",
        "(internal quotation omitted)",
        "(internal quotation marks and citation omitted)",
        "(internal quotation marks and citations omitted)",
        "(internal citation and quotation marks omitted)",
        "(quotation and citation omitted)",
        "(Internal Quotation Marks Omitted)",
    ],
)
def test_the_passage_s_own_disclosure_suppresses_the_note(disclosure):
    passage = PASSAGE.replace("(1990).", f"(1990) {disclosure}.")
    assert _marks_omitted_note(QUOTE, TEXTS, passage) is None


@pytest.mark.parametrize("unrelated", ["(emphasis added)", "(citation omitted)", "(alteration in original)"])
def test_an_unrelated_parenthetical_does_not_suppress(unrelated):
    passage = PASSAGE.replace("(1990).", f"(1990) {unrelated}.")
    assert _marks_omitted_note(QUOTE, TEXTS, passage) is QuoteNote.MARKS_OMITTED_UNNOTED


# --- MARKS_NOT_PLACED (store build, 2026-10-02) -------------------------------
# An unplaceable span used to return the same None as "no note owed", so a run could
# not count it. It now says the question went unanswered.


def test_an_unplaceable_span_is_reported_not_placed(monkeypatch):
    from beacon.checks import quote_integrity as qi

    monkeypatch.setattr(qi, "_place_window", lambda quote, texts: None)
    assert _marks_omitted_note(QUOTE, TEXTS, PASSAGE) is QuoteNote.MARKS_NOT_PLACED


def test_a_disclosing_passage_is_never_reported_not_placed(monkeypatch):
    """The disclosure is checked first: a passage that already says so needs no
    placement, and "not checked" would be false about it."""
    from beacon.checks import quote_integrity as qi

    monkeypatch.setattr(qi, "_place_window", lambda quote, texts: None)
    passage = PASSAGE.replace("(1990).", "(1990) (cleaned up).")
    assert _marks_omitted_note(QUOTE, TEXTS, passage) is None


def test_marks_that_did_not_matter_are_never_reported_not_placed(monkeypatch):
    from beacon.checks import quote_integrity as qi

    monkeypatch.setattr(qi, "_place_window", lambda quote, texts: None)
    kept = "the statute requires “fair notice of what is prohibited” before a penalty may attach"
    assert _marks_omitted_note(kept, TEXTS, PASSAGE) is None
