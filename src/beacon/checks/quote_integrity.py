"""Quote integrity — does the quoted text actually appear in the source.

Deterministic. No model, no inference, no cost. A quotation either occurs in the
cited source or it does not, and that is a string question — which makes this the
cheapest useful check in the system and the one whose verdicts are hardest to
argue with.

It serves both arenas from one implementation. Against a court opinion it catches
the misquoted-authority failure mode; against a declared web or document source
it catches the same failure in ordinary writing. The only thing that differs is
which GroundTruthSource resolves the reference.

The whole difficulty is avoiding false accusations, because correct quotation
practice deliberately alters the quoted string:

    ellipsis          "the Court held ... that the statute applies"
    alteration        "[t]he Court held" for a capitalization change
    typography        curly quotes, en dashes, non-breaking spaces from a PDF
    whitespace        line wrapping, hyphenation, column breaks

A checker that compares raw strings rejects all four and tells the author their
correct quotation is fabricated. So matching proceeds in tiers, from strictest to
most permissive, and reports which tier succeeded — the author can see whether
the match was exact or required normalization.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from enum import StrEnum
from functools import cache, lru_cache

from beacon.checks.attachment import Attachment
from beacon.checks.base import Check, CheckContext, CheckResult
from beacon.schema import CheckClass, Claim, Determination, Finding, QuoteNote, Severity
from beacon.textutil import (
    _ELLIPSIS_RE,
    _EQUIV_TABLE,
    _LINE_BREAK_HYPHEN_RE,
    SOFT_HYPHEN_BREAK_RE,
    normalise_for_comparison,
    rejoin_line_breaks_sites,
    split_on_ellipsis,
    strip_bracket_alterations,
    unpaired_quote_marks,
)
from beacon.verifier.base import ModelTier

#: Below this length a fragment matches by coincidence — "the court" appears in
#: every opinion — so an elided quotation whose pieces are all shorter than this
#: is not treated as verified.
MIN_FRAGMENT_CHARS = 24

#: A quotation this similar to a passage in the source is a misquotation of that
#: passage, not an absence. Below it, the wording has diverged far enough that
#: pointing at a "closest match" would mislead more than it helps.
NEAR_MISS_RATIO = 0.85

#: The quotation and the source must share a run at least this long before a
#: near-miss is claimed, so unrelated prose of similar shape cannot qualify.
MIN_ANCHOR_CHARS = 20

#: A bracketed alteration stands in for a word or a short phrase. Across a bracket, the
#: source may carry at most this many characters the quotation replaced; a longer
#: omission needs an ellipsis (standard citation practice). The same 40 already bounds bracket CONTENT
#: in `strip_bracket_alterations`.
BRACKET_GAP_MAX_CHARS = 40

#: The fewest words outside the brackets that a BRACKETED match may rest on. The check
#: declines quotations under 40 characters as too short to judge (`MIN_QUOTATION_CHARS`),
#: and 6 words is about 40 characters of legal prose.
MIN_UNBRACKETED_WORDS = 6

_ANY_BRACKET_RE = re.compile(r"\[[^\[\]]*\]")
#: `[W]here`: one letter, starting a word. It changes the case of the SOURCE'S OWN letter,
#: so it is content, never a split point. Splitting there let "here, there is…" start
#: anywhere, and it matched inside "where, as HERE, there is…": an unmarked omission of
#: "as here" absorbed at the edge. Found on a planted misquote.
#: Only before a LOWER-case letter: `[a]` before a word and `extend[s]` are alterations.
_CASE_CHANGE_RE = re.compile(r"(?<![A-Za-z])\[([A-Za-z])\](?=[a-z])")
_WORD_RE = re.compile(r"\w+")
#: How a bracketed quotation whose first-word bracket sits inside a source word is explained;
#: the finding's summary is chosen by it.
BRACKET_INSIDE_WORD = "the bracket joined to the quotation's first word stands inside the source word"
BRACKET_INSIDE_LAST_WORD = "the bracket joined to the quotation's last word stands inside the source word"
#: How a bracketed quotation carrying an EMPTY bracket is explained; the summary is chosen by it.
EMPTY_BRACKET = "the quotation carries an empty bracket, which marks omitted text without saying what it was"
#: The endings an attached empty bracket may stand in for: In standard citation practice `[]` marks letters
#: omitted from a word, and none of these can carry a negation.
_WORD_ENDINGS = frozenset({"s", "es", "'s", "d", "ed", "ing"})
#: The shortest stem an ending may be omitted from, so `i[]` for "is" and `an[]` for "and"
#: stay withheld.
MIN_ENDING_STEM = 3
_STEM_RE = re.compile(r"(\w+)$")
_TRAILING_ENDING_RE = re.compile(r"'s|\w+")


def _is_word_ending(stem: str, replaced: str) -> bool:
    """True if `replaced` is an ending `[]` may mark on `stem`."""
    if len(stem) < MIN_ENDING_STEM or not stem.isalpha():
        return False
    if replaced in _WORD_ENDINGS:
        return True
    # A doubled final consonant: `submit[]` for "submitted".
    return (replaced[:1] == stem[-1] and replaced[:1] not in "aeiou"
            and replaced[:1].isalpha() and replaced[1:] in ("ed", "ing"))


def _word_at(source: str, index: int) -> str:
    """The whole source word that `index` falls inside."""
    lo = hi = index
    while lo > 0 and (source[lo - 1].isalnum() or not _is_boundary(source, lo - 1)):
        lo -= 1
    while hi < len(source) and (source[hi].isalnum() or not _is_boundary(source, hi + 1)):
        hi += 1
    return source[lo:hi]


def _find_anchored(text: str, source: str, start: int = 0) -> tuple[int, int]:
    """(first occurrence at a word boundary on both edges, first occurrence at all).

    Either is -1 when there is none. A path takes the first ANCHORED occurrence, never the
    first occurrence and then tests it: a quotation found once mid-word and once at word
    boundaries is anchored. An edge is anchored when the quotation's own character there is
    not a letter or digit, or the source's character just outside it is not, which
    `_is_boundary` decides since the matched span's characters are the quotation's.
    """
    first = at = source.find(text, start)
    while at != -1:
        if _is_boundary(source, at) and _is_boundary(source, at + len(text)):
            return at, first
        at = source.find(text, at + 1)
    return -1, first


def _edge_miss(source: str, at: int, end: int, edge_left: str, edge_right: str) -> str | None:
    """The explanation for a span whose edge falls inside a source word, or None."""
    for index, edge in ((at, edge_left), (end, edge_right)):
        if not _is_boundary(source, index):
            return f"{edge} inside the source word {_word_at(source, index)!r}"
    return None


#: How a tier is printed, where that differs from its stored value. The stored value
#: "normalised" stays, since records and JSON readers hold it; users read US spelling.
_TIER_LABEL = {"normalised": "normalized"}


def tier_label(tier: str) -> str:
    """The tier as a finding prints it."""
    return _TIER_LABEL.get(str(tier), str(tier))


#: How each edge is named. An inner edge is one beside an ellipsis.
_BEGINS, _ENDS = "the quotation begins", "the quotation ends"
_BESIDE_ELLIPSIS = "a fragment of the quotation beside an ellipsis stops"


class MatchTier(StrEnum):
    EXACT = "exact"
    NORMALISED = "normalised"
    ELIDED = "elided"
    BRACKETED = "bracketed"
    """The words outside the brackets appear in order; the brackets are the author's
    disclosed alterations, named in the explanation."""
    BRACKETED_UNDER_GUARD = "bracketed_under_guard"
    """As BRACKETED, but too little of the quotation is outside the brackets to rest a
    verification on. Reported UNVERIFIED: it neither passes nor accuses."""
    ELIDED_OVER_NEGATION = "elided_over_negation"
    """Every fragment of an elided quotation places in order at word boundaries, but in
    every such placement the source text an inner ellipsis leaves out holds a negation.
    Reported UNVERIFIED: it neither passes nor accuses (scope 3, Rule A)."""
    JOINED_ACROSS_LINE_BREAK = "joined_across_line_break"
    """The wording matches only if two source words on either side of a line break are
    read as one word: "now" / "here" read as "nowhere". The source may print two words
    there, so the join cannot be checked. Reported UNVERIFIED, naming the words: never a
    pass and never an accusation."""
    END_MARK_CHANGED = "end_mark_changed"
    """The words match, but the quotation ends in a different mark from the source where
    one of them is a question mark or an exclamation mark: a question quoted as a
    statement, or a statement as a question. Reported UNVERIFIED, naming both marks: never
    a pass and never an accusation. A closing period where the source goes on, or has a
    comma, is ordinary quoting and is not this tier."""
    EDGE_INSIDE_WORD = "edge_inside_word"
    """Every word places, but only with an edge of the quotation (or of a fragment beside
    an ellipsis) inside a source word: "constitutional" found in "unconstitutional".
    Reported UNVERIFIED, naming the word: never a pass and never an accusation."""
    NEAR_MISS = "near_miss"
    """The passage is in the source, but the quotation's wording differs."""
    NOT_FOUND = "not_found"


def match_quote(
    quote: str, source_text: str, *, prepared_source: str | None = None
) -> tuple[MatchTier, str]:
    """Locate a quotation in a source. Returns (tier, human explanation).

    `prepared_source` lets a caller normalize a corpus once and reuse it across
    many quotations, which matters when checking a document against hundreds of
    candidate sources.
    """
    # A source word split across a line or page break is joined only where the
    # quotation places it, aligned (T′). Unaligned
    # splits stay, so "found in\nformal" never becomes "informal".
    # 🛑 An aligned join is still a guess: "applies now\nhere" joined to "nowhere" made a
    # quotation reading "applies nowhere" EXACT, reversing the source. A match that holds
    # only with a join is therefore never VERIFIED; it is UNVERIFIED, naming the words.
    original = source_text or ""
    joined, joins = rejoin_line_breaks_sites(quote, original)
    tier, explanation = _match_quote_in(quote, joined, prepared_source=prepared_source)
    if not joins or tier not in _VERIFIED_TIERS:
        return tier, explanation
    plain = _match_quote_in(quote, original, prepared_source=prepared_source)
    if plain[0] in _VERIFIED_TIERS:
        return plain
    return MatchTier.JOINED_ACROSS_LINE_BREAK, _joined_explanation(joins)


def _joined_explanation(joins: list[tuple[str, str]]) -> str:
    named = "; ".join(f"“{left}” and “{right}” as “{left}{right}”" for left, right in joins)
    return (
        "the wording matches only if words on either side of a line break in the source "
        f"are read as one word ({named}); the source may print two separate words there"
    )


def _match_quote_in(
    quote: str, source_text: str, *, prepared_source: str | None = None
) -> tuple[MatchTier, str]:
    """`match_quote` on a source already rejoined (or deliberately not)."""
    if not quote.strip() or not source_text.strip():
        return MatchTier.NOT_FOUND, "empty quotation or empty source text"

    # 🛑 Every path is a substring test, and a substring can start or end inside a source
    # word: "constitutional as applied" was EXACT inside "unconstitutional as applied",
    # reversing the holding it quoted. Each path now takes only an occurrence whose edges
    # meet word boundaries. One found only mid-word is HELD here, and reported UNVERIFIED
    # naming the word if no later path verifies it.
    edge_miss: str | None = None
    at, seen = _find_anchored(quote, source_text)
    if at != -1:
        return MatchTier.EXACT, "found verbatim in the source"
    if seen != -1:
        edge_miss = _edge_miss(source_text, seen, seen + len(quote), _BEGINS, _ENDS)

    # Bracket stripping MUST be applied to both sides. Stripping only the quote
    # turned a faithful reproduction of the source's own bracketed alteration
    # into a mismatch — "state[ ] clearly" in the source against "state clearly"
    # in the prepared quote. Alone that was masked by the exact-match path, but
    # a reporter line wrap inside the same passage defeats exact match, and the
    # two together produced a NEAR_MISS: a BLOCKING "quotation misquotes" on a
    # correctly copied quotation. That is the false accusation this check exists
    # to avoid, and it was reachable from real opinion text (Destfino v. Reiswig,
    # 630 F.3d 952, 958) with an ordinarily-formatted quotation.
    prepared_quote = normalise_for_comparison(strip_bracket_alterations(quote))
    if prepared_source is None:
        prepared_source = normalise_for_comparison(
            strip_bracket_alterations(source_text)
        )

    at, seen = _find_anchored(prepared_quote, prepared_source)
    if seen != -1 and edge_miss is None:
        edge_miss = _edge_miss(prepared_source, seen, seen + len(prepared_quote), _BEGINS, _ENDS)
    if at != -1:
        return (
            MatchTier.NORMALISED,
            "found after normalizing typography, whitespace and bracketed "
            "alterations — the wording matches",
        )

    fragments = [
        normalise_for_comparison(strip_bracket_alterations(part))
        for part in split_on_ellipsis(quote)
    ]
    fragments = [f for f in fragments if f]
    # An elided quotation that fails is HELD, not returned: a bracket that adds or
    # replaces words fails every path above, and gets its own chance below.
    elided_miss: tuple[MatchTier, str] | None = None
    if len(fragments) > 1:
        position = 0
        for ordinal, fragment in enumerate(fragments, start=1):
            index = prepared_source.find(fragment, position)
            if index == -1:
                elided_miss = (
                    MatchTier.NOT_FOUND,
                    f"the quotation is elided, and fragment {ordinal} of "
                    f"{len(fragments)} ({fragment[:60]!r}…) does not appear in the "
                    "source after the preceding fragment",
                )
                break
            position = index + len(fragment)
        else:
            if max(len(f) for f in fragments) < MIN_FRAGMENT_CHARS:
                elided_miss = (
                    MatchTier.NOT_FOUND,
                    "every fragment of the elided quotation is too short to constitute "
                    "a reliable match; treated as unverified rather than accepted on "
                    "coincidence",
                )
            elif (miss := _elided_edge_miss(fragments, prepared_source)) is not None:
                # Every fragment places, but not with every edge at a word boundary:
                # "can . . . review" found "can" inside "cannot".
                edge_miss = edge_miss or miss
            elif (negation := _elided_negation(fragments, prepared_source)) is not None:
                # Rule A: every anchored placement leaves out a negation in some gap.
                return MatchTier.ELIDED_OVER_NEGATION, _over_negation_explanation(negation)
            else:
                return (
                    MatchTier.ELIDED,
                    f"all {len(fragments)} fragments of the elided quotation appear in the "
                    "source, in order",
                )

    # Where it ran before the bracket path existed: only for a quotation that is not
    # elided. Placed after the bracket path, it let 48 real quotations that verify
    # NORMALISED here leave that tier.
    closing = _found_but_for_terminal_punctuation(prepared_quote, prepared_source) \
        if len(fragments) <= 1 else False
    if isinstance(closing, str):
        edge_miss = edge_miss or closing
    elif closing:
        return (
            MatchTier.NORMALISED,
            "found once the punctuation mark closing the quotation is set aside — "
            "the source has punctuation or a closing quotation mark at the same "
            "point, so the difference is where the mark sits, not the wording",
        )

    if bracketed := _bracketed_match(quote, prepared_source):
        return bracketed

    if edge_miss is not None:
        return MatchTier.EDGE_INSIDE_WORD, edge_miss

    if elided_miss is not None:
        return elided_miss

    if near := _near_miss(prepared_quote, prepared_source):
        return MatchTier.NEAR_MISS, near

    return MatchTier.NOT_FOUND, "the quoted wording does not appear in the source"


def _elided_edge_miss(fragments: list[str], prepared_source: str) -> str | None:
    """None if the fragments place in order with every edge at a word boundary; otherwise
    the explanation naming the first edge that falls inside a source word.

    Called only once the fragments have placed without that condition. Leftmost-first is
    complete here: each fragment's edges depend only on its own position, so taking the
    first anchored occurrence of each in turn finds an anchored placement if one exists.
    """
    position = 0
    for fragment in fragments:
        at, _ = _find_anchored(fragment, prepared_source, position)
        if at == -1:
            break
        position = at + len(fragment)
    else:
        return None
    # Name the edge from the placement that verified before this rule existed.
    position, last = 0, len(fragments) - 1
    for k, fragment in enumerate(fragments):
        at = prepared_source.find(fragment, position)
        end = at + len(fragment)
        if miss := _edge_miss(prepared_source, at, end,
                              _BEGINS if k == 0 else _BESIDE_ELLIPSIS,
                              _ENDS if k == last else _BESIDE_ELLIPSIS):
            return miss
        position = end
    return f"{_BESIDE_ELLIPSIS} inside a source word"


#: Rule A (scope 3): the negation words an inner ellipsis may not leave out. A word is a
#: whole word of the prepared text; a word ending in "n't" is one too. This list is ruled.
NEGATION_WORDS = frozenset(
    {"not", "no", "never", "nor", "neither", "none", "nothing", "nobody", "nowhere", "cannot"}
)
_GAP_WORD_RE = re.compile(r"\w+(?:'\w+)*")

#: Served words, Rule A (approved by the owner as written, 2026-11-28).
QUOTE_OVER_NEGATION_SUMMARY = "Quotation from {cite} not verified (an ellipsis leaves out a negation)"
QUOTE_OVER_NEGATION_EXPLANATION = (
    "Every fragment of the elided quotation appears in the source, in order, but wherever "
    "they are placed, the source text an ellipsis leaves out holds a negation ({word!r})."
)
QUOTE_OVER_NEGATION_BASIS_REST = (
    " Leaving out a negation can reverse what the court said, so veriph.ai does not verify the "
    "quotation. This is NOT a finding that the quotation is inaccurate. Read the omitted text."
)


def _negation_in(gap: str) -> str | None:
    """The first negation word of a prepared gap, or None."""
    for m in _GAP_WORD_RE.finditer(gap):
        word = m.group()
        if word in NEGATION_WORDS or word.endswith("n't"):
            return word
    return None


def _over_negation_explanation(word: str) -> str:
    return QUOTE_OVER_NEGATION_EXPLANATION.format(word=word)


def _elided_negation(fragments: list[str], prepared_source: str) -> str | None:
    """None if SOME anchored placement of the fragments leaves no negation in any gap;
    otherwise the negation word of the leftmost anchored placement.

    Called only once an anchored placement is known to exist. The leftmost placement alone
    is not enough: a source can hold the first fragment once before a "not" and once right
    before the second fragment, and that quotation stays ELIDED. A gap only grows as a
    fragment's position moves right, so the first negation ends the search for that
    fragment. A search that reaches the bound gives the negation, never ELIDED.
    """
    memo: dict[tuple[int, int], bool] = {}
    last = len(fragments)

    def clean(i: int, prev_end: int) -> bool:
        if i == last:
            return True
        if (i, prev_end) in memo:
            return memo[i, prev_end]
        fragment, start, tried, result = fragments[i], prev_end, 0, False
        while True:
            at = prepared_source.find(fragment, start)
            # 200 occurrences per fragment, as `_bracketed_match` bounds its own search.
            if at == -1 or tried >= 200:
                break
            tried += 1
            if i and _negation_in(prepared_source[prev_end:at]) is not None:
                break
            if _is_boundary(prepared_source, at) and \
                    _is_boundary(prepared_source, at + len(fragment)) and \
                    clean(i + 1, at + len(fragment)):
                result = True
                break
            start = at + 1
        memo[i, prev_end] = result
        return result

    if clean(0, 0):
        return None
    position, found = 0, None
    for k, fragment in enumerate(fragments):
        at, _ = _find_anchored(fragment, prepared_source, position)
        if at == -1:
            break
        if k and found is None:
            found = _negation_in(prepared_source[position:at])
        position = at + len(fragment)
    return found or "not"


#: American style sets a comma or period INSIDE the closing quotation mark whether or
#: not the source had one there: the brief writes “clearly erroneous,” where the opinion
#: reads `clearly erroneous.` and “prospective application.” where it reads
#: `"prospective application" would`. Only these four marks; `?` and `!` change what the
#: sentence asserts and are never set aside.
_TERMINAL_MARK = re.compile(r"[.,;:]$")

#: What the SOURCE must have immediately after the words for the mark to be typesetting:
#: punctuation, a closing quotation mark, or the end of the text. A hyphen is excluded
#: because it may join a compound, and a dash with it, since a dash normalizes to one.
#: A LETTER or a SPACE there means the source sentence runs on. Whether a period added
#: to a truncated sentence misrepresents it is a question of quotation convention that
#: is not ruled, and this does not decide it.
_PHRASE_BOUNDARY = frozenset(".,;:!?\"')]")


def _found_but_for_terminal_punctuation(prepared_quote: str, prepared_source: str) -> bool | str:
    """True when the quotation matches once its closing mark is set aside, at a point
    where the source's own words also end at a phrase boundary.

    🔑 Found 2026-09-23 on two correctly attributed, verbatim-present quotations, both
    flagged. Both carry a line break, and the line break is NOT the cause:
    `normalise_for_comparison` already collapses it. The closing mark is. It was
    pre-registered before this was written.

    The words must also BEGIN at a source word boundary; the right edge is a phrase
    boundary by this rule already. Found only inside a word, the explanation naming it
    is returned in place of True.
    """
    if not _TERMINAL_MARK.search(prepared_quote):
        return False
    words = prepared_quote[:-1].rstrip()
    if not words:
        return False
    at = prepared_source.find(words)
    inside: str | None = None
    while at != -1:
        after = prepared_source[at + len(words): at + len(words) + 2]
        # An apostrophe followed by a letter is a possessive or contraction, and the
        # word runs on: "the court," is not "the court's".
        if not after or (after[0] in _PHRASE_BOUNDARY
                         and not (after[0] == "'" and after[1:].isalpha())):
            if _is_boundary(prepared_source, at):
                return True
            inside = inside or _edge_miss(prepared_source, at, at, _BEGINS, _BEGINS)
        at = prepared_source.find(words, at + 1)
    return inside or False



def _bracket_segments(quote: str):
    """Split a quotation into (fragment, separator-before, brackets) triples, or None.

    Ellipses first, then every bracket span. The separator is
    "ellipsis" (unbounded gap), "bracket" (bounded gap) or None for the first fragment;
    `attached` records, per edge, whether the bracket touches the fragment with no space
    between them (`[T]he`), since only then may the fragment begin or end mid-word.
    Returns None when a bracket is unbalanced or nested: those keep today's result.
    """
    segments = []
    pending_sep, pending_brackets, attach_left = None, [], False
    for part_no, part in enumerate(split_on_ellipsis(quote)):
        if part_no:
            pending_sep = "ellipsis"
        pos = 0
        for m in list(_ANY_BRACKET_RE.finditer(part)) + [None]:
            end = m.start() if m else len(part)
            raw = part[pos:end]
            if "[" in raw or "]" in raw:
                return None
            text = normalise_for_comparison(raw)
            if text:
                segments.append({
                    "text": text,
                    "sep": pending_sep,
                    "brackets": pending_brackets,
                    "attach_left": attach_left and not raw[:1].isspace(),
                    "attach_right": bool(m) and not raw[-1:].isspace(),
                })
                pending_sep, pending_brackets = None, []
            if m:
                if pending_sep != "ellipsis":
                    pending_sep = "bracket"
                pending_brackets = pending_brackets + [m.group(0)]
                attach_left = True
                pos = m.end()
            else:
                attach_left = False
    if pending_brackets and segments:
        segments[-1]["trailing"] = pending_brackets
    return segments


#: An apostrophe between two letters is inside a word: "can" is not a word of "can't".
_INWORD_APOSTROPHES = frozenset("'’")
#: Hyphens, after normalization and before it. The em-dash also normalizes to "-", so a
#: hyphen alone cannot say whether two words are one; see `_NEGATING_PREFIXES`.
_HYPHENS = frozenset("-‐‑")
#: A hyphen is inside a word only after one of these, where a quotation that drops the
#: prefix says the opposite: "binding" is not a word of "non-binding". Any other hyphen
#: (or an unspaced em-dash, which reads the same here) is still a word edge.
_NEGATING_PREFIXES = frozenset({"non", "un", "anti", "counter", "dis", "mis", "not", "no"})


def _joins_word(source: str, mark: int) -> bool:
    """True if the apostrophe or hyphen at `mark`, which has a letter or digit on each
    side, joins one word rather than separating two."""
    if source[mark] in _INWORD_APOSTROPHES:
        return True
    if source[mark] not in _HYPHENS:
        return False
    lo = mark
    while lo > 0 and source[lo - 1].isalnum():
        lo -= 1
    return source[lo:mark].lower() in _NEGATING_PREFIXES


def _is_boundary(source: str, index: int) -> bool:
    """True if `index` falls between words in the prepared source."""
    if index <= 0 or index >= len(source):
        return True
    before, after = source[index - 1], source[index]
    if before.isalnum() and after.isalnum():
        return False
    # "can|'t" and "non-|binding": a mark with a letter or digit on each side.
    if (before.isalnum() and index + 1 < len(source) and source[index + 1].isalnum()
            and _joins_word(source, index)):
        return False
    return not (after.isalnum() and index >= 2 and source[index - 2].isalnum()
                and _joins_word(source, index - 1))


def _bracketed_match(quote: str, prepared_source: str) -> tuple[MatchTier, str] | None:
    """A quotation whose brackets ADD or REPLACE words, matched as disclosed alterations.

    🔑 A bracketed alteration is a disclosed alteration, like an ellipsis. The words
    outside the brackets are verified;
    the explanation names every bracket and what it stands in for; and a minimum count of
    unbracketed words is required, so a mostly-bracketed quotation cannot pass.

    Reached only after EXACT, NORMALISED and ELIDED have all failed, so `[t]he` and a
    faithful copy of the source's own brackets keep their tiers. Returns the explanation,
    or None — and None leaves today's result in place, so no rule here can create an
    accusation.

    The guard (enough words outside the brackets) no longer decides between a match and
    today's result. The placement search runs either way. If the words place but the guard
    fails, the tier is BRACKETED_UNDER_GUARD, which the check reports UNVERIFIED. A guard
    failure used to keep today's FLAG, which accused a quotation whose every word was
    found.

    ⚠️ A bracket that changes MEANING while the words around it match (`the court [did
    not] find`) places here, with the alteration named. In release 1 (scope 3) a BRACKETED
    result reads UNVERIFIED, not verified: Beacon does not judge whether a bracket changes
    the meaning.
    """
    if "[" not in quote:
        return None
    case_changes = _CASE_CHANGE_RE.findall(quote)
    quote = _CASE_CHANGE_RE.sub(r"\1", quote)
    segments = _bracket_segments(quote)
    if not segments or not any(s["brackets"] or s.get("trailing") for s in segments):
        return None
    brackets = _ANY_BRACKET_RE.findall(quote)
    # `can[]` placed against "cannot", naming "'[]' in place of 'not'": an empty bracket
    # names nothing, so it can stand in for anything. UNVERIFIED, never a pass and never an
    # accusation, unless it marks letters omitted from a word's ending, which the naming
    # loop below decides.
    unexcused = 0
    outside = len(_WORD_RE.findall(_ANY_BRACKET_RE.sub(" ", quote)))
    inside = sum(len(_WORD_RE.findall(b)) for b in brackets)
    longest = max(len(s["text"]) for s in segments)
    guard_failures = []
    if outside < MIN_UNBRACKETED_WORDS:
        guard_failures.append(f"{outside} word(s) outside the brackets, under {MIN_UNBRACKETED_WORDS}")
    if outside <= inside:
        guard_failures.append(f"{outside} word(s) outside the brackets against {inside} inside them")
    if longest < MIN_FRAGMENT_CHARS:
        guard_failures.append(
            f"the longest unbracketed stretch is {longest} characters, under {MIN_FRAGMENT_CHARS}")

    memo: dict[tuple[bool, int, int | None], list | None] = {}
    strict = True
    last = len(segments) - 1

    def _lone_empty(label: list[str]) -> bool:
        return len(label) == 1 and not label[0][1:-1].strip()

    def _open_right_edge(i: int) -> bool:
        """The quotation's last edge, or one before an ellipsis, with no bracket joined."""
        seg = segments[i]
        return not seg["attach_right"] and (
            (i == last and not seg.get("trailing"))
            or (i < last and segments[i + 1]["sep"] == "ellipsis"))

    def _joined_trailing(i: int) -> bool:
        return i == last and bool(segments[i].get("trailing")) and segments[i]["attach_right"]

    def place(i: int, prev_end: int | None):
        """Positions for segments[i:], leftmost-first with backtracking, or None.

        Memoised on (i, prev_end), of which the answer is a pure function. Without it the
        backtracking is exponential in the number of fragments: measured at over
        60 s on 16 KB of repetitive prose for three ellipses and a bracket.
        """
        if (strict, i, prev_end) not in memo:
            memo[strict, i, prev_end] = _place(i, prev_end)
        return memo[strict, i, prev_end]

    def _place(i: int, prev_end: int | None):
        if i == len(segments):
            return []
        seg = segments[i]
        text = seg["text"]
        start = 0 if prev_end is None else prev_end
        tried = 0
        while True:
            at = prepared_source.find(text, start)
            if at == -1 or tried >= 200:
                return None
            tried += 1
            # The bound is on the words the bracket replaced, not the spaces around them.
            # It only grows as `at` moves right, so the first overrun ends the search.
            if seg["sep"] == "bracket" and prev_end is not None \
                    and len(prepared_source[prev_end:at].strip()) > BRACKET_GAP_MAX_CHARS:
                return None
            ok = True
            # A fragment detached from its bracket must meet it at a word boundary, or
            # "the court [held]" would verify against "the courts held" and hide the "s".
            if seg["brackets"] and not seg["attach_left"] and not _is_boundary(prepared_source, at):
                ok = False
            # A bracket joined to the quotation's FIRST word must replace a whole source
            # word's start, not letters inside one: "[Wh]ere,
            # there is…" found "here, there is…" inside "where, as HERE, there is…" and
            # verified, naming only the "h" while the dropped "as here" went unnamed.
            if strict and i == 0 and seg["brackets"] and seg["attach_left"] \
                    and not _is_boundary(prepared_source, at):
                ok = False
            # An unbracketed edge of the quotation, or beside an ellipsis, must meet a source
            # word boundary like every other path's.
            if strict and not seg["brackets"] and (i == 0 or seg["sep"] == "ellipsis") \
                    and not _is_boundary(prepared_source, at):
                ok = False
            end = at + len(text)
            closes_on_bracket = i + 1 < len(segments) and segments[i + 1]["sep"] == "bracket"
            if (closes_on_bracket or seg.get("trailing")) and not seg["attach_right"] \
                    and not _is_boundary(prepared_source, end):
                ok = False
            if strict and _open_right_edge(i) and not _is_boundary(prepared_source, end):
                ok = False
            # A bracket joined to the quotation's LAST word must follow a whole source word,
            # as one joined to its first must: `claim[s]` for "claimant". An empty bracket
            # is the exception, anchored at the end of the ending it names
            # (`_excused_ending`): `proceeding[]` for "proceedings".
            if strict and _joined_trailing(i) and not _lone_empty(seg["trailing"]) \
                    and not _is_boundary(prepared_source, end):
                ok = False
            if ok:
                rest = place(i + 1, end)
                if rest is not None:
                    return [(at, end)] + rest
            start = at + 1

    spans = place(0, None)
    inside_word = inside_last = open_edge = None
    if spans is None:
        # Placed only with an edge inside a source word: reported UNVERIFIED, naming the
        # word, and never verified. A bracket joined to that edge keeps the guard's tier;
        # an unbracketed edge takes the edge tier every other path reports.
        strict = False
        spans = place(0, None)
        if spans is None:
            return None
        for i, seg in enumerate(segments):
            at, end = spans[i]
            if not _is_boundary(prepared_source, at):
                if i == 0 and seg["brackets"] and seg["attach_left"]:
                    inside_word = _word_at(prepared_source, at)
                elif not seg["brackets"] and (i == 0 or seg["sep"] == "ellipsis"):
                    open_edge = open_edge or (f"{_BEGINS if i == 0 else _BESIDE_ELLIPSIS} inside the "
                                    f"source word {_word_at(prepared_source, at)!r}")
            if not _is_boundary(prepared_source, end):
                if _joined_trailing(i) and not _lone_empty(seg["trailing"]):
                    inside_last = _word_at(prepared_source, end)
                elif _open_right_edge(i):
                    open_edge = open_edge or (f"{_ENDS if i == last else _BESIDE_ELLIPSIS} inside the "
                                    f"source word {_word_at(prepared_source, end)!r}")
        if inside_word is None and inside_last is None and open_edge is None:
            inside_word = _word_at(prepared_source, spans[0][0])

    def _excused_ending(i: int, leading: bool, label: list[str]) -> str | None:
        """The word ending an empty bracket stands in for, or None.

        Excused only alone in its group, joined to the word before it and not the word
        after, with the whole of the source text it replaces an ending that stops at a
        source word boundary. `hold[]s` against "holdings" stops inside the word.
        """
        if len(label) != 1:
            return None
        if leading:
            # Joined to the next WORD refuses (`hold[]s`); joined to punctuation does not:
            # `complaint[].` splits the period into a segment of its own.
            joined_to_word = segments[i]["attach_left"] and segments[i]["text"][:1].isalnum()
            if i == 0 or segments[i]["sep"] == "ellipsis" or joined_to_word \
                    or not segments[i - 1]["attach_right"]:
                return None
            before, start = segments[i - 1], spans[i - 1][1]
            # The whole gap, less the space before the next word: a leading space would
            # mean the source has a separate word here, not an ending.
            replaced = prepared_source[start:spans[i][0]].rstrip()
        else:
            if not segments[i]["attach_right"]:
                return None
            before, start = segments[i], spans[i][1]
            m = _TRAILING_ENDING_RE.match(prepared_source, start)
            replaced = m.group(0) if m else ""
        stem = _STEM_RE.search(before["text"])
        if not replaced or stem is None or not _is_word_ending(stem.group(1), replaced):
            return None
        if not _is_boundary(prepared_source, start + len(replaced)):
            return None
        return replaced

    named = []
    for i, seg in enumerate(segments):
        for label, gap_from, gap_to in (
            (seg["brackets"], spans[i - 1][1] if i else None, spans[i][0]),
            (seg.get("trailing", []), spans[i][1], None),
        ):
            if not label:
                continue
            shown = "".join(label)
            leading = label is seg["brackets"]
            ending = None
            if any(not b[1:-1].strip() for b in label):
                ending = _excused_ending(i, leading, label)
                if ending is None:
                    unexcused += sum(not b[1:-1].strip() for b in label)
            if ending is not None:
                named.append(f"{shown!r} in place of {ending!r} (letters omitted from the word's ending)")
            elif seg["sep"] == "ellipsis" and leading:
                named.append(f"{shown!r} beside an omission marked by an ellipsis")
            elif (gap_from is None or gap_to is None) and \
                    (seg["attach_left"] if leading else seg["attach_right"]):
                # An edge bracket joined to its word replaces part of THAT word, so name
                # the source's letters it stands in for, up to the word's own boundary.
                at = spans[i][0] if leading else spans[i][1]
                edge = at
                step = -1 if leading else 1
                while 0 < edge < len(prepared_source) and \
                        prepared_source[edge - 1 if leading else edge].isalnum():
                    edge += step
                replaced = prepared_source[min(at, edge):max(at, edge)]
                named.append(f"{shown!r} in place of {replaced!r}" if replaced else f"{shown!r} added to the word")
            elif gap_from is None or gap_to is None:
                named.append(f"{shown!r} at the edge of the quotation")
            else:
                replaced = prepared_source[gap_from:gap_to].strip()
                named.append(f"{shown!r} in place of {replaced!r}" if replaced else f"{shown!r} inserted")
    named += [f"'[{c}]' a change of case" for c in case_changes]
    disclosed = (
        f"the quotation carries {len(brackets) + len(case_changes)} bracketed alteration(s) the source "
        f"does not contain: {'; '.join(named)}. The bracketed words are the author's, not the "
        "court's, and were not verified"
    )
    edges = [f"{BRACKET_INSIDE_WORD} {inside_word!r}"] if inside_word is not None else []
    edges += [f"{BRACKET_INSIDE_LAST_WORD} {inside_last!r}"] if inside_last is not None else []
    edges += [open_edge] if open_edge is not None else []
    if unexcused:
        return MatchTier.BRACKETED_UNDER_GUARD, (
            f"{EMPTY_BRACKET} ({unexcused} of them)"
            + "".join(f"; and {e}" for e in edges)
            + (f"; and {'; '.join(guard_failures)}" if guard_failures else "")
            + "; " + disclosed
        )
    if inside_word is not None or inside_last is not None:
        return MatchTier.BRACKETED_UNDER_GUARD, (
            "; and ".join(edges)
            + (", so what the source says before it is not shown" if inside_word is not None
               else ", so what the source says after it is not shown")
            + (f" (and {'; '.join(guard_failures)})" if guard_failures else "")
            + "; " + disclosed
        )
    if open_edge is not None:
        return MatchTier.EDGE_INSIDE_WORD, (
            open_edge + (f" (and {'; '.join(guard_failures)})" if guard_failures else "")
            + "; " + disclosed
        )
    if guard_failures:
        return MatchTier.BRACKETED_UNDER_GUARD, (
            "the words outside the brackets appear in the source, in order, but too few "
            f"of them to verify the quotation on ({'; '.join(guard_failures)}), and "
            + disclosed
        )
    return MatchTier.BRACKETED, (
        "the words outside the brackets appear in the source, in order, and " + disclosed
    )


def locate_in_source(quote: str, source_text: str) -> tuple[int, str] | None:
    """Where in the source the quotation sits, with surrounding context.

    Returns (character offset, context window) or None.

    ⚠️ **This is an offset, not a pincite.** Measured 2026-08-06: the loaded
    CourtListener bulk text carries no usable star pagination — zero of 25 long
    opinions sampled contained star marks within their own reporter page range —
    so a reporter page number cannot be derived here at all. That matches the
    mechanism the Princeton benchmark gives for pincite failure: page numbers for
    many cases are available only through Westlaw and Lexis.

    An offset plus context is what this corpus can honestly support: enough for a
    reviewer to find the passage, and explicitly not a citation locator.
    """
    if not quote.strip() or not source_text.strip():
        return None

    idx = source_text.find(quote)
    if idx < 0:
        # Fall back to the leading fragment, which survives most quotation-mark
        # and whitespace differences without needing the full normalization pass.
        head = " ".join(quote.split())[:40]
        if len(head) < 12:
            return None
        idx = source_text.find(head)
        if idx < 0:
            return None

    start = max(0, idx - 60)
    end = min(len(source_text), idx + len(quote) + 60)
    window = " ".join(source_text[start:end].split())
    return idx, window

def _aligned_window(prepared_quote: str, prepared_source: str) -> str | None:
    """The passage in the source a quotation was probably taken from, or None.

    Factored out of `_near_miss` so the abstention policy can ask what the source
    ACTUALLY says at this point without re-deriving the alignment by a second
    route. Two alignments that disagreed would make condition 4 a caption rather
    than a measurement — it would be describing a passage the accusation was not
    made against.
    """
    matcher = SequenceMatcher(None, prepared_quote, prepared_source, autojunk=False)
    anchor = matcher.find_longest_match(0, len(prepared_quote), 0, len(prepared_source))
    if anchor.size < MIN_ANCHOR_CHARS:
        return None
    # Align a window of the source to where the quotation would start.
    start = max(0, anchor.b - anchor.a)
    window = prepared_source[start : start + len(prepared_quote) + 40]
    return window or None


def _near_miss(prepared_quote: str, prepared_source: str) -> str | None:
    """Find the passage a quotation was probably taken from, and say what differs.

    A bare "not found" is the least useful true statement available here. An
    author who has mistyped one word, or dropped an ellipsis, needs to be shown
    the discrepancy — not told their quotation is absent from a source that
    plainly contains it.
    """
    window = _aligned_window(prepared_quote, prepared_source)
    if window is None:
        return None

    ratio = SequenceMatcher(None, prepared_quote, window, autojunk=False).ratio()
    if ratio < NEAR_MISS_RATIO:
        return None

    differences = _describe_differences(prepared_quote, window)
    return (
        f"a passage {ratio:.0%} similar appears in the source, so this is a "
        f"misquotation rather than an absence. {differences}"
    )


def _describe_differences(quote: str, source_window: str, limit: int = 4) -> str:
    """Word-level account of how a quotation departs from its source."""
    quote_words = quote.split()
    source_words = source_window.split()
    opcodes = SequenceMatcher(None, quote_words, source_words, autojunk=False).get_opcodes()

    notes: list[str] = []
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            continue
        quoted = " ".join(quote_words[i1:i2]).strip()
        actual = " ".join(source_words[j1:j2]).strip()
        if tag == "replace" and quoted and actual:
            notes.append(f"the quotation has {quoted!r} where the source has {actual!r}")
        elif tag == "delete" and quoted:
            notes.append(f"the quotation adds {quoted!r}, which the source does not contain")
        elif tag == "insert" and actual:
            notes.append(f"the quotation omits {actual!r} without marking an elision")
        if len(notes) >= limit:
            notes.append("…and further differences")
            break

    return ("Specifically: " + "; ".join(notes) + ".") if notes else (
        "The difference is in punctuation or spacing that normalization did not fold away."
    )


# ======================================================================================
# THE ABSTENTION POLICY — pre-registered.
#
# 🔴 THE MEASUREMENT THAT FORCED IT. On 799 real briefs this check FLAGGED 18,835 of
# 25,399 quotations — 74% — on UNALTERED text. A blind adjudication of 50 of those
# against scans of the printed reporters found AT LEAST 87% to be this check's own
# error and exactly ONE genuine misquotation.
#
# 🔑 An absence claim against our stored text is not evidence about the brief. From our
# text alone a real misquotation and a gap in our corpus are INDISTINGUISHABLE — the one
# real misquotation in the sample was NOT_FOUND with no near passage, and so were the
# eight corpus-gap rows. So a rule keyed on the match tier alone either disarms the
# check or keeps it wrong.
#
# ⚠️ THE RISK, and it is the reason the conditions are conjunctive rather than a
# threshold: a policy that converts EVERY miss into an abstention makes the check
# incapable of finding a real misquotation — a control reporting success while doing
# nothing, adopted deliberately, inside the product built to prevent exactly that.
#
# WHAT DISCRIMINATES IS COVERAGE EVIDENCE, and it is measurable from the document
# itself: if the same brief quotes the same citation elsewhere and THAT quotation
# matched our text, our text demonstrably covers that opinion, so a miss here is
# evidence about the BRIEF rather than about us.
#
# Measured over the 25,399-row population: 13,374 (document, citation) pairs, 48% quoted
# more than once, 2,584 pairs MIXED, and 4,717 of the 18,835 flags — 25.0% — sit in a
# mixed pair. That 25% is the ceiling on what this policy can still accuse, and it is an
# artifact of relying on the brief to supply our evidence rather than a property of the
# problem. Per-opinion coverage measurement would raise it; that is not built.
#
# 🛑 CONDITION 1 WAS REMOVED 2026-09-14, and the history matters because the
# measurements below were taken WITH it.
#
# Condition 1 required COVERAGE EVIDENCE: another quotation of the same citation that
# matched our text. Brief-side, it made a case quoted ONCE structurally unaccusable — and
# it measurably cost the Gamez brief, the real sanctioned filing, which went `blocked` ->
# `warning` with both fabricated Destfino quotations abstaining. Corpus-side was then
# ruled and TESTED: observed-verification coverage does not reach Destfino at all, and
# structural completeness discriminated by -0.2 points, which is nothing. Both rejected on
# pre-registered criteria. The condition was then dropped rather than replaced.
#
# ⚠️ SO THE 25% CEILING NO LONGER APPLIES, and neither does the claim that abstention is
# what protects a correctly-quoting brief from this check. What remains is conditions 2-4,
# which address misattribution-by-proximity, spans that are not quotations, and
# transcription artifacts — and NOT the corpus-coverage problem, which is the larger part
# of the >=87%. That gap is now uncovered by the policy and must be disclosed as such.
#
# 2026-09-28: condition 5 added (attachment, variant 4): the quotation must not be
# anchored to a different case in the sentence.
#
# ⭐ THE CHECK MAY ACCUSE ONLY WHEN ALL FOUR HOLD. Otherwise it ABSTAINS and says WHICH
# KIND of abstention it is — an abstention that does not name its reason is
# indistinguishable from a silence, which is this codebase's recurring defect.
# ======================================================================================

class AbstentionKind(StrEnum):
    """WHICH condition withheld the accusation.

    🔑 An abstention that does not name its reason is indistinguishable from a silence,
    and this codebase's recurring defect is a control reporting success while doing
    nothing. The kind is carried in the finding's summary so it is countable in a run
    rather than only readable in prose.
    """

    SIBLING_VERIFIED_THIS_QUOTATION = "sibling_verified_this_quotation"
    """Condition 2. Another citation in the same claim carries this exact quotation."""

    NOT_A_QUOTATION = "not_a_quotation"
    """Condition 3. The span is a fragment or reference-table furniture."""

    TRANSCRIPTION_DELTA = "transcription_delta"
    """Condition 4. The difference is an OCR or reporter artifact, not a misquotation."""

    NOT_ATTACHED = "not_attached"
    """Condition 5. The quotation's anchor in the sentence is a different case from the
    cited one, so the pairing — not the brief — is what the flag rests on. Variant 4;
    see `beacon.checks.attachment`."""


#: Condition 3. A span shorter than this is not a quotation a reader would recognize as
#: one; 28% of the adjudicated accusations were spans that are not quotations at all —
#: table-of-contents headings, table-of-authorities blocks, two-word fragments.
MIN_QUOTATION_CHARS = 40

#: Condition 3. Table-of-authorities and table-of-contents furniture. A dot-leader run or
#: a `passim` in the surrounding claim marks a reference table rather than an argument.
_TOA_FURNITURE = re.compile(r"\.\s?\.\s?\.\s?\.|\u2026{2,}|\.{4,}|\bpassim\b", re.I)

#: Condition 4. Star pagination and reporter apparatus embedded in a quotation — `*1234`,
#: `[**5]`, a bare page number between brackets. A quotation differing from the source
#: only by this is a transcription artifact of the reporter, not a misquotation.
_REPORTER_APPARATUS = re.compile(r"\*+\s?\d+|\[\s?\*{0,2}\s?\d+\s?\]")


def _condition_2_no_sibling_verification(
    claim_id: str, quote: str, verified_in_claim: dict[str, set[str]]
) -> tuple[AbstentionKind, str] | None:
    """None when no other citation in the same claim carries this exact quotation.

    Misattribution-by-proximity was 40% of the adjudicated causes: a sentence citing
    several authorities has its quotation bound to each of them by the extractor, so the
    quotation is genuinely present in ONE of the cited cases and absent from the rest.
    Accusing on the others is accusing the brief of our own extraction artifact.
    """
    if quote in verified_in_claim.get(claim_id, ()):
        return (
            AbstentionKind.SIBLING_VERIFIED_THIS_QUOTATION,
            "this same quotation was verified against another authority cited in the "
            "same passage, so the mismatch here is which citation the quotation was "
            "bound to — an artifact of how veriph.ai reads a multi-citation sentence, not "
            "a defect in the brief",
        )
    return None


#: Added to a launch-scope miss whose quotation verified under another citation in the claim.
SIBLING_VERIFIED_MISS_BASIS = (
    " The same quotation was verified against another citation in this passage, so this miss "
    "is how veriph.ai paired the quotation with the citations, not a defect in the brief."
)


def _tag_sibling_verified_misses(
    findings: list[Finding], not_accused: list[tuple[int, str, str]],
    verified_in_claim: dict[str, set[str]],
) -> None:
    """Tag, in place, each launch-scope miss whose exact quotation verified under another
    citation in the same claim, with condition 2's kind, as the abstention policy tags an
    accusation it withholds. The row stays UNVERIFIED; the tag only says why.

    Before this, a launch-scope miss never reached the abstention policy, so it was never
    tagged, and a quotation each case confirmed read UNVERIFIED in Word because it was also
    tried under its neighbor (decisions 2026-12-06, finding 8)."""
    kind = AbstentionKind.SIBLING_VERIFIED_THIS_QUOTATION
    for index, claim_id, quote in not_accused:
        if _condition_2_no_sibling_verification(claim_id, quote, verified_in_claim) is None:
            continue
        f = findings[index]
        head, sep, tail = (f.summary or "").partition(" not verified: ")
        if not sep:  # not the launch-scope row's wording; a test pins it
            continue
        findings[index] = f.model_copy(update={
            "summary": f"{head} not verified [{kind}]: {tail}",
            "basis": (f.basis or "") + SIBLING_VERIFIED_MISS_BASIS,
        })


def _condition_3_is_a_quotation(
    quote: str, claim_text: str
) -> tuple[AbstentionKind, str] | None:
    """None when the span IS a quotation; otherwise the kind and the reason it is not.

    Rules out the `not-a-quotation` class — 28% of the adjudicated causes.
    """
    stripped = " ".join((quote or "").split())
    if len(stripped) < MIN_QUOTATION_CHARS:
        return AbstentionKind.NOT_A_QUOTATION, (
            f"the quoted span is {len(stripped)} characters, below the "
            f"{MIN_QUOTATION_CHARS}-character floor at which a span is treated as a "
            "quotation rather than a fragment"
        )
    if _TOA_FURNITURE.search(claim_text or "") or _TOA_FURNITURE.search(stripped):
        return AbstentionKind.NOT_A_QUOTATION, (
            "the surrounding text carries table-of-authorities furniture (a dot-leader "
            "run or `passim`), so this span is a reference-table entry rather than a "
            "quotation in an argument"
        )
    return None


def _without_apparatus(words: list[str]) -> list[str]:
    """`words` with any token that is purely reporter apparatus removed."""
    return [w for w in words if not _REPORTER_APPARATUS.fullmatch(w.strip(".,;:()[]"))]


def _condition_5_is_attached(
    attachment: Attachment, quote: str, citation: str
) -> tuple[AbstentionKind, str] | None:
    """Withhold an accusation whose quotation is anchored to a different case in the sentence.

    Only the two resolutions variant 4 registered withhold: a full citation in another
    parallel group, and a short form naming another case. Everything else — no anchor, an
    `Id.` reaching outside the sentence, a statute or record anchor, a citation nested in
    the anchor's own chain — keeps the accusation.
    """
    d = attachment.decide(quote, citation)
    if not d["moved"]:
        return None
    owner = d["owner"]
    anchor = attachment.sentence[owner["start"]:owner["end"]]
    return AbstentionKind.NOT_ATTACHED, (
        f"the quotation is not attributed to {citation} in the brief: the sentence "
        f"attributes it to \u201c{anchor}\u201d, a different case, so a miss against "
        "this citation says nothing about the brief"
    )


def _condition_4_is_a_transcription_delta(
    quote: str, source_window: str
) -> tuple[AbstentionKind, str] | None:
    """The reason to abstain when the mismatch is a transcription artifact, else None.

    ⚠️ ONE WORD OR ONE LETTER. Two of three `present-but-flagged` rows in the adjudicated
    sample were exactly this. A single-token difference between our stored text and the
    printed reporter is far more often an OCR or transcription artifact than a brief
    misquoting — and this is the condition the sentinel's shapes (a) and (d) are designed
    to trip, so its firing is verified rather than assumed.
    """
    q, s = (quote or "").split(), (source_window or "").split()
    if not q or not s:
        return None
    # 🔴 CUT THE WINDOW TO THE QUOTATION'S LENGTH, or this condition is a dead branch.
    # `_aligned_window` deliberately returns 40 characters MORE than the quotation so a
    # near-miss can show what follows. Those trailing words are every one of them a
    # difference, so `changed` would never be 1 except where the quotation runs to the
    # end of the opinion — a condition that cannot fire, reporting success while doing
    # nothing, which is the exact defect this file's policy exists to avoid.
    # Found by writing the test, not by running it: the ad-hoc exercise that "passed"
    # fed a hand-made window of the same length as the quotation, so it varied the
    # predicate without varying the input the product actually supplies.
    s = s[: len(q)]
    opcodes = [
        op for op in SequenceMatcher(None, q, s, autojunk=False).get_opcodes()
        if op[0] != "equal"
    ]
    # 🔴 THE APPARATUS TEST IS ABOUT THE DIFFERENCE, NOT ITS NEIGHBORHOOD. The first
    # implementation asked whether `_REPORTER_APPARATUS` appeared ANYWHERE in the
    # quotation or the source window. A window is the quotation's length again, and a
    # stretch of opinion text that size very often contains a bracketed number — so the
    # branch fired on prose. Measured 2026-09-14: 6 of 286 genuine
    # planted misquotations were written off as transcription
    # artifacts, five of them by this branch, including a quotation whose only brackets
    # were the court's own enumerated elements `[1] … [3] … [4]` and one with no
    # brackets or stars at all.
    #
    # ⚠️ The direction is the dangerous one: it withholds an accusation against a real
    # misquotation, and it does so silently, wearing a reason that reads plausible.
    #
    # 🔑 This is a defect against the PRE-REGISTERED condition, not a change to it. The
    # condition reads "the difference involves reporter apparatus"; testing for presence
    # was never what it said.
    # Stated as a REMOVAL rather than as a test over the differing tokens: drop apparatus
    # from both sides and ask whether what remains agrees. Enumerating the differing
    # tokens looks equivalent and is not — the window is cut to the quotation's length,
    # so a quotation carrying an EXTRA token pulls one word of prose past the cut and
    # that word lands in the difference. The removal form is immune to the overhang
    # because it compares `qa` against the prefix of `sa`.
    qa, sa = _without_apparatus(q), _without_apparatus(s)
    if (len(qa) != len(q) or len(sa) != len(s)) and qa and qa == sa[: len(qa)]:
        return AbstentionKind.TRANSCRIPTION_DELTA, (
            "the quotation and the source agree once reporter apparatus is removed — "
            "star pagination or a bracketed page number embedded in the text — which is "
            "a transcription artifact rather than a misquotation"
        )
    changed = sum(max(i2 - i1, j2 - j1) for _tag, i1, i2, j1, j2 in opcodes)
    if changed == 1:
        return AbstentionKind.TRANSCRIPTION_DELTA, (
            "the quotation differs from our stored text by a single word, which is "
            "indistinguishable from an OCR or transcription artifact in our corpus"
        )
    return None



# ======================================================================================
# CONDITION 4 — one alternative, transcribed, and nothing from the other
# alternatives.
#   R1  quote and source both go through C' drop_marks, strip_bracket_alterations and
#       normalise_for_comparison (the shipped block normalized only the source window).
#   R2  word-level alignment over the source words the quotation's anchor overlaps,
#       padded by 3 words each side; a leading and a trailing `insert` are dropped, and
#       an edge `replace` that swallowed pad words is split 1:1.
#   A1  changed == 1 abstains. The apparatus branch keeps its logic on the trimmed words.
# The window is taken from the FIRST text that yields an anchor, as before.
# ⚠️ Known limits, carried from the measurement: 434 FLAGGED -> UNVERIFIED over 25,399
# pairs; planted-misquotation withholding MSA 148/200, MSA-N 90/120 (the accepted cost);
# M1 does not move (59/61, Wilson upper 0.991, full-population
# and so evidence only).
# `_condition_4_is_a_transcription_delta` above is no longer called by the policy; its
# own tests still pin it.
# ======================================================================================

_C4_PAD = 3
_C4_EDGE = ".,;:()[]!?\"'"


def _c4_prepare(text: str) -> str:
    return normalise_for_comparison(strip_bracket_alterations(_c2_drop_marks(text or "")))


def _c4_window_words(pq: str, ps: str) -> list[str] | None:
    """The source words the quotation's anchor covers, padded by `_C4_PAD`; None without one."""
    m = SequenceMatcher(None, pq, ps, autojunk=False).find_longest_match(0, len(pq), 0, len(ps))
    if m.size < MIN_ANCHOR_CHARS:
        return None
    start = max(0, m.b - m.a)
    end = start + len(pq)
    spans = [(x.start(), x.end()) for x in re.finditer(r"\S+", ps)]
    idx = [k for k, (a, b) in enumerate(spans) if b > start and a < end]
    if not idx:
        return None
    lo, hi = max(0, idx[0] - _C4_PAD), min(len(spans), idx[-1] + 1 + _C4_PAD)
    return [ps[a:b] for a, b in spans[lo:hi]]


def _c4_judge(q: list[str], s: list[str]) -> tuple[AbstentionKind, str] | None:
    # Edge punctuation is stripped from each token before alignment; a token that is all
    # edge punctuation is dropped. Raw and stripped lists stay index-parallel.
    q = [w for w in q if w.strip(_C4_EDGE)]
    s = [w for w in s if w.strip(_C4_EDGE)]
    qs, ss = [w.strip(_C4_EDGE) for w in q], [w.strip(_C4_EDGE) for w in s]
    ops = SequenceMatcher(None, qs, ss, autojunk=False).get_opcodes()
    lo, hi = 0, len(s)
    if ops and ops[0][0] == "insert":
        lo = ops[0][4]
        ops = ops[1:]
    if ops and ops[-1][0] == "insert":
        hi = ops[-1][3]
        ops = ops[:-1]
    # When the quotation's first or last word itself differs, SequenceMatcher merges that
    # replace with the pad words into one opcode; split it 1:1 and treat the rest as
    # outside the quotation (a conformance fix made before the run).
    if ops and ops[-1][0] == "replace" and ops[-1][2] == len(qs) and ops[-1][4] == hi \
            and ops[-1][4] - ops[-1][3] > ops[-1][2] - ops[-1][1]:
        t, i1, i2, j1, _j2 = ops[-1]
        hi = j1 + (i2 - i1)
        ops = ops[:-1] + [(t, i1, i2, j1, hi)]
    if ops and ops[0][0] == "replace" and ops[0][1] == 0 and ops[0][3] == lo \
            and ops[0][4] - ops[0][3] > ops[0][2] - ops[0][1]:
        t, i1, i2, _j1, j2 = ops[0]
        lo = j2 - (i2 - i1)
        ops = [(t, i1, i2, lo, j2)] + ops[1:]
    core = s[lo:hi]
    qa, sa = _without_apparatus(q), _without_apparatus(core)
    if (len(qa) != len(q) or len(sa) != len(core)) and qa and qa == sa[: len(qa)]:
        return AbstentionKind.TRANSCRIPTION_DELTA, (
            "the quotation and the source agree once reporter apparatus is removed — "
            "star pagination or a bracketed page number embedded in the text — which is "
            "a transcription artifact rather than a misquotation"
        )
    changed = sum(max(i2 - i1, j2 - j1) for t, i1, i2, j1, j2 in ops if t != "equal")
    if changed == 1:
        return AbstentionKind.TRANSCRIPTION_DELTA, (
            "the quotation differs from our stored text by a single word, which is "
            "indistinguishable from an OCR or transcription artifact in our corpus"
        )
    return None


def _condition_4_word_delta(
    quote: str, texts: list[tuple[str, str | None]]
) -> tuple[AbstentionKind, str] | None:
    """Condition 4: abstain on a one-word or apparatus-only difference."""
    pq = _c4_prepare(quote)
    for text, _opinion_type in texts:
        ps = _c4_prepare(text)
        s = _c4_window_words(pq, ps)
        if s is None:
            continue
        return _c4_judge(pq.split(), s)
    return None


#: Better is lower. A tier absent from this map sorts worst and stays visible.
_TIER_RANK = {
    MatchTier.EXACT: 0,
    MatchTier.NORMALISED: 1,
    MatchTier.ELIDED: 2,
    MatchTier.BRACKETED: 3,
    MatchTier.BRACKETED_UNDER_GUARD: 4,
    # Scope 3, Rule A: unverified, ahead of the edge and absence tiers.
    MatchTier.ELIDED_OVER_NEGATION: 5,
    # Ahead of NEAR_MISS: a quotation withheld for a mid-word edge in one stored text of a
    # case and NEAR_MISS in another must stay UNVERIFIED, not be accused (an em-dash lost
    # from one text). The cost, recorded: a genuine NEAR_MISS in one text can be masked by
    # this tier in another.
    # Unverified like the edge tier, and ahead of it: the words were all found as words.
    MatchTier.JOINED_ACROSS_LINE_BREAK: 6,
    # Unverified, and the words were all found: beside the join tier.
    MatchTier.END_MARK_CHANGED: 7,
    MatchTier.EDGE_INSIDE_WORD: 8,
    MatchTier.NEAR_MISS: 9,
    MatchTier.NOT_FOUND: 10,
}

#: The tiers that say the wording is NOT in the text. Only these are absence claims,
#: so only these are withheld when the text cannot carry one.
#:
#: 🛑 The condition used to be `tier is not EXACT`, which also withheld NORMALISED and
#: ELIDED — MATCHES, not misses. On the shipped path, which never records a
#: sub-opinion, every quotation that was not byte-exact came back UNVERIFIED: a
#: correctly-quoting brief with one curly apostrophe could never verify. Measured
#: 2026-09-24 on the varied VERBATIM set: a verbatim control verified iff it was
#: byte-exact, 54 of 54. Fixed.
_ABSENCE_TIERS = frozenset({MatchTier.NEAR_MISS, MatchTier.NOT_FOUND})

#: The tiers reported VERIFIED by `_finding_for`; a test holds the two equal.
#: Scope 3, Rule B: BRACKETED left this set; a bracket that changes or adds words reads
#: UNVERIFIED in release 1.
_VERIFIED_TIERS = frozenset({MatchTier.EXACT, MatchTier.NORMALISED, MatchTier.ELIDED})

#: Served words, Rules B and C (approved by the owner as written, 2026-11-28).
QUOTE_BRACKETED_SUMMARY = "Quotation from {cite} not verified (a bracket changes or adds words)"
QUOTE_BRACKETED_BASIS_TAIL = (
    "A bracketed change can alter what the court said, and veriph.ai does not judge meaning, so "
    "the quotation is not verified. This is NOT a finding that the quotation is inaccurate. "
    "Compare the bracketed words with the source."
)
QUOTE_DISSENT_ONLY_SUMMARY = "Quotation from {cite} not verified (found only in a dissent)"
QUOTE_DISSENT_ONLY_BASIS = (
    "The wording was found only in a dissent, not in the opinion of the court. A dissent is "
    "not the holding, so veriph.ai does not verify the quotation as the court's. This is NOT a "
    "finding that the quotation is inaccurate. If the brief quotes the dissent and says so, "
    "the wording matched."
)
#: The opinion code Rule C reads as a dissent, after `_opinion_code` folds it.
DISSENT_CODE = "040dissent"

# Exhaustive over the output enum: a tier added without a rank is a defect, not a default.
# The `99` fallback below stays as a second guard.
assert set(_TIER_RANK) == set(MatchTier), sorted(set(MatchTier) - set(_TIER_RANK), key=str)

#: Launch scope: this release does not accuse a quotation. A miss is reported as one
#: fixed UNVERIFIED row, the same whichever absence path it would have taken, so the row
#: does not leak the verdict. `accuse=True` restores the full behavior.
QUOTE_ACCUSATIONS_THIS_RELEASE = False

#: The tiers the launch-scope choke point withholds. Equal to `_ABSENCE_TIERS`.
_NOT_ACCUSED_TIERS = _ABSENCE_TIERS

NOT_ACCUSED_BASIS = (
    "veriph.ai could not confirm this quotation in its stored text of the cited case. "
    "This release does not judge whether a quotation is accurate, so nothing was found "
    "either way. Check the wording against the source. This is not a pass."
)


# ======================================================================================
# CHAIN C′ — typography normalization before matching.
#
# Every pattern below is taken unchanged from the harness this chain was landed
# against, and the landing is held to a ZERO diff against its flags over all 25,399
# population pairs and every plant. Do not "tidy" a pattern without re-running that
# diff: each one is a measured decision.
#
# The order is registered and matters: marks are dropped before the terminal trim, and
# the header strip runs last. Steps that apply to the source too are the ones a brief
# cannot have introduced (marks, star paging); the terminal trim and the brief-header
# strip touch the quotation only.
# ======================================================================================

_C2_DOUBLE_MARK_RE = re.compile(r"[“”\"]")
#: A single mark at a word edge, never an in-word apostrophe ("court's" keeps its ').
_C2_EDGE_SINGLE_MARK_RE = re.compile(r"(?<!\w)[‘’']|[‘’'](?!\w)")
_C2_TERMINAL_RE = re.compile(r"[\s.,;:’”'\"]+$")
#: trim_terminal′: a quotation that ENDS in an ellipsis once trimmed is left untouched.
#: Trimming "word . . . ." to "word . . ." turned a closing elision into an accusation in
#: an earlier version; a later version narrowed it.
_C2_ENDS_IN_ELLIPSIS_RE = re.compile(r"(?:…|\.\.\.|\. \. \.)\s*$")
_C2_STAR_PAGE_RE = re.compile(r"\*\d{1,5}\b")
#: The court's ECF header stamped through a brief ("Case: 21-1234 Document: 12 Page: 7 …"),
#: stripped from the quotation before comparison. Between the docket and the closing page
#: field only stamp fields may sit, each a keyword bound to a number, as in textutil's
#: `_STAMP_FIELD`, so no field matches prose: also the bankruptcy fields ("Entered 01/03/20
#: 12:34:56 Desc Main Document"), "ECF No. 5", a court code in capitals ("Filed on 01/02/20
#: in TXSD"), and the Ninth Circuit's bare date and "ID: 11630551". An unbounded `.*?`
#: between "case" and "page N" once deleted a planted clause, so the docket must hold a digit
#: and the gaps stay on one line. A stamp with a field not listed stays in the quotation,
#: which then reads unverified.
#:
#: WHY A SCANNER AND NOT A REGEX. Written as one regular expression, the header let a brief
#: plant a stall twice: repeated "Entry 1" fields (13 s at 138 characters), and after the
#: fields were made atomic, "Case " + digits + " Entry" + spaces (18.8 s at 600 characters),
#: where the docket's two greedy runs around one digit and the failing field's three
#: adjacent `\s*` still backtracked. Python's engine retries the same place in the pattern at
#: the same place in the text many times over. The matcher below reads the same pattern,
#: with the same first match at each start and the same atomic field group, and explores
#: each (place in the pattern, place in the text) pair once, so its time grows with the
#: length of the text. A cheap regex with no nested repetition finds where a header can
#: start. This step runs on the quotation only, never on the source.
@cache
def _hs_cls(pattern: str, ci: bool):
    rx = re.compile(pattern, re.I if ci else 0)
    return lru_cache(maxsize=4096)(lambda c: rx.fullmatch(c) is not None)


def _hs_char(pattern, ci=True):
    return ("c", _hs_cls(pattern, ci))


def _hs_lit(text, ci=True):
    return ("s", tuple(_hs_char(re.escape(ch), ci) for ch in text))


def _hs_seq(*parts):
    return ("s", parts)


def _hs_alt(*parts):
    return ("a", parts)


def _hs_star(p, lazy=False):
    return ("*", p, lazy)


def _hs_plus(p):
    return _hs_seq(p, _hs_star(p))


def _hs_opt(p):
    return ("?", p)


def _hs_rep(p, lo, hi):
    tail = None
    for _ in range(hi - lo):
        tail = _hs_opt(_hs_seq(p, tail) if tail else p)
    return _hs_seq(*([p] * lo + ([tail] if tail else [])))


def _hs_atomic(p):
    return ("A", p)


_HS_WB = ("b",)


class _HsProg:
    """Compiled to instructions: ('c', pred), ('split', x, y) trying x first,
    ('jmp', x), ('b',) a word boundary, ('A', prog) an atomic group, ('m',)."""

    def __init__(self, node):
        self.code = []
        self._emit(node)
        self.code.append(("m",))

    def _emit(self, n):
        k = n[0]
        code = self.code
        if k == "c" or k == "b":
            code.append(n)
        elif k == "s":
            for p in n[1]:
                self._emit(p)
        elif k == "a":
            jumps = []
            for i, p in enumerate(n[1]):
                if i < len(n[1]) - 1:
                    at = len(code)
                    code.append(None)
                    self._emit(p)
                    jumps.append(len(code))
                    code.append(None)
                    code[at] = ("split", at + 1, len(code))
                else:
                    self._emit(p)
            for j in jumps:
                code[j] = ("jmp", len(code))
        elif k == "?":
            at = len(code)
            code.append(None)
            self._emit(n[1])
            code[at] = ("split", at + 1, len(code))
        elif k == "*":
            at = len(code)
            code.append(None)
            self._emit(n[1])
            code.append(("jmp", at))
            code[at] = ("split", len(code), at + 1) if n[2] else ("split", at + 1, len(code))
        elif k == "A":
            code.append(("A", _HsProg(n[1])))
        else:  # pragma: no cover
            raise ValueError(k)

    def run(self, s, start, seen, wordc, amemo):
        """The end of the first match at `start` in leftmost-first order, or -1.

        `seen` holds (pc, pos) pairs already explored: there are no captures and no
        empty loops, so a pair reached again cannot lead to a match the first visit
        missed. Each pair is explored once, so the work is bounded by the program
        size times the text length."""
        code, n = self.code, len(s)
        stack = [(0, start)]
        while stack:
            pc, pos = stack.pop()
            while True:
                if (pc, pos) in seen:
                    break
                seen.add((pc, pos))
                op = code[pc]
                k = op[0]
                if k == "c":
                    if pos < n and op[1](s[pos]):
                        pc, pos = pc + 1, pos + 1
                        continue
                    break
                if k == "split":
                    stack.append((op[2], pos))
                    pc = op[1]
                    continue
                if k == "jmp":
                    pc = op[1]
                    continue
                if k == "b":
                    before = pos > 0 and wordc(s[pos - 1])
                    after = pos < n and wordc(s[pos])
                    if before != after:
                        pc += 1
                        continue
                    break
                if k == "A":
                    end = op[1].first_end(s, pos, wordc, amemo)
                    if end < 0:
                        break
                    pc, pos = pc + 1, end
                    continue
                return pos  # "m"
        return -1

    def first_end(self, s, pos, wordc, amemo):
        """An atomic group's one end at `pos` (or -1): the first match, never another."""
        key = (id(self), pos)
        if key not in amemo:
            amemo[key] = self.run(s, pos, set(), wordc, amemo)
        return amemo[key]



_HS_WS = _hs_char(r"\s")
_HS_H = _hs_char(r"[^\S\n]")
_HS_D = _hs_char(r"\d")


def _hs_ws0():
    return _hs_star(_HS_WS)


_HS_DATE = _hs_seq(_hs_rep(_HS_D, 1, 2), _hs_lit("/"), _hs_rep(_HS_D, 1, 2), _hs_lit("/"), _hs_rep(_HS_D, 2, 4))
_HS_FIELD_ATOMIC = _hs_alt(
    _hs_seq(_hs_lit("Doc"), _hs_opt(_hs_lit("ument")), _hs_opt(_hs_lit(".")), _hs_ws0(), _hs_star(_hs_char(r"[:#]")), _hs_ws0(),
         _hs_opt(_hs_lit("#")), _hs_plus(_HS_D), _hs_opt(_hs_seq(_hs_lit("-"), _hs_plus(_HS_D)))),
    _HS_DATE,
    _hs_seq(_hs_lit("ID"), _hs_opt(_hs_lit(":")), _hs_ws0(), _hs_plus(_HS_D)),
    _hs_seq(_hs_lit("ECF"), _hs_plus(_HS_WS), _hs_lit("No"), _hs_opt(_hs_lit(".")), _hs_ws0(), _hs_plus(_HS_D), _hs_opt(_hs_seq(_hs_lit("-"), _hs_plus(_HS_D)))),
    _hs_seq(_hs_opt(_hs_seq(_hs_lit("Date"), _hs_plus(_HS_WS))), _hs_lit("Filed"), _hs_opt(_hs_seq(_hs_plus(_HS_WS), _hs_lit("on"))), _hs_opt(_hs_lit(":")),
         _hs_ws0(), _HS_DATE),
    _hs_seq(_hs_lit("Entered"), _hs_opt(_hs_lit(":")), _hs_ws0(), _HS_DATE,
         _hs_opt(_hs_seq(_hs_plus(_HS_WS), _hs_rep(_HS_D, 1, 2), _hs_lit(":"), _hs_rep(_HS_D, 2, 2), _hs_opt(_hs_seq(_hs_lit(":"), _hs_rep(_HS_D, 2, 2)))))),
    _hs_seq(_hs_lit("Desc"), _hs_plus(_HS_WS), _hs_lit("Main"), _hs_plus(_HS_WS), _hs_lit("Document")),
    _hs_seq(_hs_lit("Entry"), _hs_ws0(), _hs_opt(_hs_lit("ID")), _hs_ws0(), _hs_star(_hs_char(r"[:#]")), _hs_ws0(), _hs_plus(_HS_D)),
    _hs_seq(_hs_lit("DktEntry"), _hs_ws0(), _hs_star(_hs_char(r"[:#]")), _hs_ws0(), _hs_plus(_hs_char(r"[\d.\-]"))),
)
_HS_STAMP_FIELD = _hs_alt(
    _hs_atomic(_HS_FIELD_ATOMIC),
    _hs_seq(_hs_lit("in", ci=False), _hs_plus(_HS_WS), _hs_rep(_hs_char("[A-Z]", ci=False), 2, 6)),
)
_HS_DOCKET_CH = _hs_char(r"[\w:.\-]")
_HS_HEADER = _hs_seq(
    _hs_opt(_hs_seq(_HS_WB, _hs_rep(_HS_D, 1, 3), _hs_plus(_HS_WS))),
    _hs_opt(_hs_seq(_hs_lit("USCA"), _hs_plus(_HS_D), _hs_plus(_HS_WS))),
    _hs_lit("Case"), _hs_opt(_hs_lit(":")), _hs_ws0(), _hs_opt(_hs_seq(_hs_lit("No"), _hs_opt(_hs_lit(".")), _hs_ws0())),
    _hs_star(_HS_DOCKET_CH), _HS_D, _hs_star(_HS_DOCKET_CH),
    _hs_star(_hs_seq(_hs_opt(_hs_lit(",")), _hs_plus(_HS_H), _HS_STAMP_FIELD), lazy=True),
    _hs_opt(_hs_lit(",")), _hs_star(_HS_H),
    _hs_alt(
        _hs_seq(_hs_lit("Page"), _hs_opt(_hs_lit(":")), _hs_ws0(), _hs_plus(_HS_D), _hs_opt(_hs_seq(_hs_plus(_HS_WS), _hs_lit("of"), _hs_plus(_HS_WS), _hs_plus(_HS_D)))),
        _hs_seq(_hs_lit("Entry ID"), _hs_opt(_hs_lit(":")), _hs_ws0(), _hs_plus(_HS_D)),
        _hs_seq(_hs_lit("PageID"), _hs_star(_hs_char(r"[#.:]")), _hs_ws0(), _hs_plus(_HS_D)),
    ),
    _hs_opt(_hs_seq(_hs_plus(_HS_WS), _hs_lit("Date Filed"), _hs_opt(_hs_lit(":")), _hs_ws0(), _hs_plus(_hs_char(r"[\d/]")))),
    _hs_opt(_hs_seq(_hs_plus(_HS_WS), _hs_lit("Entry ID"), _hs_opt(_hs_lit(":")), _hs_ws0(), _hs_plus(_HS_D))),
)
#: Where a header can start: what the pattern must read before its docket. A start
#: this does not find cannot be the start of a header.
_HS_HEADER_START = re.compile(r"(?:\b\d{1,3}\s+)?(?:USCA\d+\s+)?Case", re.I)


class _HsSpan:
    __slots__ = ("_a", "_b", "_s")

    def __init__(self, s, a, b):
        self._s, self._a, self._b = s, a, b

    def start(self):
        return self._a

    def end(self):
        return self._b

    def group(self, i=0):
        return self._s[self._a : self._b]


class _HeaderScanner:
    """`finditer` and `sub` with the header pattern's matches, in linear time."""

    def __init__(self):
        self._prog = _HsProg(_HS_HEADER)
        self._wordc = _hs_cls(r"\w", False)

    def finditer(self, s):
        pos, seen, amemo = 0, set(), {}
        while True:
            m = _HS_HEADER_START.search(s, pos)
            if m is None:
                return
            at = m.start()
            end = self._prog.run(s, at, seen, self._wordc, amemo)
            if end < 0:
                pos = at + 1
                continue
            yield _HsSpan(s, at, end)
            seen = set()
            pos = end

    def sub(self, repl, s):
        out, pos = [], 0
        for m in self.finditer(s):
            out.append(s[pos : m.start()])
            out.append(repl)
            pos = m.end()
        out.append(s[pos:])
        return "".join(out)


#: The header step uses `finditer` and `sub` as the regex did.
_C2_BRIEF_HEADER_RE = _HeaderScanner()
_C2_DASH_PAGE_RE = re.compile(r"(?:^|\s)-\s*\d{1,3}\s*-(?=\s)")


def _c2_drop_marks(s: str) -> str:
    return _C2_EDGE_SINGLE_MARK_RE.sub("", _C2_DOUBLE_MARK_RE.sub("", s))


def _c2_trim_terminal(s: str) -> str:
    trimmed = _C2_TERMINAL_RE.sub("", s)
    return s if _C2_ENDS_IN_ELLIPSIS_RE.search(trimmed) else trimmed


def _c2_strip_star(s: str) -> str:
    return _C2_STAR_PAGE_RE.sub(" ", s)


def _c2_strip_header(s: str) -> str:
    return _C2_DASH_PAGE_RE.sub(" ", _C2_BRIEF_HEADER_RE.sub(" ", s))


#: (name, applies to the quotation, applies to the source, transform), in registered order.
_C2_CHAIN = (
    ("drop_marks", True, True, _c2_drop_marks),
    ("trim_terminal", True, False, _c2_trim_terminal),
    ("strip_star", True, True, _c2_strip_star),
    ("strip_header", True, False, _c2_strip_header),
)
_C2 = tuple(step[0] for step in _C2_CHAIN)
#: C′ without `drop_marks`: the comparison that says whether the marks were what mattered.
_C2_NODROP = tuple(n for n in _C2 if n != "drop_marks")


def _typography(quote: str, texts, steps=_C2):
    """Apply the named C′ steps, in chain order, to the quotation and the source texts."""
    q, ts = quote, [(t or "", ot) for t, ot in texts]
    for name, on_quote, on_source, f in _C2_CHAIN:
        if name not in steps:
            continue
        if on_quote:
            q = f(q)
        if on_source:
            ts = [(f(t), ot) for t, ot in ts]
    return q, ts



def _best_match(quote: str, texts: list[tuple[str, str | None]]):
    """Best match for `quote` across every sub-opinion, and where it was found, after
    chain C′.

    Returns (tier, explanation, matched_in). Only the MATCH sees C′: the abstention
    policy's alignment and the finding's location read the texts as stored, exactly as
    in the measured run.

    A miss is then given to rule U (below), which clears a quotation whose only
    differences from the source are articles, punctuation, capitals or ellipses.
    """
    q, ts = _typography(quote, texts)
    best = _rank_match(q, ts)
    if best[0] in _ABSENCE_TIERS:
        u = _u_rule(quote, q, ts)
        if u is not None:
            best = u
    if best[0] in _VERIFIED_TIERS and (changed := _end_mark_change(quote, texts)) is not None:
        return MatchTier.END_MARK_CHANGED, changed, best[2]
    return best


#: Closing quotation marks and brackets that may sit after a sentence's final mark.
_END_CLOSERS = "\"'’”)] \t\n"
#: Fewer words than this at the end of the quotation are not placed: too common to say
#: which sentence of the source they close.
_END_MIN_WORDS = 3


def _end_mark(text: str, at: int) -> str:
    """The mark at `at` in `text`, past closing quotation marks: ".", "?", "!", or ""."""
    while at < len(text) and text[at] in _END_CLOSERS:
        at += 1
    return text[at] if at < len(text) and text[at] in ".?!" else ""


def _end_mark_change(quote: str, texts) -> str | None:
    """Why a verified quotation's final mark misstates the source, or None.

    It does when the quotation ends in "." and every place its last words stand in the
    source ends them with "?" or "!", or when it ends in "?" or "!" and no such place
    ends them with that mark. A period where the source goes on, or has a comma, is
    ordinary quoting and passes as before. Where the last words cannot be placed
    literally (rule U, brackets), nothing is said: that gap is a known limit.
    """
    raw = quote.rstrip(_END_CLOSERS)
    mark = raw[-1:] if raw[-1:] in (".", "?", "!") else ""
    if not mark or raw.endswith(("...", "…", ". . .")):
        return None
    core = normalise_for_comparison(strip_bracket_alterations(raw[:-1])).rstrip(" .?!,;:")
    tail = split_on_ellipsis(core)[-1].strip()
    if len(tail.split()) < _END_MIN_WORDS:
        return None
    found: set[str] = set()
    for text, _ in texts:
        src = normalise_for_comparison(strip_bracket_alterations(text or ""))
        at = src.find(tail)
        while at != -1:
            if _is_boundary(src, at) and _is_boundary(src, at + len(tail)):
                found.add(_end_mark(src, at + len(tail)))
            at = src.find(tail, at + 1)
    if not found:
        return None
    if mark == "." and found <= {"?", "!"}:
        had = "a question mark" if found == {"?"} else "an exclamation mark" if found == {"!"} \
            else "a question or exclamation mark"
        return f"the quotation ends in a period where the source has {had}"
    if mark in "?!" and mark not in found:
        name = "a question mark" if mark == "?" else "an exclamation mark"
        return f"the quotation ends in {name} where the source does not"
    return None


#: The opinion a verified quotation was found in, in words. It says where the wording
#: was found, not that the court adopted it. A combined opinion holds every writing.
_COURT_WORDS = "Matched in the opinion of the court."
#: When another opinion matches more closely than the one named.
_COURT_WORDS_CLOSER = (
    "Matched in the opinion of the court, with differences the check allows; a closer "
    "match is in another opinion in this case."
)
_CLOSER_WORDS = " A closer match is in another opinion in this case."
_OTHER_WRITING_WORDS = (
    "This quotation is from another writing in this case, not known to be the opinion "
    "of the court."
)
_OPINION_WORDS = {
    "015unamimous": _COURT_WORDS,
    "020lead": _COURT_WORDS,
    "080onthemerits": _COURT_WORDS,
    "025plurality": "Matched in the plurality opinion.",
    "100trialcourt": "Matched in the trial court opinion.",
    "010combined": "The part of the opinion it is from is not known.",
    "030concurrence": "This quotation is from a concurrence.",
    "035concurrenceinpart": (
        "This quotation is from a concurrence in part; such a writing may also dissent "
        "in part."
    ),
    "040dissent": "This quotation is from a dissent.",
    "050addendum": _OTHER_WRITING_WORDS,
    "060remittitur": _OTHER_WRITING_WORDS,
    "070rehearing": _OTHER_WRITING_WORDS,
    "090onmotiontostrike": _OTHER_WRITING_WORDS,
}
_UNKNOWN_OPINION_WORDS = "The type of the opinion is not known."
#: Named first when the wording is also in another writing of the case.
_COURT_OPINION_CODES = frozenset(c for c, w in _OPINION_WORDS.items() if w is _COURT_WORDS)


def _opinion_code(opinion_type: str | None) -> str:
    return (opinion_type or "").strip().lower()


def _opinion_words(opinion_type: str | None, closer_elsewhere: bool = False) -> str:
    code = _opinion_code(opinion_type)
    words = _OPINION_WORDS.get(code, _UNKNOWN_OPINION_WORDS)
    if not closer_elsewhere:
        return words
    return _COURT_WORDS_CLOSER if code in _COURT_OPINION_CODES else words + _CLOSER_WORDS


def _match_rank(tier: MatchTier, explanation: str) -> tuple[int, bool]:
    """Lower is closer. A rule-U match is farther than another match of its tier."""
    return _TIER_RANK[tier], explanation.startswith(_U_NOTE)


def _named_opinion(
    quote: str,
    texts: list[tuple[str, str | None]],
    best: tuple[MatchTier, str, str | None],
) -> tuple[str | None, bool]:
    """The opinion to NAME for a quotation `_best_match` found at a verified tier, and
    whether another opinion matches more closely.

    An opinion of the court that holds the wording at a verified tier is named, whatever
    its tier: `_rank_match` prefers the better tier, so a curly apostrophe in the lead
    opinion and a straight one in a dissent named the dissent. Otherwise the first
    opinion, in the order returned, that holds it. Tier and status do not move.
    """
    tier, explanation, matched_in = best
    if len(texts) < 2:
        return matched_in, False
    ordered = sorted(texts, key=lambda t: _opinion_code(t[1]) not in _COURT_OPINION_CODES)
    for text, opinion_type in ordered:
        own_tier, own_explanation, _ = _best_match(quote, [(text, opinion_type)])
        if own_tier in _VERIFIED_TIERS:
            return opinion_type, (
                _match_rank(own_tier, own_explanation) > _match_rank(tier, explanation)
            )
    return matched_in, False


def _found_only_in_a_dissent(quote: str, texts: list[tuple[str, str | None]]) -> bool:
    """Rule C (scope 3): True when every text that verifies `quote` on its own is a dissent.

    Rules A and B apply first, text by text: a text that holds the quotation only at
    BRACKETED or ELIDED_OVER_NEGATION does not verify it.
    """
    codes = {
        _opinion_code(opinion_type)
        for text, opinion_type in texts
        if _best_match(quote, [(text, opinion_type)])[0] in _VERIFIED_TIERS
    }
    return codes == {DISSENT_CODE}


def _rank_match(quote: str, texts: list[tuple[str, str | None]]):
    """`_best_match` without C′. An EXACT match short-circuits: one opinion containing
    the quotation settles the question for the whole case.
    """
    # 🛑 Rank ALL tiers. The first version propagated only EXACT and NEAR_MISS,
    # so a NORMALISED or ELIDED match — a quotation found after folding
    # typography, whitespace or an ellipsis — fell through and was reported
    # NOT_FOUND. **That is a false accusation against a correctly-quoting brief,
    # and normalization is the COMMON case for real quotations**: a brief quotes
    # with curly apostrophes and the corpus stores straight ones.
    #
    # Introduced when sub-opinion matching was wired, and found by the first
    # run on correctly quoted fixtures — 9 of 20 correctly-quoted fixtures FLAGGED. The
    # existing suite never caught it because its fixtures match exactly.
    #
    # Enumerating the good tiers was the error. Ranking them cannot silently
    # forget one: a new tier that is not in `_TIER_RANK` sorts worst and is
    # visible, rather than vanishing into NOT_FOUND.
    best: tuple = (MatchTier.NOT_FOUND, "the quoted wording does not appear in the source", None)
    for text, opinion_type in texts:
        tier, explanation = match_quote(quote, text)
        if _TIER_RANK.get(tier, 99) < _TIER_RANK.get(best[0], 99):
            best = (tier, explanation, opinion_type)
        if tier is MatchTier.EXACT:
            break
    return best


# ======================================================================================
# RULE U — note small unmarked changes, flag content-word changes. The landing is held
# to a ZERO diff against the research harness it was ported from, over all 25,399 population pairs.
#
# A quotation that misses under C′ is cleared, as NORMALISED with a U-note, when every
# word it changes, adds or drops is an article and each ellipsis
# fragment anchors on at least MIN_ANCHOR words in order. A content-word change keeps
# the miss. Do not "tidy" a constant without re-running that diff.
#
# ⚠️ Known limits, carried from the measurement: no legal reader has checked the movers;
# the positive controls are design rows; rule N leaves a road-sign quotation a known
# false accusation, and a narrower N is a separate pre-registration.
#
# N_re: the glue also holds re, parte, ex, rel, et, al, so "In re X", "Ex parte Y",
# "State ex rel. Z" and "X et al." read as names. Held to a ZERO diff against the
# research harness's N_re run; 0 of 25,399 population rows change. Limits: the fire gate
# passed by construction (accepted after the fire; 100/110 as written); the census
# total differs from the dev total by 1,189 names, not reconciled; a name with a
# lowercase content word ("In re the Arbitration between ...") stays not-a-name, the
# residual gap (10,940 store names).
# ======================================================================================

#: The only words U may see changed.
_U_LIST = frozenset({"a", "an", "the"})
_U_MIN_ANCHOR = 4
_U_SPAN_PAD = 10
_U_LEFT_PAD = 10
_U_CAP = 5                  # anchor occurrences tried
_U_W = re.compile(r"\w+")
_U_NOTE = "U-note:"
#: Words that do not break a name's capitalization.
_U_GLUE = frozenset({"of", "the", "and", "for", "in", "on", "at", "to", "a", "an", "v", "vs", "de", "la",
                     "re", "parte", "ex", "rel", "et", "al"})  # second row: N_re
_U_ALPHA = re.compile(r"[A-Za-z][A-Za-z'’\-]*")
_U_E_NOTE = "the cited opinion marks an omission here that the quotation does not show"
_U_D_NOTE = "page-header text inside the brief's quotation was set aside before comparison"
_U_PUNCT = "the quotation differs from the source only in punctuation, capitals or ellipses"
#: MARKS_NOT_PLACED's closing sentence on a U-noted pair.
_U_CLOSE_OLD = "The wording matched."
_U_CLOSE_NEW = "The wording matched apart from the change noted above."


def _u_junk(w: str) -> bool:
    # A list word cannot SEED a match block (it can still extend one).
    return w in _U_LIST


def _u_tok(s: str) -> list[str]:
    return _U_W.findall(normalise_for_comparison(strip_bracket_alterations(s)))


def _u_frags(s: str) -> list[list[str]]:
    parts = split_on_ellipsis(normalise_for_comparison(strip_bracket_alterations(s)))
    return [f for f in (_U_W.findall(p) for p in parts) if f]


def _u_omission_marks(text: str) -> tuple[list[str], set[int]]:
    """U's source tokens, and the word indices at which a source omission mark falls."""
    toks, out = [], set()
    for i, p in enumerate(_ELLIPSIS_RE.split(normalise_for_comparison(strip_bracket_alterations(text)))):
        if i:
            out.add(len(toks))
        toks += _U_W.findall(p)
    return toks, out


def _u_name_shaped(raw: str) -> bool:
    """Every alphabetic word outside the glue starts with a capital."""
    ws = [w for w in _U_ALPHA.findall(raw) if w.lower().strip("'’-") not in _U_GLUE]
    return bool(ws) and all(w[0].isupper() for w in ws)


def _u_ed1(a: str, b: str) -> bool:
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1 or any(
            a[:i] + a[i + 1] + a[i] + a[i + 2:] == b for i in range(len(a) - 1))
    s, lg = (a, b) if len(a) < len(b) else (b, a)
    return any(lg[:i] + lg[i + 1:] == s for i in range(len(lg)))


def _u_header_words(raw: str, q: str) -> list[str]:
    """Quote words that only the brief-header strip removed."""
    nohdr = _typography(raw, [], steps=tuple(n for n in _C2 if n != "strip_header"))[0]
    return sorted((Counter(_u_tok(nohdr)) - Counter(_u_tok(q))).elements())


def _u_ops(F, span, a, bb, size):
    """Opcodes for F against span around the anchor F[a:a+size] == span[bb:bb+size],
    the left part aligned reversed (from the anchor outward), the right part forward."""
    lops = SequenceMatcher(_u_junk, F[:a][::-1], span[:bb][::-1], autojunk=False).get_opcodes()
    left = [(t, a - i2, a - i1, bb - j2, bb - j1) for t, i1, i2, j1, j2 in reversed(lops)]
    rops = SequenceMatcher(_u_junk, F[a + size:], span[bb + size:], autojunk=False).get_opcodes()
    right = [(t, i1 + a + size, i2 + a + size, j1 + bb + size, j2 + bb + size) for t, i1, i2, j1, j2 in rops]
    out: list = []
    for o in left + [("equal", a, a + size, bb, bb + size)] + right:
        if o[1] == o[2] and o[3] == o[4]:
            continue
        if out and out[-1][0] == o[0] == "equal":
            p = out[-1]
            out[-1] = ("equal", p[1], o[2], p[3], o[4])
        else:
            out.append(o)
    return out


def _u_edge_replace(ops, F, span):
    """An edge `replace` whose quote side is all list words is a quote-side
    delete only if its source side holds no list word."""
    o = list(ops)
    for k, edge in ((0, lambda i1, i2: i1 == 0), (-1, lambda i1, i2: i2 == len(F))):
        t, i1, i2, j1, j2 = o[k]
        if (t == "replace" and edge(i1, i2) and all(w in _U_LIST for w in F[i1:i2])
                and not (set(span[j1:j2]) & _U_LIST)):
            o[k] = ("delete", i1, i2, j2, j2) if k == 0 else ("delete", i1, i2, j1, j1)
    return o


def _u_judge(F, span, ops, start, S):
    """(ok, changes, end, begin) in source-word indices, or None where U does not apply."""
    while ops and ops[0][0] == "insert":
        ops = ops[1:]
    while ops and ops[-1][0] == "insert":
        ops = ops[:-1]
    if not ops:
        return None
    ops = _u_edge_replace(ops, F, span)
    changes = []
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            continue
        qw, sw = F[i1:i2], span[j1:j2]
        if not all(w in _U_LIST for w in qw + sw):
            return (False, None, None, None)
        ch = (tag, qw, sw)
        # An edge "adds w" beside a once-occurring source token one edit from w is
        # damage in the source text, not the brief's change.
        if tag == "delete" and len(qw) == 1 and (i1 == 0 or i2 == len(F)):
            k = j1 - 1 if i1 == 0 else j2
            if 0 <= k < len(span):
                t = span[k]
                if t not in _U_LIST and t.isalpha() and _u_ed1(t, qw[0]) and S.count(t) == 1:
                    ch = ("damage", qw, [t])
        changes.append(ch)
    return (True, changes, start + ops[-1][4], start + ops[0][3])


def _u_align(F, S, pos):
    """One fragment against source words from `pos`."""
    m = SequenceMatcher(None, F, S, autojunk=False).find_longest_match(0, len(F), pos, len(S))
    if m.size < _U_MIN_ANCHOR:
        return None
    blk = F[m.a:m.a + m.size]
    cands = [j for j in range(pos, len(S) - m.size + 1) if S[j:j + m.size] == blk][:_U_CAP] or [m.b]
    first = None
    for b in cands:
        start = max(pos, b - m.a - _U_LEFT_PAD)
        span = S[start:max(pos, b - m.a) + len(F) + _U_SPAN_PAD]
        r = _u_judge(F, span, _u_ops(F, span, m.a, b - start, m.size), start, S)
        if r is not None and r[0]:
            return r
        if first is None:
            first = r
    return first


def _u_note(changes, omit: int, header: list[str]) -> str:
    wc, dmg = [], []
    for tag, qw, sw in changes:
        q, s = " ".join(qw), " ".join(sw)
        if tag == "delete":
            wc.append(f"the quotation has '{q}' where the cited opinion's text does not")
        elif tag == "insert":
            wc.append(f"the cited opinion's text has '{s}' where the quotation does not")
        elif tag == "replace":
            wc.append(f"the quotation has '{q}' where the cited opinion's text has '{s}'")
        else:
            dmg.append(f"the source text appears damaged here ('{s}' where the quotation has '{q}')")
    segs = (["small wording difference — " + "; ".join(wc)] if wc else []) + dmg + ([_U_E_NOTE] if omit else [])
    if not segs:
        segs = [_U_PUNCT]
    if header:
        segs.append(_U_D_NOTE)
    return _U_NOTE + " " + "; ".join(segs)


#: Marks that change what a passage says, which the word tokens of rule U cannot see:
#: a sign before a digit, a comparison, a percent, a currency, a section or paragraph
#: mark. A hyphen between words is not one, so "well settled" for "well-settled"
#: still clears.
_U_SYMBOL_RE = re.compile(r"[<>≤≥=±%$€£§¶]|(?<![\w])[+\-](?=\d)")


def _u_symbols(s: str) -> list[str]:
    return _U_SYMBOL_RE.findall(s)


def _u_source_span(prepared: str, spans, begin: int, end: int) -> str:
    """The source text U aligned to words `begin`..`end`, with the marks that touch its
    first and last word ("-5%")."""
    lo, hi = spans[begin][0], spans[end - 1][1]
    while lo > 0 and not prepared[lo - 1].isspace():
        lo -= 1
    while hi < len(prepared) and not prepared[hi].isspace():
        hi += 1
    return prepared[lo:hi]


def _u_rule(raw: str, q: str, texts):
    """(NORMALISED, U-note, matched_in) when the C′ miss `q` differs from some text only
    by list words, punctuation, capitals or ellipses; else None. `raw` is the quotation
    before C′ (for N and D). A changed or dropped symbol (`_U_SYMBOL_RE`) is not
    punctuation: "+5%" for "-5%" is not cleared."""
    frags = _u_frags(q)
    if not frags:
        return None
    parts = [p for p in split_on_ellipsis(normalise_for_comparison(strip_bracket_alterations(q)))
             if _U_W.findall(p)]
    if len(parts) != len(frags):
        return None
    if any(sum(1 for w in F if w not in _U_LIST) < MIN_UNBRACKETED_WORDS for F in frags):
        return None
    over_negation = None
    for text, ot in texts:
        S = _u_tok(text or "")
        toks, marks = _u_omission_marks(text or "")
        if toks != S:       # never seen on the population; no E note rather than a wrong one
            marks = set()
        pos, changes, omit, ok = 0, [], 0, True
        prepared = normalise_for_comparison(strip_bracket_alterations(text or ""))
        spans = [m.span() for m in _U_W.finditer(prepared)]
        negation = None
        for k, F in enumerate(frags):
            r = _u_align(F, S, pos)
            if r is None or not r[0]:
                ok = False
                break
            if len(spans) != len(S) or _u_symbols(parts[k]) != _u_symbols(
                    _u_source_span(prepared, spans, r[3], r[2])):
                ok = False
                break
            # Rule A (scope 3): the source words between two fragments, in U's alignment.
            if k and negation is None and len(spans) == len(S):
                left = spans[pos - 1][1] if pos > 0 else 0
                right = spans[r[3]][0] if r[3] < len(spans) else len(prepared)
                negation = _negation_in(prepared[left:right])
            changes += r[1]
            omit += sum(1 for x in marks if r[3] < x < r[2])
            pos = r[2]
        if ok:
            if _u_name_shaped(raw):     # a name is not a quotation U may clear
                return None
            if negation is not None:
                if over_negation is None:
                    over_negation = (MatchTier.ELIDED_OVER_NEGATION,
                                     _over_negation_explanation(negation), ot)
                continue
            return (MatchTier.NORMALISED, _u_note(changes, omit, _u_header_words(raw, q)), ot)
    return over_negation



# ======================================================================================
# THE NOTE `marks_omitted_unnoted`.
#
# A quotation that matches under C′ but would still miss with its marks kept carries
# fewer quotation marks than the source passage, unless the passage says so. That is a
# NOTE, never a flag. It is placed by mapping the window `_aligned_window` chose back to
# the RAW source, character by character, and counting marks there. Where the placement
# cannot be shown exact, there is NO note: the rule is "no approximation".
# ======================================================================================

#: The citing passage's own disclosure that marks were dropped: "internal quotation marks omitted",
#: widened 2026-10-02 to "cleaned up" and every "quotation(s) / quotation marks ... omitted" form, with or
#: without "internal" and with or without "and citation(s)". A disclosure that belongs to a
#: DIFFERENT quotation in the same passage still suppresses: silence on a wrongly suppressed pair
#: is the safer direction.
_SUPPRESS_NOTE_RE = re.compile(r"cleaned[\s-]+up|\bquotations?\b(?:\s+marks?)?[^().]{0,60}?\bomitted", re.I)
_QM = "“”„‟\"‘’‚‛'"
_QM_RE = re.compile(f"[{_QM}]")
_QM_EDGE_RE = re.compile(f"^[\\s{_QM}]+|[\\s{_QM}]+$")
_SBA_RE = re.compile(r"\[([^\[\]]{0,40})\]")
_WS_RE = re.compile(r"\s+")
_SOFT_HYPHEN_RE = re.compile("­")


def _msub(s, m, pat, repl):
    """`re.sub` carrying a map from each output character to a raw offset. `repl(match)`
    returns [(text, start_in_s, copy)]: with `copy`, character k maps to m[start + k];
    otherwise every character of text maps to m[start]."""
    out, om, pos = [], [], 0
    for mt in pat.finditer(s):
        out.append(s[pos : mt.start()])
        om += m[pos : mt.start()]
        for text, at, copy in repl(mt):
            out.append(text)
            om += [m[at + k] if copy else m[min(at, len(m) - 1)] for k in range(len(text))]
        pos = mt.end()
    out.append(s[pos:])
    om += m[pos:]
    return "".join(out), om


def _drop(mt):
    return []


def _space(mt):
    return [(" ", mt.start(), False)]


def _m_drop_marks(s, m):
    s, m = _msub(s, m, _C2_DOUBLE_MARK_RE, _drop)
    return _msub(s, m, _C2_EDGE_SINGLE_MARK_RE, _drop)


def _m_trim_terminal(s, m):
    r, rm = _msub(s, m, _C2_TERMINAL_RE, _drop)
    return (s, m) if _C2_ENDS_IN_ELLIPSIS_RE.search(r) else (r, rm)


def _m_strip_star(s, m):
    return _msub(s, m, _C2_STAR_PAGE_RE, _space)


def _m_strip_header(s, m):
    s, m = _msub(s, m, _C2_BRIEF_HEADER_RE, _space)
    return _msub(s, m, _C2_DASH_PAGE_RE, _space)


_MAPPED_STEP = {
    "drop_marks": _m_drop_marks,
    "trim_terminal": _m_trim_terminal,
    "strip_star": _m_strip_star,
    "strip_header": _m_strip_header,
}


def _m_normalise(s, m):
    """`normalise_for_comparison` with the offset map. NFKC composes a base with its
    combining marks, so it runs per CLUSTER (base plus following combining characters);
    every output character maps to the cluster's first raw offset."""
    o, om, cluster = [], [], []

    def flush():
        if cluster:
            for c in unicodedata.normalize("NFKC", "".join(x for x, _ in cluster)):
                o.append(c)
                om.append(cluster[0][1])
            cluster.clear()

    for ch, k in zip(s, m):
        if not (cluster and unicodedata.combining(ch)):
            flush()
        cluster.append((ch, k))
    flush()
    s, m = "".join(o), om
    o, om = [], []
    for ch, k in zip(s, m):
        for c in ch.translate(_EQUIV_TABLE):
            o.append(c)
            om.append(k)
    s, m = "".join(o), om
    s, m = _msub(s, m, SOFT_HYPHEN_BREAK_RE, _drop)
    s, m = _msub(s, m, _SOFT_HYPHEN_RE, _drop)
    s, m = _msub(s, m, _LINE_BREAK_HYPHEN_RE, _drop)
    s, m = _msub(s, m, _WS_RE, _space)
    lead, keep = len(s) - len(s.lstrip()), len(s.rstrip())
    s, m = s[lead:keep], m[lead:keep]
    low = s.lower()  # whole-string lower: the final sigma is context-sensitive
    if len(low) == len(s):
        return low, m
    o, om = [], []
    for ch, k in zip(s, m):
        for c in ch.lower():
            o.append(c)
            om.append(k)
    return "".join(o), om


def _prepared_source_map(raw: str):
    """(prepared, map) for a source text through C′'s source steps, bracket stripping and
    normalization; None unless the mapped string is byte-identical to what the matcher
    compared, so the map can never describe a string the checker did not see."""
    s, m = raw, list(range(len(raw)))
    plain = raw
    for name, _on_quote, on_source, f in _C2_CHAIN:
        if on_source:
            s, m = _MAPPED_STEP[name](s, m)
            plain = f(plain)
    if s != plain:
        return None
    s, m = _msub(s, m, _SBA_RE, lambda mt: [(mt.group(1), mt.start(1), True)])
    s, m = _m_normalise(s, m)
    if s != normalise_for_comparison(strip_bracket_alterations(plain)):
        return None
    return s, m


def _place_window(quote: str, texts) -> str | None:
    """The raw source span the C′ match aligned to, or None when it cannot be placed
    exactly (no window, an empty or non-monotone span, or a span that does not
    re-normalize to the window)."""
    q2, ts2 = _typography(quote, texts)
    tier, _, matched_in = _rank_match(q2, ts2)
    if tier in _ABSENCE_TIERS:
        return None
    idx = next(
        (k for k, (t, ot) in enumerate(ts2) if ot == matched_in and match_quote(q2, t)[0] == tier),
        None,
    )
    if idx is None:
        return None
    raw_src = texts[idx][0] or ""
    pq = normalise_for_comparison(strip_bracket_alterations(q2))
    mapped = _prepared_source_map(raw_src)
    if mapped is None:
        return None
    ps, smap = mapped
    # `_aligned_window`'s start, re-derived, and required to reproduce its window exactly.
    window = _aligned_window(pq, ps)
    if window is None:
        return None
    anchor = SequenceMatcher(None, pq, ps, autojunk=False).find_longest_match(0, len(pq), 0, len(ps))
    start = max(0, anchor.b - anchor.a)
    if ps[start : start + len(pq) + 40] != window:
        return None
    end = min(start + len(pq), len(ps))
    if end <= start:
        return None
    seg = smap[start:end]
    if any(b < a for a, b in zip(seg, seg[1:])):
        return None
    r0, r1 = smap[start], smap[end - 1] + 1
    # Never widen. A window edge can fall inside a [...] group the
    # matcher strips; the span then holds that group's "]" (left edge) or "[" (right edge)
    # without its partner. Only those orphaned brackets are removed, and only to
    # re-normalize: the span itself never reaches outside the window's mapped range.
    raw_span = raw_src[r0:r1]
    if not raw_span.strip():
        return None
    groups = list(_SBA_RE.finditer(raw_src))
    orphans = {g.end() - 1 - r0 for g in groups if g.start() < r0 <= g.end() - 1 < r1} | {
        g.start() - r0 for g in groups if r0 <= g.start() < r1 <= g.end() - 1
    }
    span_r = "".join(ch for k, ch in enumerate(raw_span) if k not in orphans)
    renorm = normalise_for_comparison(
        strip_bracket_alterations(_c2_strip_star(_c2_drop_marks(span_r)))
    )
    if renorm != ps[start:end].strip():
        return None
    return raw_span


def _count_marks(s: str) -> int:
    """Quotation-mark characters, the string's own edges and in-word apostrophes excluded."""
    s = _QM_EDGE_RE.sub("", s)
    return sum(
        1
        for mt in _QM_RE.finditer(s)
        if not (0 < mt.start() < len(s) - 1 and s[mt.start() - 1].isalnum() and s[mt.start() + 1].isalnum())
    )


def _marks_omitted_note(quote: str, texts, passage: str) -> QuoteNote | None:
    """MARKS_OMITTED_UNNOTED when the note fires, MARKS_NOT_PLACED when it is owed a
    look but the span cannot be placed exactly, else None. Asked only of a quotation
    the C′ match did not accuse."""
    q, ts = _typography(quote, texts, _C2_NODROP)
    if _rank_match(q, ts)[0] not in _ABSENCE_TIERS:
        return None  # the marks were not what mattered
    if _SUPPRESS_NOTE_RE.search(passage or ""):
        return None
    raw_span = _place_window(quote, texts)
    if raw_span is None:
        # Cannot be placed exactly: never an approximate note, but say the question
        # went unanswered rather than returning the "no note owed" None.
        return QuoteNote.MARKS_NOT_PLACED
    if _count_marks(quote) < _count_marks(raw_span):
        return QuoteNote.MARKS_OMITTED_UNNOTED
    return None


#: What a reader is told for each note. Exhaustive over QuoteNote, asserted below.
QUOTE_NOTE_TEXT = {
    QuoteNote.MARKS_OMITTED_UNNOTED: (
        " Note: the quotation leaves out quotation marks that the source passage "
        "carries, and the citing passage does not say \u201cinternal quotation marks "
        "omitted\u201d. This is a note, not an accusation: the wording matched."
    ),
    QuoteNote.MARKS_NOT_PLACED: (
        " Not checked: the quotation matched only once quotation marks were set aside, "
        "but it could not be placed exactly in the source, so whether it leaves out "
        "quotation marks the source carries was not checked. The wording matched."
    ),
}
assert set(QUOTE_NOTE_TEXT) == set(QuoteNote), sorted(set(QuoteNote) - set(QUOTE_NOTE_TEXT), key=str)

#: Any quotation mark the extractor recognizes. Used ONLY to tell "this document
#: contains no quotation" (NOT_APPLICABLE, a fact about the document) from
#: "extraction kept no span" (UNVERIFIED, a fact about us).
_QUOTE_MARK_RE = re.compile(r"[\u201c\u201d\u201e\u201f\u2018\u2019\"']")
_DOUBLE_QUOTE_MARK_RE = re.compile(r"[\u201c\u201d\u201e\u201f\"]")
_SINGLE_QUOTE_MARK_RE = re.compile(r"[\u2018\u2019']")


def _has_quotation_mark(text: str) -> bool:
    """Whether `text` holds a mark that can be a QUOTATION mark.

    ⛔ An apostrophe is not one. `_QUOTE_MARK_RE` alone counted ' and ’, so a citing
    sentence reading "Lujan v. Nat’l Wildlife Fed’n" was told a quotation was present
    but not extracted: an UNVERIFIED about a quotation that does not exist, and any
    UNVERIFIED makes the run a WARNING. 100 of 879 citing claims in 40 of 53 briefs.
    A double mark counts; a single mark counts only when it is NOT flanked by letters
    on both sides, and not when it follows s/S with a non-letter after it, a plural
    possessive (`plaintiffs’ fees`). Declared costs: a claim with
    no double mark whose single marks are all letter-flanked or follow s/S — so a
    single-quoted quotation ending in "s" whose opening mark was lost — is no longer
    reported (an intact opening mark still counts). This rule moved 7 claims on the
    53 briefs and 393 in the 775-brief population; every one read was a possessive.
    An OCR'd section sign (`’ 1983`) still counts (1 of the 100 on the 53 briefs).
    """
    if _DOUBLE_QUOTE_MARK_RE.search(text):
        return True
    for m in _SINGLE_QUOTE_MARK_RE.finditer(text):
        i = m.start()
        before = text[i - 1] if i else ""
        after = text[i + 1] if i + 1 < len(text) else ""
        if before.isalpha() and after.isalpha():
            continue
        if before in ("s", "S") and not after.isalpha():
            continue
        return True
    return False


class QuoteIntegrityCheck(Check):
    check_class = CheckClass.QUOTE_INTEGRITY
    tier = ModelTier.FIXED_FORM
    requires_source_text = True

    def __init__(self, *, accuse: bool = QUOTE_ACCUSATIONS_THIS_RELEASE) -> None:
        self.accuse = accuse

    async def run(self, claims: list[Claim], ctx: CheckContext) -> CheckResult:
        findings: list[Finding] = []

        # ── state for the abstention policy ──────────────────────────────────
        # Conditions 1 and 2 are questions about the WHOLE DOCUMENT, so they
        # cannot be answered where the accusation is made: a quotation later in
        # the brief may be the very coverage evidence that licenses this one.
        # Deciding in place would make the verdict depend on reading order,
        # which is not a property of the brief.
        #
        # So every accusation is recorded with its index and rewritten in a
        # single post-pass once the document is fully read.
        verified_in_claim: dict[str, set[str]] = {}
        accusations: list[dict] = []
        # Launch-scope misses (index, claim id, quotation). Tagged after the loop, once every
        # citation in the claim has been tried: the order varies, and a miss can come first.
        not_accused: list[tuple[int, str, str]] = []

        for claim in claims:
            # EVERY quotation in the claim. Checking `quoted_text` alone meant
            # only the first quotation in a sentence was ever examined — and both
            # fabricated Destfino quotations in the Gamez brief share one
            # sentence, so the second produced no finding of any kind. The green
            # signal that shape produces: a sentence quoting once genuinely and
            # once falsely, fabrication second, reads clean.
            checkable = list(claim.quoted_texts) or list(claim.bound_quotes)
            if not checkable:
                # NOT_APPLICABLE, not silence. A claim citing an authority
                # without quoting it has nothing to check on THIS dimension —
                # but saying nothing at all is indistinguishable from the check
                # never running, and under the reduction that read as CLEAR.
                # 44 of 47 proposition-bearing correctly quoted items reached CLEAR this
                # way, which is most of what a 93.2% CLEAR precision was made
                # of.
                if claim.cited_authorities:
                    cite = claim.cited_authorities[0].citation
                    if _has_quotation_mark(claim.text):
                        # ⛔ There ARE quotation marks; extraction simply kept no
                        # span. Saying "cited without a quotation" here asserts
                        # something FALSE about the document — strictly worse
                        # than the silence it replaced, because a reader cannot
                        # tell an affirmative N/A from a verified one.
                        # Demonstrated on a clean item: extract.py drops spans
                        # under 20 chars, and "Dates may vary." is 15.
                        findings.append(
                            self._unverified(
                                f"the passage quotes {cite} but no quotation "
                                "survived extraction (length filter or unpaired "
                                "marks), so this dimension was NOT checked.",
                                claim_id=claim.claim_id,
                                # Claim-wide finding naming the first citation:
                                # name it only when it is the claim's sole one.
                                about_citation=(
                                    cite if len(claim.cited_authorities) == 1 else None
                                ),
                                summary=(
                                    f"{cite}: quotation present but not "
                                    "extracted — unchecked, not clean"
                                ),
                                reached=False,
                            )
                        )
                    else:
                        findings.append(
                            self._not_applicable(
                                f"{cite} is cited without a quotation, so there "
                                "is nothing to check on this dimension.",
                                claim_id=claim.claim_id,
                                about_citation=(
                                    cite if len(claim.cited_authorities) == 1 else None
                                ),
                            )
                        )
                continue
            # A quotation credited only to a short form is attributed: it goes on to the
            # short-form path below, which checks it or says it was not checked.
            if not claim.cited_authorities and not any(claim.quote_short_forms):
                findings.append(
                    self._not_applicable(
                        "the passage contains a quotation but attributes it to no "
                        "source, so there is nothing to check it against.",
                        claim_id=claim.claim_id,
                        about_citation=None,
                    )
                )
                continue

            # 🔑 A SECOND QUOTATION THAT WAS NOT CHECKED. The branch above reports a
            # claim whose marks yielded no quotation at all. A claim with one checked
            # quotation and one whose marks did not pair — most often a multi-sentence
            # quotation cut in two by sentence splitting — was silent: the checked
            # quotation's verdict stood for the whole claim. 23 of 879 citing claims on
            # 53 briefs.
            if unpaired_quote_marks(claim.text):
                named = list(claim.cited_authorities) or list(claim.short_form_authorities)
                cite = (named[0].citation if named
                        else next(s for s in claim.quote_short_forms if s))
                findings.append(
                    self._unverified(
                        f"the passage quotes {cite}, and a further quotation in it has "
                        "a mark that pairs with nothing (often a quotation cut at a "
                        "sentence boundary), so that quotation was NOT checked. The "
                        "quotation(s) that did pair are checked below.",
                        claim_id=claim.claim_id,
                        # Claim-wide finding naming the first citation: name it
                        # only when it is the claim's sole one.
                        about_citation=(
                            cite if len(claim.cited_authorities) == 1 else None
                        ),
                        summary=(
                            f"{cite}: a further quotation present but not extracted "
                            "— unchecked, not clean"
                        ),
                        reached=False,
                    )
                )

            # 🔑 EACH QUOTATION AGAINST ITS OWN CITATION. Extraction binds every quotation
            # to one citation (`extract.bind_quotations`). Trying each quotation against
            # every citation of the sentence let a Twombly quotation read "confirmed in
            # 556 U.S. 662" from Souter's dissent, when the splitter merged two sentences
            # (Word run 2026-12-07). A claim with no binding (a caller's claim, or
            # quotations bound in from the next sentence) keeps the old pairing.
            # A binding that names no citation of the claim is no binding: that quotation is
            # tried against every citation, so it can never go unchecked.
            #
            # 🔑 A QUOTATION CREDITED TO A SHORT FORM ("Anderson, 477 U.S. at 248") is tried
            # against the full citation the short form refers to (`short_form_authorities`),
            # and against no other. One whose short form refers to nothing is NOT CHECKED.
            # Before, the short form was skipped, the quotation went to the next full
            # citation, and Anderson's quotation read "confirmed" in Twombly (Word run
            # 2026-12-08).
            targets = list(claim.cited_authorities) + [
                a for a in claim.short_form_authorities
                if a.citation not in {c.citation for c in claim.cited_authorities}
            ]
            cited_names = {a.citation for a in targets}
            shorts = (
                list(claim.quote_short_forms)
                if len(claim.quote_short_forms) == len(claim.quoted_texts)
                else [None] * len(claim.quoted_texts)
            )
            bound = (
                [(q, c if c in cited_names else None, s)
                 for q, c, s in zip(claim.quoted_texts, claim.quote_citations, shorts, strict=True)]
                if claim.quote_citations and checkable == list(claim.quoted_texts)
                else None
            )
            for q, c, s in bound or []:
                if s is not None and c is None:
                    findings.append(
                        self._unverified(
                            f"The quotation is credited to the short form {s}, and no full "
                            "citation earlier in the document has that volume and reporter "
                            "with a first page at or before its pin cite, so it was not "
                            "checked against any case.",
                            claim_id=claim.claim_id,
                            about_citation=None,
                            summary=f"Quotation not checked: cited by short form ({s})",
                            reached=False,
                        )
                    )
            for cited in targets:
                mine = (
                    checkable if bound is None
                    else [q for q, c, s in bound if c == cited.citation or (c is None and s is None)]
                )
                if not mine:
                    continue
                # 🔑 The caption is load-bearing: volume-page keys are
                # many-to-one, and checking a quotation against the WRONG
                # case's text manufactures a false "quotation not found".
                resolution = await ctx.ground_truth.resolve(
                    cited.citation,
                    need_text=True,
                    asserted_name=cited.case_name or None,
                )
                ctx.record_ground_truth(
                    cited.citation,
                    found=resolution.found,
                    reason=resolution.unavailable_reason,
                )

                if not resolution.can_support_representational_check:
                    findings.append(
                        self._unverified(
                            f"The quotation attributed to {cited.citation} was not "
                            f"checked: {resolution.unavailable_reason or 'source text unavailable'}",
                            claim_id=claim.claim_id,
                            about_citation=cited.citation,
                            summary=f"Quotation from {cited.citation} not verified",
                            reached=False,
                        )
                    )
                    continue

                # An absence claim needs stronger evidence than a match does.
                # Computed once per citation, consulted only when a quote misses.
                absence_blocked = resolution.absence_claim_support

                # Every sub-opinion of the cited case, not just the one the
                # resolver happened to return. A quotation is absent only if it
                # is absent from ALL of them, and a match in any one clears it —
                # the reader's question is "is this quotation in the case they
                # cited", not "is it in the opinion our type-rank preferred".
                #
                # Measured on the amended Thai v. Ashcroft: the preferred opinion
                # is a 516-char stub sitting beside a 22,550-char combined
                # opinion and a 21,445-char dissent.
                texts = resolution.sub_opinions or [
                    (resolution.full_text or "", resolution.opinion_type)
                ]

                for quote in mine:
                    tier, explanation, matched_in = _best_match(quote, texts)
                    closer_elsewhere = False
                    if tier in _VERIFIED_TIERS:
                        matched_in, closer_elsewhere = _named_opinion(
                            quote, texts, (tier, explanation, matched_in)
                        )
                    # 🛑 A MISS against text that cannot carry an absence claim is
                    # UNVERIFIED, never FLAG. `opinion_text` holds ONE row per
                    # cluster and 17.6% of them are under 500 characters, so a
                    # quotation can be missing for reasons that say nothing about
                    # the brief: the corpus stored an order instead of the
                    # opinion, or stored a dissent, or never recorded which
                    # sub-opinion it holds. Measured: `841 F.2d 398` — a citation
                    # in the Gamez brief Beacon actually ran — stores 187
                    # characters. A brief quoting it correctly would have been
                    # FLAGGED.
                    #
                    # This inverts the usual recall-over-precision constraint,
                    # deliberately: the output is an accusation, and a tool that
                    # accuses a correctly-quoting brief is worse than one that
                    # abstains.
                    # ⛔ LAUNCH SCOPE: a miss is never judged this release. Placed before
                    # every absence path, so the row is the same whichever path the miss
                    # would have taken.
                    if tier in _NOT_ACCUSED_TIERS and not self.accuse:
                        shown = quote if len(quote) <= 70 else quote[:67] + "…"
                        not_accused.append((len(findings), claim.claim_id, quote))
                        findings.append(
                            Finding(
                                check=self.check_class,
                                claim_id=claim.claim_id,
                                about_citation=cited.citation,
                                determination=Determination.UNVERIFIED,
                                reached=True,
                                mode=self.mode,
                                summary=f"Quotation from {cited.citation} not verified: “{shown}”",
                                basis=NOT_ACCUSED_BASIS,
                                checked_against=(
                                    [resolution.authority] if resolution.authority else []
                                ),
                            )
                        )
                        continue
                    if tier in _ABSENCE_TIERS and absence_blocked:
                        findings.append(
                            self._unverified(
                                f"The quotation attributed to {cited.citation} did "
                                f"not match the retrieved text, but {absence_blocked}. "
                                "This is NOT a finding that the quotation is absent "
                                "— it is a finding that veriph.ai could not check it.",
                                claim_id=claim.claim_id,
                                about_citation=cited.citation,
                                summary=(
                                    f"Quotation from {cited.citation} not verified "
                                    "(source text insufficient for an absence claim)"
                                ),
                                reached=False,
                            )
                        )
                        continue
                    if tier in _VERIFIED_TIERS and _found_only_in_a_dissent(quote, texts):
                        # Rule C (scope 3): a dissent is not the holding.
                        finding = self._unverified(
                            QUOTE_DISSENT_ONLY_BASIS,
                            claim_id=claim.claim_id,
                            about_citation=cited.citation,
                            summary=QUOTE_DISSENT_ONLY_SUMMARY.format(cite=cited.citation),
                            reached=True,
                        )
                    else:
                        finding = self._finding_for(
                            tier, explanation, claim, cited, resolution, quote,
                            matched_in=matched_in, closer_elsewhere=closer_elsewhere,
                        )
                    if tier not in _ABSENCE_TIERS:
                        note = _marks_omitted_note(quote, texts, claim.text)
                        if note is not None:
                            text = QUOTE_NOTE_TEXT[note]
                            # Beside a U-note, "matched" must not read as "matched
                            # exactly".
                            if _U_NOTE in finding.basis and text.endswith(_U_CLOSE_OLD):
                                text = text[: -len(_U_CLOSE_OLD)] + _U_CLOSE_NEW
                            finding = finding.model_copy(
                                update={
                                    "quote_note": note,
                                    "basis": finding.basis + text,
                                }
                            )
                    findings.append(finding)
                    if finding.determination is Determination.VERIFIED:
                        verified_in_claim.setdefault(claim.claim_id, set()).add(quote)
                    elif finding.determination is Determination.FLAGGED:
                        accusations.append(
                            {
                                "index": len(findings) - 1,
                                "claim_id": claim.claim_id,
                                "claim_text": claim.text,
                                "citation": cited.citation,
                                "quote": quote,
                                # The texts, not a window: condition 4 needs the
                                # passage the accusation was actually made
                                # against, and computing it now would pay for an
                                # alignment on every flag including the ones
                                # conditions 1–3 will withhold anyway.
                                "texts": texts,
                            }
                        )

        _tag_sibling_verified_misses(findings, not_accused, verified_in_claim)
        self._apply_abstention_policy(findings, accusations, verified_in_claim)

        return self._result(
            findings,
            nothing_reason=(
                "no quotation paired with a citation was extracted from this document, so there was no quoted passage to compare against a source"
            ),
        )

    def _apply_abstention_policy(
        self,
        findings: list[Finding],
        accusations: list[dict],
        verified_in_claim: dict[str, set[str]],
    ) -> None:
        """Rewrite every accusation conditions 2-5 do not license, in place.

        The conditions are evaluated in their pre-registered order and the FIRST
        failure is the one reported, so the kind a reader sees is stable rather than
        dependent on which check happened to run first.

        ⚠️ An abstention is NOT a clearance, and the text says so. `_unverified`
        produces UNVERIFIED, which `status_for` downgrades the gate to WARNING on —
        so a withheld accusation cannot read as a passed document. That is the
        difference between this and deleting the finding, and deleting it was the
        obvious implementation.
        """
        attachments: dict[str, Attachment] = {}
        for rec in accusations:
            verdict = (
                _condition_2_no_sibling_verification(
                    rec["claim_id"], rec["quote"], verified_in_claim
                )
                or _condition_3_is_a_quotation(rec["quote"], rec["claim_text"])
            )
            if verdict is None:
                # Only now is the alignment worth paying for.
                verdict = _condition_4_word_delta(rec["quote"], rec["texts"])
            if verdict is None:
                # Condition 5 runs LAST, so conditions 2-4 keep the kind they reported
                # before it existed and it withholds only what they left standing.
                sentence = rec["claim_text"]
                if sentence not in attachments:
                    attachments[sentence] = Attachment(sentence)
                verdict = _condition_5_is_attached(
                    attachments[sentence], rec["quote"], rec["citation"]
                )
            if verdict is None:
                continue

            kind, reason = verdict
            excerpt = rec["quote"]
            shown = excerpt if len(excerpt) <= 70 else excerpt[:67] + "\u2026"
            # The replacement must name the citation the finding it replaces
            # named; the accusation recorded it in `about_citation`.
            replaced = findings[rec["index"]]
            findings[rec["index"]] = self._unverified(
                f"The quotation attributed to {rec['citation']} did not match our "
                f"stored text, and veriph.ai is NOT reporting it as a misquotation: "
                f"{reason}. \u26a0 THIS IS AN ABSTENTION, NOT A CLEARANCE \u2014 the "
                "quotation was not verified, and whether it is accurate is unknown.",
                claim_id=rec["claim_id"],
                about_citation=replaced.about_citation,
                summary=(
                    f"Quotation from {rec['citation']} NOT VERIFIED and not accused "
                    f"[{kind}]: \u201c{shown}\u201d"
                ),
                reached=True,
            )

    @staticmethod
    def _sibling_caveat(resolution) -> str:
        """Disclose that the case exists at another citation. Never resolve it.

        The corpus cannot join clusters safely — `case_name` is all it offers and
        it is not an identity — so a quotation absent here MIGHT be present in the
        same case at another citation. Saying so costs nothing; matching across
        would risk clearing a fabricated quote against an unrelated document.
        """
        sibs = getattr(resolution, "sibling_clusters", None) or []
        if not sibs:
            return ""
        return (
            f" ⚠️ This case also appears in the corpus as {len(sibs)} other "
            "record(s) — often an amended or superseding opinion at a different "
            "citation. The quotation was NOT checked against those, and veriph.ai "
            "cannot safely match across them. If the brief quotes the amended "
            "opinion, check that citation directly."
        )

    def _finding_for(
        self, tier, explanation, claim, cited, resolution, quote: str | None = None,
        matched_in: str | None = None, closer_elsewhere: bool = False,
    ) -> Finding:
        # The quote under test, not the claim's first — otherwise every finding
        # for a multi-quote sentence names the same passage and a reader cannot
        # tell which quotation failed.
        excerpt = quote if quote is not None else (claim.quoted_text or "")
        shown = excerpt if len(excerpt) <= 70 else excerpt[:67] + "…"

        if tier is MatchTier.BRACKETED_UNDER_GUARD:
            # 🛑 Explicit, so this tier can never fall through to VERIFIED below. Every
            # word outside the brackets was found, so this is not an accusation; too few
            # were outside them, or a bracket names nothing, so it is not a pass either.
            return self._unverified(
                f"{explanation[:1].upper()}{explanation[1:]}. This is NOT a finding that "
                "the quotation is inaccurate.",
                claim_id=claim.claim_id,
                about_citation=cited.citation,
                summary=(
                    f"Quotation from {cited.citation} not verified "
                    + ("(an empty bracket stands in for omitted text)"
                       if explanation.startswith(EMPTY_BRACKET)
                       else "(a bracket at its start stands inside a source word)"
                       if explanation.startswith(BRACKET_INSIDE_WORD)
                       else "(a bracket at its end stands inside a source word)"
                       if explanation.startswith(BRACKET_INSIDE_LAST_WORD)
                       else "(too little unbracketed text to verify)")
                ),
                reached=True,
            )

        if tier is MatchTier.ELIDED_OVER_NEGATION:
            # Scope 3, Rule A: never VERIFIED and never an accusation.
            return self._unverified(
                explanation + QUOTE_OVER_NEGATION_BASIS_REST,
                claim_id=claim.claim_id,
                about_citation=cited.citation,
                summary=QUOTE_OVER_NEGATION_SUMMARY.format(cite=cited.citation),
                reached=True,
            )

        if tier is MatchTier.BRACKETED:
            # Scope 3, Rule B: the words outside the brackets placed, but a bracket changes
            # or adds words, and Beacon does not judge meaning.
            return self._unverified(
                f"{explanation[:1].upper()}{explanation[1:]}. {QUOTE_BRACKETED_BASIS_TAIL}",
                claim_id=claim.claim_id,
                about_citation=cited.citation,
                summary=QUOTE_BRACKETED_SUMMARY.format(cite=cited.citation),
                reached=True,
            )

        if tier is MatchTier.JOINED_ACROSS_LINE_BREAK:
            # 🛑 Explicit: never VERIFIED, and never an accusation. The wording matched only
            # with two source words read as one across a line break, which can reverse
            # the source ("now" / "here" as "nowhere").
            return self._unverified(
                f"{explanation[:1].upper()}{explanation[1:]}. This is NOT a finding that the "
                "quotation is inaccurate. Compare the joined word with the source.",
                claim_id=claim.claim_id,
                about_citation=cited.citation,
                summary=(
                    f"Quotation from {cited.citation} not verified "
                    "(it matches only with two words joined across a line break)"
                ),
                reached=True,
            )

        if tier is MatchTier.END_MARK_CHANGED:
            # 🛑 Explicit: never VERIFIED, and never an accusation. The words are in the
            # source; the closing mark turns a question into a statement, or back.
            return self._unverified(
                f"{explanation[:1].upper()}{explanation[1:]}. Every quoted word was found. "
                "This is NOT a finding that the quotation is inaccurate. Compare its closing "
                "mark with the source.",
                claim_id=claim.claim_id,
                about_citation=cited.citation,
                summary=(
                    f"Quotation from {cited.citation} not verified "
                    "(its closing mark differs from the source's question or exclamation mark)"
                ),
                reached=True,
            )

        if tier is MatchTier.EDGE_INSIDE_WORD:
            # 🛑 Explicit, like the guard's tier: never VERIFIED, and never an accusation.
            # The words were found, but one edge only as part of a longer source word, so
            # the source was not shown to say them as quoted. "constitutional" inside
            # "unconstitutional" reverses a holding and lands here, not as a misquote: an
            # accepted cost.
            return self._unverified(
                f"{explanation[:1].upper()}{explanation[1:]}. Every quoted word was found, "
                "but at that edge only as part of a longer source word, so the source was not "
                "shown to say what is quoted. This is NOT a finding that the quotation is "
                "inaccurate.",
                claim_id=claim.claim_id,
                about_citation=cited.citation,
                summary=(
                    f"Quotation from {cited.citation} not verified "
                    "(it begins or ends inside a source word)"
                ),
                reached=True,
            )

        if tier is MatchTier.NEAR_MISS:
            # Blocking, like an outright absence: a quotation that does not match
            # its source should be corrected before filing either way. The value
            # of the distinction is the diagnosis, not a softer verdict — a single
            # altered word can invert a holding.
            return Finding(
                check=self.check_class,
                claim_id=claim.claim_id,
                about_citation=cited.citation,
                determination=Determination.FLAGGED,
                severity=Severity.BLOCKING,
                summary=f"Quotation misquotes {cited.citation}: “{shown}”",
                basis=(
                    f"{explanation.capitalize()} Check the wording against the "
                    "source and correct the quotation, or mark the omission with an "
                    "ellipsis." + self._sibling_caveat(resolution)
                ),
                checked_against=[resolution.authority] if resolution.authority else [],
            )

        if tier is MatchTier.NOT_FOUND:
            # ⛔ THE ACCUSATION IS WITHHELD WHEN THE CASE IDENTITY IS UNCONFIRMED.
            #
            # `_apply_name_confirmation` sets `name_confirmed=False` while KEEPING
            # the text when only one party could be compared — a half-read caption
            # that cleared on its other half. Withhold the accusation, not the text.
            #
            # 🔑 The asymmetry is the whole point. A quotation FOUND in unconfirmed
            # text is still evidence the language appears at this citation. A
            # quotation NOT FOUND in text that may belong to a different case is no
            # evidence of anything — and this branch reports it as BLOCKING against
            # a brief. That is the false-accusation direction the pre-registered
            # ethics gate treats as unacceptable.
            #
            # ⚠️ `is False` specifically, not falsy. `None` means no name was
            # asserted, so there was nothing to confirm and the citation stands on
            # its own — that keeps its accusation.
            # ⭐ And a cite with NO name on a key naming several decisions
            # (`identity_ambiguous`): the same asymmetry, with its own wording, since
            # no name was compared at all.
            if getattr(resolution, "identity_ambiguous", False):
                return Finding(
                    check=self.check_class,
                    claim_id=claim.claim_id,
                    about_citation=cited.citation,
                    determination=Determination.UNVERIFIED,
                    reached=False,
                    summary=(
                        f"Quotation could not be checked against {cited.citation}: "
                        "the case identity is not confirmed"
                    ),
                    basis=(
                        f"{explanation.capitalize()}. BUT THE CITING TEXT GIVES NO "
                        "CASE NAME and more than one decision may sit at this "
                        "citation, so the text checked against may belong to a "
                        "different case than the one the brief meant. A quotation "
                        "not found in possibly wrong text is not evidence the "
                        "quotation is inaccurate, and is not reported as such."
                    ),
                    checked_against=[resolution.authority] if resolution.authority else [],
                )
            if resolution.name_confirmed is False:
                grade = getattr(resolution, "caption_grade", None)
                return Finding(
                    check=self.check_class,
                    claim_id=claim.claim_id,
                    about_citation=cited.citation,
                    determination=Determination.UNVERIFIED,
                    reached=False,
                    # ⚠️ NO severity. `_severity_iff_graded` permits it only on
                    # FLAGGED and VERIFIED_WITH_MISMATCH, and it refused this
                    # finding until the field was removed — the invariant doing
                    # exactly its job. UNVERIFIED already downgrades the gate to
                    # WARNING in `status_for`, so nothing is lost.
                    summary=(
                        f"Quotation could not be checked against {cited.citation}: "
                        "the case identity is not confirmed"
                    ),
                    basis=(
                        f"{explanation.capitalize()}. BUT ONLY ONE PARTY OF THE "
                        "CAPTION COULD BE COMPARED, so the text checked against may "
                        "belong to a different case at the same volume-page key, "
                        "which are many-to-one. A quotation not found in possibly "
                        "wrong text is not evidence the quotation is inaccurate, and "
                        "is not reported as such."
                        + (f" {grade.caveat()}" if grade is not None else "")
                    ),
                    checked_against=[resolution.authority] if resolution.authority else [],
                )
            return Finding(
                check=self.check_class,
                claim_id=claim.claim_id,
                about_citation=cited.citation,
                determination=Determination.FLAGGED,
                severity=Severity.BLOCKING,
                summary=f"Quotation not found in {cited.citation}: “{shown}”",
                basis=(
                    f"{explanation.capitalize()}. The comparison allowed for "
                    "typography, whitespace, bracketed alterations and ellipses, so "
                    "this is not a formatting difference. Either the wording is "
                    "inaccurate or it is attributed to the wrong source."
                ),
                checked_against=[resolution.authority] if resolution.authority else [],
            )

        located = locate_in_source(excerpt, getattr(resolution, "full_text", "") or "")
        anchor = ""
        if located is not None:
            offset, window = located
            # Offset, not pincite. This corpus cannot yield a reporter page, and
            # implying one would be the incorrect-pincite failure by another route.
            anchor = (
                f" Located at character {offset:,} of the opinion text "
                f"(offset, not a reporter page): “…{window}…”."
            )
        return Finding(
            check=self.check_class,
            claim_id=claim.claim_id,
            about_citation=cited.citation,
            determination=Determination.VERIFIED,
            summary=f"Quotation confirmed in {cited.citation} ({tier_label(tier)})",
            # Name WHICH sub-opinion matched. A quotation confirmed in a dissent
            # is confirmed — and a reader deciding whether to rely on it needs to
            # know that, because "the case says X" and "a dissent says X" are
            # different claims about the same true match.
            # First letter only: `capitalize()` lowercases the rest, and a BRACKETED
            # explanation quotes the author's brackets and the source's words.
            basis=(
                f"{explanation[:1].upper()}{explanation[1:]}.{anchor}"
                f" {_opinion_words(matched_in, closer_elsewhere)}"
            ),
            checked_against=[resolution.authority] if resolution.authority else [],
        )
