"""Text normalization shared by every ground-truth source.

Both the legal corpus and arbitrary web/document sources arrive as markup of one
kind or another — Harvard XML, lawbox HTML, a news page, a markdown note. A
verifier that compares a quotation against raw markup will report a mismatch
caused by a `<em>` tag, which is a false accusation. Normalization happens once,
here, so every source is compared on the same footing.
"""

from __future__ import annotations

import re
import unicodedata
from html import unescape

_TAG_RE = re.compile(r"<[^>]+>")
_BLANKLINE_RE = re.compile(r"[ \t]*\n\s*\n\s*")

#: A hyphen joining a word broken across a line: "inher-\nently". The line may end in LF or
#: CRLF: 1.1 confirmed "inher-" CR LF "ently", and leaving the CR out sent the site to the
#: line-break join, so a correctly copied quotation read unverified. A lone CR is not a line end here.
_LINE_BREAK_HYPHEN_RE = re.compile(r"(?<=\w)-[ \t]*\r?\n[ \t]*(?=\w)")
#: A soft hyphen at a line end, with the line break after it. Slip opinions from CourtListener
#: print "conclu\u00ad" + newline + "sory": dropping the soft hyphen alone left the newline,
#: which became a space, and a correctly copied quotation read as not found (Iqbal at 678,
#: Word run 2026-12-07). The pair is one join, not a hyphen and a separate break.
SOFT_HYPHEN_BREAK_RE = re.compile("\u00ad[ \t]*\r?\n[ \t]*")
_DROP_ELEMENTS_RE = re.compile(
    r"<(script|style|noscript|svg|nav|footer|header|form)[^>]*>.*?</\1>",
    flags=re.S | re.I,
)

#: Typographic characters that mean the same thing as their ASCII counterpart.
#: A quotation copied from a PDF and the same passage served as HTML routinely
#: differ only by these, and treating that as a misquote would be wrong.
_EQUIVALENTS = {
    "‘": "'", "’": "'", "‚": "'", "‛": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"',
    "‐": "-", "‑": "-", "‒": "-", "–": "-",
    "—": "-", "―": "-", "−": "-",
    " ": " ", " ": " ", " ": " ", " ": " ", " ": " ",
    "​": "", "‌": "", "‍": "", "﻿": "",
}
_EQUIV_TABLE = str.maketrans(_EQUIVALENTS)


#: Markdown blockquote markers are markup, not content. Left in place they end
#: up inside extracted passages — "a pure content company… > We are a technology
#: company" — which then fail to match the very source they were taken from.
_BLOCKQUOTE_RE = re.compile(r"^[ \t]*>[ \t]?", re.M)


def to_plain_text(raw: str) -> str:
    """Reduce markup to plain prose, preserving paragraph structure."""
    raw = _BLOCKQUOTE_RE.sub("", raw)
    if "<" not in raw:
        return raw.strip()
    text = _DROP_ELEMENTS_RE.sub(" ", raw)
    text = re.sub(r"</(p|div|li|h[1-6]|tr)>", "\n\n", text, flags=re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = _TAG_RE.sub(" ", text)
    text = unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    return _BLANKLINE_RE.sub("\n\n", text).strip()


def normalise_for_comparison(text: str) -> str:
    """Fold away differences that carry no meaning for a quotation check.

    Unicode-normalizes, maps typographic quotes and dashes to ASCII, collapses
    all whitespace, and lowercases. Deliberately aggressive: the question a quote
    check answers is whether the words are there, not whether the typesetting
    matches.
    """
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_EQUIV_TABLE)
    # Soft hyphens are pure typesetting and never part of a word. One at a line end joins
    # the word across the break; any other is dropped.
    text = SOFT_HYPHEN_BREAK_RE.sub("", text)
    text = text.replace("\u00ad", "")
    # Rejoin words split across a line break. Printed opinions and PDFs hyphenate
    # constantly — "inher-\nently" — and a comparison that leaves the break in
    # place reports a correctly copied quotation as a misquotation. Only breaks
    # containing a newline are joined; a hyphen followed by an ordinary space is
    # left alone, since it is not a typesetting artifact.
    text = _LINE_BREAK_HYPHEN_RE.sub("", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


#: Bracketed alterations — "[t]he Court held" — are standard quotation practice
#: for adjusting capitalization or grammar. The brackets are editorial marks, not
#: content; a checker that treats them literally rejects correctly-quoted text.
_BRACKET_ALTERATION_RE = re.compile(r"\[([^\[\]]{0,40})\]")

#: Ellipses mark elided material. A quotation containing one is not expected to
#: appear contiguously in the source, so it is matched fragment-by-fragment.
_ELLIPSIS_RE = re.compile(r"\s*(?:\.\s*\.\s*\.|…)\s*")


def strip_bracket_alterations(text: str) -> str:
    """Remove editorial brackets, keeping what is inside them.

    "[t]he" becomes "the"; "[emphasis added]" becomes "emphasis added", which is
    harmless because such notes sit outside the quoted span in practice.
    """
    return _BRACKET_ALTERATION_RE.sub(r"\1", text)


def split_on_ellipsis(text: str) -> list[str]:
    """Split a quotation into the fragments an ellipsis separates."""
    return [part for part in _ELLIPSIS_RE.split(text) if part.strip()]


#: A word split across a line or page break with NO hyphen, or with a hyphen the
#: hyphen rule above does not reach ("sen\n\n \n\nsitive", "non-\n\nobviousness").
#: Letter run, optional hyphen, whitespace holding at least one line terminator,
#: lowercase run.
_REJOIN_SITE_RE = re.compile(r"([A-Za-z]+)(-?)([ \t\xa0]*[\n\r\f\v\u2028\u2029\u0085]\s*)([a-z]+)")
#: The part of `_LINE_BREAK_HYPHEN_RE` after its lookbehind: a site it already joins.
_REJOIN_HANDLED_RE = re.compile(r"-[ \t]*\r?\n[ \t]*")
_REJOIN_K, _REJOIN_K_MIN, _REJOIN_WIN = 3, 3, 200


def _whole_word_in(word: str, text: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text) is not None


def _rejoin_letters(text: str) -> str:
    return re.sub(r"\W", "", normalise_for_comparison(text).lower())


def rejoin_line_breaks(quote: str, source: str) -> str:
    """Join a source word split across a line break, only where the quotation
    places that word, aligned (T′). The joins made are in `rejoin_line_breaks_sites`.

    🛑 A blind join is wrong. Joining every split whose two halves make a word the
    quotation contains rewrote "found in\nformal and informal policy" into
    "informal", and changed verdicts on pairs with no edit at all. So a site joins
    only when ALL of these hold:
      - the joined word is a whole word of the quotation;
      - the two halves as separate words are NOT in the quotation;
      - at some occurrence of the word in a quotation fragment, the up-to-3 fragment
        words on each side (at least 3 in all) match the source's letters
        immediately left and right of the site.
    Everything else is left exactly as it was.

    🛑 A join is a guess. "now\nhere" joins to "nowhere" when the quotation says
    "nowhere", which reverses the source. A caller that certifies a match must ask
    `rejoin_line_breaks_sites` which joins it made.
    """
    return rejoin_line_breaks_sites(quote, source)[0]


def rejoin_line_breaks_sites(quote: str, source: str) -> tuple[str, list[tuple[str, str]]]:
    """`rejoin_line_breaks`, and the (left, right) halves of each join it made, in order."""
    joins: list[tuple[str, str]] = []
    if not source:
        return source, joins
    nq = normalise_for_comparison(strip_bracket_alterations(quote))
    frags = [f for f in (re.findall(r"\w+", p) for p in split_on_ellipsis(nq)) if f]

    def aligned(m: re.Match) -> bool:
        w = (m.group(1) + m.group(4)).lower()
        left = _rejoin_letters(source[max(0, m.start() - _REJOIN_WIN):m.start()])
        right = _rejoin_letters(source[m.end():m.end() + _REJOIN_WIN])
        for f in frags:
            for i, tok in enumerate(f):
                if tok != w:
                    continue
                ql, qr = f[max(0, i - _REJOIN_K):i], f[i + 1:i + 1 + _REJOIN_K]
                if len(ql) + len(qr) < _REJOIN_K_MIN:
                    continue
                if left.endswith(_rejoin_letters(" ".join(ql))) and right.startswith(_rejoin_letters(" ".join(qr))):
                    return True
        return False

    def rep(m: re.Match) -> str:
        if m.group(2) and _REJOIN_HANDLED_RE.fullmatch(m.group(2) + m.group(3)):
            return m.group(0)
        left, right = m.group(1), m.group(4)
        if not _whole_word_in((left + right).lower(), nq):
            return m.group(0)
        if _whole_word_in(f"{left.lower()} {right.lower()}", nq):
            return m.group(0)
        if not aligned(m):
            return m.group(0)
        joins.append((left, right))
        return left + right

    return _REJOIN_SITE_RE.sub(rep, source), joins


#: The longest curly quotation `quoted_spans` reads. Quote integrity and the
#: attachment check see no quotation longer than this; quote integrity reports
#: one it could not pair as NOT checked. Attribution alone reads longer ones,
#: through `long_curly_quoted_spans`.
_CURLY_SPAN_MAX = 600

#: Typographic quotation marks are directional, so they pair unambiguously.
_CURLY_QUOTE_RE = re.compile(rf"“([^“”]{{1,{_CURLY_SPAN_MAX}}})”", re.DOTALL)

#: A straight quotation mark is the same character opening and closing, so pairs
#: are judged mark by mark in `quoted_spans`, never searched for. Searching for
#: "opening mark, content, closing mark" lets the *closing* mark of one
#: quotation pair with the *opening* mark of the next, splicing the prose between
#: two short quotations into a phantom passage. That bug shipped; see
#: tests/test_verify_article_quote_pairing.py.
_STRAIGHT_QUOTE_MARK_RE = re.compile(r'"')

#: What may stand beside a straight mark that OPENS or CLOSES a quotation. Moved from
#: the N2 masking pin, where the classifier was validated. The
#: straight single mark (a quotation within a quotation, or a possessive) and the page
#: breaks \f and \v were added after review: that validation flattened only curly
#: DOUBLE marks, so a straight ' beside a straight " never occurred in it, and a
#: quotation that quoted a quotation was dropped without trace (44 population rows).
_OPEN_BEFORE = set(" \t\n\r\f\v([{—-‘“'")
_OPEN_AFTER = set("([{‘“$'")
_CLOSE_AFTER = set(" \t\n\r\f\v)]}.,;:!?—-’”'")
_CLOSE_BEFORE = set(".,;:!?)]}’'")


def straight_mark_kind(text: str, i: int) -> str:
    """'O', 'C' or '?' for the straight mark at `i`, from adjacency alone.

    Validated against free ground truth: curly marks are directional by definition, so
    flattening them to straight gives labeled marks in real legal prose. On 53 briefs
    (every brief in the corpus but one OCR'd exhibit dump), 4,993 curly double marks:
    with the curly doubles flattened, 4,967 typed correctly, NONE backwards, 26 abstained
    ('?'); with the curly SINGLES flattened too, as in a brief typed with straight marks,
    4,969 correct, NONE backwards, 24 abstained. Before the straight ' was admitted beside
    a straight mark, the second figure was 113 abstained.
    tests/test_n2_direction_aware_pairing.py re-runs both where the corpus is present.
    """
    before = text[i - 1] if i else "\n"
    after = text[i + 1] if i + 1 < len(text) else "\n"
    opens = (before in _OPEN_BEFORE) and (after.isalnum() or after in _OPEN_AFTER)
    closes = (before.isalnum() or before in _CLOSE_BEFORE) and (after in _CLOSE_AFTER)
    if opens and not closes:
        return "O"
    if closes and not opens:
        return "C"
    return "?"


def quoted_spans(text: str) -> list[tuple[int, int, str]]:
    """Every quoted span, as (start, end, inner text), in document order.

    Curly and straight quotations are located by different means because they
    are different problems: typographic marks carry direction, straight marks do
    not, so each straight mark's direction is inferred from what stands beside it.

    🔑 N2: two straight marks are a
    quotation only if they are CONSECUTIVE and the first types as opening and the second
    as closing. Positional pairing (first with second, third with fourth) let one lost
    mark re-phase every pair after it and weld unrelated passages into a span found in no
    source: a false accusation. Two lost marks leave an even count, so no parity check
    catches it. Judged pair by pair, a lost mark costs only the pairs that touch it, and
    a mark that cannot be typed pairs with nothing: that quotation goes unchecked (an
    abstention) rather than guessed.
    """
    spans: list[tuple[int, int, str]] = []

    for match in _CURLY_QUOTE_RE.finditer(text):
        spans.append((match.start(), match.end(), match.group(1)))

    marks = [m.start() for m in _STRAIGHT_QUOTE_MARK_RE.finditer(text)]
    for open_at, close_at in zip(marks, marks[1:]):
        if straight_mark_kind(text, open_at) == "O" and straight_mark_kind(text, close_at) == "C":
            spans.append((open_at, close_at + 1, text[open_at + 1 : close_at]))

    spans.sort()

    # A straight pair can bracket a curly one when styles are mixed. Keep
    # whichever opened first so a passage is never reported under two framings.
    kept: list[tuple[int, int, str]] = []
    for span in spans:
        if kept and span[0] < kept[-1][1]:
            continue
        kept.append(span)
    return kept


def unpaired_quote_marks(text: str) -> int:
    """How many quotation marks in `text` belong to no quoted span.

    A straight mark counts when it is not an endpoint of a pair `quoted_spans` emits
    (typed '?', or typed with no partner beside it); a curly mark counts when it lies
    inside no curly match. A mark counted here opened or closed a quotation that
    nothing checks. The commonest cause in a citing sentence is not N2 but sentence
    splitting: a quotation holding a full stop is cut in two, and each half leaves a
    lone mark (26 such quotations in 17 of 53 briefs).
    """
    marks = [m.start() for m in _STRAIGHT_QUOTE_MARK_RE.finditer(text)]
    paired: set[int] = set()
    for open_at, close_at in zip(marks, marks[1:]):
        if straight_mark_kind(text, open_at) == "O" and straight_mark_kind(text, close_at) == "C":
            paired.update((open_at, close_at))
    inside: set[int] = set()
    for match in _CURLY_QUOTE_RE.finditer(text):
        inside.update((match.start(), match.end() - 1))
    curly = sum(1 for i, ch in enumerate(text) if ch in "“”" and i not in inside)
    return len(marks) - len(paired) + curly


def long_curly_quoted_spans(text: str, max_chars: int) -> list[tuple[int, int, str]]:
    """Curly quotations longer than `quoted_spans` reads, up to `max_chars` characters.

    For attribution only. A press release can quote its speaker at more length than
    a brief quotes a court, and a credit needs the span to anchor to. Quote integrity
    and the attachment check do not call this: there a quotation this long stays
    unread, and quote integrity says it was NOT checked.

    Curly marks have a direction and the body holds neither mark, so two quotations
    cannot weld into one. The body holds no blank line either: a long run between
    marks in different paragraphs is more likely two stray marks than one quotation.
    Returned as (start, end, inner text), in document order.
    """
    if max_chars <= _CURLY_SPAN_MAX:
        return []
    pattern = re.compile(
        rf"“((?:(?!\n[ \t]*\n)[^“”]){{{_CURLY_SPAN_MAX + 1},{max_chars}}})”"
    )
    return [(m.start(), m.end(), m.group(1)) for m in pattern.finditer(text)]


#: A quotation spanning a paragraph break is almost always a mis-pair rather
#: than a long quotation, and treating it as one manufactures an artifact by a
#: different route. Measured 2026-09-14 against 358 spans drawn from the
#: citation corpus: this single condition removes 190 of the 258 carrying a
#: citation inside the span, and 7 of the 100 that do not. What it removes is
#: overwhelmingly tables of authorities that two stray marks happened to
#: bracket — not quotations at all.
#:
#: The cost is known and is not zero. Priced across the 25,399-quotation
#: population on 2026-09-14: this removes 2,051 spans, of which 185 sit in the
#: VERIFIED group. 173 of those matched only after normalizing typography,
#: whitespace and brackets, and normalization cannot supply intervening brief
#: prose that is absent from the source — so those are genuine block quotations
#: spanning paragraphs, and dropping them is a real loss. The remaining 12
#: matched at the elided tier, "all fragments appear in the source, in order",
#: which is the one mode a mis-pair CAN pass: fragment from the source, the
#: brief's own prose standing in for the elision, fragment from the source. A
#: match is therefore not proof of a genuine quotation at that tier.
#:
#: So the defensible false-drop rate against the group with ground truth is
#: 173/6,163 = 2.81%, with 12 rows (0.19%) that this instrument cannot settle;
#: 3.00% is the upper figure, not the measured one. Removal runs 3.23x hotter in
#: the accused group than the verified one (9.69% against 3.00%) — a rate ratio,
#: not an enrichment; the share-over-share enrichment is 1.20x. Either way
#: adopting this changes the population rather than improving detection: report
#: the before and after with their own denominators, never as a delta.
_PARA_BREAK_RE = re.compile(r"\n[ \t]*\n")

#: Quotations shorter than this match too easily to be evidence of anything.
#: Independently, a fragment this short in a brief is usually a term of art or a
#: defined term in quotation marks — quoted text, but not a quotation *claim*
#: against a source. Both readings point the same way.
#:
#: 🔴 25 → 20 on 2026-09-22, AND DO NOT
#: MOVE IT BACK WITHOUT RE-RUNNING THE MEASUREMENT BELOW. Two independent
#: reasons bear on this number and they are NOT the same axis:
#:   (a) RECALL. The 20–25 band holds 8 of 358 spans: 1 suspect, 7 probable real
#:       quotations. At 25 we discard 7 to remove 1 (2026-09-14).
#:   (b) MASKING. This constant is one of three thresholds masking the N2
#:       straight-pairing defect — see the CoverageClaim in coverage.py. Moving
#:       it can reopen that defect SILENTLY, and the two decisions
#:       never named each other until 2026-09-22.
#: The ruling was measure-first rather than take (a) on its own. Measured at floor 20
#: over the same 53 briefs, same exclusion, same classifier: 214 straight-derived
#: spans, 87 contradicted pairings, 23 surviving extraction (18 at floor 25), and
#: ZERO in both sets. Baseline control reproduced 214/87/18/0 at floor 25 before
#: the measurement ran; negative control at floor 5 fires (BOTH=1), so the zero is a
#: property of the corpus and not of a counter that cannot fire. Every floor from
#: 25 down to 10 gives zero; 5 is the first that does not.
#: ⚠️ Scope: 53 briefs. Nothing here reads across to the 25,399-quotation
#: population. The pairing defect is masked, not fixed.
MIN_QUOTE_CHARS = 20

#: Longer than this and it is a block, not a quotation.
MAX_QUOTE_CHARS = 600


def extract_quotations(text: str) -> tuple[list[str], dict[str, int]]:
    """Quoted passages worth checking, de-duplicated, with a record of the drops.

    `quoted_spans` locates paired marks. It cannot tell a quotation from a table
    of authorities that two stray marks happened to bracket, because the two are
    indistinguishable by mark count — that judgment is made here.

    **Reported, not silent.** A transform that quietly discards text is the same
    defect class as a check that quietly does not run. The counts are returned
    rather than logged so a caller that drops most of its input has to hold the
    number in a variable to ignore it.
    """
    seen: set[str] = set()
    quotes: list[str] = []
    report = {
        "spans": 0,
        "kept": 0,
        "dropped_paragraph_break": 0,
        "dropped_length": 0,
        "dropped_duplicate": 0,
    }

    for _, _, raw in quoted_spans(text):
        report["spans"] += 1
        if _PARA_BREAK_RE.search(raw):
            report["dropped_paragraph_break"] += 1
            continue
        quote = " ".join(raw.split())
        if not MIN_QUOTE_CHARS <= len(quote) <= MAX_QUOTE_CHARS:
            report["dropped_length"] += 1
            continue
        key = normalise_for_comparison(quote)
        if key in seen:
            report["dropped_duplicate"] += 1
            continue
        seen.add(key)
        quotes.append(quote)

    report["kept"] = len(quotes)
    return quotes, report


# --------------------------------------------------------------- court filings

#: The docket-number token that opens a CM/ECF stamp, district or appellate.
_STAMP_DOCKET = r"""
    (?:USCA\d*\s+)?                                     # USCA11 Case: / USCA Case #
    Case\s*[:#]?\s*(?:No\.?\s*)?
    (?:
        \#?\d+:\d+-[a-z]{1,4}-\d+(?:-[A-Za-z]{1,6})*    # 1:26-cv-00123-ABC-DEF
      | \#?\d{2}-\d{3,6}                                # 25-70015
    )
"""

#: One field of the stamp. Every alternative is a CLOSED TOKEN SHAPE — a keyword
#: bound to a number — so no alternative can match running prose.
_STAMP_FIELD = r"""
    (?:
        Doc(?:ument)?\.?\s*[:#]*\s*\#?\d+(?:-\d+)?      # Document 12 | Doc #: 45 | Doc 12
      | Page\s*ID\s*[:#]*\s*\d+
      | PageID\s*[:#]*\s*\d+
      | Page\s*[:#]?\s*\d+(?:\s+of\s+\d+)?
      | (?:Date\s+)?Filed\s*[:]?\s*\d{1,2}/\d{1,2}/\d{2,4}
      | Entry\s*(?:ID)?\s*[:#]*\s*\d+
      | DktEntry\s*[:#]*\s*[\d.\-]+
    )
"""

#: The CM/ECF stamp every federal e-filed page carries: a docket token followed
#: by one or more stamp fields, separated by WHITESPACE ONLY (`\s` covers the
#: newlines and the form feed `pdftotext` emits).
#:
#: 🔴 REBUILT 2026-09-15. The previous pattern was
#:
#:     ^.*?Case\s+\d+:\d+-[a-z]{2,3}-\d+.*?Page\s+\d+\s+of\s+\d+.*$   (re.M | re.I)
#:
#: and it carried THREE independent defects, all measured on the corpus
#: rather than reasoned about:
#:
#: 1. **`re.M` with `^…$` and no `re.S` cannot match a stamp SHREDDED across
#:    blank lines**, which is how `pdftotext` renders a multi-column stamp —
#:    `Case: 25-13005\n\nDocument: 57\n\nDate Filed: …`. That is the form the
#:    corpus actually contains.
#: 2. **It required BOTH a district docket `\d+:\d+-[a-z]{2,3}-\d+` AND
#:    `Page N of M`.** An appellate stamp has neither, so it was missed *even
#:    intact on a single line*. That is the larger of the two misses.
#: 3. ⚠️ **The `.*?` between the two anchors was a FALSE-POSITIVE hazard running
#:    the other way.** One line reading `Case 1:23-cv-00456 was consolidated.
#:    … Page 3 of 10 of the appendix is reproduced below.` MATCHED, and the
#:    whole sentence was deleted. The rebuild has no `.*?` anywhere: it is a
#:    token sequence, so it cannot swallow prose sitting between two fields.
#:
#: **What the old pattern cost, measured 2026-09-15 over the 759 documents that
#: contribute eligible spans to `quote_population.json`:**
#:
#:     documents carrying >=1 CM/ECF stamp               426  (56.1%)
#:       shipped strip reported detected=False on        415
#:       stamp characters left in the checker's text   1,015,787
#:
#: 🛑 The report did not say "I could not tell". It said
#: `detected: False, reason: "no CM/ECF stamp and no numbered gutter; returned
#: unchanged"` — an affirmative clean bill on 415 documents that each carry
#: stamps. A caller surfacing that report was told there was nothing to strip.
_ECF_STAMP_REGEX = re.compile(
    r"(?xi)" + _STAMP_DOCKET + r"(?:\s+" + _STAMP_FIELD + r")+",
)


def _ecf_stamp_tree():
    """`_ECF_STAMP_REGEX` as a pattern tree for `linearscan`, part for part.

    The regex backtracks on a run of spaces after a field keyword ("Entry", then
    1,600 spaces, then a letter took 12 s, growing about 8x per doubling), and it runs
    on the whole brief, which the other side can write. The tree holds the same
    pattern, case-insensitive throughout, and is matched in linear time."""
    from beacon.linearscan import alt, char, lit, opt, plus, rep, seq, star

    ws, d = char(r"\s"), char(r"\d")
    marks = star(char(r"[:#]"))
    docket = seq(
        opt(seq(lit("USCA"), star(d), plus(ws))),
        lit("Case"), star(ws), opt(char(r"[:#]")), star(ws), opt(seq(lit("No"), opt(lit(".")), star(ws))),
        alt(
            seq(opt(lit("#")), plus(d), lit(":"), plus(d), lit("-"), rep(char("[a-z]"), 1, 4), lit("-"),
                plus(d), star(seq(lit("-"), rep(char("[A-Za-z]"), 1, 6)))),
            seq(opt(lit("#")), rep(d, 2, 2), lit("-"), rep(d, 3, 6)),
        ),
    )
    field = alt(
        seq(lit("Doc"), opt(lit("ument")), opt(lit(".")), star(ws), marks, star(ws), opt(lit("#")), plus(d),
            opt(seq(lit("-"), plus(d)))),
        seq(lit("Page"), star(ws), lit("ID"), star(ws), marks, star(ws), plus(d)),
        seq(lit("PageID"), star(ws), marks, star(ws), plus(d)),
        seq(lit("Page"), star(ws), opt(char(r"[:#]")), star(ws), plus(d), opt(seq(plus(ws), lit("of"), plus(ws), plus(d)))),
        seq(opt(seq(lit("Date"), plus(ws))), lit("Filed"), star(ws), opt(lit(":")), star(ws),
            rep(d, 1, 2), lit("/"), rep(d, 1, 2), lit("/"), rep(d, 2, 4)),
        seq(lit("Entry"), star(ws), opt(lit("ID")), star(ws), marks, star(ws), plus(d)),
        seq(lit("DktEntry"), star(ws), marks, star(ws), plus(char(r"[\d.\-]"))),
    )
    return seq(docket, plus(seq(plus(ws), field)))


def _ecf_stamp_scanner():
    from beacon.linearscan import LinearScanner

    return LinearScanner(_ecf_stamp_tree(), re.compile(r"(?:USCA\d*\s+)?Case", re.I))


#: The stamp step uses `findall` and `sub` as it did with the regex.
_ECF_STAMP_RE = _ecf_stamp_scanner()

#: A gutter line: wide indent, then a 1–29 line number, then text. The captured
#: indent width is what makes stripping safe — see `_gutter_column`.
_GUTTER_NUMBERED_RE = re.compile(r"^([ \t]{12,})((?:[1-9]|[12]\d))[ \t]+(?=\S)")

#: Any wide indent, number or not. Continuation lines carry the indent alone.
_WIDE_INDENT_RE = re.compile(r"^[ \t]{12,}", re.M)

#: A page-footer marker: "-4-" or "- 10 -" alone on a line.
_PAGE_MARKER_RE = re.compile(r"^[ \t]*-[ \t]*\d{1,3}[ \t]*-[ \t]*$")

#: How many pages a caption line must repeat on before it counts as furniture.
_FOOTER_REPEAT_MIN = 3

#: A bare line number alone on a line — an artifact of double-spaced pleadings.
_ORPHAN_LINE_NUMBER_RE = re.compile(r"^[ \t]*(?:[1-9]|[12]\d)[ \t]*$", re.M)

#: Below this share of numbered gutter lines the document is not pleading paper.
_PLEADING_THRESHOLD = 0.25

#: Share of numbered lines a column cluster needs before it can be taken as the
#: gutter. Guards against a stray far-left numbered line hijacking the choice.
_COLUMN_SUPPORT = 0.15

#: Text that begins with a reporter or code token carrying no volume — the shape
#: left behind when a citation's volume has just been stripped as a line number.
#:
#: ⚠️ **Used only by `suspect_removals`, never at strip time.** As a strip-time
#: guard this pattern invented citations (see the block above
#: `strip_court_filing_furniture`); pointed at the removal log afterwards it is
#: exactly right, because a flagged log entry makes no claim — it queues a
#: reviewer. Same regex, opposite direction.
_ORPHANED_CITATION_RE = re.compile(
    r"""(?xi)
    ^(?:
        (?:U\.?\s?S\.?\s?C\.?|C\.?\s?F\.?\s?R\.?|Stat\.)\s*(?:§+|\d)
      | (?:F\.|F\.?\s?\dd|F\.?\s?\dth|U\.\s?S\.|S\.\s?Ct\.|L\.\s?Ed\.
         |P\.|A\.|N\.E\.|N\.W\.|S\.E\.|S\.W\.|So\.|Cal\.|N\.Y\.)
        (?:\s?\d?d|\s?\dth)?\s+\d
      | WL\s+\d
    )
    """
)


def _gutter_column(lines: list[str]) -> int | None:
    """The indent width at which line numbers sit, or None.

    Pleading paper puts its line numbers in a fixed column; body text sits a
    couple of characters further right. **Stripping any leading 1-29 instead of
    only those at the gutter column destroys substantive text** — measured
    2026-08-10: `28 U.S.C. § 1927` became `U.S.C. § 1927`, and an indented
    `18 F.4th 1091` was removed so completely that extraction returned no
    citation at all. Silent citation loss, in the transform written to prevent
    silent loss.
    """
    from collections import Counter
    widths = Counter(
        len(m.group(1).expandtabs(8))
        for m in (_GUTTER_NUMBERED_RE.match(ln) for ln in lines)
        if m
    )
    if not widths:
        return None

    # Cluster adjacent columns: pleading paper right-aligns its numbers, so "1"
    # and "10" sit one apart. In the text of a real filing that is 179 lines at 64 and 87
    # at 65 — one gutter, two columns.
    clusters: list[list[int]] = []
    for col in sorted(widths):
        if clusters and col - clusters[-1][-1] <= 1:
            clusters[-1].append(col)
        else:
            clusters.append([col])

    total = sum(widths.values())
    supported = [c for c in clusters if sum(widths[w] for w in c) >= _COLUMN_SUPPORT * total]
    if not supported:
        return widths.most_common(1)[0][0]

    # **Leftmost, not modal.** The gutter sits at the left edge of the text block;
    # quoted material is always indented further right. Taking the modal column
    # inverts on a filing that quotes a long numbered statute — the quote column
    # wins on count, its subsection numbers get eaten as line numbers, and the
    # real gutter numbers are left glued to the prose.
    cluster = supported[0]
    return max(cluster, key=lambda w: widths[w])


#: How far ahead of the expected number a gutter line may jump and still count as
#: in-sequence. Blank gutter lines and double-spacing create real gaps.
_SEQUENCE_LOOKAHEAD = 4


def _in_sequence(
    n: int, last: int | None, stride: int | None, following: int | None
) -> bool:
    """Does `n` continue a line-number sequence, or is it body text?

    **The column check alone is not enough**, and the real filing proves it:
    its text has 179 numbered lines at column 64 and **11 continuation
    lines sitting at exactly that same column**. Those 11 happen not to begin with
    a number 1-29 — so the column fix held on this sample by luck of content, not
    by geometry. A continuation line reading `28 U.S.C. § 1927` (the sanctions
    statute these very briefs cite) would have been destroyed.

    Sequence is the signal the column ignores: **real gutter numbers ascend and
    reset per page; a statute title or reporter volume does not.**

    A tolerance window alone is still too loose — double-spaced pleadings leave
    real gaps, so the window must admit them, and `18 F.4th 1091` then slips
    through a window opened for line 15. So a gap is admitted only when the
    **next** gutter candidate confirms it: a real line 17 is followed by 18, while
    a stray `18` is followed by the 15 that the actual sequence resumes at.
    """
    if last is None:
        return n <= 3  # first gutter line of the document
    if n == 1:
        return True  # page reset
    gap = n - last
    if gap == 1:
        return True  # the common case: no gap, nothing to confirm
    if gap == stride:
        return True  # matches the rhythm already established (double-spacing)
    if not 1 < gap <= _SEQUENCE_LOOKAHEAD:
        return False
    # An unexplained gap. Believe it only if what follows continues from n —
    # a real line 17 is followed by 18; a stray `18` is followed by the 15 the
    # sequence actually resumes at.
    if following is None:
        return False
    return following == 1 or n < following <= n + _SEQUENCE_LOOKAHEAD


# ⚠️ **N1 IS A KNOWN, DOCUMENTED LIMITATION — do not "fix" it with another rule.**
#
# A continuation line at the gutter column whose leading number *continues* the
# sequence — `18 F.4th 1091` directly after gutter line 17 — is indistinguishable
# from a line number by any text-side heuristic, and is stripped silently.
#
# A guard on the remainder — "does it begin with a volume-less reporter or code
# token" — was tried and does not work: it fixes synthetic repros and, on a real
# filing, INVENTS citations from lines where the leading number is a genuine
# gutter number and the statute's volume has wrapped to the previous line. A
# tool that reports authority the attorney never cited is worse than one that
# misses authority they did.
#
# The obvious repair — treat it as a wrap when the previous line ends in a digit —
# fails symmetrically: `...concluded at page 5` / `18 F.4th 1091` reads as a wrap
# and destroys the citation anyway. Each rule here trades one residual for
# another.
#
# What is done instead: `numbers_stripped` records every removal with the text
# that followed it, so the loss is **auditable after the fact** rather than
# predicted away, and the limitation is stated in the smoke-test artifact. More
# real filings are the next hardening step, not more geometry.


def _strip_page_footers(lines: list[str]) -> tuple[list[str], list[str]]:
    """Remove `-N-` page markers and the caption block repeated beneath them.

    ⚠️ **A page footer inside a quotation is a false-accusation vector.** Measured
    2026-08-10 on a real filing: `pdftotext` spliced
    `"repleading is not\n-4-\nPLAINTIFF ALAN HOLLIS'S OPPOSITION TO..."` into a
    captured quotation. A *faithful* quotation carrying that footer returns
    `not_found` against its source — a BLOCKING finding against correctly quoted
    text. It did not fire on this brief only because those quotations happened to
    carry no case citation, which is luck of attribution, not safety.

    **This is not the gutter geometry the 2026-08-10 stop signal covers.** That
    signal was about predicting whether a leading number is a line number from
    position. This is repetition: a caption line appearing identically beneath a
    page marker on three or more pages is furniture by frequency, and the
    evidence is the repetition itself rather than an assumption about layout.

    Returns (lines, removed) — removals are reported, never silent.
    """
    from collections import Counter

    marker_at = [i for i, ln in enumerate(lines) if _PAGE_MARKER_RE.match(ln)]
    if not marker_at:
        return lines, []

    # Candidate caption lines: substantive text immediately following a marker.
    candidates: Counter[str] = Counter()
    for i in marker_at:
        for ln in lines[i + 1 : i + 4]:
            body = " ".join(ln.split())
            if len(body) >= 20:
                candidates[body] += 1

    furniture = {
        text for text, n in candidates.items() if n >= min(_FOOTER_REPEAT_MIN, len(marker_at))
    }

    kept: list[str] = []
    removed: list[str] = []
    for ln in lines:
        body = " ".join(ln.split())
        if _PAGE_MARKER_RE.match(ln) or (body and body in furniture):
            removed.append(body or ln.strip())
            continue
        kept.append(ln)
    return kept, removed


def suspect_removals(report: dict[str, object]) -> list[tuple[int, str]]:
    """Removals whose following text looks like a citation missing its volume.

    **The audit half of N1.** The stripper cannot tell an in-sequence line number
    from a citation volume, and the decision was to stop trying. This runs after
    the fact over `numbers_stripped` and flags the entries a human should look at.

    Costless to be wrong: a flagged entry is a queue item, not a report claim,
    so the failure that killed the strip-time version — inventing a citation
    from a genuine line number — cannot happen here. It merely surfaces the
    wrapped-statute lines for a human to dismiss in seconds.

    Use it to *establish* that N1 did not fire on a document, rather than
    asserting it. On the text of that filing it returns the two wrapped-`42` lines and
    nothing else.
    """
    return [
        (n, following)
        for n, following in report.get("numbers_stripped", [])  # type: ignore[union-attr]
        if _ORPHANED_CITATION_RE.match(following)
    ]


def strip_court_filing_furniture(text: str) -> tuple[str, dict[str, object]]:
    """Remove CM/ECF stamps and pleading-paper gutters. Returns (text, report).

    **The two transforms are decided independently.** Stamp removal is safe on any
    filing and runs whenever stamps are present. Gutter stripping is destructive
    and runs only when the numbered-gutter share clears the threshold. Coupling
    them — as the first version did, via `share < threshold and stamps == 0` —
    meant a single stamp triggered the full destructive strip on documents with no
    gutter at all, which is most federal e-filings outside numbered-pleading
    districts.

    **Reported, not silent.** The record says which transforms ran, so a caller can
    surface it. A transform that quietly discards text is the same defect class as
    a check that quietly does not run.
    """
    lines = text.splitlines()
    non_blank = [ln for ln in lines if ln.strip()]
    if not non_blank:
        return text, {"detected": False, "reason": "empty document"}

    stamps = len(_ECF_STAMP_RE.findall(text))
    numbered = sum(1 for ln in non_blank if _GUTTER_NUMBERED_RE.match(ln))
    share = numbered / len(non_blank)
    strip_gutter = share >= _PLEADING_THRESHOLD

    if not stamps and not strip_gutter:
        return text, {
            "detected": False,
            "numbered_gutter_share": round(share, 3),
            "reason": "no CM/ECF stamp and no numbered gutter; returned unchanged",
        }

    out = _ECF_STAMP_RE.sub("", text) if stamps else text

    column = None
    off_sequence = 0
    footers: list[str] = []
    stripped: list[tuple[int, str]] = []
    if strip_gutter:
        column = _gutter_column(lines)
        body = out.splitlines()

        def _candidate(ln: str) -> int | None:
            """The gutter number on this line, if it sits at the gutter column."""
            m = _GUTTER_NUMBERED_RE.match(ln)
            if m is None or column is None:
                return None
            if abs(len(m.group(1).expandtabs(8)) - column) > 1:
                return None
            return int(m.group(2))

        candidates = [_candidate(ln) for ln in body]

        rebuilt = []
        last: int | None = None
        stride: int | None = None
        for i, ln in enumerate(body):
            m = _GUTTER_NUMBERED_RE.match(ln)
            n = candidates[i]
            if n is not None:
                following = next(
                    (c for c in candidates[i + 1:] if c is not None), None
                )
                remainder = ln[m.end():]
                if not _in_sequence(n, last, stride, following):
                    # At the gutter column but out of sequence — body text that
                    # merely starts with a number. Keep it; drop only the indent.
                    off_sequence += 1
                    ln = _WIDE_INDENT_RE.sub("", ln, count=1)
                else:
                    if last is not None and n > last and stride is None and n - last > 1:
                        stride = n - last
                    last = n
                    # **Required, not optional.** Never
                    # silently drop a filtered finding — a silent filter is
                    # unauditable, and an unauditable filter is
                    # indistinguishable from a broken one. Every removal is
                    # recorded with the text that followed it, so N1's silent
                    # destruction is at least detectable after the fact by a
                    # downstream diff. This is the whole mitigation for N1; it
                    # is not decoration, and it must not be dropped for size.
                    stripped.append((n, remainder[:60]))
                    ln = remainder
            else:
                ln = _WIDE_INDENT_RE.sub("", ln, count=1)
            rebuilt.append(ln)
        out = "\n".join(rebuilt)
        kept_lines, footers = _strip_page_footers(out.splitlines())
        out = "\n".join(kept_lines)
        out = _ORPHAN_LINE_NUMBER_RE.sub("", out)
        out = re.sub(r"[ \t]{2,}", " ", out)

    out = re.sub(r"\n{3,}", "\n\n", out)

    return out, {
        "detected": True,
        "ecf_stamps_removed": stamps,
        "gutter_stripped": strip_gutter,
        "gutter_column": column,
        "off_sequence_kept": off_sequence,
        # Every GUTTER number removed, with what followed it. The ONLY
        # thing that makes N1 auditable — see the block above _in_sequence.
        #
        # Scope, stated precisely because the claim was briefly wider than the
        # code: this itemises gutter-number removals. Orphan bare-number lines
        # (`_ORPHAN_LINE_NUMBER_RE`) and CM/ECF stamp lines are counted but not
        # itemised — both are contentless by construction, so the loss bound is
        # the number or the stamp itself, and there is no text to audit.
        "numbers_stripped": stripped,
        # Page markers and repeated caption blocks, itemised.
        "footers_removed": footers,
        "numbered_gutter_share": round(share, 3),
        "chars_before": len(text),
        "chars_after": len(out),
        "chars_removed": len(text) - len(out),
    }
