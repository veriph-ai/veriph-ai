"""Attribution tier 2, fix round 1a: the label in the basis, the two limits,
the Fox shape and the rules that had no test.

Every case goes through `check_reported_attributions` only. The verifier is
`StubVerifier` with `default=`, or a subclass where a case needs one. Documents
and sources are written here; no file or socket is opened.
"""

from __future__ import annotations

import asyncio
import re

import pytest

from beacon.attribution import AttributionForm, extract_attributions
from beacon.attribution_check import DeclaredSource
from beacon.attribution_reported import (
    MAX_WINDOW_CHARS,
    MAX_WINDOWS,
    REPORTED_SPEECH_QUESTION,
    SEVERITY_CAP,
    check_reported_attributions,
)
from beacon.groundtruth.documents import SourceRef
from beacon.schema import (
    AttributionOutcome,
    Determination,
    FindingMode,
    QuoteForm,
    Severity,
    SourceKind,
)
from beacon.verifier.base import (
    Adjudication,
    SpendCeilingExceeded,
    StubVerifier,
)

FOX_LINE = (
    "Its tooling, Fox says, performs at the level of a strong senior associate."
)

_LABELS = ("CREDITED", "ALTERED", "OTHER_VOICE", "ABSENT", "CANNOT_TELL")


def _source(
    text: str | None,
    kind: SourceKind | str | None = SourceKind.ARTICLE,
    *,
    target: str = "article",
) -> DeclaredSource:
    return DeclaredSource(
        SourceRef(raw=target, kind="url", target=target, source_kind=kind), text
    )


def _stub(answer: str = "CREDITED", reasoning: str = "stub reasoning") -> StubVerifier:
    return StubVerifier(default=Adjudication(answer=answer, reasoning=reasoning))


def _run(document, sources, verifier, max_calls=None):
    if max_calls is None:
        return asyncio.run(check_reported_attributions(document, sources, verifier))
    return asyncio.run(
        check_reported_attributions(document, sources, verifier, max_calls=max_calls)
    )


def _only(result):
    assert len(result.findings) == 1, [f.summary for f in result.findings]
    return result.findings[0]


def _window_texts(source: str) -> list[str]:
    """The window texts these inputs give: each sentence naming Fox, collapsed."""
    return [
        " ".join(part.split())
        for part in re.split(r"(?<=\.)\s+", source)
        if "Fox" in part
    ]


class _KeyRaises(StubVerifier):
    def __init__(self, error):
        super().__init__(default=Adjudication(answer="CREDITED", reasoning="r"))
        self.error = error
        self.key_calls = 0

    def credential_missing(self):
        self.key_calls += 1
        raise self.error


class _Raising(StubVerifier):
    def __init__(self, error):
        super().__init__(default=Adjudication(answer="CREDITED", reasoning="r"))
        self.error = error
        self.attempts = 0

    async def adjudicate(self, *, question, source_material, claim, max_tokens=1024):
        self.attempts += 1
        raise self.error


class _SpendOnFirst(StubVerifier):
    def __init__(self):
        super().__init__(default=Adjudication(answer="CREDITED", reasoning="r"))
        self.attempts = 0

    async def adjudicate(self, *, question, source_material, claim, max_tokens=1024):
        self.attempts += 1
        if self.attempts == 1:
            raise SpendCeilingExceeded("the ceiling was reached")
        return await super().adjudicate(
            question=question,
            source_material=source_material,
            claim=claim,
            max_tokens=max_tokens,
        )


# ---------------------------------------------------------------------------
# The label in the basis
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("label", _LABELS)
def test_the_basis_names_its_label_once(label):
    verifier = _stub(label)
    result = _run(FOX_LINE, [_source("Fox said the rollout was quick.")], verifier)
    finding = _only(result)

    assert len(verifier.calls) == 1
    basis = finding.basis
    assert verifier.identity.attest() in basis
    assert re.findall(rf"\b{label}\b", basis) == [label]
    for other in _LABELS:
        if other != label:
            assert re.findall(rf"\b{other}\b", basis) == []


def test_the_basis_holds_the_stripped_answer_with_no_newline():
    verifier = _stub("  OTHER_VOICE\n")
    result = _run(FOX_LINE, [_source("Fox said the rollout was quick.")], verifier)
    finding = _only(result)

    basis = finding.basis
    assert re.findall(r"\bOTHER_VOICE\b", basis) == ["OTHER_VOICE"]
    assert "\n" not in basis


# ---------------------------------------------------------------------------
# The two limits
# ---------------------------------------------------------------------------


def _count_source() -> str:
    return " ".join(
        f"Fox reviewed plan {number}." for number in range(1, MAX_WINDOWS + 2)
    )


def _character_source() -> str:
    return " ".join(
        f"Fox reviewed plan {number} " + "the details " * 90 + "."
        for number in range(1, MAX_WINDOWS + 1)
    )


def test_only_the_window_count_stops_the_claim():
    source = _count_source()
    windows = _window_texts(source)
    assert len(windows) > MAX_WINDOWS
    assert sum(len(window) for window in windows) <= MAX_WINDOW_CHARS

    verifier = _stub()
    finding = _only(_run(FOX_LINE, [_source(source)], verifier))

    assert len(verifier.calls) == 0
    assert finding.determination is Determination.UNVERIFIED
    assert finding.reached is False
    basis = finding.basis
    assert re.findall(rf"\b{MAX_WINDOWS}\b", basis) == [str(MAX_WINDOWS)]
    assert re.findall(rf"\b{MAX_WINDOW_CHARS}\b", basis) == []
    assert str(sum(len(window) for window in windows)) not in basis


def test_only_the_window_characters_stop_the_claim():
    source = "Fox reviewed the plan " + "the details " * 500 + "."
    windows = _window_texts(source)
    count = len(windows)
    characters = sum(len(window) for window in windows)
    assert count == 1
    assert count <= MAX_WINDOWS
    assert characters > MAX_WINDOW_CHARS

    verifier = _stub()
    finding = _only(_run(FOX_LINE, [_source(source)], verifier))

    assert len(verifier.calls) == 0
    assert finding.determination is Determination.UNVERIFIED
    assert finding.reached is False
    basis = finding.basis
    assert re.findall(rf"\b{MAX_WINDOW_CHARS}\b", basis) == [str(MAX_WINDOW_CHARS)]
    assert str(characters) in basis
    assert re.findall(rf"\b{MAX_WINDOWS}\b", basis) == []
    assert basis == (
        f"The rules found 1 window holding {characters} characters of window "
        f"text; at most {MAX_WINDOW_CHARS} characters of window text are "
        "sent, so the verifier was not asked."
    )


def test_the_two_summaries_differ_and_both_exceeded_takes_the_count_words():
    count_summary = _only(
        _run(FOX_LINE, [_source(_count_source())], _stub())
    ).summary
    character_summary = _only(
        _run(FOX_LINE, [_source(_character_source())], _stub())
    ).summary
    assert count_summary != character_summary

    both_source = " ".join(
        f"Fox reviewed plan {number} " + "the details " * 90 + "."
        for number in range(1, MAX_WINDOWS + 2)
    )
    windows = _window_texts(both_source)
    assert len(windows) > MAX_WINDOWS
    assert sum(len(window) for window in windows) > MAX_WINDOW_CHARS

    verifier = _stub()
    finding = _only(_run(FOX_LINE, [_source(both_source)], verifier))
    assert len(verifier.calls) == 0
    assert finding.reached is False
    assert finding.summary == count_summary


# ---------------------------------------------------------------------------
# The Fox shape
# ---------------------------------------------------------------------------

_QUOTED = 'Fox said, "We moved the whole team to the new office in March."'
_CHARACTERISING = (
    "The tooling that Fox built performs at the level of a strong senior "
    "associate."
)
_OTHER = "The team settled in over the summer."


def test_a_characterising_sentence_that_names_fox_is_sent():
    article = f"{_QUOTED} {_CHARACTERISING} {_OTHER}"
    verifier = _stub("OTHER_VOICE", "the reporter's own view")
    result = _run(FOX_LINE, [_source(article)], verifier)
    finding = _only(result)

    assert len(verifier.calls) == 1
    assert verifier.calls[0]["question"] == REPORTED_SPEECH_QUESTION
    material = verifier.calls[0]["source_material"]
    assert _CHARACTERISING in material
    assert (
        '[window 1: article, article]\n'
        'Fox said, "We moved the whole team to the new office in March.\n'
        in material
    )
    assert finding.determination is Determination.FLAGGED
    assert finding.attribution is not None
    assert finding.attribution.outcome is AttributionOutcome.UNATTRIBUTED_IN_SOURCE
    assert finding.severity is Severity.WARNING


def test_a_characterising_sentence_that_refers_back_with_its_is_not_sent():
    back_reference = (
        "Its tooling performs at the level of a strong senior associate."
    )
    article = f"{_QUOTED} {_OTHER} {back_reference}"

    for answer, determination in (
        ("OTHER_VOICE", Determination.FLAGGED),
        ("ABSENT", Determination.UNVERIFIED),
    ):
        verifier = _stub(answer, "r")
        finding = _only(_run(FOX_LINE, [_source(article)], verifier))
        assert len(verifier.calls) == 1
        assert back_reference not in verifier.calls[0]["source_material"]
        assert finding.determination is determination


def test_the_characterising_sentence_reads_as_no_claim():
    assert extract_attributions(_CHARACTERISING) == []


# ---------------------------------------------------------------------------
# The rules that had no test
# ---------------------------------------------------------------------------


def test_a_credential_lookup_that_raises_comes_out_unchanged():
    error = RuntimeError("the credential lookup failed")
    verifier = _KeyRaises(error)
    with pytest.raises(RuntimeError) as info:
        _run(FOX_LINE, [_source("Fox said the rollout was quick.")], verifier)

    assert info.value is error
    assert verifier.key_calls == 1
    assert verifier.calls == []


def test_a_frontmatter_claim_is_not_checked():
    document = (
        "---\n"
        'note: "Fox says the frontmatter claim is true."\n'
        "---\n"
        "The rollout started in the spring. Fox says the body claim is true.\n"
    )
    verifier = _stub()
    result = _run(document, [_source("Fox said the rollout was quick.")], verifier)

    finding = _only(result)
    assert finding.claim_id == "reported-1"
    assert len(verifier.calls) == 1
    assert "body claim" in verifier.calls[0]["claim"]
    assert "frontmatter claim" not in verifier.calls[0]["claim"]

    whole = extract_attributions(document)
    assert len(whole) == 2
    assert [claim.form for claim in whole] == [
        AttributionForm.REPORTED,
        AttributionForm.REPORTED,
    ]
    assert [claim.speaker for claim in whole] == ["Fox", "Fox"]


def test_an_anchored_claim_is_ignored_and_the_reported_claim_is_checked():
    document = 'Fox says the tooling works. Fox said, "We moved teams."'
    verifier = _stub()
    result = _run(document, [_source("Fox said the rollout was quick.")], verifier)

    finding = _only(result)
    assert finding.claim_id == "reported-1"
    assert finding.attribution is not None
    assert finding.attribution.form_claimed is QuoteForm.REPORTED
    assert len(verifier.calls) == 1


def test_model_notes_are_the_first_thousand_characters_of_the_reasoning():
    reasoning = "x" * 1500
    verifier = _stub("CREDITED", reasoning)
    finding = _only(
        _run(FOX_LINE, [_source("Fox said the rollout was quick.")], verifier)
    )

    assert finding.model_notes == reasoning[:1000]
    assert len(finding.model_notes) == 1000


def test_a_spend_ceiling_on_the_first_claim_does_not_stop_the_second():
    document = "Fox says the tooling works. Fox says the pace is quick."
    verifier = _SpendOnFirst()
    result = _run(document, [_source("Fox said the rollout was quick.")], verifier)

    assert len(result.findings) == 2
    first, second = result.findings
    assert first.determination is Determination.UNVERIFIED
    assert first.reached is False
    assert "SpendCeilingExceeded" in first.basis
    assert second.determination is Determination.VERIFIED
    assert verifier.attempts == 2


def test_the_budget_note_when_some_claims_were_sent():
    document = "Fox says the tooling works. Fox says the pace is quick."
    verifier = _stub()
    result = _run(
        document,
        [_source("Fox said the rollout was quick.")],
        verifier,
        max_calls=1,
    )

    assert len(result.findings) == 2
    first, second = result.findings
    assert first.determination is Determination.VERIFIED
    assert second.determination is Determination.UNVERIFIED
    assert second.reached is False
    assert len(verifier.calls) == 1
    [note] = [n for n in result.coverage if "budget" in n.summary]
    assert note.examined == 2
    assert note.reached == 1


def test_an_unreached_claim_has_the_abstention_fields():
    raising = _Raising(ValueError("an internal message"))
    raised = _only(
        _run(FOX_LINE, [_source("Fox said the rollout was quick.")], raising)
    )
    outside = _only(
        _run(
            FOX_LINE,
            [_source("Fox said the rollout was quick.")],
            _stub("NOT_A_LABEL"),
        )
    )

    for finding in (raised, outside):
        assert finding.mode is FindingMode.FLAG
        assert finding.checked_against == []
        assert finding.reached is False
        assert finding.attribution is not None
        assert finding.attribution.form_supported is None
        assert finding.attribution.source_kind is None


def test_altered_from_a_secondary_transcription():
    verifier = _stub("ALTERED")
    finding = _only(
        _run(
            FOX_LINE,
            [
                _source(
                    "Fox said the rollout was quick.",
                    SourceKind.SECONDARY_TRANSCRIPTION,
                )
            ],
            verifier,
        )
    )

    assert len(verifier.calls) == 1
    assert finding.determination is Determination.FLAGGED
    assert finding.attribution is not None
    assert finding.attribution.outcome is AttributionOutcome.CONTENT_ALTERED
    assert finding.severity is Severity.WARNING
    assert finding.severity is SEVERITY_CAP
    assert finding.attribution.source_kind is SourceKind.SECONDARY_TRANSCRIPTION
