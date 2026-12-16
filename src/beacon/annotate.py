"""Word write-back: from a verdict to the items a reviewer sees as comments in the .docx.

One comment per identified item, anchored on the item's own words:
  - each citation a claim cites, with every finding about it (existence, name, date, holding and
    the rest), the date being one line of it;
  - each quotation, with its quote-integrity finding;
  - each place a statutory citation is written;
  - a claim's sentence, for findings about the claim that name no citation or quotation.
An item with no finding still gets a comment: IDENTIFIED, no check reached it.

An item's status is the most serious of its findings' statuses, in STATUS_ORDER. The colour,
the comment's author and its first line all carry the status, so colour is never the only sign.

The comment text is a formatter's, not an author's: every line is a fixed template below,
filled with counts, ids and status words, or a finding's own summary or basis, word for word,
with one change: the product name is written as veriph.ai where the finding text says Beacon
(own_words). The comment sits in the user's own document, and the internal name does not
belong there (decisions 2026-12-06, "Word write-back: internal name in comments only").
tests/test_annotate.py holds that guard and a paraphrase that must fail it.

A summary comment on the first body paragraph is always written, whatever `--comment-on`
chooses, so a narrowed copy never reads as a clean brief.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from beacon.docx_annotate import Item
from beacon.schema import (
    CheckClass,
    Determination,
    Finding,
    FindingMode,
    Severity,
    VerificationVerdict,
    check_label,
)

FLAGGED, MISMATCH, FOR_REVIEW, UNVERIFIED, NOT_CHECKED, VERIFIED = (
    "FLAGGED", "MISMATCH", "FOR REVIEW", "UNVERIFIED", "NOT CHECKED", "VERIFIED")

#: Most serious first. An item takes the first status any of its findings has.
STATUS_ORDER = (FLAGGED, MISMATCH, FOR_REVIEW, UNVERIFIED, NOT_CHECKED, VERIFIED)

#: Word's highlight names, as accepted (decisions 2026-12-05, draft 2).
COLOURS = {
    FLAGGED: "red", MISMATCH: "yellow", FOR_REVIEW: "yellow",
    UNVERIFIED: "lightGray", NOT_CHECKED: "lightGray", VERIFIED: "green",
}

#: The words `--comment-on` takes, and the status each names.
FLAG_WORDS = {
    "flagged": FLAGGED, "mismatch": MISMATCH, "for-review": FOR_REVIEW,
    "unverified": UNVERIFIED, "not-checked": NOT_CHECKED, "verified": VERIFIED,
}

AUTHOR = "veriph.ai {status}"
SUMMARY_AUTHOR = "veriph.ai SUMMARY"

# ---- the fixed lines (templates). An item comment holds only `statement` lines (decisions
# 2026-12-06, "Word comments: short status statements"): a plain status and the case, no color
# words, internal labels, offsets or disclaimers. That detail stays in the terminal and JSON.
T_STATUS = "{status}"
T_NOTHING_REACHED = "Not checked: no check reached this {kind}."
T_QUOTE_ON_SENTENCE = "Quotation checks are on the sentence's comment."
T_MORE = "{n} more in the full report."
T_SUM_HEAD = "Review copy from veriph.ai. File the original, not this copy."
T_SUM_ITEMS = "Items: {n}. {by_status}."
T_SUM_NO_COLOUR = "Color is off."
T_SUM_UNCOLOURED = "{n} item(s) are not colored, because the text has a highlight or shading of its own."
T_SUM_NOT_PLACED = "{n} item(s) could not be placed in this copy."
T_SUM_LEFT_OUT = "{n} item(s) have no comment: this copy shows only the statuses asked for."
T_SUM_NO_CITATIONS = "Citations were not checked against case law: check each one."
T_SUM_NO_HOLDINGS = "Holdings were not checked: read each case cited for what it holds."
T_SUM_NO_HISTORY = "Subsequent history was not checked: confirm each case is still good law."
T_SUM_NO_ADVERSE = "Adverse authority was not fully searched."
T_SUM_REPORT = "Every finding, with its reasons, is in the terminal report and intake.json."
T_SUM_REPORT_FILE = "Every finding, with its reasons, is in {report}, by item number."
T_ITEM_NO = "Item {n}. {line}"

TEMPLATES = (
    T_STATUS, T_NOTHING_REACHED, T_QUOTE_ON_SENTENCE, T_MORE, T_SUM_HEAD, T_SUM_ITEMS, T_SUM_NO_COLOUR,
    T_SUM_UNCOLOURED, T_SUM_NOT_PLACED, T_SUM_LEFT_OUT, T_SUM_NO_CITATIONS, T_SUM_NO_HOLDINGS,
    T_SUM_NO_HISTORY, T_SUM_NO_ADVERSE, T_SUM_REPORT, T_SUM_REPORT_FILE, T_ITEM_NO,
)

#: At most this many lines in an item comment: a long comment risks being ignored.
MAX_ITEM_LINES = 3

#: The status word that opens a statement no check-specific rule covers.
STATUS_WORD = {FLAGGED: "Flagged", MISMATCH: "Mismatch", FOR_REVIEW: "For review",
               UNVERIFIED: "Not verified", NOT_CHECKED: "Not checked", VERIFIED: "Verified"}

#: The summary's legend: each color word is written in its own highlight.
LEGEND = [("Colors: ", None), ("red", "red"), (" flagged; ", None), ("yellow", "yellow"),
          (" mismatch or for review; ", None), ("light gray", "lightGray"),
          (" not verified or not checked; ", None), ("green", "green"), (" verified.", None)]


class AnnotateError(Exception):
    """Write-back cannot run for this verdict. The check's result stands."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def parse_comment_on(value: str | None) -> frozenset[str]:
    """`--comment-on` words to statuses. ValueError names the six words."""
    if value is None or value.strip() == "all":
        return frozenset(STATUS_ORDER)
    words = [w.strip() for w in value.split(",") if w.strip()]
    bad = [w for w in words if w not in FLAG_WORDS]
    if not words or bad:
        raise ValueError(
            f"--comment-on takes {', '.join(FLAG_WORDS)} or all, separated by commas"
            + (f"; not {', '.join(bad)}" if bad else "")
        )
    return frozenset(FLAG_WORDS[w] for w in words)


def status_of(f: Finding) -> str:
    """One finding's status, in the terminal's own words."""
    if f.not_performed or f.determination is Determination.NOT_APPLICABLE:
        return NOT_CHECKED
    if f.determination is Determination.FLAGGED:
        return FOR_REVIEW if f.severity is Severity.ADVISORY else FLAGGED
    if f.determination is Determination.VERIFIED_WITH_MISMATCH:
        return MISMATCH
    if f.determination is Determination.UNVERIFIED:
        return UNVERIFIED
    return VERIFIED


#: The tag quote integrity writes in the summary of an UNVERIFIED quote finding that it held back
#: because the same quotation was verified against another citation in the passage
#: (`AbstentionKind.SIBLING_VERIFIED_THIS_QUOTATION`). The kind has no field of its own yet, so
#: it is read from the summary, as the quote-abstention tests read it.
SIBLING_VERIFIED_TAG = "[sibling_verified_this_quotation]"


def ranks_for_status(f: Finding) -> bool:
    """False for a quote finding held back because the quotation was verified under another
    citation in the same passage: a miss of our own pairing, not of the brief. It does not set
    the item's status, so an item reads VERIFIED only when one of its own quote checks verified
    (decisions 2026-12-06, finding 6), and it is not written in the Word comment (finding 8).
    Quote integrity tags such a miss in the launch scope too (finding 8): before that, only a
    withheld accusation carried the tag, and the shipped check makes no accusations."""
    return not (f.check is CheckClass.QUOTE_INTEGRITY and f.determination is Determination.UNVERIFIED
                and SIBLING_VERIFIED_TAG in (f.summary or ""))


def _mark(f: Finding) -> str:
    """The line's mark: the status, except a model's adverse-authority VERIFIED, which the
    terminal prints NOT FLAGGED (a model found nothing to flag)."""
    if (f.check is CheckClass.ADVERSE_AUTHORITY_OMISSION and f.mode is FindingMode.FLAG
            and f.determination is Determination.VERIFIED):
        return "NOT FLAGGED"
    return status_of(f)


#: The internal name as it appears in shared finding text, and what a comment writes instead.
#: Terminal and JSON output keep the shared text as it is.
INTERNAL_NAME = re.compile(r"\bBeacon\b")
PRODUCT_NAME = "veriph.ai"


def own_words(text: str) -> str:
    """A finding's own text as a comment writes it: word for word, with the product name."""
    return INTERNAL_NAME.sub(PRODUCT_NAME, text)


_CITED_AS = re.compile(r" is cited as (\S+); the decision is from (\S+)")
_AGREES = re.compile(r"\((\S+)\) — year agrees")
_IMPOSSIBLE = re.compile(r"carries a year it cannot have: (\S+)")
_SERIES = re.compile(r"cites reporter series (['\"])(.+?)\1")
_SECOND_LOOK = re.compile(r"^Worth a second look: (.+) may be binding authority", re.S)
_LAUNCH_MISS = " not verified"


def _case(f: Finding) -> str:
    """The case a finding was checked against: its name and citation, as far as they are known."""
    a = f.checked_against[0] if f.checked_against else None
    cite = f.about_citation or (a.citation if a else None)
    name = a.case_name if a and a.case_name else None
    if name and cite and cite not in name:
        return f"{name}, {cite}"
    return name or cite or "the cited case"


def statement(f: Finding) -> str:
    """One plain line for a Word comment: the status first, then the case it was checked against.
    Terminal and JSON output keep the finding's full text."""
    s, c, text = status_of(f), f.check, f.summary or ""
    good, bad = s == VERIFIED, s in (FLAGGED, MISMATCH, FOR_REVIEW)
    case = _case(f)
    if f.determination is Determination.NOT_APPLICABLE:
        # Nothing to check: say so, never a miss (a citation with no quotation, for one).
        if c is CheckClass.QUOTE_INTEGRITY:
            return "No quotation to check."
        return f"Not applicable: {check_label(c).lower()}."
    if not good and not bad and f.about_citation and text == f"{f.about_citation} was NOT CHECKED":
        # The gate's line for an authority its ground truth does not cover (a statute, for one).
        # It opens with the item's own status word, as the report's heading does.
        return f"{STATUS_WORD[s]}: {f.about_citation} was not examined. Check it by hand."
    if c is CheckClass.CITATION_EXISTENCE:
        if f.name_mismatch is not None and s != VERIFIED:
            return (f"Name differs: the brief says {f.name_mismatch.cited_name}; "
                    f"the case is {f.name_mismatch.resolved_name}.")
        if good:
            return f"Citation found: {case}."
        if s == FLAGGED:
            return f"Citation not found: {f.about_citation or case} matches no opinion. Check the citation."
        return f"Citation not confirmed: {f.about_citation or case}. Check the citation."
    if c is CheckClass.CITATION_DATE:
        if (m := _CITED_AS.search(text)) and not good:
            return f"Year wrong: cited {m[1]}, decided {m[2]}."
        if (m := _IMPOSSIBLE.search(text)) and not good:
            return f"Year wrong: {f.about_citation or case} cannot carry {m[1]}."
        if good:
            return f"Year right: {m[1]}." if (m := _AGREES.search(text)) else "Year right."
        return "Year not checked: the decision date could not be confirmed."
    if c is CheckClass.QUOTE_INTEGRITY:
        if good:
            return f"Quotation found in {case}."
        if s == FLAGGED:
            return f"Quotation differs from {case}. Check the source."
        if f.reached is False:
            return f"Quotation not checked: no text of {case} was available."
        if text.startswith(f"Quotation from {f.about_citation}{_LAUNCH_MISS}: "):
            return f"Quotation not found in {case}. Check the source."
        return f"Quotation not confirmed in {case}. Check the source."
    if c is CheckClass.HOLDING_MISREPRESENTATION:
        if good:
            return f"Holding matches: {case} supports the statement."
        if s == FLAGGED:
            return f"Holding at odds: {case} may not support the statement."
        if bad:
            return f"Holding worth a second look: {case}."
        return f"Holding not checked: {case}."
    if c is CheckClass.ADVERSE_AUTHORITY_OMISSION:
        if (m := _SECOND_LOOK.search(text)):
            return f"Possible adverse authority: {m[1]}."
        if good:
            return "No adverse authority found."
        return "Adverse-authority search incomplete."
    if c is CheckClass.FABRICATED_REPORTER_SERIES and (m := _SERIES.search(text)):
        return f"Reporter series not in the reporter list: {m[2]}."
    where = f" for {f.about_citation}" if f.about_citation else ""
    return f"{STATUS_WORD[s]}: {check_label(c).lower()}{where}."


def item_lines(findings: list[Finding]) -> list[str]:
    """An item comment's lines: one statement per finding, most serious first, without repeats,
    at most MAX_ITEM_LINES in all."""
    ordered = sorted(findings, key=lambda f: STATUS_ORDER.index(status_of(f)))
    lines: list[str] = []
    for f in ordered:
        line = statement(f)
        if line not in lines:
            lines.append(line)
    if len(lines) > MAX_ITEM_LINES:
        lines = [*lines[:MAX_ITEM_LINES - 1], T_MORE.format(n=len(lines) - (MAX_ITEM_LINES - 1))]
    return lines


def place_of(doc_map: list[dict] | None, start: int, end: int) -> str:
    """Where [start, end) sits, in a reader's terms: the body paragraph's number among the
    paragraphs that hold text (Word shows no empty one), or the note's number in the order its
    references appear. A page is not given: Word lays out pages when it opens the file. A
    paragraph in a table is counted as a paragraph."""
    if not doc_map:
        return ""
    body = [e for e in doc_map if e["part"] == "body"]

    def one(at: int) -> str:
        for e in doc_map:
            if e["start"] <= at <= e["end"]:
                if e["part"] == "body":
                    return f"Paragraph {body.index(e) + 1}"
                note = f"{e['part'].capitalize()} {e['note']}"
                many = sum(1 for x in doc_map if x["part"] == e["part"] and x["note"] == e["note"]) > 1
                return f"{note}, paragraph {e['paragraph']}" if many else note
        return ""

    a, b = one(start), one(max(start, end - 1))
    return a if a == b or not b else f"{a} to {b.lower() if b.startswith('Paragraph') else b}"


def _paragraph_start(text: str, at: int) -> int:
    """Where the paragraph holding offset `at` begins. Paragraphs are joined by a blank line."""
    i = text.rfind("\n\n", 0, at)
    return 0 if i < 0 else i + 2


@dataclass
class Entry:
    """One identified item, numbered in document order before --comment-on leaves any out, so
    the comment, the report and the JSON share the number."""

    number: int
    label: str
    kind: str
    #: The item's own words in the text.
    words: str
    #: Where the item is, in a reader's terms: "Paragraph 2", "Footnote 3".
    place: str
    status: str
    start: int
    end: int
    #: Every finding about the item, in full, most serious first.
    findings: list[Finding]
    #: The comment's statement lines (without the Details line); empty when left out.
    lines: list[str]
    commented: bool


@dataclass
class Plan:
    """What write-back will write, before it is written."""

    items: list[Item]
    summary: Item | None
    #: Every identified item's status, written or not.
    statuses: list[str] = field(default_factory=list)
    left_out: int = 0
    #: Findings and statutes with no position, named on the summary.
    unanchored: list[str] = field(default_factory=list)
    #: Every identified item, numbered, written or left out.
    entries: list[Entry] = field(default_factory=list)
    #: Findings about the whole document.
    doc_level: list[Finding] = field(default_factory=list)
    #: The summary's limit lines, without the legend: the report repeats them.
    limits: list[str] = field(default_factory=list)


def plan(verdict: VerificationVerdict, text: str, *, first_paragraph: tuple[int, int],
         comment_on: frozenset[str], colour: bool, label_lines: list[str],
         report_name: str | None = None, doc_map: list[dict] | None = None) -> Plan:
    anchors = verdict.claim_anchors
    if anchors is None:
        raise AnnotateError("the claims were supplied by the caller, so the gate holds no positions for them")
    used: set[int] = set()  # ids of findings placed on an item
    # start, end, label, findings written on the item, kind, findings its status comes from
    # (the same list, except for a shared quotation: below)
    candidates: list[tuple[int, int, str, list[Finding], str, list[Finding]]] = []

    by_claim: dict[str, list[Finding]] = {}
    for f in verdict.findings:
        if f.claim_id:
            by_claim.setdefault(f.claim_id, []).append(f)

    for cid, anchor in anchors.claims.items():
        found = by_claim.get(cid, [])
        quotes = [f for f in found if f.check is CheckClass.QUOTE_INTEGRITY]
        for c in anchor.citations:
            fs = [f for f in found if f.about_citation == c.citation and f.check is not CheckClass.QUOTE_INTEGRITY]
            used.update(id(f) for f in fs)
            candidates.append((c.start, c.end, f"{cid}: {c.citation}", fs, "citation", fs))
        # A quotation bound to a citation no other quotation in the sentence is bound to
        # takes that citation's quote findings, on its own item (decisions 2026-12-07,
        # "Word-run quotation bugs: full fix now"). Before, two quotations in one sentence
        # always shared every quote finding, so a Twombly quotation sat under Iqbal's row.
        binds = list(anchor.quote_citations) if len(anchor.quote_citations) == len(anchor.quotes) else []
        own = {c for c in binds if c is not None and binds.count(c) == 1}
        if len(anchor.quotes) == 1:
            used.update(id(f) for f in quotes)
            s, e = anchor.quotes[0]
            candidates.append((s, e, f"{cid}: quotation", quotes, "quotation", quotes))
        elif own:
            placed = [f for f in quotes if f.about_citation in own]
            used.update(id(f) for f in placed)
            shared = [f for f in quotes if id(f) not in used]
            for n, (s, e) in enumerate(anchor.quotes, 1):
                if binds[n - 1] in own:
                    fs = [f for f in placed if f.about_citation == binds[n - 1]]
                    candidates.append((s, e, f"{cid}: quotation {n}", fs, "quotation", fs))
                else:
                    candidates.append((s, e, f"{cid}: quotation {n}", [],
                                       "quotation" if not shared else "shared", shared))
        else:
            # Two or more quotations in one sentence: a quote finding names its citation, not
            # which quotation it is about, so the findings go on the sentence's comment. Each
            # quotation still takes their status (decisions 2026-12-06, "green must work with
            # API lookups"), so a verified quote never reads NOT CHECKED.
            for n, (s, e) in enumerate(anchor.quotes, 1):
                candidates.append((s, e, f"{cid}: quotation {n}", [], "quotation" if not quotes else "shared",
                                   quotes))
        rest = [f for f in found if id(f) not in used]
        if rest:
            used.update(id(f) for f in rest)
            s, e = anchor.sentence
            # A sentence can begin in an earlier paragraph when that paragraph has no full stop,
            # such as a heading. The comment and its colour start no earlier than the paragraph
            # that holds the sentence's first citation or quotation.
            marks = [c.start for c in anchor.citations] + [q for q, _ in anchor.quotes]
            if marks:
                s = max(s, _paragraph_start(text, min(marks)))
            candidates.append((s, e, f"{cid}: sentence", rest, "sentence", rest))

    statute_findings: dict[str, list[Finding]] = {}
    for f in verdict.findings:
        if f.claim_id is None and f.about_citation:
            statute_findings.setdefault(f.about_citation, []).append(f)
    seen_statutes: Counter[str] = Counter()
    for place in anchors.statutes:
        fs = statute_findings.get(place.citation, [])
        used.update(id(f) for f in fs)
        seen_statutes[place.citation] += 1
        candidates.append((place.start, place.end, f"{place.citation} (place {seen_statutes[place.citation]})",
                           fs, "statutory citation", fs))

    items: list[Item] = []
    entries: list[Entry] = []
    statuses: list[str] = []
    left_out = 0
    ordered = sorted(candidates, key=lambda c: (c[0], c[1], c[2]))
    for number, (start, end, label, fs, kind, ranked) in enumerate(ordered, 1):
        status = min((status_of(f) for f in ranked if ranks_for_status(f)), key=STATUS_ORDER.index,
                     default=NOT_CHECKED)
        statuses.append(status)
        full = sorted(fs, key=lambda f: STATUS_ORDER.index(status_of(f)))
        if status not in comment_on:
            left_out += 1
            entries.append(Entry(number, label, kind, text[start:end], place_of(doc_map, start, end),
                                 status, start, end, full, [], False))
            continue
        # A miss held back because its quotation verified under another citation here is not
        # written in the comment either: the quotation was confirmed, and the line read as a
        # miss (decisions 2026-12-06, finding 8). Terminal and JSON output keep it.
        shown = [f for f in fs if ranks_for_status(f)]
        lines = item_lines(shown)
        if kind == "shared":
            lines.append(T_QUOTE_ON_SENTENCE)
        elif not shown:
            lines.append(T_NOTHING_REACHED.format(kind=kind))
        entries.append(Entry(number, label, kind, text[start:end], place_of(doc_map, start, end),
                             status, start, end, full, list(lines), True))
        # The comment leads with the item's number, so it can be found in the report.
        lines = [T_ITEM_NO.format(n=number, line=lines[0]), *lines[1:]]
        items.append(Item(start=start, end=end, author=AUTHOR.format(status=status),
                          colour=COLOURS[status] if colour else None, lines=lines,
                          rank=STATUS_ORDER.index(status), label=label))

    doc_level = [f for f in verdict.findings if id(f) not in used and f.claim_id is None]
    # Findings and statutory citations with no position in the text: counted on the summary.
    unanchored = [f"a finding on claim {f.claim_id}" for f in verdict.findings
                  if id(f) not in used and f.claim_id is not None]
    unanchored += [f"statutory citation {c}" for c in anchors.statutes_unplaced]

    p = Plan(items=items, summary=None, statuses=statuses, left_out=left_out, unanchored=unanchored,
             entries=entries, doc_level=doc_level)

    reached = {f.check for f in verdict.findings if status_of(f) in (VERIFIED, FLAGGED, MISMATCH, FOR_REVIEW)}

    def summary_lines(not_anchored: list[tuple[str, str]], uncoloured: list[str]) -> list:
        """Counts, the legend, and only the limits that change what the reviewer does."""
        by_status = Counter(statuses)
        lines: list = [
            T_SUM_HEAD,
            T_SUM_ITEMS.format(n=len(statuses), by_status=", ".join(
                f"{by_status[s]} {s.lower()}" for s in STATUS_ORDER if by_status[s]) or "none checked"),
            list(LEGEND) if colour else T_SUM_NO_COLOUR,
        ]
        if CheckClass.CITATION_EXISTENCE not in reached:
            lines.append(T_SUM_NO_CITATIONS)
        if CheckClass.HOLDING_MISREPRESENTATION not in reached:
            lines.append(T_SUM_NO_HOLDINGS)
        if CheckClass.SUBSEQUENT_HISTORY not in reached:
            lines.append(T_SUM_NO_HISTORY)
        if CheckClass.ADVERSE_AUTHORITY_OMISSION not in reached:
            lines.append(T_SUM_NO_ADVERSE)
        if uncoloured:
            lines.append(T_SUM_UNCOLOURED.format(n=len(uncoloured)))
        if left_out:
            lines.append(T_SUM_LEFT_OUT.format(n=left_out))
        if not_anchored or unanchored:
            lines.append(T_SUM_NOT_PLACED.format(n=len(not_anchored) + len(unanchored)))
        # A check that did not run says so (the reporter-series NOT RUN row has no fixed line).
        for f in doc_level:
            if f.check is CheckClass.FABRICATED_REPORTER_SERIES and f.reached is False:
                line = own_words(f.summary).rstrip(".") + "."
                if line not in lines:
                    lines.append(line)
        # A finding about the whole document is written only when it asks for action; the
        # other checks that did not run are the fixed lines above.
        for f in doc_level:
            if status_of(f) not in (FLAGGED, MISMATCH, FOR_REVIEW):
                continue
            line = statement(f)
            if line not in lines:
                lines.append(line)
        lines += label_lines
        p.limits = [x for x in lines[3:] if isinstance(x, str)]
        lines.append(T_SUM_REPORT_FILE.format(report=report_name) if report_name else T_SUM_REPORT)
        return lines

    p.summary = Item(start=first_paragraph[0], end=first_paragraph[1], author=SUMMARY_AUTHOR, colour=None,
                     lines=summary_lines, rank=len(STATUS_ORDER), label="summary")
    return p
