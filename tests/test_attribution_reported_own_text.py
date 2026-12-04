"""M10 C1: tier 2 searches a speaker's own text (diarized transcripts, primary text).

Every case goes through `check_reported_attributions` or `parse_source_ref` only. The
verifier is `StubVerifier` with `default=`. Documents and sources are written here; no
file or socket is opened.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from beacon.attribution_check import DeclaredSource
from beacon.attribution_reported import (
    MAX_WINDOW_CHARS,
    MAX_WINDOWS,
    OWN_TEXT_MIN_SHARED_WORDS,
    check_reported_attributions,
)
from beacon.groundtruth.documents import SourceRef, parse_source_ref
from beacon.schema import Determination, SourceKind
from beacon.verifier.base import Adjudication, StubVerifier

#: Content words the claim holds: waiting, lists, fall, spring (4 of them).
CLAIM = "Rachel Reeves said the waiting lists would fall by spring.\n"

SPEECH = (
    "Thank you all for coming today. "
    "The waiting lists will fall by spring, and I am sure of it. "
    "Our schools need new roofs. "
    "Spring is a season of hope for everyone."
)

OWNERS_SENTENCE = (
    "For a `primary_text` source, add `speaker: <name>` to its gloss to say whose own "
    "words it holds. Without it, Beacon does not search that source for reported speech."
)


def _primary(text: str | None, speaker: str | None, target: str = "speech.md") -> DeclaredSource:
    return DeclaredSource(
        SourceRef(
            raw=target,
            kind="file",
            target=target,
            source_kind=SourceKind.PRIMARY_TEXT,
            speaker=speaker,
        ),
        text,
    )


def _diarized(text: str, target: str = "transcript.md") -> DeclaredSource:
    return DeclaredSource(
        SourceRef(
            raw=target, kind="file", target=target, source_kind=SourceKind.DIARIZED_TRANSCRIPT
        ),
        text,
    )


def _stub() -> StubVerifier:
    return StubVerifier(default=Adjudication(answer="CREDITED", reasoning="r"))


def _run(document, sources, verifier):
    return asyncio.run(check_reported_attributions(document, sources, verifier))


def _windows(call) -> list[str]:
    """The window texts sent in one call, in order."""
    lines = call["source_material"].splitlines()[1:-1]
    return [lines[i + 1] for i, line in enumerate(lines) if line.startswith("[window ")]


# --- 1. the gloss ---------------------------------------------------------------


def test_the_speaker_item_is_read_from_the_gloss() -> None:
    ref = parse_source_ref("speeches/r.md (kind: primary_text; speaker: Rachel Reeves)")
    assert ref.speaker == "Rachel Reeves"
    assert ref.source_kind is SourceKind.PRIMARY_TEXT


def test_the_speaker_key_is_casefolded_and_the_value_collapsed() -> None:
    ref = parse_source_ref("speeches/r.md (kind: primary_text;  SPEAKER :  Rachel   Reeves )")
    assert ref.speaker == "Rachel Reeves"


@pytest.mark.parametrize(
    "raw",
    [
        "speeches/r.md (kind: primary_text)",
        "speeches/r.md (kind: primary_text; speaker:)",
        "speeches/r.md (kind: primary_text; speaker:   )",
        "speeches/r.md (kind: primary_text; speaker: A B; speaker: A B)",
        "speeches/r.md (kind: primary_text; speaker: A B; speaker: C D)",
        "speeches/r.md",
    ],
    ids=["absent", "empty", "blank", "twice-equal", "twice-unequal", "no-gloss"],
)
def test_the_speaker_fails_closed(raw: str) -> None:
    assert parse_source_ref(raw).speaker is None


def test_the_kind_is_unchanged_beside_a_speaker_item() -> None:
    with_speaker = parse_source_ref("https://e.org/a (speaker: Fox; kind: article)")
    without = parse_source_ref("https://e.org/a (kind: article)")
    assert with_speaker.source_kind is without.source_kind is SourceKind.ARTICLE
    assert with_speaker.target == without.target


def test_the_owners_sentence_is_in_the_docstring_word_for_word() -> None:
    import dataclasses

    import beacon.groundtruth.documents as documents

    source = Path(documents.__file__).read_text(encoding="utf-8")
    assert OWNERS_SENTENCE in source
    assert [f.name for f in dataclasses.fields(SourceRef)][-1] == "speaker"


def test_a_speaker_item_on_an_article_is_ignored_with_its_note() -> None:
    article = DeclaredSource(
        SourceRef(
            raw="a", kind="url", target="a", source_kind=SourceKind.ARTICLE, speaker="Rachel Reeves"
        ),
        "Reeves said the waiting lists would fall by spring.",
    )
    plain = DeclaredSource(
        SourceRef(raw="a", kind="url", target="a", source_kind=SourceKind.ARTICLE),
        "Reeves said the waiting lists would fall by spring.",
    )
    v1, v2 = _stub(), _stub()
    r1 = _run(CLAIM, [article], v1)
    r2 = _run(CLAIM, [plain], v2)
    assert _windows(v1.calls[0]) == _windows(v2.calls[0])
    notes = [n for n in r1.coverage if "speaker item ignored" in n.summary]
    assert len(notes) == 1
    assert not [n for n in r2.coverage if "speaker item ignored" in n.summary]


# --- 2. primary text ------------------------------------------------------------


def test_primary_text_with_a_matching_speaker_gives_windows() -> None:
    verifier = _stub()
    _run(CLAIM, [_primary(SPEECH, "Rachel Reeves")], verifier)
    assert len(verifier.calls) == 1
    assert _windows(verifier.calls[0]) == [
        "The waiting lists will fall by spring, and I am sure of it."
    ]


@pytest.mark.parametrize(
    ("speaker", "reason"),
    [("Wes Streeting", "a NO_MATCH speaker"), ("Joan Reeves", "an UNDECIDED speaker")],
)
def test_primary_text_for_another_or_an_undecided_speaker_gives_none(speaker, reason) -> None:
    verifier = _stub()
    result = _run(CLAIM, [_primary(SPEECH, speaker)], verifier)
    assert verifier.calls == []
    assert result.findings[0].determination is Determination.UNVERIFIED
    notes = [n for n in result.coverage if n.summary.startswith("no window from")]
    assert [n.summary for n in notes] == [f"no window from speech.md: {reason}"]


def test_primary_text_with_no_speaker_is_counted_not_searched() -> None:
    verifier = _stub()
    result = _run(CLAIM, [_primary(SPEECH, None)], verifier)
    assert verifier.calls == []
    [note] = [n for n in result.coverage if "not searched" in n.summary]
    assert note.detail["no_speaker"] == 1
    assert note.detail["other_kind"] == 0
    assert "1 primary text with no speaker declared" in note.summary


# --- 3. diarized transcripts ----------------------------------------------------

TRANSCRIPT = (
    "Recorded at the committee.\n"
    "Rachel Reeves: The waiting lists will fall by spring. We have the money.\n"
    "Wes Streeting: The waiting lists will fall by spring, I agree with that.\n"
    "Rachel Reeves: Spring comes early this year for the lists.\n"
)


def test_a_diarized_transcript_sends_only_the_speakers_own_turns() -> None:
    verifier = _stub()
    _run(CLAIM, [_diarized(TRANSCRIPT)], verifier)
    windows = _windows(verifier.calls[0])
    assert windows == [
        "The waiting lists will fall by spring.",
        "Spring comes early this year for the lists.",
    ]
    assert not any("agree" in w for w in windows)
    assert not any("Recorded" in w for w in windows)


def test_an_unreadable_transcript_gives_no_window_and_the_note() -> None:
    bad = "Rachel Reeves: The waiting lists will fall by spring.\nrachel reeves: lists fall spring\n"
    verifier = _stub()
    result = _run(CLAIM, [_diarized(bad)], verifier)
    assert verifier.calls == []
    reasons = [n.summary.split(": ", 1)[1] for n in result.coverage if n.summary.startswith("no window")]
    assert reasons == ["unreadable transcript"]


def test_an_undecided_turn_label_gives_no_window_and_the_note() -> None:
    text = (
        "Rachel Reeves: The waiting lists will fall by spring.\n"
        "Joan Reeves: The waiting lists will fall by spring too.\n"
    )
    verifier = _stub()
    result = _run(CLAIM, [_diarized(text)], verifier)
    assert verifier.calls == []
    reasons = [n.summary.split(": ", 1)[1] for n in result.coverage if n.summary.startswith("no window")]
    assert reasons == ["an UNDECIDED turn label"]


# --- 4. the own-text rule -------------------------------------------------------


def test_one_shared_word_is_not_sent_and_two_are() -> None:
    assert OWN_TEXT_MIN_SHARED_WORDS == 2
    one = "Nothing here but spring flowers in bloom."
    two = "Spring brings the lists down."
    verifier = _stub()
    _run(CLAIM, [_primary(f"{one} {two}", "Rachel Reeves")], verifier)
    assert _windows(verifier.calls[0]) == [two]


def test_windows_are_chosen_by_score_then_returned_in_source_order() -> None:
    low = [f"Spring lists item {i} here." for i in range(MAX_WINDOWS)]
    high = "The waiting lists will fall by spring."
    text = " ".join([*low, high])
    verifier = _stub()
    _run(CLAIM, [_primary(text, "Rachel Reeves")], verifier)
    windows = _windows(verifier.calls[0])
    assert len(windows) == MAX_WINDOWS
    assert high in windows
    assert windows[-1] == high
    assert windows[:-1] == low[: MAX_WINDOWS - 1]


def test_the_character_cap_skips_a_long_sentence_and_goes_on() -> None:
    long = "The waiting lists will fall by spring " + "and so on " * 700 + "."
    assert len(long) > MAX_WINDOW_CHARS
    short = "Spring lists are short."
    verifier = _stub()
    _run(CLAIM, [_primary(f"{long} {short}", "Rachel Reeves")], verifier)
    assert _windows(verifier.calls[0]) == [short]


def test_a_source_is_never_sent_as_one_block() -> None:
    sentences = [f"The waiting lists fall in spring number {i}." for i in range(12)]
    verifier = _stub()
    _run(CLAIM, [_primary(" ".join(sentences), "Rachel Reeves")], verifier)
    windows = _windows(verifier.calls[0])
    assert len(windows) == MAX_WINDOWS
    assert all(w in sentences for w in windows)


def test_no_candidate_is_the_no_window_path_not_a_call() -> None:
    verifier = _stub()
    result = _run(CLAIM, [_primary("Our schools need new roofs.", "Rachel Reeves")], verifier)
    assert verifier.calls == []
    finding = result.findings[0]
    assert finding.determination is Determination.UNVERIFIED
    assert finding.reached is False
    assert "own text" in finding.basis
