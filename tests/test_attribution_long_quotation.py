"""A credit beside a long curly quotation must anchor to it.

`quoted_spans` reads a curly quotation of at most 600 characters, the bound
quote integrity uses. A press release quotes its speaker at more length. A
credit beside a longer quotation found no span, fell back to REPORTED, and the
source then read the words as its own: a correct attribution was accused.

Attribution reads curly quotations up to `MAX_ATTRIBUTED_QUOTE_CHARS` within
one paragraph. Quote integrity's spans do not change. All text is made up.
"""

from __future__ import annotations

import pytest

import beacon.attribution as _attribution
from beacon.attribution import AttributionForm, extract_attributions
from beacon.attribution_check import DeclaredSource, check_attributions
from beacon.groundtruth.documents import parse_source_ref
from beacon.schema import AttributionOutcome, Determination
from beacon.textutil import quoted_spans

#: Read with a default so these tests judge a version without the constant by
#: what it does, not by an import error.
CAP = getattr(_attribution, "MAX_ATTRIBUTED_QUOTE_CHARS", 3000)

SENTENCES = [
    "The survey station will open before the winter storms arrive",
    "Crews have tested every sensor on the northern ridge twice",
    "We expect the first readings to reach the public within a month",
    "Our partners in three counties will share the data with schools",
    "The budget covers two more stations in the coming year",
    "Each station runs on solar power and needs no road access",
]


def _long_quote(length: int, start: int = 0) -> str:
    words: list[str] = []
    index = start
    while len(". ".join(words)) < length:
        words.append(SENTENCES[index % len(SENTENCES)])
        index += 1
    return ". ".join(words) + "."


def _article(text: str) -> DeclaredSource:
    return DeclaredSource(parse_source_ref("release.md (kind: article)"), text)


def _document(name: str, words: str) -> str:
    return f'---\ntitle: note\n---\n\n{name} said, "{words}"\n'


def _one(document: str, source: str):
    result = check_attributions(document, [_article(source)])
    assert len(result.findings) == 1, [f.summary for f in result.findings]
    return result.findings[0]


def _subject_first(credit: str, quote: str) -> str:
    return f"The plan was released today.\n\n{credit} said, “{quote}”\n"


def _inverted(credit: str, quote: str) -> str:
    return f"The plan was released today.\n\n“{quote[:-1]},” said {credit}.\n"


@pytest.mark.parametrize("length", [700, 1500])
@pytest.mark.parametrize("source_form", [_subject_first, _inverted])
@pytest.mark.parametrize("quoted", ["a run", "the whole"])
def test_a_credit_beside_a_long_quotation_verifies(
    length: int, source_form, quoted: str
) -> None:
    quote = _long_quote(length)
    assert len(quote) > 600
    words = SENTENCES[2] if quoted == "a run" else quote[:-1]
    finding = _one(_document("Rhea Okonkwo", words), source_form("Rhea Okonkwo", quote))
    assert finding.determination is Determination.VERIFIED, finding.basis


@pytest.mark.parametrize("source_form", [_subject_first, _inverted])
def test_a_wrong_speaker_beside_a_long_quotation_is_a_mismatch(source_form) -> None:
    quote = _long_quote(1500)
    finding = _one(
        _document("Dana Ortiz", SENTENCES[2]), source_form("Rhea Okonkwo", quote)
    )
    assert finding.determination is Determination.FLAGGED
    assert finding.attribution is not None
    assert finding.attribution.outcome is AttributionOutcome.SPEAKER_MISMATCH


def test_the_source_credit_is_anchored() -> None:
    claims = extract_attributions(_subject_first("Rhea Okonkwo", _long_quote(1500)))
    assert [(c.speaker, c.form) for c in claims] == [
        ("Rhea Okonkwo", AttributionForm.ANCHORED)
    ]


def test_quote_integrity_spans_do_not_change() -> None:
    text = _subject_first("Rhea Okonkwo", _long_quote(1500))
    assert all(end - start <= 602 for start, end, _ in quoted_spans(text))


OTHER = [
    "Harbor traffic fell by a third after the bridge closed in March",
    "Ferry riders will see new timetables posted at every dock",
    "The council voted to keep the night service running all summer",
    "Repairs on the east span should finish late next spring",
    "Fares stay the same for students and riders over sixty-five",
    "Two extra boats join the fleet once the crews are trained",
]


def _other_quote(length: int) -> str:
    words: list[str] = []
    index = 0
    while len(". ".join(words)) < length:
        words.append(OTHER[index % len(OTHER)])
        index += 1
    return ". ".join(words) + "."


def _two_quotation_source() -> str:
    first, second = _long_quote(700), _other_quote(700)
    return (
        f"“{first[:-1]},” said Rhea Okonkwo.\n\n"
        f"“{second[:-1]},” said Dana Ortiz.\n"
    )


def test_two_long_quotations_stay_two_spans() -> None:
    claims = extract_attributions(_two_quotation_source())
    assert [c.speaker for c in claims] == ["Rhea Okonkwo", "Dana Ortiz"]
    assert all(c.form is AttributionForm.ANCHORED for c in claims)
    assert OTHER[1] not in claims[0].content
    assert SENTENCES[1] not in claims[1].content


@pytest.mark.parametrize(
    ("name", "determination"),
    [("Dana Ortiz", Determination.VERIFIED), ("Rhea Okonkwo", Determination.FLAGGED)],
)
def test_each_long_quotation_keeps_its_own_speaker(name: str, determination) -> None:
    finding = _one(_document(name, OTHER[1]), _two_quotation_source())
    assert finding.determination is determination, finding.basis


def test_a_stray_opening_mark_does_not_weld_a_span_across_paragraphs() -> None:
    text = (
        f"“{_long_quote(400)} The text runs on with no closing mark.\n\n"
        f"{_other_quote(400)[:-1]},” said Rhea Okonkwo.\n"
    )
    assert [c.form for c in extract_attributions(text)] == [AttributionForm.REPORTED]


def test_a_quotation_over_the_cap_gets_no_span() -> None:
    quote = _long_quote(CAP + 200)
    text = _subject_first("Rhea Okonkwo", quote)
    assert [c.form for c in extract_attributions(text)] == [AttributionForm.REPORTED]
