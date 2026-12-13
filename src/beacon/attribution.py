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

from beacon.textutil import long_curly_quoted_spans, quoted_spans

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

#: The most capitalised tokens a name may hold. A press-office credit carries
#: its titles and agency before the name ("NASA Associate Administrator Amit
#: Kshatriya" is five), and a window of four cut that credit before the surname,
#: which then accused a correct attribution. A credit longer than this is not
#: cut: `extract_attributions` leaves its speaker unresolved (see
#: `_runs_past_window`).
MAX_NAME_TOKENS = 7

#: Abbreviations whose period does not end a name: `Sen. Cindy Hyde-Smith`,
#: `Mary St. John`, `Pat Lee Jr.`. Any other word ending in a period ends the
#: name there, because that period is far more often a sentence end
#: (`said Pat Lee. The agency …`). An abbreviation missing from this list, in
#: front of a name, cuts the name at it: a known limit.
_NAME_ABBREVIATIONS = (
    "Mr|Mrs|Ms|Mx|Dr|Prof|Hon|Rev|Fr|Sr|Jr|Esq|St|Ste|Mt|Ft|Sen|Rep|Gov|Pres|"
    "Lt|Gen|Col|Maj|Capt|Cmdr|Cdr|Adm|Sgt|Cpl|Pvt|Supt|Insp|Det|Atty|Amb|Sec|"
    "Rt|Messrs|Mme|Mlle"
)

#: One name token: a listed abbreviation or an initial with its period, or a
#: capitalised word with no period. Internal punctuation is allowed so
#: "M. Fox" and "O'Brien" survive.
_NAME_TOKEN = (
    rf"(?:(?:{_NAME_ABBREVIATIONS})\.|[A-Z]\.|[A-Z][\w'’\-]*)"  # noqa: RUF001
)

#: One to `MAX_NAME_TOKENS` capitalised tokens, joined by spaces or tabs only:
#: a name never runs across a line break ("Nelson.\n\nKey" was once a speaker).
_NAME = rf"(?:{_NAME_TOKEN}(?:[ \t]+{_NAME_TOKEN}){{0,{MAX_NAME_TOKENS - 1}}})"

#: What, straight after a name that follows its cue, shows the name ran past the
#: window: another capitalised word on the same line.
_MORE_NAME_RE = re.compile(r"[ \t]+[A-Z]")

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
#: Many surnames end the same way (Streeting, Fleming, King), so the rule is
#: narrower than "the last word ends in -ing": see `_is_gerund_phrase`.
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

#: The patterns whose name follows its cue (`said X`, `according to X`, `per X`,
#: `— X`, `in X's own words`). A heading cannot stand there, so a one-word name
#: ending in -ing after one of these cues is read as a name.
_NAME_AFTER_CUE_PATTERNS = (
    _INVERTED_RE,
    _ACCORDING_TO_RE,
    _PER_RE,
    _DASH_ATTRIB_RE,
    _IN_WORDS_RE,
)

#: How far from the cue a quotation may sit and still be the thing attributed.
ANCHOR_WINDOW_CHARS = 200

#: The longest curly quotation a credit may anchor to. `quoted_spans` stops at
#: 600 characters, the bound quote integrity uses for a quotation in a brief. A
#: press release quotes its speaker at more length than that (1,153 characters
#: in one release), and a credit beside a quotation with no span fell back to
#: REPORTED, so the source read the words as its own and accused a correct
#: attribution. Only attribution reads these longer spans; quote integrity's
#: bounds do not change.
MAX_ATTRIBUTED_QUOTE_CHARS = 3000


def _attribution_spans(text: str) -> list[tuple[int, int, str]]:
    """The quoted spans a credit may anchor to, in document order.

    Every span `quoted_spans` finds, plus each longer curly quotation of up to
    `MAX_ATTRIBUTED_QUOTE_CHARS` characters within one paragraph
    (`long_curly_quoted_spans`).
    """
    spans = quoted_spans(text)
    spans.extend(long_curly_quoted_spans(text, MAX_ATTRIBUTED_QUOTE_CHARS))
    return sorted(spans)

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
    """The resolved name, or None when the subject is a pronoun or a name that
    runs past `MAX_NAME_TOKENS` after its cue."""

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
        """False when the speaker is a pronoun and needs coreference, or a name
        too long to read whole."""
        return self.speaker is not None

    @property
    def checkable(self) -> bool:
        """Whether Tier 1 could adjudicate this claim as it stands."""
        return self.form is AttributionForm.ANCHORED and self.resolved


def _line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _is_gerund_phrase(tokens: list[str], name_after_cue: bool) -> bool:
    """Whether the words read as a gerund phrase ("Drafting notes") rather than a name.

    Only a phrase whose last word ends in -ing can be one. One such word before its
    cue is a heading ("## Drafting notes"); after its cue (`said King`) it is a name.
    Several words are a phrase only when the first word ends in -ing too ("Opening
    Briefing notes"); otherwise they are a name ending in an -ing surname ("Wes
    Streeting"). A one-word -ing surname before its cue ("King said") is still read
    as a heading: a stated limit.
    """
    if not tokens or not _GERUND_RE.search(tokens[-1]):
        return False
    if len(tokens) == 1:
        return not name_after_cue
    return _GERUND_RE.search(tokens[0]) is not None


def _classify_speaker(
    surface: str, name_after_cue: bool = False
) -> tuple[str | None, bool]:
    """Return (resolved name, is_attribution). Rejects sentence-openers."""
    cleaned = surface.strip()
    lowered = cleaned.lower()
    if lowered in _PRONOUNS:
        return None, True
    if lowered in _POSSESSIVES or _is_gerund_phrase(cleaned.split(), name_after_cue):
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


def _runs_past_window(
    pattern: re.Pattern[str], text: str, match: re.Match[str]
) -> bool:
    """Whether a name after its cue was cut by the window, not by the text.

    A cut name is never compared: its last word may be a given name, so a
    correct credit would read as someone else. The claim is kept, with its
    speaker unresolved, so a source that holds it abstains instead of accusing.

    Only the patterns whose name follows its cue can cut a name before its
    surname. A name before its cue that runs past the window loses words at its
    front, and keeps the surname the comparison turns on.
    """
    if pattern not in (_INVERTED_RE, _ACCORDING_TO_RE, _PER_RE):
        return False
    return _MORE_NAME_RE.match(text, match.end("name")) is not None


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
    spans = _attribution_spans(text)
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
            speaker, is_attribution = _classify_speaker(
                surface, name_after_cue=pattern in _NAME_AFTER_CUE_PATTERNS
            )
            if not is_attribution:
                continue
            if pattern is _APPOSITIVE_RE and _pronoun_takes_no_appositive(speaker):
                continue
            if len(surface.split()) == 1 and _DETERMINER_BEFORE_RE.search(
                text[: match.start("name")]
            ):
                continue

            if _runs_past_window(pattern, text, match):
                speaker = None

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
