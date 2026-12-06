"""Sentence positions carried out of the extractor.

`split_sentence_spans` gives the (start, end) of each sentence, and `split_sentences`
reads its sentences from those spans, so the boundaries are found in one place.
`extract_claims` puts each claim's sentence span on `Claim.span`. All case names here
are made up.
"""
from itertools import pairwise

import pytest

from beacon.extract import extract_claims, split_sentence_spans, split_sentences
from beacon.schema import SCHEMA_VERSION, Claim, VerificationRequest

UNICODE_SPACES = ["\xa0", "\u2003", "\u3000", "\u2028", "\x85", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x1f"]

TEXTS = [
    "",
    "   ",
    " \t\n ",
    "".join(UNICODE_SPACES),
    "  Alder v. Birch, 512 F.3d 101 (9th Cir. 2008), governs.  ",
    "\tThe rule is settled.\n\nIt applies here.\n",
    "The U.S. Supreme Court has not spoken. The question is open.",
    "J. Quill wrote the opinion. The panel agreed.",
    "Cedar Co. v. Dunmore, 88 F.4th 12 (2d Cir. 2023), is close. It is not binding.",
    *[f"First point.{ws}Second point.{ws}" for ws in UNICODE_SPACES],
    *[f"{ws}Leading space.{ws}{ws}Trailing space.{ws}" for ws in UNICODE_SPACES],
]


@pytest.mark.parametrize("text", TEXTS)
def test_split_sentences_is_the_text_of_its_spans(text):
    spans = split_sentence_spans(text)
    assert split_sentences(text) == [text[a:b] for a, b in spans]
    for a, b in spans:
        piece = text[a:b]
        assert piece == piece.strip() and piece


@pytest.mark.parametrize("text", TEXTS)
def test_spans_are_in_order_and_do_not_overlap(text):
    spans = split_sentence_spans(text)
    for a, b in spans:
        assert 0 <= a < b <= len(text)
    for (_, b), (next_a, _) in pairwise(spans):
        assert b <= next_a


def test_empty_and_whitespace_only_give_no_spans():
    assert split_sentence_spans("") == []
    assert split_sentence_spans(" \t\n") == []
    assert split_sentence_spans("".join(UNICODE_SPACES)) == []
    assert split_sentences("".join(UNICODE_SPACES)) == []


FIXED = ("\u2003\tAlder v. Birch, 512 F.3d 101 (9th Cir. 2008), governs.\xa0\xa0The U.S. rule is narrow."
         "\u3000J. Quill disagreed.\u2028\x85Cedar Co. v. Dunmore held otherwise.\x0b\x0c Fin.\x1c\x1d\x1e\x1f\n")


def test_a_fixed_text_splits_into_the_written_out_sentences():
    # Written out by hand, so that a span moved by one character in both functions fails here.
    assert split_sentences(FIXED) == [
        "Alder v. Birch, 512 F.3d 101 (9th Cir. 2008), governs.",
        "The U.S. rule is narrow.",
        "J. Quill disagreed.",
        "Cedar Co. v. Dunmore held otherwise.",
        "Fin.",
    ]
    assert split_sentence_spans(FIXED)[0] == (2, 56)


def test_each_claim_span_gives_its_own_sentence_when_sentences_are_skipped():
    text = ("Short one.  Background follows. "
            "Alder v. Birch, 512 F.3d 101 (9th Cir. 2008), holds that the duty is owed to the buyer.  "
            "Ok.  "
            "Cedar Co. v. Dunmore, 88 F.4th 12 (2d Cir. 2023), holds the reverse for a lessee.")
    spans = split_sentence_spans(text)
    claims = extract_claims(text)
    assert len(claims) == 2 and len(spans) == 5
    for claim in claims:
        assert claim.span is not None
        a, b = claim.span
        assert text[a:b] == claim.text
        index = int(claim.claim_id[1:]) - 1
        assert claim.locator == f"sentence {index + 1}"
        assert claim.span == spans[index]
    assert [c.claim_id for c in claims] == ["c3", "c5"]



def test_a_repeated_sentence_gives_each_claim_its_own_position():
    # The same cited sentence twice: text[a:b] == claim.text holds for either copy, so
    # each claim must be pinned to the span of its own sentence, by index.
    sentence = "Alder v. Birch, 512 F.3d 101 (9th Cir. 2008), holds that the duty is owed to the buyer."
    text = f"{sentence}  The parties agree on the facts of the sale.  {sentence}"
    spans = split_sentence_spans(text)
    claims = extract_claims(text)
    assert [c.claim_id for c in claims] == ["c1", "c3"]
    first, second = claims
    assert first.text == second.text == sentence
    assert first.span == spans[0] == (0, len(sentence))
    assert second.span == spans[2]
    assert second.span[0] > first.span[1]
    assert text[second.span[0]:second.span[1]] == sentence

@pytest.mark.parametrize("bad", [(5, 5), (6, 5), (-1, 3)])
def test_the_validator_refuses_an_empty_reversed_or_negative_span(bad):
    with pytest.raises(ValueError):
        Claim(claim_id="c1", text="Alder v. Birch governs.", span=bad)


def test_the_validator_accepts_none_and_a_json_list():
    assert Claim(claim_id="c1", text="x").span is None
    request = VerificationRequest.model_validate_json(
        '{"output_text": "Alder v. Birch governs.", '
        '"claims": [{"claim_id": "c1", "text": "x", "span": [3, 9]}, '
        '{"claim_id": "c2", "text": "y", "span": null}]}'
    )
    assert request.claims[0].span == (3, 9)
    assert request.claims[1].span is None


def test_a_bad_span_from_json_is_refused():
    with pytest.raises(ValueError):
        VerificationRequest.model_validate_json(
            '{"output_text": "t", "claims": [{"claim_id": "c1", "text": "x", "span": [9, 3]}]}'
        )


def test_the_schema_version_is_unchanged():
    assert SCHEMA_VERSION == "0.3.0"
