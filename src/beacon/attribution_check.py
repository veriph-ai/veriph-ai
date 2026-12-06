"""Attribution integrity: does a declared source credit the words to that person?

The contract for an attribution claim lives in `beacon.schema`; the enumeration
of a document's attribution claims lives in `beacon.attribution`. This module is
the check that uses both: for each quotation the document credits to a named
person, it asks whether a declared source credits those words to the same
person.

It is a function, not a `Check` subclass. A `Check` must join the legal-filing
registry, and attribution is not wired into that arena yet. The caller reads the
declared sources and hands their text in; this module never opens a file or the
network.

The determination is deliberately conservative in both directions:

  * an unreadable source never decides anything — if one declared source has no
    text, a miss across the others is UNVERIFIED, not an accusation;
  * a source that cannot carry a speaker (`UNDIARIZED_ASR`, or no declared
    kind) can hold the words but never produces a mismatch or an unattributed
    result, even when its text shows a different name;
  * a transcript that cannot be read reliably (a label-like line that is not a
    turn label, or words outside any turn) holds the words but cannot decide
    the speaker. It is never "not held".

`CONTENT_NOT_FOUND` says the words are absent from the sources the document
declared. It does not say they are fabricated: a source outside the declared
list looks exactly the same from here.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

from beacon.attribution import (
    _PRONOUNS,
    AttributionClaim,
    AttributionForm,
    extract_attributions,
)
from beacon.checks.base import CheckResult
from beacon.groundtruth.documents import SourceRef
from beacon.schema import (
    ATTRIBUTION_OUTCOME_SEVERITY,
    Attribution,
    AttributionOutcome,
    Authority,
    CheckClass,
    CoverageNote,
    Determination,
    Finding,
    QuoteForm,
    SourceKind,
    normalize_speaker_name,
    supports_attribution,
)

#: A source the document declared, with whatever text the caller could obtain.
#: `text=None` means the source could not be read; the check never fetches it.
@dataclass(frozen=True, slots=True)
class DeclaredSource:
    ref: SourceRef
    text: str | None


#: YAML frontmatter at the start of a Markdown document. Only the body after it
#: is scanned: a note's frontmatter is metadata, not prose the document claims.
_FRONTMATTER_RE = re.compile(
    r"\A---[ \t]*\r?\n.*?\r?\n---[ \t]*(?:\r?\n|\Z)", re.S
)

#: One word of a turn label or a blockquote credit. The first character's case
#: is checked with `str.isupper`, not with an ASCII `[A-Z]`, so `Á`, `É`, `Ł`,
#: `Ø` and `Ç` are capital letters too.
_LABEL_WORD = r"[\w'’.\-]+"  # noqa: RUF001

#: A turn label: optional `[HH:MM:SS]`/`HH:MM:SS` timestamp, then one to five
#: words and a colon. What follows on the line is that turn's text.
_TURN_RE = re.compile(
    rf"^(?:\[\d{{2}}:\d{{2}}:\d{{2}}\]|\d{{2}}:\d{{2}}:\d{{2}})?[ \t]*"
    rf"(?P<name>{_LABEL_WORD}(?:[ \t]+{_LABEL_WORD}){{0,4}}):"
    r"[ \t]?(?P<text>.*)$"
)

#: The last non-empty line of a Markdown blockquote may be a speaker credit:
#: `— Name` or `-- Name`. Only the name, on its own line, qualifies.
_BLOCKQUOTE_ATTRIBUTION_RE = re.compile(
    rf"^(?:—|--)[ \t]*(?P<name>{_LABEL_WORD}(?:[ \t]+{_LABEL_WORD}){{0,4}})"
    r"[ \t]*$"
)

#: A line that looks like a turn label even if the turn grammar rejects it:
#: an optional prefix of digits, colons, dots and square brackets followed by
#: spaces, then one to eight words, then a colon followed by a space or the end
#: of the line. Any such line that is not a turn label means the transcript
#: cannot be read reliably.
_LABEL_LIKE_RE = re.compile(
    r"^(?:[0-9:.\[\]]+[ \t]+)?"
    r"[^\s:]+(?:[ \t]+[^\s:]+){0,7}"
    r"[ \t]*:(?=[ \t]|$)"
)

#: Curly quotation marks and apostrophes become their straight counterparts.
_CURLY_TO_STRAIGHT = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "‚": "'",
        "‛": "'",
        "“": '"',
        "”": '"',
        "„": '"',
        "‟": '"',
    }
)

#: Every dash-like character becomes an ASCII hyphen-minus, so the choice of
#: dash in a document or a source cannot decide whether the words match.
_DASHES_TO_HYPHEN = str.maketrans(
    {ch: "-" for ch in "‐‑‒–—―−⸺⸻﹘﹣－"}
)

#: Words that, at the end of a name, are a suffix and not part of the surname.
_NAME_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "esq"})

#: Words that, at the start of a name, are a title and not a given name.
_NAME_TITLES = frozenset(
    {
        "mr",
        "mrs",
        "ms",
        "mx",
        "miss",
        "dr",
        "prof",
        "professor",
        "judge",
        "justice",
        "chief",
        "hon",
        "honorable",
        "the",
    }
)


#: Why a source cannot decide the speaker. Each reason has its own words, so a
#: reader (and a test) can tell them apart.
_DETAIL_UNREADABLE = (
    "a label-like line is not a turn label, so the transcript cannot be read "
    "reliably"
)
_DETAIL_UNPLACEABLE = "an occurrence lies outside every turn"
_DETAIL_PRONOUN = (
    "its anchored attribution uses a pronoun, so it names no one"
)
_DETAIL_NAME_TOO_LONG = (
    "its anchored attribution names someone in more words than the check "
    "reads, so the name is not compared"
)


class _Evidence(Enum):
    """What one readable source says about the quotation."""

    NOT_HELD = "not_held"
    """The source does not contain the words."""

    SAME = "same"
    """The source credits the words to the document's speaker."""

    MISMATCH = "mismatch"
    """The source credits the words to someone else."""

    UNATTRIBUTED = "unattributed"
    """The words are in the source as its author's or reporter's own."""

    UNDECIDED = "undecided"
    """The source holds the words but cannot say who spoke them."""


class _NameComparison(Enum):
    """The three-way result of comparing two speaker names."""

    MATCH = "match"
    NO_MATCH = "no_match"
    UNDECIDED = "undecided"


@dataclass(frozen=True, slots=True)
class _SourceVerdict:
    evidence: _Evidence
    speaker: str | None = None
    detail: str = ""
    #: Every turn label the deciding occurrence spans, in turn order. Used by
    #: the summary for a quotation across turns.
    labels: tuple[str, ...] = ()
    #: Whether that occurrence spans more than one turn.
    across_turns: bool = False


@dataclass(frozen=True, slots=True)
class _Quotation:
    """One checkable quotation, in body-relative document order."""

    offset: int
    speaker: str
    text: str


@dataclass(frozen=True, slots=True)
class _Turn:
    name: str
    text: str


@dataclass(frozen=True, slots=True)
class _OccurrenceVerdict:
    """What one occurrence of a quotation says about who said it."""

    evidence: _Evidence
    speaker: str | None = None
    detail: str = ""
    labels: tuple[str, ...] = ()
    across_turns: bool = False


# ---------------------------------------------------------------------------
# Normalisation, containment and name comparison
# ---------------------------------------------------------------------------


def _normalize_text(text: str) -> str:
    """Normalize text for containment, per the check's contract.

    NFKC, curly quotes and apostrophes to straight, every dash to `-`, runs of
    whitespace to one space, then casefold. The source and the quotation are
    normalized the same way, so typography cannot decide a match.
    """
    value = unicodedata.normalize("NFKC", text)
    value = value.translate(_CURLY_TO_STRAIGHT)
    value = value.translate(_DASHES_TO_HYPHEN)
    value = " ".join(value.split())
    return value.casefold()


def _is_edge_punctuation(char: str) -> bool:
    return char.isspace() or unicodedata.category(char).startswith("P")


def _strip_edge_punctuation(text: str) -> str:
    """Strip leading and trailing punctuation and spaces from a quotation."""
    start, end = 0, len(text)
    while start < end and _is_edge_punctuation(text[start]):
        start += 1
    while end > start and _is_edge_punctuation(text[end - 1]):
        end -= 1
    return text[start:end]


def _normalized_quotation(text: str) -> str:
    return _strip_edge_punctuation(_normalize_text(text))


def _find_occurrences(quotation: str, text: str) -> list[tuple[int, int]]:
    """Every placed occurrence of `quotation` in `text`, with word boundaries.

    An occurrence counts only when no letter or digit sits immediately before
    its first character and none immediately after its last, in the normalized
    text. `fair` is not in `unfair`. Every overlapping occurrence is returned.
    """
    if not quotation:
        return []
    found: list[tuple[int, int]] = []
    length = len(quotation)
    start = text.find(quotation)
    while start != -1:
        end = start + length
        before = text[start - 1] if start > 0 else ""
        after = text[end] if end < len(text) else ""
        if not (before.isalnum() or after.isalnum()):
            found.append((start, end))
        start = text.find(quotation, start + 1)
    return found


def _holds(quotation: str, text: str) -> bool:
    """Whether the normalized quotation occurs in `text` on word boundaries."""
    return bool(_find_occurrences(quotation, _normalize_text(text)))


def _clean_name_word(word: str) -> str:
    """One comparable name word: casefolded, punctuation removed.

    A trailing possessive (`McCormack's`) is taken off first, then every
    punctuation character is removed. This changes nothing else.
    """
    value = word.casefold()
    value = re.sub(r"['’]s$", "", value)  # noqa: RUF001
    return "".join(
        char for char in value if not unicodedata.category(char).startswith("P")
    ).strip()


def _name_parts(name: str) -> tuple[list[str], list[str]]:
    """The comparable base words of a name and its ordered suffix words.

    Titles are dropped from the front and suffixes collected from the back. A
    name that is only titles keeps its last word; a name that is only a suffix
    keeps it (and so has no suffix list).
    """
    words = [
        cleaned
        for cleaned in (
            _clean_name_word(word) for word in normalize_speaker_name(name).split()
        )
        if cleaned
    ]
    while len(words) > 1 and words[0] in _NAME_TITLES:
        words.pop(0)
    suffixes: list[str] = []
    while len(words) > 1 and words[-1] in _NAME_SUFFIXES:
        suffixes.insert(0, words.pop())
    return words, suffixes


def _suffixes_differ(first: str, second: str) -> bool:
    """Whether both names carry a suffix and their ordered suffixes differ.

    This is the condition under which `_compare_names` returns UNDECIDED for a
    pair of names that would otherwise be the same person, so the reason for
    such a result can say that the suffixes differ.
    """
    _, first_suffixes = _name_parts(first)
    _, second_suffixes = _name_parts(second)
    return bool(
        first_suffixes
        and second_suffixes
        and first_suffixes != second_suffixes
    )


def _compare_names(document_speaker: str, source_speaker: str) -> _NameComparison:
    """Compare two names under the contract's rule.

    Both sides are normalized with `normalize_speaker_name` (the single
    normalizer the contract provides), then their words are casefolded with
    punctuation removed, titles dropped from the front and suffixes collected
    from the back. Unequal last words are two people, whatever the suffixes.
    When both names carry suffixes, unequal ordered suffix lists are undecided
    (a suffix on one side only is dropped). Equal last words with two
    multi-word names whose first words differ are undecided, never a match and
    never a mismatch. A bare surname matches either.
    """
    document_words, document_suffixes = _name_parts(document_speaker)
    source_words, source_suffixes = _name_parts(source_speaker)
    if not document_words or not source_words:
        return _NameComparison.NO_MATCH
    if document_words[-1] != source_words[-1]:
        return _NameComparison.NO_MATCH
    if (
        document_suffixes
        and source_suffixes
        and document_suffixes != source_suffixes
    ):
        return _NameComparison.UNDECIDED
    if len(document_words) > 1 and len(source_words) > 1:
        if document_words[0] != source_words[0] and not _one_holds_the_other(
            document_words, source_words
        ):
            return _NameComparison.UNDECIDED
    return _NameComparison.MATCH


def _one_holds_the_other(first: list[str], second: list[str]) -> bool:
    """Whether the shorter name's words appear, in order, in the longer name.

    A credit carries words before the personal name (an office, a rank, an
    agency) that no fixed title list can hold: `NASA Associate Administrator
    Amit Kshatriya`. A document that names `Amit Kshatriya` or `Associate
    Administrator Kshatriya` uses words the credit holds, in its order, with the
    same last word, so it names no one the credit does not. This is no looser
    than the bare-surname rule, which already matches either. `Pat Kshatriya`
    holds a word the credit lacks, and stays undecided.
    """
    shorter, longer = sorted((first, second), key=len)
    remaining = iter(longer)
    return all(word in remaining for word in shorter)


# ---------------------------------------------------------------------------
# Source structure
# ---------------------------------------------------------------------------


def _coerce_kind(kind: SourceKind | str | None) -> SourceKind | None:
    """The declared kind as an enum, or None when it is absent or unknown."""
    if isinstance(kind, SourceKind):
        return kind
    if kind is None:
        return None
    try:
        return SourceKind(kind)
    except ValueError:
        return None


def _valid_label_words(name: str) -> bool:
    """Whether a label is one to five words, each starting with a capital."""
    words = name.split()
    return (
        1 <= len(words) <= 5
        and all(word and word[0].isupper() for word in words)
    )


def _match_turn_line(line: str) -> re.Match[str] | None:
    """The turn-label match for a line, or None when the grammar rejects it."""
    match = _TURN_RE.match(line)
    if match is None:
        return None
    if not _valid_label_words(match.group("name")):
        return None
    return match


def _parse_transcript(
    text: str,
) -> tuple[list[str], list[_Turn], bool]:
    """Preamble lines, speaker turns, and whether a label-like line was unusable.

    A turn starts on a line with an optional timestamp and a label of one to
    five capitalised words followed by a colon. Lines without a label belong to
    the turn above them; text before the first label belongs to no turn. A
    label-like line the grammar rejects marks the transcript as unreadable.
    """
    preamble: list[str] = []
    turns: list[_Turn] = []
    current_name: str | None = None
    current_lines: list[str] = []
    unreadable = False

    def flush() -> None:
        nonlocal current_name, current_lines
        if current_name is None:
            preamble.extend(current_lines)
        else:
            turns.append(_Turn(current_name, "\n".join(current_lines)))
        current_lines = []

    for line in text.splitlines():
        match = _match_turn_line(line)
        if match is not None:
            flush()
            current_name = match.group("name").strip()
            current_lines = [match.group("text")]
            continue
        if _LABEL_LIKE_RE.match(line):
            unreadable = True
        current_lines.append(line)
    flush()
    return preamble, turns, unreadable


def _blockquote_quotations(body: str) -> list[_Quotation]:
    """Markdown blockquotes ending in a dash speaker credit.

    This is the one shape `extract_attributions` does not find: its dash rule
    requires a quotation mark earlier on the same line, so a blockquote whose
    words are unmarked and whose last line is `— Name` is invisible to it.
    """
    quotations: list[_Quotation] = []
    lines = body.splitlines(keepends=True)
    offsets: list[int] = []
    position = 0
    plain: list[str] = []
    for line in lines:
        offsets.append(position)
        position += len(line)
        plain.append(line.rstrip("\r\n"))

    index = 0
    while index < len(plain):
        if not plain[index].startswith(">"):
            index += 1
            continue
        start = index
        block: list[str] = []
        while index < len(plain) and plain[index].startswith(">"):
            inner = plain[index][1:]
            if inner.startswith((" ", "\t")):
                inner = inner[1:]
            block.append(inner)
            index += 1
        while block and not block[-1].strip():
            block.pop()
        if not block:
            continue
        attribution = _BLOCKQUOTE_ATTRIBUTION_RE.match(block[-1].strip())
        if attribution is None or not _valid_label_words(
            attribution.group("name")
        ):
            continue
        quotations.append(
            _Quotation(
                offset=offsets[start],
                speaker=attribution.group("name").strip(),
                # An empty quotation is still a found quotation; it is reported
                # as uncheckable by the coverage note, not as a finding.
                text=" ".join(part.strip() for part in block[:-1]).strip(),
            )
        )
    return quotations


# ---------------------------------------------------------------------------
# What one source says
# ---------------------------------------------------------------------------


def _judge_turn_occurrence(
    holder_names: Sequence[str], document_speaker: str
) -> _OccurrenceVerdict:
    """Whether one occurrence's turns credit the document's speaker.

    Every pair of the turns' labels is compared under the name rule, and the
    document's speaker is compared with every label. The name rule is not
    transitive (a bare surname matches either first name), so comparing each
    label only with the first would let two people pass as one. The checks run
    in the order the contract gives: a pair that is two people wins, then any
    undecided comparison, then the document's speaker against the labels. All
    comparisons are made before any verdict is returned, so the wrapper around
    the normalizer sees every label.
    """
    holders = list(holder_names)
    if not holders:
        return _OccurrenceVerdict(
            _Evidence.UNDECIDED,
            detail=_DETAIL_UNPLACEABLE,
        )

    distinct = list(dict.fromkeys(holders))
    pair_verdicts: list[tuple[str, str, _NameComparison]] = []
    for index, first in enumerate(distinct):
        for second in distinct[index + 1 :]:
            pair_verdicts.append(
                (first, second, _compare_names(first, second))
            )
    speaker_verdicts = [
        (label, _compare_names(document_speaker, label)) for label in distinct
    ]
    across_turns = len(holders) > 1

    for _first, _second, comparison in pair_verdicts:
        if comparison is _NameComparison.NO_MATCH:
            return _OccurrenceVerdict(
                _Evidence.MISMATCH,
                speaker=" and ".join(distinct),
                detail=(
                    "the quotation runs across turns of different speakers "
                    f"({', '.join(repr(name) for name in distinct)}), so it is "
                    "credited to someone else"
                ),
                labels=tuple(holders),
                across_turns=across_turns,
            )
    if any(
        comparison is _NameComparison.UNDECIDED
        for _, _, comparison in pair_verdicts
    ):
        return _OccurrenceVerdict(
            _Evidence.UNDECIDED,
            speaker=distinct[0],
            detail=(
                "the quotation runs across turns whose labels cannot be told "
                f"apart ({', '.join(repr(name) for name in distinct)})"
            ),
            labels=tuple(holders),
            across_turns=across_turns,
        )
    for label, comparison in speaker_verdicts:
        if comparison is _NameComparison.UNDECIDED:
            if _suffixes_differ(document_speaker, label):
                detail = (
                    f"the turn is labelled {label!r}, whose suffixes differ "
                    f"from {document_speaker!r}"
                )
            else:
                detail = (
                    f"the turn is labelled {label!r}, whose first name cannot "
                    f"be told apart from {document_speaker!r}"
                )
            return _OccurrenceVerdict(
                _Evidence.UNDECIDED,
                speaker=label,
                detail=detail,
                labels=tuple(holders),
                across_turns=across_turns,
            )
    for label, comparison in speaker_verdicts:
        if comparison is _NameComparison.NO_MATCH:
            return _OccurrenceVerdict(
                _Evidence.MISMATCH,
                speaker=label,
                detail=(
                    f"the turn is labelled {label!r}, not {document_speaker!r}"
                ),
                labels=tuple(holders),
                across_turns=across_turns,
            )

    return _OccurrenceVerdict(
        _Evidence.SAME,
        speaker=distinct[0],
        detail=f"the turn is labelled {distinct[0]!r}",
        labels=tuple(holders),
        across_turns=across_turns,
    )


def _segment_occurrences(
    segments: Sequence[tuple[str | None, str]],
    quotation: str,
    document_speaker: str,
) -> list[_OccurrenceVerdict]:
    """Every occurrence of the quotation across ordered text segments."""
    parts: list[str] = []
    bounds: list[tuple[int, int, str | None]] = []
    position = 0
    for name, segment_text in segments:
        normalized = _normalize_text(segment_text)
        start, end = position, position + len(normalized)
        parts.append(normalized)
        bounds.append((start, end, name))
        position = end + 1  # the separating space

    joined = " ".join(parts)
    verdicts: list[_OccurrenceVerdict] = []
    for start, end in _find_occurrences(quotation, joined):
        unplaceable = False
        holders: list[str] = []
        for segment_start, segment_end, name in bounds:
            if segment_start < end and segment_end > start:
                if name is None:
                    unplaceable = True
                else:
                    holders.append(name)
        if unplaceable:
            verdicts.append(
                _OccurrenceVerdict(
                    _Evidence.UNDECIDED,
                    detail=_DETAIL_UNPLACEABLE,
                )
            )
        else:
            verdicts.append(_judge_turn_occurrence(holders, document_speaker))
    return verdicts


def _as_source_verdict(verdict: _OccurrenceVerdict) -> _SourceVerdict:
    """The same verdict, as a source-level answer."""
    return _SourceVerdict(
        verdict.evidence,
        verdict.speaker,
        verdict.detail,
        verdict.labels,
        verdict.across_turns,
    )


def _evaluate_turns(
    text: str, quotation: str, document_speaker: str
) -> _SourceVerdict:
    """What a diarized transcript says about every occurrence."""
    preamble, turns, unreadable = _parse_transcript(text)
    whole_holds = _holds(quotation, text)

    segments: list[tuple[str | None, str]] = []
    if preamble:
        segments.append((None, "\n".join(preamble)))
    segments.extend((turn.name, turn.text) for turn in turns)

    if unreadable:
        # Fail closed for every quotation the source holds, including one that
        # only the joined turns hold because a label word sits between its
        # parts. It never credits the named person and never someone else.
        if whole_holds or _segment_occurrences(
            segments, quotation, document_speaker
        ):
            return _SourceVerdict(
                _Evidence.UNDECIDED,
                detail=_DETAIL_UNREADABLE,
            )
        return _SourceVerdict(_Evidence.NOT_HELD)
    if not turns:
        if whole_holds:
            return _SourceVerdict(
                _Evidence.UNDECIDED,
                detail=(
                    "the source holds the words but no line is a turn label, so "
                    "no turn can be attributed"
                ),
            )
        return _SourceVerdict(_Evidence.NOT_HELD)

    verdicts = _segment_occurrences(segments, quotation, document_speaker)
    if not verdicts:
        if whole_holds:
            return _SourceVerdict(
                _Evidence.UNDECIDED,
                detail=(
                    "the source holds the words but they do not fall inside "
                    "the joined turns"
                ),
            )
        return _SourceVerdict(_Evidence.NOT_HELD)

    # Any occurrence in the named person's turns decides for that person, even
    # when another occurrence is undecided or belongs to someone else: a repeat
    # inside one source is not a conflict.
    for verdict in verdicts:
        if verdict.evidence is _Evidence.SAME:
            return _as_source_verdict(verdict)
    for verdict in verdicts:
        if verdict.evidence is _Evidence.UNDECIDED:
            return _as_source_verdict(verdict)
    for verdict in verdicts:
        if verdict.evidence is _Evidence.MISMATCH:
            return _as_source_verdict(verdict)
    # Every occurrence was NOT_HELD (only possible when the joined form holds
    # nothing after normalization).
    return _SourceVerdict(_Evidence.NOT_HELD)


def _evaluate_attributed_text(
    text: str, quotation: str, document_speaker: str
) -> _SourceVerdict:
    """An article or secondary transcription: it may name its own sources."""
    if not _holds(quotation, text):
        return _SourceVerdict(_Evidence.NOT_HELD)

    claiming = [
        claim
        for claim in extract_attributions(text)
        if claim.form is AttributionForm.ANCHORED
        and _holds(quotation, claim.content)
    ]

    # Any anchored attribution that holds the quotation and names the document's
    # speaker decides for that person, whatever another attribution says.
    for claim in claiming:
        if claim.speaker is not None and (
            _compare_names(document_speaker, claim.speaker)
            is _NameComparison.MATCH
        ):
            return _SourceVerdict(
                _Evidence.SAME,
                speaker=claim.speaker,
                detail=f"an anchored attribution there names {claim.speaker!r}",
            )

    for claim in claiming:
        if claim.speaker is None:
            return _SourceVerdict(
                _Evidence.UNDECIDED,
                detail=(
                    _DETAIL_PRONOUN
                    if claim.speaker_surface.casefold() in _PRONOUNS
                    else _DETAIL_NAME_TOO_LONG
                ),
            )
        if (
            _compare_names(document_speaker, claim.speaker)
            is _NameComparison.UNDECIDED
        ):
            if _suffixes_differ(document_speaker, claim.speaker):
                detail = (
                    f"an anchored attribution there names {claim.speaker!r}, "
                    f"whose suffixes differ from {document_speaker!r}"
                )
            else:
                detail = (
                    f"an anchored attribution there names {claim.speaker!r}, "
                    f"whose first name cannot be told apart from "
                    f"{document_speaker!r}"
                )
            return _SourceVerdict(
                _Evidence.UNDECIDED,
                speaker=claim.speaker,
                detail=detail,
            )

    for claim in claiming:
        if claim.speaker is not None and (
            _compare_names(document_speaker, claim.speaker)
            is _NameComparison.NO_MATCH
        ):
            return _SourceVerdict(
                _Evidence.MISMATCH,
                speaker=claim.speaker,
                detail=(
                    f"an anchored attribution there names {claim.speaker!r}, "
                    f"not {document_speaker!r}"
                ),
            )

    return _SourceVerdict(
        _Evidence.UNATTRIBUTED,
        detail="no anchored attribution there claims the words, so they are its own",
    )


def _evaluate_source(
    source: DeclaredSource, quotation: str, document_speaker: str
) -> _SourceVerdict:
    """What one readable declared source says about `quotation`."""
    assert source.text is not None
    kind = _coerce_kind(source.ref.source_kind)

    if kind is SourceKind.DIARIZED_TRANSCRIPT:
        return _evaluate_turns(source.text, quotation, document_speaker)
    if kind in (SourceKind.ARTICLE, SourceKind.SECONDARY_TRANSCRIPTION):
        return _evaluate_attributed_text(source.text, quotation, document_speaker)
    if kind is SourceKind.PRIMARY_TEXT:
        if _holds(quotation, source.text):
            return _SourceVerdict(
                _Evidence.UNDECIDED,
                detail="the source is primary text and no author is declared for it",
            )
        return _SourceVerdict(_Evidence.NOT_HELD)

    # No kind, an unknown kind, or an undiarized machine transcript: it can
    # hold the words but it can never say who said them.
    if _holds(quotation, source.text):
        return _SourceVerdict(
            _Evidence.UNDECIDED,
            detail="its kind cannot carry a speaker, so it can only hold the words",
        )
    return _SourceVerdict(_Evidence.NOT_HELD)


# ---------------------------------------------------------------------------
# Findings and coverage
# ---------------------------------------------------------------------------


def _quoted_labels(labels: Sequence[str]) -> str:
    """The labels quoted and joined for the across-turns summary."""
    quoted = [f"'{label}'" for label in labels]
    if len(quoted) == 1:
        return quoted[0]
    if len(quoted) == 2:
        return f"{quoted[0]} and {quoted[1]}"
    return ", ".join(quoted[:-1]) + f", and {quoted[-1]}"


def _secondary_note(kind: SourceKind | None) -> str:
    if kind is SourceKind.SECONDARY_TRANSCRIPTION:
        return (
            " This is a secondary transcription: it shows what the transcription "
            "says, not what the speaker said."
        )
    return ""


def _attribution(
    document_speaker: str,
    *,
    kind: SourceKind | None,
    outcome: AttributionOutcome | None,
    form_supported: QuoteForm | None = None,
) -> Attribution:
    """Build a fresh `Attribution`; never copy one and patch it."""
    return Attribution(
        speaker=document_speaker,
        form_claimed=QuoteForm.VERBATIM,
        form_supported=form_supported,
        source_kind=kind,
        outcome=outcome,
    )


def _flagged(
    *,
    claim_id: str,
    document_speaker: str,
    kind: SourceKind | None,
    outcome: AttributionOutcome,
    summary: str,
    basis: str,
) -> Finding:
    return Finding(
        check=CheckClass.ATTRIBUTION_INTEGRITY,
        claim_id=claim_id,
        determination=Determination.FLAGGED,
        severity=ATTRIBUTION_OUTCOME_SEVERITY[outcome],
        summary=summary,
        basis=basis,
        attribution=_attribution(document_speaker, kind=kind, outcome=outcome),
    )


def _unverified(
    *,
    claim_id: str,
    document_speaker: str,
    reached: bool,
    summary: str,
    basis: str,
) -> Finding:
    return Finding(
        check=CheckClass.ATTRIBUTION_INTEGRITY,
        claim_id=claim_id,
        determination=Determination.UNVERIFIED,
        reached=reached,
        summary=summary,
        basis=basis,
        attribution=_attribution(document_speaker, kind=None, outcome=None),
    )


def _verified(
    *,
    claim_id: str,
    document_speaker: str,
    kind: SourceKind,
    target: str,
    summary: str,
    basis: str,
) -> Finding:
    return Finding(
        check=CheckClass.ATTRIBUTION_INTEGRITY,
        claim_id=claim_id,
        determination=Determination.VERIFIED,
        summary=summary,
        basis=basis,
        checked_against=[
            Authority(citation=target, retrieved_from="declared-source")
        ],
        attribution=_attribution(
            document_speaker,
            kind=kind,
            outcome=None,
            form_supported=QuoteForm.VERBATIM,
        ),
    )


def _finding_for(
    claim_id: str,
    quotation: _Quotation,
    sources: Sequence[DeclaredSource],
) -> Finding:
    """Apply the determination rules to one quotation."""
    normalized = _normalized_quotation(quotation.text)
    verdicts: list[tuple[DeclaredSource, _SourceVerdict]] = []
    for source in sources:
        if source.text is None:
            continue
        verdicts.append(
            (source, _evaluate_source(source, normalized, quotation.speaker))
        )

    # Rule 1: any source credits the words to another person.
    for source, verdict in verdicts:
        if verdict.evidence is _Evidence.MISMATCH:
            kind = _coerce_kind(source.ref.source_kind)
            summary = (
                "the source credits the quotation to a different speaker"
                f" ({verdict.speaker or 'someone else'}, not {quotation.speaker})."
                + _secondary_note(kind)
            )
            basis = (
                f"The quotation appears in declared source {source.ref.target!r}; "
                f"{verdict.detail}."
            )
            return _flagged(
                claim_id=claim_id,
                document_speaker=quotation.speaker,
                kind=kind,
                outcome=AttributionOutcome.SPEAKER_MISMATCH,
                summary=summary,
                basis=basis,
            )

    # Rule 2: any source credits the words to the same person.
    for source, verdict in verdicts:
        if verdict.evidence is _Evidence.SAME:
            kind = _coerce_kind(source.ref.source_kind)
            assert kind is not None
            document_display = normalize_speaker_name(quotation.speaker)
            source_display = normalize_speaker_name(verdict.speaker or "")
            if kind is SourceKind.DIARIZED_TRANSCRIPT:
                if verdict.across_turns:
                    label_displays: list[str] = []
                    seen_displays: set[str] = set()
                    for label in verdict.labels:
                        display = normalize_speaker_name(label)
                        if display not in seen_displays:
                            seen_displays.add(display)
                            label_displays.append(display)
                    summary = (
                        "the source's turns are labelled "
                        f"{_quoted_labels(label_displays)}, which match the "
                        f"surname of {document_display}."
                    )
                else:
                    summary = (
                        f"the source's turn is labelled '{source_display}', "
                        f"which matches the surname of {document_display}."
                    )
            else:
                summary = (
                    f"the source credits the quotation to '{source_display}', "
                    f"which matches the surname of {document_display}."
                )
            summary += _secondary_note(kind)
            basis = (
                f"The quotation appears in declared source {source.ref.target!r}; "
                f"{verdict.detail}."
            )
            return _verified(
                claim_id=claim_id,
                document_speaker=quotation.speaker,
                kind=kind,
                target=source.ref.target,
                summary=summary,
                basis=basis,
            )

    # Rule 3: any source holds them as its author's or reporter's own words.
    for source, verdict in verdicts:
        if verdict.evidence is _Evidence.UNATTRIBUTED:
            kind = _coerce_kind(source.ref.source_kind)
            document_display = normalize_speaker_name(quotation.speaker)
            summary = (
                "the source holds these words but no anchored attribution there "
                f"names {document_display}."
            ) + _secondary_note(kind)
            basis = (
                f"The quotation appears in declared source {source.ref.target!r} "
                f"but {verdict.detail}."
            )
            return _flagged(
                claim_id=claim_id,
                document_speaker=quotation.speaker,
                kind=kind,
                outcome=AttributionOutcome.UNATTRIBUTED_IN_SOURCE,
                summary=summary,
                basis=basis,
            )

    # Rule 4: any source holds them but cannot decide who spoke.
    for source, verdict in verdicts:
        if verdict.evidence is _Evidence.UNDECIDED:
            return _unverified(
                claim_id=claim_id,
                document_speaker=quotation.speaker,
                reached=True,
                summary=(
                    "the quotation appears in a declared source, but that source "
                    "cannot say who said it"
                ),
                basis=(
                    f"Declared source {source.ref.target!r} holds the quotation, "
                    f"but {verdict.detail}."
                ),
            )

    # Rule 5: something was declared that could not be read at all.
    for source in sources:
        if source.text is None:
            return _unverified(
                claim_id=claim_id,
                document_speaker=quotation.speaker,
                reached=False,
                summary=(
                    "the quotation was not checked: a declared source has no text"
                ),
                basis=(
                    f"Declared source {source.ref.target!r} could not be obtained, "
                    "so the words were not compared against every declared source."
                ),
            )

    # Rule 6: every declared source was searched and none holds the words.
    if sources:
        attributable = [
            source
            for source in sources
            if supports_attribution(_coerce_kind(source.ref.source_kind))
        ]
        if attributable:
            kind = _coerce_kind(attributable[0].ref.source_kind)
            summary = (
                "quotation not found in the declared sources."
                + _secondary_note(kind)
            )
            basis = (
                "Every declared source was searched and none contains the "
                "quotation after normalization. A source outside the declared "
                "list would look the same, so this says the words are not in "
                "the sources the document declared, not that they are wrong."
            )
            return _flagged(
                claim_id=claim_id,
                document_speaker=quotation.speaker,
                kind=kind,
                outcome=AttributionOutcome.CONTENT_NOT_FOUND,
                summary=summary,
                basis=basis,
            )
        # No source can carry a speaker. An outcome is forbidden on such a
        # source, and a source that cannot carry a speaker never flags.
        return _unverified(
            claim_id=claim_id,
            document_speaker=quotation.speaker,
            reached=True,
            summary=(
                "quotation not found in the declared sources, but no declared "
                "source can carry a speaker"
            ),
            basis=(
                "Every declared source was searched and none contains the "
                "quotation; every one is an undiarized transcription or declares "
                "no kind, so none can decide who said it."
            ),
        )

    # Rule 7: nothing was declared.
    return _unverified(
        claim_id=claim_id,
        document_speaker=quotation.speaker,
        reached=False,
        summary="the quotation was not checked: no declared sources",
        basis=(
            "The document declares no sources, so there was nothing to compare "
            "the quotation's attribution against."
        ),
    )


def _coverage_notes(
    sources: Sequence[DeclaredSource],
    claims: Sequence[AttributionClaim],
    *,
    quotations_found: int = 0,
    empty_quotations: int = 0,
) -> list[CoverageNote]:
    notes: list[CoverageNote] = []

    declared = len(sources)
    without_kind = sum(1 for source in sources if source.ref.source_kind is None)
    if without_kind > 0:
        notes.append(
            CoverageNote(
                check=CheckClass.ATTRIBUTION_INTEGRITY,
                examined=declared,
                reached=declared - without_kind,
                summary=(
                    f"attribution not checked: {without_kind} of {declared} "
                    "sources declare no kind"
                ),
                basis=(
                    "A source with no declared kind can hold the words but "
                    "cannot say who spoke them, so it cannot decide an "
                    "attribution and is counted as not reached."
                ),
            )
        )

    attributions = list(claims)
    uncheckable = sum(1 for claim in attributions if not claim.checkable)
    if uncheckable > 0:
        notes.append(
            CoverageNote(
                check=CheckClass.ATTRIBUTION_INTEGRITY,
                examined=len(attributions),
                reached=len(attributions) - uncheckable,
                summary=(
                    f"attribution not checked: {uncheckable} of "
                    f"{len(attributions)} attributions are reported speech or "
                    "name no speaker"
                ),
                basis=(
                    "A reported attribution has no quotation to match against a "
                    "source, and an attribution to a pronoun has no name to "
                    "compare, nor has a name longer than the check reads. All "
                    "are inventoried but not adjudicated."
                ),
            )
        )

    if empty_quotations > 0:
        notes.append(
            CoverageNote(
                check=CheckClass.ATTRIBUTION_INTEGRITY,
                examined=quotations_found,
                reached=quotations_found - empty_quotations,
                summary=(
                    f"attribution not checked: {empty_quotations} of "
                    f"{quotations_found} quotations have no words after "
                    "normalization"
                ),
                basis=(
                    "A quotation that is only punctuation or whitespace leaves "
                    "nothing to compare with a source, so it gets no finding and "
                    "is counted as not reached."
                ),
            )
        )

    return notes


def _body_after_frontmatter(document: str) -> str:
    match = _FRONTMATTER_RE.match(document)
    return document[match.end() :] if match else document


def _all_quotations(
    body: str,
) -> tuple[list[_Quotation], list[AttributionClaim]]:
    """Every quotation found in document order, plus all extracted claims.

    This includes quotations whose normalized form is empty; the caller counts
    and then drops them.
    """
    claims = extract_attributions(body)
    quotations = [
        _Quotation(
            offset=claim.span[0],
            speaker=claim.speaker or "",
            text=claim.content,
        )
        for claim in claims
        if claim.checkable
    ]

    # The key the job before the fix round used: the normalized words and the
    # speaker as printed. Restored; the fix round's name-rule key was out of
    # scope.
    seen = {
        (_normalized_quotation(item.text), item.speaker) for item in quotations
    }
    for item in _blockquote_quotations(body):
        key = (_normalized_quotation(item.text), item.speaker)
        if key in seen:
            continue
        seen.add(key)
        quotations.append(item)

    quotations.sort(key=lambda item: item.offset)
    return quotations, claims


def check_attributions(
    document: str, sources: Sequence[DeclaredSource]
) -> CheckResult:
    """Check every quotation the document credits to a named person.

    The caller supplies the declared sources and whatever text it could read
    for each. This function performs no I/O.
    """
    body = _body_after_frontmatter(document)
    quotations, claims = _all_quotations(body)

    quotations_found = len(quotations)
    checkable = [
        quotation
        for quotation in quotations
        if _normalized_quotation(quotation.text)
    ]
    empty_quotations = quotations_found - len(checkable)
    notes = _coverage_notes(
        sources,
        claims,
        quotations_found=quotations_found,
        empty_quotations=empty_quotations,
    )

    findings = [
        _finding_for(f"attribution-{number}", quotation, sources)
        for number, quotation in enumerate(checkable, start=1)
    ]
    return CheckResult.of(findings, coverage=notes)
