"""Attribution tier 2, fix round 1b: every sentence the check builds.

Every case here goes through `check_reported_attributions` only. The verifier
is `StubVerifier` with `default=`. Documents and sources are written here; no
file or socket is opened. Each expected sentence is a literal with its own
case's numbers written in; none is built from the module.
"""

from __future__ import annotations

import asyncio

import pytest

from beacon.attribution_check import DeclaredSource
from beacon.attribution_reported import check_reported_attributions
from beacon.groundtruth.documents import SourceRef
from beacon.schema import SourceKind
from beacon.verifier.base import Adjudication, StubVerifier


FOX_LINE = (
    "Its tooling, Fox says, performs at the level of a strong senior "
    "associate."
)

ATTESTATION = "stub/stub-v0 [reasoning] veriph-ai-provisioned direct"


def _source(
    text: str | None,
    kind: SourceKind | str | None = SourceKind.ARTICLE,
    *,
    target: str = "article",
) -> DeclaredSource:
    return DeclaredSource(
        SourceRef(
            raw=target,
            kind="url",
            target=target,
            source_kind=kind,
        ),
        text,
    )


def _run(document, sources, answer="CREDITED", max_calls=None):
    verifier = StubVerifier(
        default=Adjudication(answer=answer, reasoning="stub reasoning")
    )
    if max_calls is None:
        return asyncio.run(
            check_reported_attributions(document, sources, verifier)
        )
    return asyncio.run(
        check_reported_attributions(
            document, sources, verifier, max_calls=max_calls
        )
    )


def _only(result):
    assert len(result.findings) == 1, [f.summary for f in result.findings]
    return result.findings[0]


def _mention_source(count: int) -> str:
    """A source giving `count` distinct mention windows, and nothing else."""
    return " ".join(
        f"Fox reviewed plan {number}." for number in range(1, count + 1)
    )


# ---------------------------------------------------------------------------
# L1: the label texts and the labelled basis
# ---------------------------------------------------------------------------


_LABELLED_BASIS = {
    "CREDITED": (
        "Attribution verifier stub/stub-v0 [reasoning] veriph-ai-provisioned "
        'direct answered CREDITED, which the question put to the verifier '
        'defines as "if a window credits this content to this speaker, with '
        'its meaning unchanged".'
    ),
    "ALTERED": (
        "Attribution verifier stub/stub-v0 [reasoning] veriph-ai-provisioned "
        'direct answered ALTERED, which the question put to the verifier '
        'defines as "if a window credits it to this speaker but the claim '
        "changes its meaning, for example a negation added or removed, a "
        'hedge dropped, or a qualification cut".'
    ),
    "OTHER_VOICE": (
        "Attribution verifier stub/stub-v0 [reasoning] veriph-ai-provisioned "
        'direct answered OTHER_VOICE, which the question put to the verifier '
        'defines as "if the content is in a window but in the writer\'s own '
        'voice or credited to someone else".'
    ),
    "ABSENT": (
        "Attribution verifier stub/stub-v0 [reasoning] veriph-ai-provisioned "
        'direct answered ABSENT, which the question put to the verifier '
        'defines as "if no window holds this content".'
    ),
    "CANNOT_TELL": (
        "Attribution verifier stub/stub-v0 [reasoning] veriph-ai-provisioned "
        'direct answered CANNOT_TELL, which the question put to the verifier '
        'defines as "if the windows do not let you decide".'
    ),
}


@pytest.mark.parametrize("label", sorted(_LABELLED_BASIS))
def test_the_labelled_basis_quotes_the_question(label):
    finding = _only(
        _run(
            FOX_LINE,
            [_source("Fox said the rollout was quick.")],
            answer=label,
        )
    )
    assert finding.basis == _LABELLED_BASIS[label]


# ---------------------------------------------------------------------------
# L2 to L6: the labelled summaries at one window and at more than one
# ---------------------------------------------------------------------------


_LABELLED_SUMMARIES = {
    ("CREDITED", 1): (
        "not flagged: the verifier answered CREDITED about the 1 window sent"
    ),
    ("CREDITED", 4): (
        "not flagged: the verifier answered CREDITED about the 4 windows "
        "sent together"
    ),
    ("ALTERED", 1): (
        "flagged: the verifier answered ALTERED about the 1 window sent"
    ),
    ("ALTERED", 4): (
        "flagged: the verifier answered ALTERED about the 4 windows sent "
        "together"
    ),
    ("OTHER_VOICE", 1): (
        "flagged: the verifier answered OTHER_VOICE about the 1 window sent"
    ),
    ("OTHER_VOICE", 4): (
        "flagged: the verifier answered OTHER_VOICE about the 4 windows sent "
        "together"
    ),
    ("ABSENT", 1): (
        "not confirmed: the verifier answered ABSENT about the 1 window "
        "sent; text not sent to the verifier, if there is any, was not judged"
    ),
    ("ABSENT", 4): (
        "not confirmed: the verifier answered ABSENT about the 4 windows "
        "sent together; text not sent to the verifier, if there is any, was "
        "not judged"
    ),
    ("CANNOT_TELL", 1): (
        "not confirmed: the verifier answered CANNOT_TELL about the 1 window "
        "sent"
    ),
    ("CANNOT_TELL", 4): (
        "not confirmed: the verifier answered CANNOT_TELL about the 4 "
        "windows sent together"
    ),
}


@pytest.mark.parametrize(("label", "count"), sorted(_LABELLED_SUMMARIES))
def test_each_labelled_summary_at_each_window_count(label, count):
    finding = _only(
        _run(
            FOX_LINE,
            [_source(_mention_source(count))],
            answer=label,
        )
    )
    assert finding.summary == _LABELLED_SUMMARIES[(label, count)]


# ---------------------------------------------------------------------------
# S2: the secondary-transcription clause
# ---------------------------------------------------------------------------


SECONDARY = SourceKind.SECONDARY_TRANSCRIPTION


def test_s2_one_window_is_from_a_secondary_transcription():
    finding = _only(
        _run(
            FOX_LINE,
            [_source("Fox reviewed plan 1.", SECONDARY)],
            answer="CREDITED",
        )
    )
    assert finding.summary == (
        "not flagged: the verifier answered CREDITED about the 1 window "
        "sent; it is from a source declared as a secondary transcription"
    )


def test_s2_one_of_two_windows_is_from_a_secondary_transcription():
    finding = _only(
        _run(
            FOX_LINE,
            [
                _source("Fox reviewed plan 1."),
                _source("Fox reviewed plan 2.", SECONDARY),
            ],
            answer="ALTERED",
        )
    )
    assert finding.summary == (
        "flagged: the verifier answered ALTERED about the 2 windows sent "
        "together; 1 of them is from a source declared as a secondary "
        "transcription"
    )


def test_s2_three_of_four_windows_are_each_from_a_secondary_transcription():
    finding = _only(
        _run(
            FOX_LINE,
            [
                _source("Fox reviewed plan 1.", SECONDARY),
                _source("Fox reviewed plan 2.", SECONDARY),
                _source("Fox reviewed plan 3.", SECONDARY),
                _source("Fox reviewed plan 4."),
            ],
            answer="OTHER_VOICE",
        )
    )
    assert finding.summary == (
        "flagged: the verifier answered OTHER_VOICE about the 4 windows sent "
        "together; 3 of them are each from a source declared as a secondary "
        "transcription"
    )


def test_an_absent_summary_never_carries_s2():
    finding = _only(
        _run(
            FOX_LINE,
            [_source("Fox reviewed plan 1.", SECONDARY)],
            answer="ABSENT",
        )
    )
    assert finding.summary == (
        "not confirmed: the verifier answered ABSENT about the 1 window "
        "sent; text not sent to the verifier, if there is any, was not judged"
    )
    assert "secondary transcription" not in finding.summary


# ---------------------------------------------------------------------------
# N1: no window found
# ---------------------------------------------------------------------------


_NO_WINDOW_SUPPLIED = (
    "not checked: no declared source was supplied, so no window was found"
)
_NO_WINDOW_SEARCHED = (
    "not checked: no declared source was searched, so no window was found"
)
_NO_WINDOW_ONE = (
    "not checked: the window rules found no window for this speaker in the "
    "1 source this check searches"
)
_NO_WINDOW_TWO = (
    "not checked: the window rules found no window for this speaker in the "
    "2 sources this check searches"
)

_NO_WINDOW_BASIS_SUPPLIED = (
    "No declared source was supplied, so the check searched none and the "
    "verifier was not asked."
)
_NO_WINDOW_BASIS_SEARCHED = (
    # M10 C1: diarized transcripts and primary text with a declared speaker are
    # searched too, so the sentence names all four.
    "No declared source is a readable article, secondary transcription, "
    "diarized transcript, or primary text with a declared speaker, "
    "so the check searched none and the verifier was not asked."
)
_NO_WINDOW_BASIS_ONE = (
    'The check searched 1 declared source for an attribution to the speaker '
    '"Fox", and for sentences that contain "Fox" at word boundaries as a '
    "regular expression reads them, and with the same capitals (a surname "
    "that ends in an apostrophe matches only where a letter, digit or "
    'underscore follows it). "Fox" is the last word of the name, with any . '
    "or , at its ends removed, once trailing words jr, sr, ii, iii and esq "
    "are dropped. The rules found no window, so the verifier was not asked."
)
_NO_WINDOW_BASIS_TWO = (
    'The check searched 2 declared sources for an attribution to the '
    'speaker "Fox", and for sentences that contain "Fox" at word boundaries '
    "as a regular expression reads them, and with the same capitals (a "
    "surname that ends in an apostrophe matches only where a letter, digit "
    'or underscore follows it). "Fox" is the last word of the name, with any '
    ". or , at its ends removed, once trailing words jr, sr, ii, iii and "
    "esq are dropped. The rules found no window, so the verifier was not "
    "asked."
)
_NO_WINDOW_BASIS_NO_SURNAME = (
    'The check searched 1 declared source for an attribution to the speaker '
    '"Jr.". No word of the name is left once trailing words jr, sr, ii, iii '
    "and esq are dropped, so no sentence was searched for it. The rules "
    "found no window, so the verifier was not asked."
)


_NO_WINDOW_CASES = [
    pytest.param(
        FOX_LINE,
        [],
        _NO_WINDOW_SUPPLIED,
        _NO_WINDOW_BASIS_SUPPLIED,
        id="d0",
    ),
    pytest.param(
        FOX_LINE,
        [_source(None)],
        _NO_WINDOW_SEARCHED,
        _NO_WINDOW_BASIS_SEARCHED,
        id="s0",
    ),
    pytest.param(
        FOX_LINE,
        [_source("The rollout was quick.")],
        _NO_WINDOW_ONE,
        _NO_WINDOW_BASIS_ONE,
        id="s1-surname",
    ),
    pytest.param(
        FOX_LINE,
        [_source("The rollout was quick."), _source("It went well.")],
        _NO_WINDOW_TWO,
        _NO_WINDOW_BASIS_TWO,
        id="s2-surname",
    ),
    pytest.param(
        "Jr. says the plan shipped.",
        [_source("The rollout was quick.")],
        _NO_WINDOW_ONE,
        _NO_WINDOW_BASIS_NO_SURNAME,
        id="s1-no-surname",
    ),
]


@pytest.mark.parametrize(
    ("document", "sources", "summary", "basis"), _NO_WINDOW_CASES
)
def test_the_no_window_finding_for_each_form(
    document, sources, summary, basis
):
    finding = _only(_run(document, sources))
    assert finding.summary == summary
    assert finding.basis == basis


# ---------------------------------------------------------------------------
# X1: the character-limit basis
# ---------------------------------------------------------------------------

_X1_ONE_SOURCE = "Fox reviewed the plan " + "the details " * 500 + "."
_X1_TWO_SOURCE = (
    ("Fox reviewed plan one " + "the details " * 270 + ".")
    + " "
    + ("Fox reviewed plan two " + "the details " * 270 + ".")
)


def test_x1_one_window_over_the_character_limit():
    finding = _only(_run(FOX_LINE, [_source(_X1_ONE_SOURCE)]))
    assert finding.summary == "not checked: too many window characters to send"
    assert finding.basis == (
        "The rules found 1 window holding 6023 characters of window text; at "
        "most 6000 characters of window text are sent, so the verifier was "
        "not asked."
    )


def test_x1_two_windows_over_the_character_limit():
    finding = _only(_run(FOX_LINE, [_source(_X1_TWO_SOURCE)]))
    assert finding.summary == "not checked: too many window characters to send"
    assert finding.basis == (
        "The rules found 2 windows holding 6526 characters of window text; at "
        "most 6000 characters of window text are sent, so the verifier was "
        "not asked."
    )


# ---------------------------------------------------------------------------
# B1: the budget-stop basis
# ---------------------------------------------------------------------------


def test_b1_no_calls_made():
    finding = _only(
        _run(
            "Fox says the tooling works.",
            [_source("Fox said the rollout was quick.")],
            max_calls=0,
        )
    )
    assert finding.summary == "not checked: the call budget was reached"
    assert finding.basis == (
        "The run had made 0 calls to the verifier, and its budget is 0, so "
        "this claim was not sent."
    )


def test_b1_one_call_made():
    result = _run(
        "Fox says the tooling works. Fox says the pace is quick.",
        [_source("Fox said the rollout was quick.")],
        max_calls=1,
    )
    assert len(result.findings) == 2
    finding = result.findings[1]
    assert finding.summary == "not checked: the call budget was reached"
    assert finding.basis == (
        "The run had made 1 call to the verifier, and its budget is 1, so "
        "this claim was not sent."
    )


# ---------------------------------------------------------------------------
# C1: the reported-claims note
# ---------------------------------------------------------------------------

_C1_BASIS = (
    "A reported claim has no quotation to match. When this check asks about "
    "one, it asks a reasoning verifier about the windows its fixed rules "
    "found in the searched sources. A claim that reached a label got one of "
    "the labels as the verifier's answer; one that did not was stopped "
    "before the call, or its call raised or gave another answer."
)


def test_c1_one_reported_claim_with_a_named_speaker():
    result = _run(
        "Fox says the tooling works.",
        [_source("Fox said the rollout was quick.")],
    )
    [note] = [n for n in result.coverage if n.summary.startswith("reported")]
    assert note.summary == (
        "reported claims: 1 of 1 reported claim with a named speaker reached "
        "a verifier label"
    )
    assert note.basis == _C1_BASIS


def test_c1_two_reported_claims_with_a_named_speaker():
    result = _run(
        "Fox says the tooling works. Fox says the pace is quick.",
        [_source("Fox said the rollout was quick.")],
    )
    [note] = [n for n in result.coverage if n.summary.startswith("reported")]
    assert note.summary == (
        "reported claims: 2 of 2 reported claims with a named speaker "
        "reached a verifier label"
    )
    assert note.basis == _C1_BASIS


def test_c1_one_of_two_reported_claims_reached_a_label():
    result = _run(
        "Fox says the tooling works. Lee says the pace is quick.",
        [_source("Fox said the rollout was quick.")],
    )
    [note] = [n for n in result.coverage if n.summary.startswith("reported")]
    assert note.summary == (
        "reported claims: 1 of 2 reported claims with a named speaker "
        "reached a verifier label"
    )
    assert note.basis == _C1_BASIS
    assert note.examined == 2
    assert note.reached == 1


def test_c1_none_of_one_reported_claim_reached_a_label():
    result = _run(
        "Lee says the tooling works.",
        [_source("Fox said the rollout was quick.")],
    )
    [note] = [n for n in result.coverage if n.summary.startswith("reported")]
    assert note.summary == (
        "reported claims: 0 of 1 reported claim with a named speaker "
        "reached a verifier label"
    )
    assert note.basis == _C1_BASIS
    assert note.examined == 1
    assert note.reached == 0


def test_c1_none_of_two_reported_claims_reached_a_label():
    result = _run(
        "Lee says the tooling works. Lee says the pace is quick.",
        [_source("Fox said the rollout was quick.")],
    )
    [note] = [n for n in result.coverage if n.summary.startswith("reported")]
    assert note.summary == (
        "reported claims: 0 of 2 reported claims with a named speaker "
        "reached a verifier label"
    )
    assert note.basis == _C1_BASIS
    assert note.examined == 2
    assert note.reached == 0


# ---------------------------------------------------------------------------
# C2: the pronoun note
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("document", "summary"),
    [
        (
            "It says the plan shipped.",
            "attribution not checked: 1 of 1 reported claim names a "
            "pronoun, not a speaker",
        ),
        (
            "It says the plan shipped. Fox says the plan is late.",
            "attribution not checked: 1 of 2 reported claims names a "
            "pronoun, not a speaker",
        ),
        (
            "It says the plan shipped. They say the plan is late.",
            "attribution not checked: 2 of 2 reported claims name a "
            "pronoun, not a speaker",
        ),
    ],
)
def test_c2_the_pronoun_note_for_each_form(document, summary):
    result = _run(document, [_source("Fox said the rollout was quick.")])
    [note] = [n for n in result.coverage if "pronoun" in n.summary]
    assert note.summary == summary


# ---------------------------------------------------------------------------
# C3: the budget note
# ---------------------------------------------------------------------------

_C3_BASIS = (
    "The run stops asking the verifier once max_calls calls have been made. "
    "Claims that drew no nonce, and claims stopped earlier, use no budget."
)


@pytest.mark.parametrize(
    ("document", "max_calls", "summary"),
    [
        (
            "Fox says the tooling works.",
            0,
            "call budget: 0 of 1 claim that reached the budget step was sent "
            "to the verifier",
        ),
        (
            "Fox says the tooling works. Fox says the pace is quick.",
            1,
            "call budget: 1 of 2 claims that reached the budget step was "
            "sent to the verifier",
        ),
        (
            "Fox says the tooling works. Fox says the pace is quick.",
            0,
            "call budget: 0 of 2 claims that reached the budget step were "
            "sent to the verifier",
        ),
    ],
)
def test_c3_the_budget_note_for_each_form(document, max_calls, summary):
    result = _run(
        document,
        [_source("Fox said the rollout was quick.")],
        max_calls=max_calls,
    )
    [note] = [n for n in result.coverage if "call budget" in n.summary]
    assert note.summary == summary
    assert note.basis == _C3_BASIS
