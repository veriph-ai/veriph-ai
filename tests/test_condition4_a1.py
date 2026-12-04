"""Condition 4 as landed (A1): a one-word or apparatus-only difference abstains, and nothing wider.

The A1 rule is landed exactly as measured. These tests pin what that rule changed against
the shipped condition 4 and what it must not change (two words still flag; apparatus
elsewhere does not excuse a prose difference).

🔑 Each "abstains" test below is paired with a "still flags" neighbor one word away, so a
rule that abstained on everything would fail half of this file.
"""

from __future__ import annotations

from beacon.checks.quote_integrity import (
    AbstentionKind,
    _condition_4_is_a_transcription_delta,
    _condition_4_word_delta,
)

SRC = (
    "Before reaching the merits we note the posture. The court held that a party who fails "
    "to object at trial waives the issue on appeal, and the rule applies equally to claims "
    "arising under state law. We therefore affirm."
)
EXACT = "a party who fails to object at trial waives the issue on appeal"
ONE_WORD = "a party who fails to object at trial forfeits the issue on appeal"
TWO_WORDS = "a party who neglects to object at trial forfeits the issue on appeal"


def _c4(quote, *texts):
    return _condition_4_word_delta(quote, [(t, None) for t in texts])


def test_a_one_word_difference_abstains() -> None:
    kind, why = _c4(ONE_WORD, SRC)
    assert kind is AbstentionKind.TRANSCRIPTION_DELTA
    assert "single word" in why


def test_a_two_word_difference_still_flags() -> None:
    assert _c4(TWO_WORDS, SRC) is None


def test_no_anchor_is_no_verdict() -> None:
    assert _c4(ONE_WORD, "Nothing in this opinion resembles the quotation at all, not a word.") is None


def test_the_first_text_with_an_anchor_decides() -> None:
    assert _c4(ONE_WORD, "Unrelated text with no anchor whatever in it, none.", SRC) is not None


# --- the quotation is normalized too ---------------------------------------


def test_curly_quotes_and_case_in_the_QUOTATION_do_not_count_as_words() -> None:
    # The shipped condition 4 normalized only the source window, so the quotation's own
    # typography counted against it.
    assert _c4("“A Party who fails to object at trial forfeits the issue on appeal”", SRC) is not None


# --- the quotation's first or last word itself differs ---------------------


def test_a_differing_LAST_word_is_one_word_not_the_pad() -> None:
    q = "a party who fails to object at trial waives the issue on review"
    assert _c4(q, SRC) is not None
    # the shipped rule cut the window to the quotation's length in characters
    assert _c4("a party who fails to object at trial waives the matter on review", SRC) is None


def test_a_differing_FIRST_word_is_one_word_not_the_pad() -> None:
    q = "any party who fails to object at trial waives the issue on appeal"
    assert _c4(q, SRC) is not None
    assert _c4("any person who fails to object at trial waives the issue on appeal", SRC) is None


def test_edge_punctuation_is_not_a_word() -> None:
    kind, _ = _c4("a party who fails to object at trial, forfeits the issue on appeal.", SRC)
    assert kind is AbstentionKind.TRANSCRIPTION_DELTA


# --- the apparatus branch keeps its logic ------------------------------------


def test_embedded_star_pagination_abstains_as_apparatus() -> None:
    q = "a party who fails to object at *512 trial waives the issue"
    kind, why = _c4(q, SRC)
    assert kind is AbstentionKind.TRANSCRIPTION_DELTA
    assert "apparatus" in why


def test_the_apparatus_branch_compares_raw_tokens() -> None:
    # As measured: edge punctuation is stripped for the alignment only. Here the source
    # reads "appeal," so the apparatus comparison fails and the star page falls through
    # to the one-word branch, which abstains on it as one changed word.
    q = "a party who fails to object at *512 trial waives the issue on appeal"
    kind, why = _c4(q, SRC)
    assert kind is AbstentionKind.TRANSCRIPTION_DELTA
    assert "single word" in why


def test_apparatus_ELSEWHERE_does_not_excuse_a_prose_difference() -> None:
    q = "a party who neglects to object at *512 trial forfeits the issue on appeal"
    assert _c4(q, SRC) is None


# --- the old function is kept, and is no longer what the policy calls -------


def test_the_shipped_condition_4_is_still_importable_for_its_own_tests() -> None:
    assert callable(_condition_4_is_a_transcription_delta)


def test_the_policy_calls_the_A1_rule() -> None:
    import inspect

    from beacon.checks.quote_integrity import QuoteIntegrityCheck

    src = inspect.getsource(QuoteIntegrityCheck._apply_abstention_policy)
    assert "_condition_4_word_delta(" in src
    assert "_condition_4_is_a_transcription_delta(" not in src
