"""Attribution claims — who a document says produced a passage.

Quote integrity asks whether wording exists in a source. Attribution integrity
asks whether the source says *this person* produced it. This module does the
first half: it finds the claims. It does not adjudicate them.

Enumeration is worth shipping on its own, because an attribution claim is
currently invisible to every other check here. "X says Y" with no quotation
marks is not a citation, not a quotation, and not a claim about the law — so a
document's attribution surface is unmeasured, and unmeasured is where this
project's failures have consistently lived. Listing the claims converts an
unbounded risk into a finite one.

Five documented failures motivate it, all from this vault, all caught by hand:

    McCormack    undiarized ASR merged two speakers; the text was attributed to
                 the wrong one
    Ramanathan   a quotation attributed to a named executive that appears
                 nowhere in the transcript
    Weinberg     an attributed clause carrying the opposite of what was said
    Levy         a paraphrase presented as verbatim
    Fox          a reporter's characterisation attributed to the subject, with
                 the hedge stripped in the move

Note the last one has no quotation marks at all. That is why enumeration comes
before adjudication: the claims that most need checking are the ones no
quotation-shaped check can see.

See docs/design-attribution-integrity.md for the full check-class design.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from beacon.textutil import quoted_spans

#: Verbs and phrases that credit a passage to someone on their own: one of these
#: counts straight after a name or a pronoun, and after a name with an
#: appositive; a pronoun takes no appositive. It needs no complement to do so.
#: Deliberately broad on reporting verbs and narrow on everything else: a missed
#: cue is a claim that never reaches the inventory, which is the failure mode
#: that matters here. Verbs that only report with a complement live in
#: `_COMPLEMENT_CUE` instead.
_SPEECH_CUE = (
    r"said|says|say|wrote|writes|told|tells|argued|argues|noted|notes|"
    r"observed|observes|claimed|claims|described|describes|added|adds|"
    r"explained|explains|recalled|recalls|recounted|recounts|stated|states|"
    r"reported|reports|testified|testifies|articulated|articulates|"
    r"framed|frames|conceded|concedes|acknowledged|acknowledges|"
    r"warned|warns|insisted|insists|put it|calls it|called it"
)

#: Verbs that only report when a complement follows. `… maintained the bridge`
#: and `… denied him entry` report upkeep and a refusal, not speech, so one of
#: these counts only when `_COMPLEMENT_AFTER` follows it. Lower case only.
_COMPLEMENT_CUE = (
    r"suggested|suggests|proposed|proposes|asserted|asserts|predicted|predicts|"
    r"denied|denies|maintained|maintains|cautioned|cautions|promised|promises"
)

#: What may follow a `_COMPLEMENT_CUE` word for it to count: after any
#: whitespace, line breaks included, the word `that`, a quotation mark, the word
#: `not`, or a word of five or more letters ending in "ing"; or a colon straight
#: after the word, with nothing between. The `-ing` branch also admits nouns
#: ending in "ing" ("funding"), a known limit of the rule.
_COMPLEMENT_AFTER = r"(?::|\s*(?:that\b|[\"“]|not\b|[a-z]{2,}ing\b))"

#: One to four capitalised tokens. Initials and internal punctuation allowed so
#: "Raghu Ramanathan", "M. Fox" and "O'Brien" survive.
_NAME = r"(?:[A-Z][\w'’\-]*\.?(?:\s+[A-Z][\w'’\-]*\.?){0,3})"  # noqa: RUF001

#: Capitalised words that begin sentences and are not speakers. Without this,
#: every sentence opening with "The" or "This" before a reporting verb produces
#: a phantom speaker.
_NOT_A_SPEAKER = frozenset(
    [
        "the",
        "this",
        "that",
        "these",
        "those",
        "but",
        "and",
        "however",
        "here",
        "there",
        "what",
        "which",
        "who",
        "whose",
        "if",
        "as",
        "in",
        "on",
        "at",
        "a",
        "an",
        "both",
        "neither",
        "either",
        "some",
        "many",
        "most",
        "one",
        "two",
        "three",
        "when",
        "where",
        "while",
        "though",
        "although",
        "because",
        "so",
        "then",
        "now",
        "later",
        "today",
        "yesterday",
        "still",
        "yet",
        "also",
        "thus",
        "hence",
        "therefore",
        "meanwhile",
        "instead",
        "rather",
    ]
)

#: Pronoun subjects are real attribution claims whose speaker cannot be resolved
#: without coreference. They are inventoried and marked, never silently dropped:
#: an unresolvable attribution is harder for a human to check, not easier.
_PRONOUNS = frozenset(["he", "she", "they", "it", "we", "i", "you"])

#: Possessive determiners are never speakers. "Its described function is
#: structural" is an adjective, not a report.
_POSSESSIVES = frozenset(["its", "his", "her", "their", "our", "my", "your"])

#: A determiner before a *one-word* capitalised token marks a common noun rather
#: than a name: "the AI told us" attributes nothing to anyone called AI.
#: Multi-token names are exempt, because "The Financial Times reported" is one.
_DETERMINER_BEFORE_RE = re.compile(r"\b(?:the|a|an)\s+$", re.I)

#: A gerund is a heading or a noun phrase, not a speaker: "## Drafting notes".
_GERUND_RE = re.compile(r"ing$", re.I)

#: Subject first, cue second: `Maria Okafor said …`. A name or a pronoun may be
#: the subject, and only a `_SPEECH_CUE` word counts here, because those need no
#: complement. Two widenings sit below: a `_COMPLEMENT_CUE` word needs a
#: complement to count, and a name may carry a bracketed appositive between it
#: and its cue (`Maria Okafor, the director, said …`), which only a name may do.
_SUBJECT_FIRST_RE = re.compile(
    rf"\b(?P<name>{_NAME}|[Hh]e|[Ss]he|[Tt]hey|[Ii]t|[Ww]e)\s+(?P<cue>{_SPEECH_CUE})\b"
)

#: Subject first, then a complement-requiring cue. The complement lookahead is
#: zero-width and outside the match, so the span still ends with the verb.
_SUBJECT_FIRST_COMPLEMENT_RE = re.compile(
    rf"\b(?P<name>{_NAME}|[Hh]e|[Ss]he|[Tt]hey|[Ii]t|[Ww]e)\s+"
    rf"(?P<cue>{_COMPLEMENT_CUE})\b(?={_COMPLEMENT_AFTER})"
)

#: A name, then an appositive, then a cue. The appositive begins with a
#: lower-case letter, is one to eighty characters, and holds no comma, period,
#: quotation mark, semicolon, colon or line break; apostrophes are allowed. It
#: must close with a comma before the cue, so a following clause is not mistaken
#: for its tail. Pronouns are not names here: `He, the director, said …` is left
#: out, and so is a pronoun spelled after a sentence opener.
_APPOSITIVE_BODY = r"[a-z][^,.\"“”;:\n]{0,79}"
_APPOSITIVE_RE = re.compile(
    rf"\b(?P<name>{_NAME}), "
    rf"(?P<appositive>{_APPOSITIVE_BODY}), "
    rf"(?P<cue>{_SPEECH_CUE}|(?:{_COMPLEMENT_CUE})(?={_COMPLEMENT_AFTER}))\b"
)

#: Inversion — `"…," said Fox.` Anchored to a preceding quotation mark on
#: purpose: bare `said <Capitalised>` also matches "said Beacon should ship",
#: where the capitalised token is the subject of the reported clause rather than
#: the speaker.
_INVERTED_RE = re.compile(
    rf"[\"”][,.]?\s+(?P<cue>said|says|wrote|told|noted|added|explained|argued|"
    rf"recalled|observed)\s+(?P<name>{_NAME})\b"
)

#: Case-insensitivity cannot be applied to these patterns as a whole: `re.I`
#: makes the `[A-Z]` in the name class match lowercase, so "according to the
#: report" yields "report" as a speaker. Sentence-initial capitals are spelled
#: out instead.
_ACCORDING_TO_RE = re.compile(rf"\b(?P<cue>[Aa]ccording to)\s+(?P<name>{_NAME})\b")

#: The name class admits apostrophes so "O'Brien" survives, which means a greedy
#: match swallows the possessive it is supposed to leave behind. Matched lazily
#: here so "Junestrand's" yields the name and the suffix separately.
_IN_WORDS_RE = re.compile(
    r"\b(?P<cue>[Ii]n)\s+(?P<name>[A-Z][\w'’\-]*?(?:\s+[A-Z][\w'’\-]*?){0,3})"  # noqa: RUF001
    r"(?:'s|’s)\s+(?:own\s+)?words\b"  # noqa: RUF001
)

_PER_RE = re.compile(rf"(?<![\w-])(?P<cue>per)\s+(?P<name>{_NAME})\b")

#: An attribution dash following a quotation: `> "…" — David Fox`. Requires a
#: quotation mark earlier on the same line so ordinary em-dashes are not read as
#: attributions.
_DASH_ATTRIB_RE = re.compile(
    rf"[\"”][^\n]{{0,40}}?(?P<cue>—|–|--)\s*(?P<name>{_NAME})\s*$",  # noqa: RUF001
    re.M,
)

#: How far from the cue a quotation may sit and still be the thing attributed.
ANCHOR_WINDOW_CHARS = 200

#: A quotation in a *different sentence* is not what a cue attributes, however
#: close it sits. Without this, `"…," McCormack said. Its tooling, Fox says, …`
#: hands McCormack's words to Fox — inventing exactly the kind of misattribution
#: this module exists to surface. Abbreviations ("v.", "U.S.") make the rule
#: over-trigger, which downgrades a claim to REPORTED: under-claiming
#: checkability rather than over-claiming it, which is the right direction.
_SENTENCE_BREAK_RE = re.compile(r"[.!?][\"'”’)\]]*\s|\n\s*\n")  # noqa: RUF001

#: Bounds the reported-speech excerpt so the inventory stays readable.
MAX_EXCERPT_CHARS = 300


class AttributionForm(StrEnum):
    """How the document presents the attributed material."""

    ANCHORED = "anchored"
    """A quotation sits beside the cue. The attributed span is unambiguous, so
    this claim is checkable against a source today."""

    REPORTED = "reported"
    """Reported speech with no quotation marks. Delimiting what was actually
    claimed needs judgment, so this is inventoried but not yet checkable."""


@dataclass(frozen=True, slots=True)
class AttributionClaim:
    """One assertion that a named party produced some content."""

    speaker: str | None
    """The resolved name, or None when the subject is a pronoun."""

    speaker_surface: str
    """What actually appeared in the text."""

    cue: str
    form: AttributionForm
    content: str
    """The quotation when anchored; the surrounding excerpt when reported."""

    line: int
    span: tuple[int, int]

    @property
    def resolved(self) -> bool:
        """False when the speaker is a pronoun and needs coreference."""
        return self.speaker is not None

    @property
    def checkable(self) -> bool:
        """Whether Tier 1 could adjudicate this claim as it stands."""
        return self.form is AttributionForm.ANCHORED and self.resolved


def _line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _classify_speaker(surface: str) -> tuple[str | None, bool]:
    """Return (resolved name, is_attribution). Rejects sentence-openers."""
    cleaned = surface.strip()
    lowered = cleaned.lower()
    if lowered in _PRONOUNS:
        return None, True
    if lowered in _POSSESSIVES or _GERUND_RE.search(
        cleaned.split()[-1] if cleaned.split() else ""
    ):
        return None, False
    first = lowered.split()[0] if lowered.split() else ""
    # A lone sentence-opener is not a speaker. A multi-token phrase beginning
    # with one ("The Financial Times reported") keeps the rest.
    if first in _NOT_A_SPEAKER:
        remainder = " ".join(cleaned.split()[1:])
        if not remainder:
            return None, False
        return remainder, True
    return cleaned, True


def _pronoun_takes_no_appositive(speaker: str | None) -> bool:
    """Whether a classified speaker is a pronoun, which takes no appositive.

    Takes the speaker `_classify_speaker` already returned rather than the raw
    surface, so the name is not classified a second time. A `None` speaker is a
    bare pronoun; case is ignored, so `He` and `he` both count.
    """
    return speaker is None or speaker.lower() in _PRONOUNS


def _excerpt(text: str, start: int, end: int) -> str:
    """The sentence-ish neighbourhood of a cue, for reported speech."""
    left = text.rfind(".", max(0, start - MAX_EXCERPT_CHARS), start)
    left = left + 1 if left != -1 else max(0, start - MAX_EXCERPT_CHARS)
    right = text.find(".", end, end + MAX_EXCERPT_CHARS)
    right = right + 1 if right != -1 else min(len(text), end + MAX_EXCERPT_CHARS)
    return " ".join(text[left:right].split())


def extract_attributions(text: str) -> list[AttributionClaim]:
    """Every attribution claim in the document, in order, de-duplicated by span."""
    spans = quoted_spans(text)
    claims: dict[tuple[int, int], AttributionClaim] = {}

    patterns = (
        _DASH_ATTRIB_RE,
        _INVERTED_RE,
        _IN_WORDS_RE,
        _ACCORDING_TO_RE,
        _PER_RE,
        _SUBJECT_FIRST_RE,
        _SUBJECT_FIRST_COMPLEMENT_RE,
        _APPOSITIVE_RE,
    )

    for pattern in patterns:
        for match in pattern.finditer(text):
            surface = match.group("name")
            speaker, is_attribution = _classify_speaker(surface)
            if not is_attribution:
                continue
            if pattern is _APPOSITIVE_RE and _pronoun_takes_no_appositive(speaker):
                continue
            if len(surface.split()) == 1 and _DETERMINER_BEFORE_RE.search(
                text[: match.start("name")]
            ):
                continue

            cue_start, cue_end = match.start("cue"), match.end("cue")

            nearest = _nearest_quotation(text, spans, cue_start, cue_end)
            if nearest is not None:
                form, content = AttributionForm.ANCHORED, nearest
            else:
                form, content = (
                    AttributionForm.REPORTED,
                    _excerpt(text, match.start(), match.end()),
                )

            key = (match.start(), match.end())
            if any(s <= key[0] < e for s, e in claims):
                continue
            claims[key] = AttributionClaim(
                speaker=speaker,
                speaker_surface=surface.strip(),
                cue=match.group("cue").lower(),
                form=form,
                content=content,
                line=_line_of(text, match.start()),
                span=key,
            )

    return [claims[k] for k in sorted(claims)]


def _nearest_quotation(
    text: str, spans: list[tuple[int, int, str]], cue_start: int, cue_end: int
) -> str | None:
    """The quotation a cue attributes, if one is close enough to be that.

    Close enough means: within the window, and in the same sentence. Proximity
    alone is not enough — the sentence before ends with someone else's words.
    """
    best: tuple[int, str] | None = None
    for start, end, inner in spans:
        if start <= cue_start and cue_end <= end:
            continue  # the cue is inside the quotation; not its attribution
        if end <= cue_start:
            between, distance = text[end:cue_start], cue_start - end
        elif start >= cue_end:
            between, distance = text[cue_end:start], start - cue_end
        else:
            between, distance = "", 0
        if distance > ANCHOR_WINDOW_CHARS or _SENTENCE_BREAK_RE.search(between):
            continue
        if best is None or distance < best[0]:
            best = (distance, inner)
    return None if best is None else " ".join(best[1].split())


@dataclass(frozen=True, slots=True)
class AttributionInventory:
    """What a document claims about who said what."""

    claims: list[AttributionClaim]

    @property
    def speakers(self) -> list[str]:
        return sorted({c.speaker for c in self.claims if c.speaker})

    @property
    def anchored(self) -> list[AttributionClaim]:
        return [c for c in self.claims if c.form is AttributionForm.ANCHORED]

    @property
    def reported(self) -> list[AttributionClaim]:
        return [c for c in self.claims if c.form is AttributionForm.REPORTED]

    @property
    def unresolved(self) -> list[AttributionClaim]:
        return [c for c in self.claims if not c.resolved]


def inventory(text: str) -> AttributionInventory:
    """Enumerate a document's attribution surface."""
    return AttributionInventory(claims=extract_attributions(text))
