"""Claim and citation extraction.

Deliberately deterministic. Extraction runs on every request, so it must be
cheap; and more importantly, using a language model to decide *what to verify*
would put a model in the path before the independent check begins. A regex that
misses a citation is a coverage gap a reviewer can see and Beacon can report. A
model that quietly declines to extract a claim is a silent pass.

Callers that already have structured claims — an agent that knows what it
asserted, or a pipeline with its own parser — should pass them in and skip this
entirely.
"""

from __future__ import annotations

import contextlib
import io
import re

from beacon.schema import Authority, CitationAnchor, Claim, ClaimAnchor
from beacon.textutil import MAX_QUOTE_CHARS, MIN_QUOTE_CHARS, quoted_spans

#: Reporter abbreviations, curated rather than pattern-guessed. Precision matters
#: more than recall here: a false citation match produces a confident finding
#: about something that is not a citation, which is worse than a miss a reviewer
#: can catch.
REPORTERS: tuple[str, ...] = (
    "U.S.",
    "S. Ct.",
    "L. Ed. 2d",
    "L. Ed.",
    "F.4th",
    "F.3d",
    "F.2d",
    "F. Supp. 3d",
    "F. Supp. 2d",
    "F. Supp.",
    "F. App'x",
    "Fed. Appx.",
    "B.R.",
    "A.3d",
    "A.2d",
    "N.E.3d",
    "N.E.2d",
    "N.W.2d",
    "P.3d",
    "P.2d",
    "S.E.2d",
    "S.W.3d",
    "S.W.2d",
    "So. 3d",
    "So. 2d",
    "Cal. Rptr. 3d",
    "Cal. App. 4th",
    "N.Y.S.3d",
    "N.Y.S.2d",
    # Official state reporters. **Added per jurisdiction, deliberately — not as a
    # bulk import.** `245 Ariz. 59` extracted nothing,
    # and Arizona practice frequently cites the official reporter with no P.3d
    # parallel (post-2016 especially, where paragraph pincites replaced page
    # cites). On an Arizona brief both the statute count and the CASE-LAW count
    # could read near-zero while the brief is authority-dense.
    #
    # ⚠️ Before any delivery, check this list against the recipient's
    # jurisdiction — see `tests/test_state_reporters.py`, which pins what is
    # covered and what is knowingly not. Longer forms precede their prefixes.
    "Ariz. App.",
    "Ariz.",
    # ⚠️ Official state reporters, measured 2026-08-21. A sweep of 29 reporter
    # forms found 19 SILENTLY DROPPED — a citation that does not extract produces
    # no finding at all, so the brief reads clean. Wisconsin surfaced first:
    # "State v. Denny, 2017 WI 17, ¶ 22, 373 Wis. 2d 390" extracted NOTHING.
    #
    # Found because a claim that a fix "covers LA, ND, ME, OK,
    # WI, NM", resting on one exercised jurisdiction, was not accepted. Five of six were
    # asserted, not tested, and the assertion was wrong.
    "Wash. 2d", "Wash. App.", "Wash.",
    "N.Y.3d", "N.Y.2d", "N.Y.",
    "Cal. 5th", "Cal. 4th", "Cal. 3d", "Cal. 2d", "Cal.5th", "Cal.3d", "Cal.2d",
    "Utah 2d",
    "Wis. 2d", "Wis.",
    "Ohio St. 3d", "Ohio St. 2d", "Ohio App. 3d", "Ohio St.", "Ohio App.",
    "Ill. App. 3d", "Ill. App. 2d", "Ill. 2d", "Ill. App.", "Ill.",
    "Mich. App.", "Mich.",
    "Pa. Super.", "Pa. Commw.", "Pa.",
    "N.J. Super.", "N.J.",
    "Md. App.", "Md.",
    "Va. App.", "Va.",
    "N.C. App.", "N.C.",
    "Tex. App.", "Tex.",
    "Kan. App. 2d", "Kan.",
    "Mo. App.", "Mo.",
    "N.M.", "Nev.", "Neb.", "Mont.", "Minn.", "Miss.", "Me.", "La.", "Ky.",
    "Iowa", "Ind.", "Idaho", "Haw.", "Ga.", "Fla.", "Del.", "Conn.", "Colo.",
    "Ark.", "Ala.", "Alaska", "Utah", "Vt.", "Wyo.", "W. Va.", "S.C.", "R.I.",
    "N.H.", "N.D.", "S.D.", "Okla.", "Ore.", "Tenn.", "Cal.",
    # ⚠️ "Or." is DELIBERATELY absent — it collides with the English word,
    # and precision matters more than recall on a detector whose misses are
    # visible and whose false hits are not. Oregon stays in NOT_COVERED.
    # ⚠️ Forms measured as unextractable across the labeled eval corpus, 2026-08-21.
    # The fixture builder's self-check failed 16 of 46 items — 35% — and every
    # failure was a state citation form this list did not carry. Those items would
    # have become ABSTAIN and read as corpus coverage while testing nothing.
    #
    # New York's Appellate Division is written WITHOUT internal spaces in practice
    # ("225 AD2d 1010"), and California's older series likewise ("135 Cal.App.2d
    # 495"), so both the spaced and unspaced forms are listed. Longer forms first.
    "A.D.3d", "A.D.2d", "AD3d", "AD2d",
    "Cal.App.4th", "Cal.App.3d", "Cal.App.2d", "Cal.App.",
    "Cal. App. 3d", "Cal. App. 2d",
    "So.3d", "So.2d",
    "US",  # "556 US 662" — periodless, common in tracker prose
    "Ga. App.",
    "T.C.",
)

# Sorted longest-first so a shorter reporter can never shadow a longer one that
# starts with it ("Wis." vs "Wis. 2d"). The tuple's own order was load-bearing and
# hand-maintained, which is a control that depends on nobody making a mistake.
_REPORTER_ALT = "|".join(
    re.escape(r) for r in sorted(REPORTERS, key=len, reverse=True)
)

#: volume  reporter  page   — e.g. "347 U.S. 483", "992 F.3d 1104"
CITATION_RE = re.compile(rf"\b(\d{{1,4}})\s+({_REPORTER_ALT})\s+(\d{{1,5}})\b")

#: Public-domain (neutral) citations. **A whole citation CLASS the extractor
#: could not see at all** — measured 2026-08-21, every one of ND, ME, OK, WI, NM,
#: UT, VT, MT, CO and AR returned nothing. These states have adopted neutral
#: citation as the OFFICIAL form, so a brief may carry no parallel regional cite
#: for the extractor to fall back on, and the citation is then invisible rather
#: than unresolved. Invisible is the dangerous direction: it produces no finding,
#: and the brief reads clean.
#:
#: Three shapes, because the states did not agree on one:
#:   "2007 ND 20"        year, state, number  (ND SD ME OK WI UT VT MT CO WY IL)
#:   "2013-NMSC-020"     New Mexico, hyphenated by court
#:   "2019-Ohio-1234"    Ohio, hyphenated
_NEUTRAL_STATES = r"ND|SD|ME|OK|WI|UT|VT|MT|CO|WY|IL|PR|Ark\.|Miss\."
#:
#: Illinois Rule 23 orders carry a one-letter suffix on the number
#: ("2011 IL App (1st) 101234-U"), and the corpus keys them with it. Without the
#: suffix branch the match stopped at the digits, and 238 suffixed cites keyed to
#: an unsuffixed sibling, 236 of them a DIFFERENT decision that then read VERIFIED.
#: The 238 were allowed. Illinois only: no other
#: state's keys were found suffixed. The branch comes first so a suffixed cite takes it.
NEUTRAL_CITE_RE = re.compile(
    r"\b(?:"
    r"(?:19|20)\d{2}\s+IL"
    r"(?:\s+(?:Ct\.\s?App\.?|CIV\s+APP|App\.?|CR))?"
    r"(?:\s*\([^)]{1,12}\))?"
    r"\s+\d{1,6}-[A-Z]"
    r"|(?:19|20)\d{2}\s+(?:" + _NEUTRAL_STATES + r")"
    r"(?:\s+(?:Ct\.\s?App\.?|CIV\s+APP|App\.?|CR))?"
    r"(?:\s*\([^)]{1,12}\))?"
    r"\s+\d{1,6}"
    r"|(?:19|20)\d{2}-NM(?:SC|CA)-\d{1,4}"
    r"|(?:19|20)\d{2}-Ohio-\d{1,6}"
    r")\b"
)

#: Short-form back-reference — "492 F.3d at 466". These name no volume-page
#: pair of their own; they point at a full citation given earlier in the same
#: document. Resolving one in isolation is impossible, and reporting it as
#: unresolvable would accuse a perfectly ordinary citation form.
SHORT_FORM_RE = re.compile(rf"\b(\d{{1,4}})\s+({_REPORTER_ALT})\s+at\s+(\d{{1,5}})\b")


#: Statutory, regulatory and court-rule citations. These are well-formed legal
#: authority that a case-law corpus categorically cannot contain — not a
#: malformed case cite. Distinguishing them matters because the alternative is
#: reporting "does not parse as a reporter citation", which is technically true
#: and tells a reader nothing about the fact that no check was performed.
LAW_CITATION_RE = re.compile(
    r"""(?x)
    \b(?:
        \d{1,2}\s+U\.?\s?S\.?\s?C\.?          # 42 U.S.C. § 1983
      | \d{1,2}\s+C\.?\s?F\.?\s?R\.?          # 29 C.F.R. § 1910.1200
      | Fed\.?\s?R\.?\s?(?:Civ|Crim|Evid|App|Bankr)\.?\s?P?\.?   # Fed. R. Civ. P. 26
      | \d{1,4}\s+Stat\.                          # 124 Stat. 1376
      | \d{1,3}\s+Fed\.\s?Reg\.                    # 85 Fed. Reg. 12,345
      | Pub\.\s?L\.                               # Pub. L. No. 111-148
    )
    """
)

#: A bare section symbol with a number — the residual case (state codes,
#: local rules) where the citation is plainly to a code rather than a reporter.
_SECTION_RE = re.compile(r"§+\s*\d")

#: "88 FR 1234": volume, FR, page. Not a case reporter, so it never names one.
_FR_SHORT_RE = re.compile(r"\b\d{1,3}\s+FR\s+\d")


def law_citation_kind(raw: str) -> str | None:
    """Name the authority class if `raw` is a code/rule citation, else None.

    Beacon's ground truth is CourtListener — **case law only**. A statutory or
    regulatory citation is therefore not merely unfound, it is *uncheckable*,
    and saying so is the difference between an honest gap and a silent one.
    Measured 2026-08-06: the citation index holds zero `U.S.C.` and zero
    `C.F.R.` entries.
    """
    # eyecite's short Federal Register form ("88 FR 1234"), which the pattern pass
    # does not take; before this it fell through to the generic "a code or rule".
    if _FR_SHORT_RE.search(raw):
        return "Federal Register notice (Fed. Reg.)"
    if not LAW_CITATION_RE.search(raw):
        return None if not _SECTION_RE.search(raw) else "code or rule"
    # Periods dropped: "29 CFR" and "42 USC" were named "court rule" because the
    # tokens below were matched with their periods.
    text = raw.upper().replace(" ", "").replace(".", "")
    # Before U.S.C.: the annotated codes contain it. Neither is read by the
    # existence check (statutes.parse), so neither may be named as U.S.C.
    if "USCA" in text or "USCS" in text:
        return "annotated federal statute (U.S.C.A. or U.S.C.S.)"
    if "FEDREG" in text:
        return "Federal Register notice (Fed. Reg.)"
    if "PUBL" in text:
        return "public law (Pub. L.)"
    if "USC" in text:
        return "federal statute (U.S.C.)"
    if "CFR" in text:
        return "federal regulation (C.F.R.)"
    if "STAT" in text:
        return "session law (Stat.)"
    return "court rule"


#: Westlaw citations — "2023 WL 2760322". Unpublished decisions have no reporter
#: volume, so `CITATION_RE` cannot see them: WL is a database identifier, not a
#: reporter. Measured 2026-08-10 on a real filing (Gamez v. County of Fresno, ECF
#: 12): **all three of the court's enumerated non-existent cases were cited this
#: way, and all three were invisible** — not flagged, not abstained, never
#: extracted. Unpublished district decisions are where fabrication is easiest,
#: because there is no volume to check against, so this is the format that most
#: needs seeing.
WL_CITATION_RE = re.compile(r"\b(\d{4})\s+WL\s+(\d{4,10})\b")


def is_wl_citation(raw: str) -> bool:
    return bool(WL_CITATION_RE.search(raw))


def normalize_citation(raw: str) -> tuple[str | None, bool]:
    """Reduce a citation as written to the form a citation index stores.

    Briefs cite with pincites, courts and years — "853 F. Supp. 2d 86, 97
    (D.D.C. 2012)". A citation index stores "853 F. Supp. 2d 86". Querying the
    index with the full string matches nothing, and a verifier that treats
    "no match" as "fabricated" will condemn every properly-formed citation in
    the brief.

    Returns (base citation, is_short_form). A short form returns (None, True).
    """
    if SHORT_FORM_RE.search(raw):
        return None, True
    # WL first: a Westlaw cite carries its full identifier every time it appears,
    # so it has no volume-page short form to disambiguate. `canonical_key` already
    # keys these correctly through eyecite ("2023 wl 2760322") and the corpus
    # already indexes 1,269,830 of them — extraction was the only missing step.
    wl = WL_CITATION_RE.search(raw)
    if wl is not None:
        return f"{wl.group(1)} WL {wl.group(2)}", False
    # Neutral cites next. The corpus resolves "2007 ND 20" directly, but this
    # returned None for it, so the gate reported "does not parse as a reporter
    # citation, so no existence check applies" — the statutory disclaimer, applied
    # to a class that is both checkable and already indexed. Extraction was fixed
    # first and the citations still ABSTAINED; this was the second link, and the
    # 0/5 that found it was the test required before the claim stood.
    #
    # A neutral cite has no pincite to strip: paragraph pincites ("¶ 12") sit
    # outside the matched span, so the match IS the base citation.
    neutral = NEUTRAL_CITE_RE.search(raw)
    if neutral is not None:
        return " ".join(neutral.group(0).split()), False
    match = CITATION_RE.search(raw)
    if match is None:
        return None, False
    return f"{match.group(1)} {match.group(2)} {match.group(3)}", False


#: "Brown v. Board of Education" immediately preceding a citation
CASE_NAME_RE = re.compile(
    r"([A-Z][\w.'’&-]*(?:\s+[A-Z][\w.'’&-]*|\s+(?:of|the|and|for|de|van|von)\b)*)"
    r"\s+v\.?\s+"
    r"([A-Z][\w.'’&-]*(?:\s+[A-Z][\w.'’&-]*|\s+(?:of|the|and|for|de|van|von)\b)*)"
)

#: Only citation apparatus stands between a case name and its reporter cite:
#: a docket number and/or court-and-date parentheticals, commas and spaces.
#:
#: Public-domain (neutral) citation formats put both there — Louisiana writes
#: "Doe v. Southwest Louisiana Hosp. Ass'n, 02-180 (La. App. 3 Cir. 7/10/02),
#: 833 So.2d 1136" — which pushed the name 36 characters from the citation and
#: past the 25-character adjacency window. The name then never attached,
#: `name_mismatch` had nothing to compare, and the CASE_NAME check was silently
#: dead for every neutral-cite jurisdiction (LA, ND, ME, OK, WI, NM, and others).
#: Widening the window would attribute distant names; this permits the gap only
#: when everything in it is apparatus.
_ONLY_APPARATUS_RE = re.compile(
    r"^[\s,]*(?:\d{2,4}-\d+[A-Za-z]*[\s,]*)*(?:\([^)]*\)[\s,]*)*$"
)

#: Year in parentheses following a citation, e.g. "(2015)" or "(9th Cir. 2015)"
YEAR_RE = re.compile(r"\((?:[^)]*?\s)?(\d{4})\)")

_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(])")

#: Abbreviations whose trailing period is not a sentence boundary.
#:
#: Legal prose is unusually dense with these, and getting it wrong is not
#: cosmetic. A naive splitter breaks "Brown v. Board of Education, 347 U.S. 483"
#: after "v.", orphaning the citation into a fragment short enough to fall below
#: the length floor — at which point the citation is silently never checked.
#: A verifier that quietly declines to examine a citation is worse than one that
#: examines it and errs, because nothing surfaces for a human to catch.
_ABBREVIATIONS: frozenset[str] = frozenset(
    {
        # case names and citation apparatus
        "v", "vs", "no", "nos", "id", "ibid", "cf", "supra", "infra", "seq",
        "et", "al", "ex", "rel", "ante", "post",
        # reporters and courts
        "u.s", "s", "f", "l", "ed", "ct", "supp", "app", "cir", "dist", "div",
        "misc", "wash", "cal", "tex", "fla", "mass", "conn", "ill", "pa", "va",
        "ga", "ariz", "colo", "minn", "mich", "mo", "neb", "nev", "okla", "ore",
        "tenn", "wis", "n.d", "s.d", "e.d", "w.d", "n.y", "d.c",
        # States whose absence killed neutral-cite jurisdictions: "Doe v. SW
        # Louisiana Hosp. Ass'n, 02-180 (La. App. 3 Cir. 7/10/02), 833 So.2d
        # 1136" split at "(La." and the case name never reached its citation.
        # Only genuine ABBREVIATIONS go here — Ohio, Iowa, Utah, Idaho and Alaska
        # are written out, so their period is always a real sentence end.
        "la", "ala", "ark", "del", "ind", "kan", "ky", "md", "miss", "haw",
        "wyo", "n.h", "n.j", "n.m", "n.c", "r.i", "s.c", "w.va", "vt",
        # parties
        "inc", "co", "corp", "ltd", "llc", "lp", "llp", "bros", "assn", "ass'n",
        "natl", "nat'l", "intl", "int'l", "mfg", "univ", "dep't", "dept",
        # corporate party words. Their absence was not cosmetic: "Smith v. State
        # Farm Auto. Ins. Co., 56 F. App'x 133" split at BOTH "Auto." and "Ins.",
        # leaving the claim as "Co., 56 F. App'x 133." — the case name severed
        # from its citation. `name_mismatch` then cannot fire, because there is no
        # cited name left to compare, and the CASE_NAME check is silently disarmed
        # for exactly the corporate-party citations most likely to be miscited.
        # Found 2026-08-21 when the CASE_NAME stratum scored 3/6 and two of the
        # three misses turned out to be this.
        "ins", "assur", "cas", "mut", "indem", "sur", "reins", "auto", "mtg",
        "mortg", "bldg", "constr", "elec", "eng", "engr", "equip", "fin", "grp",
        "hldgs", "indus", "invs", "lab", "labs", "mgmt", "mkt", "mktg", "med",
        "hosp", "pharm", "prods", "prop", "props", "svcs", "servs", "serv",
        "sys", "tech", "telecom", "transp", "commc'ns", "comms", "dev",
        "distrib", "enters", "exch", "mun", "ry", "rys", "sav", "sch", "soc",
        "util", "utils", "assocs", "assoc", "mach", "mfrs", "res",
        "gen", "elec", "cap", "am", "nat", "sec", "cent", "n", "s", "e", "w",
        "expl", "min", "petro", "chem", "steel", "motors", "airlines", "ry's",
        # people and honorifics
        "mr", "mrs", "ms", "dr", "hon", "j", "jj", "c.j", "esq", "jr", "sr",
        # statutory apparatus
        "stat", "ann", "rev", "reg", "regs", "art", "sec", "ch", "para", "pp",
        "fed", "r", "civ", "crim", "evid", "proc",
        # latin and editorial
        "e.g", "i.e", "viz", "etc", "vol", "eds", "n",
        # months
        "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sept", "sep", "oct",
        "nov", "dec",
    }
)

#: Abbreviations briefs in this corpus print that the abbreviation table lacks, added
#: BY NEED, each with its source. Kept
#: OUT of `case_name_abbreviations.py`, which holds only entries sourced to The Indigo Book.
_BY_NEED_ABBREV: frozenset[str] = frozenset(
    {
        # the Indigo Book (CC0) table form
        "hum", "all", "jud", "fam", "legis", "loc", "phila",
        # printed usage only: the Indigo Book gives
        # `Dig.` and `Reg.`, and has no entry for Program or Operations
        "digit", "regul", "prog", "ops",
    }
)

#: Forms the sentence splitter treats as "not a sentence end" and NOTHING ELSE: no
#: meanings, not name-shaped, not expanded. Each was a key of the table before it was
#: narrowed to The Indigo Book (2026-10-13), where it is absent or has another meaning.
#: Kept here so the narrowing moves name matching only, not sentence splitting.
#: Deliberately NOT in `_BY_NEED_ABBREV`,
#: which also makes a token name-shaped.
_SPLITTER_ONLY_FORMS: frozenset[str] = frozenset(
    {
        "assur", "conserv", "cont", "ct", "enf", "env", "envtl", "gov", "hlth", "mem", "mgr",
        "mgrs", "pres", "prof", "ref", "reg", "rep", "soc", "std", "supt", "trans", "unif",
    }
)

#: The state forms among `_ABBREVIATIONS`. The splitter already knew `Cal.` and
#: `Tenn.`; the party repair did not, so `Cal. Rest. Ass’n` came back as `Rest. Ass’n`.
_STATE_FORMS: frozenset[str] = frozenset(
    {
        "wash", "cal", "tex", "fla", "mass", "conn", "ill", "pa", "va", "ga", "ariz",
        "colo", "minn", "mich", "mo", "neb", "nev", "okla", "ore", "tenn", "wis",
        "la", "ala", "ark", "del", "ind", "kan", "ky", "md", "miss", "haw", "wyo", "vt",
    }
)
assert _STATE_FORMS <= _ABBREVIATIONS

#: The token immediately preceding a candidate boundary.
_TRAILING_TOKEN_RE = re.compile(r"([A-Za-z][A-Za-z.'’]*)\.\s*$")

#: Dotted acronyms — "U.S.C", "C.F.R", "N.D", "e.g". Enumerating every one of
#: these is a losing game, so they are recognized structurally instead.
_DOTTED_ACRONYM_RE = re.compile(r"^(?:[a-z]\.)+[a-z]?$")


def _is_sentence_boundary(text: str, position: int) -> bool:
    """Decide whether the period ending at `position` really ends a sentence."""
    preceding = text[:position]
    match = _TRAILING_TOKEN_RE.search(preceding)
    if match is None:
        return True

    original = match.group(1)
    raw = original.lower()
    token = raw.rstrip(".")
    if token in _ABBREVIATIONS:
        return False
    # 🔴 A CAPITALIZED case-name abbreviation is never a sentence end. Measured
    # 2026-09-02: 30 of 277 name false flags were this splitter cutting
    # `Burge v. Fid. Bond & Mortg. Co.` at `Fid.` and `Thompson v. Metro.
    # Multi-List` at `Metro.` — neither was in the fixed list above, and the
    # severed name was then inherited by the next fragment as `Burge v. Fid`.
    # The abbreviation table (`case_name_abbreviations.py`), `_SPLITTER_ONLY_FORMS` and a no-vowel stem
    # (`Cntr.`, `Mgmt.`) decide it; CAPITALIZED only, so `…came to rest.` and
    # `…was found.` still end their sentences.
    if original[0].isupper():
        from beacon.case_name_abbreviations import abbreviation_known, abbreviation_stem

        stem = abbreviation_stem(original)
        if (
            abbreviation_known(stem)
            or stem in _SPLITTER_ONLY_FORMS
            or (stem.endswith("s") and stem[:-1] in _SPLITTER_ONLY_FORMS)
            or (2 <= len(stem) <= 6 and not any(v in stem for v in "aeiou"))
        ):
            return False
    # "U.S.C.", "C.F.R.", "N.D." — dotted acronyms are never sentence ends.
    if _DOTTED_ACRONYM_RE.match(raw if raw.endswith(".") else raw + "."):
        return False
    # A lone initial — "J. Smith", "W. E. B." — is never a boundary.
    return len(token) != 1


def split_sentence_spans(text: str) -> list[tuple[int, int]]:
    """The (start, end) of each sentence in `text`, in order.

    The boundaries are found here and nowhere else; `split_sentences` reads its
    sentences from these spans. Each piece between two boundaries is trimmed as
    `str.strip()` trims it, so `text[a:b] == text[start:boundary].strip()`, and a
    piece that is empty after the trim gives no span.
    """
    boundaries = [
        match.start()
        for match in _SENTENCE_BOUNDARY_RE.finditer(text)
        if _is_sentence_boundary(text, match.start())
    ]
    spans: list[tuple[int, int]] = []
    start = 0
    for end in [*boundaries, len(text)]:
        piece = text[start:end]
        a = start + len(piece) - len(piece.lstrip())
        b = start + len(piece.rstrip())
        if a < b:
            spans.append((a, b))
        start = end
    return spans


def split_sentences(text: str) -> list[str]:
    """Split into sentences without severing case names at 'v.'."""
    return [text[a:b] for a, b in split_sentence_spans(text)]

_QUOTE_RE = re.compile(r"[\"“]([^\"”]{20,600})[\"”]")


#: The same authority classes as `LAW_CITATION_RE`, but carrying the section so
#: the citation can be reported as written. `LAW_CITATION_RE` only ever
#: *classified* a string already in hand; nothing scanned for these, so
#: statutory and rule authority was invisible to the pipeline end to end.
#:
#: Measured on the preserved *Gamez* brief: it cites `42 U.S.C. § 1983` three
#: times and `Fed. R. Civ. P. 8(a)(2)`, and the review reported "8 distinct
#: citations" without them. Not wrong about the 8 — silent about the class. A
#: practitioner could not learn from the report that statutory authority had been
#: skipped rather than cleared.
LAW_CITATION_FULL_RE = re.compile(
    r"""(?x)
    \b(?:
        \d{1,2}\s+U\.?\s?S\.?\s?C\.?\s*(?:§+|Sec(?:tion)?\.?)?\s*\d+[\w()\-.–—]*
      | \d{1,2}\s+C\.?\s?F\.?\s?R\.?\s*(?:§+|Sec(?:tion)?\.?)?\s*\d+[\w()\-.–—]*
      | Fed\.?\s?R\.?\s?(?:Civ|Crim|Evid|App|Bankr)\.?\s?P?\.?\s*\d+[\w()\-.–—]*
      | \d{1,4}\s+Stat\.\s*\d+
    )
    """
)
#: 🔑 An en or em dash inside a
#: section number is a hyphen. `300aa—12(g)` was cut at the dash and checked as
#: `300aa`. The class above admits both dashes; the citation reports them as "-".
_LAW_DASHES = str.maketrans({"–": "-", "—": "-"})
#: R3: a pleading-paper line number read as part of a citation. (a) The title is
#: preceded by another bare 1-2 digit number ("42 18 U.S.C. § 1983"); (b) a
#: section written with no § is followed by "§" ("11 U.S.C. 4 § 523"). Either
#: way the title or section may be the line number, so the citation is
#: AMBIGUOUS and must not be checked. The whitespace run is uncapped: padded
#: pleading paper puts ~80 spaces between the number and the "§".
_LINE_BEFORE = re.compile(r"\s\d{1,2}\s$")
_LAW_HAS_SYM = re.compile(r"(?:U\.?\s?S\.?\s?C\.?|C\.?\s?F\.?\s?R\.?)\s*(?:§|Sec)")
_LAW_CODE = re.compile(r"^\d{1,2}\s+(?:U|C)")
LINE_NUMBER_BEFORE = "possible pleading-paper line number before the title"
LINE_NUMBER_AS_SECTION = "possible pleading-paper line number read as the section"


#: 🔑 SILENT TYPES. `LAW_CITATION_FULL_RE`
#: reads U.S.C., C.F.R., Fed. R. and Stat. only, so a Fed. Reg., Pub. L., U.S.C.A.,
#: U.S.C.S. or state-code citation produced NO finding at all: a reader could not
#: tell it from one that passed. eyecite recognizes these as `FullLawCitation`; each
#: one the pattern above did not already take is added, and the gate reports it NOT
#: CHECKED. No checking is added: `statutes.parse` reads none of these forms.
#: ⚠️ A minimum, not a census: eyecite misses some forms (`735 ILCS 5/2-619`,
#: `Mass. Gen. Laws ch. 93A`), and those still produce no finding. Declared in
#: `beacon.coverage`.
_PUB_L_TAIL = re.compile(r",\s*\d+$")


def _eyecite_law_citations(text: str) -> list[tuple[int, str]]:
    """(start, citation as written) for every eyecite `FullLawCitation`."""
    from beacon.deterministic_eyecite import get_citations

    out = []
    if not text.strip():
        return out  # eyecite raises on empty text; the pattern pass already returned nothing
    for cite in get_citations(text):
        if type(cite).__name__ != "FullLawCitation":
            continue
        start, _ = cite.span()
        written = " ".join(cite.matched_text().split()).translate(_LAW_DASHES)
        # eyecite takes the next volume into a public law ("Pub. L. No. 111-148,
        # 124" before "124 Stat. 119"); the Stat. cite is the pattern's to report.
        if written.startswith("Pub"):
            written = _PUB_L_TAIL.sub("", written)
        out.append((start, written.rstrip(".,;")))
    return out


def _law_citation_text(match: re.Match[str]) -> str:
    """A statutory citation as `extract_law_citations` reports it."""
    citation = " ".join(match.group(0).split()).translate(_LAW_DASHES)
    # A trailing sentence period is punctuation, not part of the citation —
    # but "Fed. R. Civ. P." ends in one legitimately, so only trim when the
    # citation ends in a digit-or-paren followed by a period.
    return re.sub(r"(?<=[\d)])\.$", "", citation)


def law_citation_places(text: str) -> tuple[list[CitationAnchor], list[str]]:
    """Every place a statutory citation is written, and the citations found with no end.

    `extract_law_citations_guarded` reports each citation once, at its first place. Word
    write-back marks every place, so this lists each match of the same pattern, with the
    citation text the same function gives. A citation eyecite alone found has a start but
    no end here: it is returned in the second list, by its text, and is not placed.
    """
    places: list[CitationAnchor] = []
    taken: list[tuple[int, int]] = []
    for match in LAW_CITATION_FULL_RE.finditer(text):
        citation = _law_citation_text(match)
        # The trimmed period is not part of the place either.
        end = match.start() + len(match.group(0).rstrip())
        if text[match.start():end].endswith(".") and not citation.endswith("."):
            end -= 1
        places.append(CitationAnchor(citation=citation, start=match.start(), end=end))
        taken.append(match.span())
    unplaced = [
        citation for start, citation in _eyecite_law_citations(text)
        if not any(a <= start < b for a, b in taken)
    ]
    return places, list(dict.fromkeys(unplaced))


def extract_law_citations_guarded(text: str) -> list[tuple[Authority, str | None]]:
    """`extract_law_citations`, each paired with the R3 line-number reason or None.

    The reason needs the surrounding text, which an `Authority` does not carry,
    so it travels beside it rather than being re-derived by the caller.
    """
    found: list[tuple[int, Authority, str | None]] = []
    seen: set[str] = set()
    taken: list[tuple[int, int]] = []
    for match in LAW_CITATION_FULL_RE.finditer(text):
        citation = _law_citation_text(match)
        reason = None
        if _LAW_CODE.match(citation):
            pre = text[: match.start()]
            if pre != pre.rstrip() and _LINE_BEFORE.search(" " + pre.rstrip()[-3:] + " "):
                reason = LINE_NUMBER_BEFORE
            elif not _LAW_HAS_SYM.search(citation) and re.match(r"\s*§", text[match.end():]):
                reason = LINE_NUMBER_AS_SECTION
        taken.append(match.span())
        key = citation.lower().replace(".", "").replace(" ", "")
        if key in seen:
            continue
        seen.add(key)
        found.append((match.start(), Authority(citation=citation), reason))
    for start, citation in _eyecite_law_citations(text):
        if any(a <= start < b for a, b in taken):
            continue
        key = citation.lower().replace(".", "").replace(" ", "")
        if key in seen:
            continue
        seen.add(key)
        found.append((start, Authority(citation=citation), None))
    found.sort(key=lambda f: f[0])
    return [(authority, reason) for _, authority, reason in found]


def extract_law_citations(text: str) -> list[Authority]:
    """Statutory, regulatory and rule citations, in document order.

    Kept separate from `extract_citations` **because the counts must not merge**.
    "8 citations" and "8 case-law citations plus 2 uncheckable statutory ones" are
    different statements, and collapsing them is how the class went unreported in
    the first place.
    """
    return [authority for authority, _ in extract_law_citations_guarded(text)]


#: A metadata token eyecite left ending in a bare apostrophe: `Ass'n` -> `Ass'`,
#: `Int'l` -> `Int'`, `Dep't` -> `Dep'`, `Friedman's` -> `Friedman'`.
_DANGLING_APOSTROPHE = re.compile(r"^(\w+)['’]$")
#: The connectives eyecite drops from a party name, leaving a double space
#: where the word was: `Mayor  Baltimore` for `Mayor of Baltimore`.
_DROPPED_CONNECTIVES = frozenset(
    {"of", "the", "and", "for", "de", "del", "la", "le", "du", "van", "von", "&"}
)


#: A proper name that starts lowercase — `uBID`, `eBay`, `iRobot`, `eToys`.
#: One to three lowercase letters then a capital: ordinary prose words never
#: match (`in`, `see`, `and` carry no capital), so the signature cannot absorb
#: a leading prose word the way the raw span did.
_CAMEL_CASE_NAME = re.compile(r"^[a-z]{1,3}[A-Z][\w.'’&-]*,?$")
#: A capitalized token that is prose introducing a citation, not a party.
_LEADING_PROSE = frozenset(
    {"In", "See", "But", "And", "Cf.", "Compare", "Accord", "Contra", "Citing",
     "Quoting", "Also", "E.g.,", "Id.", "Under", "Unlike", "Like", "Following"}
)
_NAME_TOKEN = re.compile(r"^[A-Z][\w.&'’-]*,?$")


#: A token eyecite may have stopped a party at: `Hosp.` `Env’t` `Ltd.` `Inc.,` `Serv.,`.
_ABBREV_START = re.compile(r"^[A-Z][A-Za-z]*(\.|['’][a-z]{1,2}\.?),?$")
#: A leading citation signal that is not a party: `See`, `See, e.g.,`, `Cf.`, `accord`.
_SIGNAL_WORD = re.compile(r"^(see|cf|e\.?g|accord|but|compare|contra|citing|quoting|also|in|id)[.,;:]*$", re.I)


#: Page furniture that sits right before a name in a table of authorities.
_FURNITURE = frozenset({"TABLE", "AUTHORITIES", "Cases", "CASES", "Cases:", "Statutes", "STATUTES",
                        "Rules", "RULES", "Regulations", "Other", "OTHER", "Page", "DktEntry:", "Authorities"})
_INITIALISM = re.compile(r"^(?:[A-Z]\.){2,},?$")  # M.P.M.  U.S.  N.L.R.B.


def _looks_abbreviated(bare: str) -> bool:
    """A period-token the abbreviation table does not know that is still an abbreviation
    by shape: no vowel in the stem (`Cntr.`, `Mgmt.`, `Servs.`, `Hwy.`) or an
    initialism (`M.P.M.`). `Casey.` has vowels and is a word — the end of the
    previous sentence, not a party."""
    if _INITIALISM.match(bare):
        return True
    stem = bare.rstrip(".").lower()
    return 2 <= len(stem) <= 6 and not any(v in stem for v in "aeiou")


def _name_shaped(tok: str, widened: bool = True) -> bool:
    """Could this token be part of a party name? Capitalized word, abbreviation,
    camel-case name, connective, or ampersand. A period-token is name-shaped only
    when the abbreviation table says it is an abbreviation — `Hosp.` yes, `Casey.` no —
    which is what keeps the previous sentence's last word out of the party."""
    from beacon.case_name_abbreviations import abbreviation_stem, is_abbreviation

    if not tok or any(ch.isdigit() for ch in tok):
        return False
    if tok in ("&",) or tok.lower() in _DROPPED_CONNECTIVES:
        return True
    if tok.endswith((";", ":", ")", "(", "]", "[", '"')):
        return False
    if _CAMEL_CASE_NAME.match(tok):
        return True
    if not tok[0].isupper():
        return False
    if tok in _FURNITURE:
        return False
    bare = tok.rstrip(",")
    if bare.endswith("."):
        return (
            is_abbreviation(bare)
            or len(bare.rstrip(".")) <= 2
            or _looks_abbreviated(bare)
            or (widened and abbreviation_stem(bare) in _BY_NEED_ABBREV)
            or (widened and abbreviation_stem(bare) in _STATE_FORMS)
        )
    return bool(_NAME_TOKEN.match(tok))


#: Lowercase words eyecite stops at inside a party: `ACLU of Nevada`, `Comm. on
#: Ways`, `Right to Read`. NOT `and` — no name in the corpus needed it.
_REPAIR_CONNECTIVES = frozenset({"of", "for", "de", "on", "to"})
#: Every connective the walk may pass, and that a name may not begin with.
_WALK_CONNECTIVES = _REPAIR_CONNECTIVES | {"the", "in", "and"}
_COURT_WORDS = frozenset({"Court", "Circuit", "Cir.", "Appeals", "District", "Supreme"})
_CORPORATE_SUFFIX = re.compile(r"^(?:Inc|Ltd|L\.P|LLC|Co)\.?,?$")
_SHORT_NUMBER = re.compile(r"^\d{1,3}$")
#: A token that ends a sentence: a word or a closing bracket, then `.` `!` `?`.
#: A dot leader (`......`) carries no letter and is not one.
_SENTENCE_END = re.compile(r"[A-Za-z0-9)\]][.!?][\"”’)\]]*$")
_MAX_WALK = 10


def _is_period_abbrev(tok: str) -> bool:
    return tok.rstrip(",").endswith(".") and _name_shaped(tok)


def _name_word(tok: str | None) -> bool:
    """Name-shaped and not itself a connective."""
    return bool(tok) and _name_shaped(tok) and tok.lower() not in _WALK_CONNECTIVES


def _widened_trigger(toks: list[str]) -> bool:
    """Is the token before eyecite's span a place eyecite stops INSIDE a name —
    a period abbreviation, `&`, a connective, or a short number, with a name word
    before it? `Consumer Fin. Prot. | Bureau`, `Rsch. & | Manufacturers`,
    `ACLU of | Nevada`, `Columbia Univ. in | City`, `Zone 1 | Pension Fund`."""
    if not toks:
        return False
    p1 = toks[-1]
    p2 = toks[-2] if len(toks) > 1 else None
    if p1 == "the" and p2 in _REPAIR_CONNECTIVES:  # `People for the | Ethical`
        p1, p2 = p2, toks[-3] if len(toks) > 2 else None
    if p1 == "in":
        return bool(p2) and _is_period_abbrev(p2)
    if p1 == "&" or p1 in _REPAIR_CONNECTIVES or _SHORT_NUMBER.match(p1) or _is_period_abbrev(p1):
        return _name_word(p2)
    return False


def _walk_back_party(toks: list[str], first: str, window_is_text_start: bool) -> list[str]:
    """Read name words back from the end of `toks` (the text before eyecite's
    span). Connectives, `&` and short numbers pass only between name words;
    signals, court words, `ex rel.`, furniture and an earlier party ending in a
    comma stop it. A prose word that opens the sentence before a connective
    (`Pursuant to`, `Except for`) is dropped."""
    run: list[str] = []
    i = len(toks) - 1
    while i >= 0 and len(run) < _MAX_WALK:
        w = toks[i]
        left = toks[i - 1] if i > 0 else None
        right = run[-1] if run else first
        if w == "in":
            ok = bool(left) and _is_period_abbrev(left)
        elif w in ("on", "to"):
            ok = _name_word(left)
        elif _SHORT_NUMBER.match(w):
            # `Loc. 7 Zone`, never `Anderson 407 U.S.`: a number before a reporter is its volume
            ok = (_name_word(left) and _name_shaped(right) and not _INITIALISM.match(right)
                  and len(right.rstrip(".,")) > 2)
        elif _SIGNAL_WORD.match(w) or w in _LEADING_PROSE or w in _COURT_WORDS or w in ("rel.", "ex"):
            ok = False
        elif w.endswith(",") and not _CORPORATE_SUFFIX.match(right):
            ok = False
        else:
            ok = _name_shaped(w)
        if not ok:
            break
        run.append(w)
        i -= 1
    run.reverse()
    at_sentence_start = (i < 0 and window_is_text_start) or (i >= 0 and bool(_SENTENCE_END.search(toks[i])))
    if (
        at_sentence_start
        and len(run) > 1
        and run[1].lower() in _WALK_CONNECTIVES
        and not run[0].endswith(".")
        and not run[0].isupper()
    ):
        run.pop(0)
    while run and (
        _SIGNAL_WORD.match(run[0])
        or run[0] in _LEADING_PROSE
        # `LA All. for Hum. Rts.`: an all-caps word is a name, not the Spanish `la`
        or (run[0].lower() in _DROPPED_CONNECTIVES | _WALK_CONNECTIVES and not run[0].isupper())
        or _SHORT_NUMBER.match(run[0])
    ):
        run.pop(0)
    return run


def _base_walk_back(before: str) -> list[str]:
    """The plaintiff walk-back exactly as base ran it, with base's knowledge
    (`_name_shaped(widened=False)`). Kept only as the floor the widened walk may
    not cut below."""
    run: list[str] = []
    for w in reversed(before.split()):
        if _name_shaped(w, widened=False) and len(run) < _MAX_WALK:
            run.append(w)
        else:
            break
    run.reverse()
    while run and (_SIGNAL_WORD.match(run[0]) or run[0] in _LEADING_PROSE or run[0].lower() in _DROPPED_CONNECTIVES):
        run.pop(0)
    return run


def _extend_truncated_parties(
    text: str, span_start: int, cite_start: int, plaintiff: str, defendant: str
) -> tuple[str, str]:
    """Undo eyecite's capitalized-abbreviation stop on both sides of the `v.`.

      * PLAINTIFF: when eyecite's plaintiff BEGINS with an abbreviation-shaped
        token (`Hosp.`, `Env’t`, `Ltd.`, `Serv.,`), the words before its span are
        read back while they are name-shaped, then leading signal words are
        dropped. `West Virginia University Hosp.` comes back; `held otherwise.`
        stops the walk at `otherwise.`; `Casey.` stops it because `casey` is not
        in the abbreviation table.
      * DEFENDANT: eyecite's defendant is compared with the raw text between the
        `v.` and the citation. When the raw defendant starts with eyecite's and
        continues only through name-shaped tokens with no digits, the raw form
        is taken: `Fid` -> `Fid. Bond & Mortg. Co.`.

    Fires ONLY on those signatures; every other party passes through unchanged.
    """
    # -- plaintiff, backward
    if plaintiff:
        first = plaintiff.split()[0]
        before = text[max(0, span_start - 200) : span_start]
        if before.endswith((" ", "\n")):
            # eyecite's span can open on a connective it then drops from the
            # party (`the Ethical Treatment`, `of Memphis City Schs.`): those
            # words belong to the text before the party, not to nothing.
            toks = before.split()
            for w in text[span_start:].split():
                if w == first or w.lower() not in _WALK_CONNECTIVES:
                    break
                toks.append(w)
            run: list[str] = []
            if _ABBREV_START.match(first) or _widened_trigger(toks):
                run = _walk_back_party(toks, first, window_is_text_start=span_start <= 200)
            # 🔴 THE WIDENED WALK NEVER CUTS WHAT BASE'S WALK KEPT. The
            # widened walk stops at a comma-ended token and at some `of`/`for`, and
            # the measurement of 2026-10-03 found what that cost: 57 names base had
            # kept whole came back shorter (`Sears, Roebuck & Co.` -> `Roebuck & Co.`,
            # `Airlines for Am.` -> `Am.`). Wherever base's walk fires, the widened
            # walk's run must END with base's run, or base's run is kept.
            if _ABBREV_START.match(first):
                kept = _base_walk_back(before)
                n_added = len(toks) - len(before.split())
                core = run[: len(run) - n_added] if n_added and run[len(run) - n_added :] == toks[len(toks) - n_added :] else run
                if kept and core[len(core) - len(kept) :] != kept:
                    run = kept
            if run:
                plaintiff = " ".join(run) + " " + plaintiff
    # -- defendant, forward
    if defendant and cite_start > span_start:
        raw = text[span_start:cite_start]
        m = re.search(r"\s+vs?\.?\s+", raw)
        if m:
            raw_def = " ".join(raw[m.end():].split()).rstrip(" ,")
            d_norm = " ".join(defendant.split())
            if raw_def != d_norm and raw_def.startswith(d_norm) and not any(ch.isdigit() for ch in raw_def):
                tail = raw_def[len(d_norm):].lstrip(".").split()
                if tail and all(_name_shaped(t) for t in tail):
                    defendant = raw_def
    # -- a leading citation signal is never a party: eyecite carries `Compare`
    #    and `See, e.g.,` into the plaintiff when the sentence opens with them.
    #    `In re …` captions keep their `In`.
    words = plaintiff.split()
    while len(words) > 1 and _SIGNAL_WORD.match(words[0]) and not (words[0].lower() == "in" and words[1].lower() == "re"):
        words.pop(0)
    plaintiff = " ".join(words)
    # -- whitespace inside a name is never part of it
    return " ".join(plaintiff.split()), " ".join(defendant.split())


def _recover_camel_case_party(
    text: str, span_start: int, plaintiff: str, defendant: str
) -> tuple[str, str]:
    """Put back a camel-case first word eyecite dropped from a party name.

    Two shapes, both measured (uBID -> "BID, Inc." in one
    reading, "Inc." in eyecite's; eBay -> "Bay Inc." / "Inc."):

      A. the PLAINTIFF starts with the camel-case word — eyecite's span begins
         at the next token, so the word is the last token before the span.
      B. the DEFENDANT starts with it — eyecite then finds no plaintiff at all
         ("v. eBay Inc." stops the scan). The word is prepended to the
         defendant, and the plaintiff is read back from before " v. " as the
         run of name-shaped tokens, minus a leading prose word.

    Fires ONLY when the token immediately before eyecite's span carries the
    signature. Every other party passes through byte-identical, and the
    eval corpus (782 named citations) was measured to confirm that.
    """
    before = text[max(0, span_start - 200) : span_start]
    if not before or not before.endswith(" "):
        return plaintiff, defendant
    words = before.split()
    if not words:
        return plaintiff, defendant
    last = words[-1]
    # A. plaintiff shape: `... uBID, ` + span `Inc. v. GoDaddy`
    if plaintiff and _CAMEL_CASE_NAME.match(last):
        return f"{last} {plaintiff}", defendant
    # B. defendant shape: `... MercExchange, L.L.C. v. eBay ` + span `Inc., `
    if defendant and not plaintiff and len(words) >= 3 and words[-2] == "v." and _CAMEL_CASE_NAME.match(last):
        run: list[str] = []
        for w in reversed(words[:-2]):
            if _NAME_TOKEN.match(w) or _CAMEL_CASE_NAME.match(w) or w.lower() in _DROPPED_CONNECTIVES:
                run.append(w)
                if len(run) >= 8:
                    break
            else:
                break
        run.reverse()
        while run and run[0] in _LEADING_PROSE:
            run.pop(0)
        while run and run[0].lower() in _DROPPED_CONNECTIVES:
            run.pop(0)
        recovered = " ".join(run).strip(" ,")
        return recovered, f"{last} {defendant}"
    return plaintiff, defendant


def _repair_eyecite_party(party: str, raw_span: str) -> str:
    """Undo two specific manglings in eyecite's reassembled party name, using
    the RAW SOURCE TEXT of the citation's `full_span` as the reference.

    🔑 SIGNATURE-BASED, NOT LIST-BASED. Each repair fires only on a shape
    eyecite's tokenizer leaves behind, and replaces only the token carrying
    that shape. A party with neither signature passes through byte-identical.

        1. a token ending in a bare apostrophe  -> the raw word with that stem
           `Nat' Lime Ass'`   ->  `Nat'l Lime Ass'n`
        2. a double space                       -> the connective(s) eyecite
           `Estate  Smith`     ->  `Estate of Smith`         dropped there

    ⚠️ Why not use the raw span outright: measured 2026-09-01 across 799
    citations, the raw span is BETTER on 59 (these two classes) and WORSE on
    50 — it swallows a leading prose word (`and Nozzi v. …`) on 17 and an
    intervening PARALLEL CITATION (`… Cnty., 165 Wash. App. 346, 353`) on 33.
    The targeted form takes the 59 and none of the 50.

    Measured on the same 799: 46 parties repaired, 753 untouched, ZERO changed
    that carried neither signature. `tests/test_eyecite_party_repair.py`.
    """
    if not party or not raw_span:
        return party
    raw_words = raw_span.split()
    parts = re.split(r"(\s+)", party)
    out: list[str] = []
    for i, seg in enumerate(parts):
        if seg.isspace():
            if len(seg) >= 2 and 0 < i < len(parts) - 1:
                left = parts[i - 1].strip(",")
                right = parts[i + 1].strip(",")
                lstem = left.rstrip(".").split(".")[0][:4]
                try:
                    li = next(
                        k for k, w in enumerate(raw_words)
                        if lstem and w.strip(",").startswith(lstem)
                    )
                    ri = next(
                        k for k in range(li + 1, len(raw_words))
                        if raw_words[k].strip(",").startswith(right[:4])
                    )
                    between = [
                        w for w in raw_words[li + 1 : ri]
                        if w.lower().strip(",") in _DROPPED_CONNECTIVES
                    ]
                    if between:
                        out.append(" " + " ".join(between) + " ")
                        continue
                except StopIteration:
                    pass
            out.append(" ")
            continue
        trailing = "," if seg.endswith(",") else ""
        m = _DANGLING_APOSTROPHE.match(seg.rstrip(","))
        if m:
            stem = m.group(1)
            full = next(
                (
                    w.strip(",") for w in raw_words
                    if w.startswith(stem) and re.match(r"\w+['’]\w+", w)
                ),
                None,
            )
            out.append((full or seg.rstrip(",")) + trailing)
            continue
        out.append(seg)
    return "".join(out)


class _EyeciteMatch:
    """Adapts an eyecite citation to the `.start()` / `.citation` shape the
    matcher loop already speaks, so eyecite joins as a SOURCE rather than as a
    rewrite of the loop."""

    __slots__ = ("_start", "citation", "case_name", "year", "end", "page", "meta_year")

    def __init__(
        self,
        start: int,
        citation: str,
        case_name: str | None,
        year: int | None,
        end: int | None = None,
        page: str | None = None,
    ):
        self._start, self.citation = start, citation
        self.case_name, self.year = case_name, year
        # eyecite's own `metadata.year`, kept apart from `year` so the caller can
        # re-read the year once it knows where the next case's citation starts.
        self.meta_year: int | None = None
        # `end` is where the PAGE GROUP ends in the text, `page` its digits —
        # what `page_continuation_after` needs, and what the regex path gets
        # from `match.end(3)` / `match.group(3)`.
        self.end, self.page = end, page

    def start(self) -> int:
        return self._start


_REPORTER_FIRST_RE = re.compile(rf"(?:{_REPORTER_ALT})(?=[\s,]|$)")


def _with_leading_number(text: str, pos: int, name: str) -> str:
    """Put back a case name's leading number: `279 Club, Inc. v. Doe`.

    Both name sources start the plaintiff after a leading number, so the brief's
    "279 Club, Inc." was compared as "Club, Inc.". The number at `text[:pos]` is
    taken when all of these hold, and the name is returned unchanged otherwise:
      * the name begins with an uppercase letter;
      * one space, and only a space, separates the number from the name;
      * the number is a whole token of one to three digits, so a four-digit year
        before a case name ("In 1955 Smith v. Jones") is never taken;
      * the token before the number does not end in a digit or a period, so a pin
        cite or a sentence end ("at 12. 412 Harbor") does not lend its number.
      * the name does not begin with a reporter ("Anderson 407 U.S. v. Liberty
        Lobby"): a number before a reporter is a citation volume.
    Stated limit: a pin cite with no punctuation before a name ("at 495 Harbor
    v. Board") still lends its number.
    """
    if not name or not name[0].isupper() or pos < 2 or text[pos - 1] != " ":
        return name
    if _REPORTER_FIRST_RE.match(name):
        return name
    end = pos - 1
    start = end
    while start > 0 and "0" <= text[start - 1] <= "9":
        start -= 1
    digits = text[start:end]
    if not 1 <= len(digits) <= 3:
        return name
    if start > 0 and not text[start - 1].isspace():
        return name
    before = text[:start].rstrip()
    if before and (("0" <= before[-1] <= "9") or before[-1] == "."):
        return name
    return f"{digits} {name}"


def _plaintiff_start(text: str, plaintiff: str, span_start: int, cite_start: int) -> int | None:
    """Where the (repaired) plaintiff begins in the text: the last occurrence that
    starts at or before eyecite's span. None when the printed text does not hold it."""
    words = plaintiff.split()
    if not words:
        return None
    pattern = re.compile(r"\s+".join(re.escape(w) for w in words))
    lo = max(0, span_start - 300)
    found = None
    for m in pattern.finditer(text, lo, cite_start):
        if m.start() <= span_start:
            found = m.start()
    return found


def _eyecite_matches(text: str) -> list[_EyeciteMatch]:
    """Full case citations from eyecite (Free Law Project), with structured parties.

    🔑 ADDED 2026-08-28. This is ADDITIVE — the hand-rolled
    `CITATION_RE` still runs, so nothing previously found can be lost, and the
    dedup key decides overlaps. The reason to add rather than replace:

      * `REPORTERS` held 125 entries against `reporters_db`'s 3,592 editions, and
        EVERY first series was missing — `F.`, `N.W.`, `S.E.`, `S.W.`, `N.E.`,
        `P.`, `A.`, `So.` — while their 2d/3d descendants were present. Measured:
        19.4% of full case citations were invisible to the extractor.
      * Simply widening the tuple would have cost precision: `P.`, `A.` and `So.`
        in a bare regex match ordinary prose, and this module chose precision
        deliberately. eyecite parses with context instead, which is the whole
        reason it is the right instrument rather than a bigger list.

    Errors are swallowed per-document: a parser failure must degrade to the
    regex path, never take extraction down with it.
    """
    try:
        # 🔴 NOT `from eyecite import get_citations` — that tokenizer's extractor
        # order is hash-seed dependent, so the same brief parsed twice can yield
        # different citations. See `beacon.deterministic_eyecite`.
        from beacon.deterministic_eyecite import get_citations
    except ImportError:  # pragma: no cover - declared dependency
        return []

    out: list[_EyeciteMatch] = []
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            found = get_citations(text)
    except Exception:  # pragma: no cover - defensive; see docstring
        return []

    for cite in found:
        if type(cite).__name__ != "FullCaseCitation":
            continue
        groups = getattr(cite, "groups", {}) or {}
        volume, reporter, page = (
            groups.get("volume"),
            groups.get("reporter"),
            groups.get("page"),
        )
        if not (volume and reporter and page):
            continue
        meta = cite.metadata
        plaintiff = (getattr(meta, "plaintiff", None) or "").strip(" ,*")
        defendant = (getattr(meta, "defendant", None) or "").strip(" ,*")
        # 🔑 eyecite's reassembled parties drop apostrophe tails and connectives
        # (`Ass'n` -> `Ass'`, `Estate of Smith` -> `Estate  Smith`). The raw
        # source span still has them. Repair by SIGNATURE, never by list.
        try:
            full_span = cite.full_span()
            cite_span = cite.span()
        except Exception:  # pragma: no cover - both exist on FullCaseCitation
            full_span = cite_span = None
        if full_span and cite_span and full_span[0] < cite_span[0]:
            raw_span = text[full_span[0] : cite_span[0]]
            plaintiff = _repair_eyecite_party(plaintiff, raw_span)
            defendant = _repair_eyecite_party(defendant, raw_span)
            # 🔑 THE PRINTED BRIEF IS THE STANDARD. eyecite's backward scan for a party stops at a
            # token that starts lowercase, so `uBID, Inc.` became `Inc.` and
            # `eBay Inc.` became `Inc.` — the printed name lost its first word,
            # and the residual name failures were text-shaped, not
            # noise. The dropped token sits BEFORE eyecite's own span, so it is
            # recovered from the text preceding it, by signature: a word that
            # starts with one to three lowercase letters and then a capital.
            plaintiff, defendant = _recover_camel_case_party(
                text, full_span[0], plaintiff, defendant
            )
            # 🔴 THE LARGEST SINGLE CAUSE OF NAME FALSE FLAGS (measured
            # 2026-09-02: ~110 of 277). eyecite reads a capitalized abbreviation
            # as a sentence boundary, so `West Virginia University Hosp. v. Casey`
            # yields plaintiff `Hosp.` and `Burge v. Fid. Bond & Mortg. Co.`
            # yields defendant `Fid`. Declared 2026-09-01 as unmeasured; now
            # repaired from the raw text on both sides, by signature, with the
            # abbreviation table deciding whether a period-token is an
            # abbreviation (`Hosp.`) or the end of the previous sentence
            # (`Casey.`).
            plaintiff, defendant = _extend_truncated_parties(
                text, full_span[0], cite_span[0], plaintiff, defendant
            )
            # A leading number ("279 Club, Inc.") is outside eyecite's span and is
            # dropped by the walk-backs above; put it back by the stated rule.
            at = _plaintiff_start(text, plaintiff, full_span[0], cite_span[0])
            if at is not None:
                plaintiff = _with_leading_number(text, at, plaintiff)
        # Both parties or no name. One party alone is not a case name, and
        # composing "X v. " from a half-resolved pair would reintroduce exactly
        # the truncation class this change exists to remove.
        case_name = f"{plaintiff} v. {defendant}" if plaintiff and defendant else None
        # 🔴 eyecite's `metadata.year` walks to the WRONG parenthetical when
        # citations and parentheticals alternate in one sentence. Reproduced
        # 2026-09-01 on a fixture — "Brown v. Board of Education, 347
        # U.S. 483 (1955), and later Hiatt v. Vaughn, 430 So.2d 597 (Fla. 4th
        # DCA 1983)." gives 347 U.S. 483 the year 1983 — and measured at 43 of
        # 862 eyecite years (5.0%) on the corrected eval corpus. Erie's three
        # parallel cites all took 1986 from the NEXT citation; that citation
        # took Erie's 1938. The consumer is adverse_authority's
        # `a.year != b.year -> different cases`, so a swapped year splits a
        # brief's own citation from its corpus match: accusation-side.
        #
        # So the year comes from the parenthetical adjacent to THIS citation —
        # exactly what the regex path below has always done — and eyecite's
        # value is the fallback only when no parenthetical follows.
        year = None
        try:
            _end = cite.span()[1]
            if year_match := YEAR_RE.search(text[_end : _end + 60]):
                year = int(year_match.group(1))
        except Exception:  # pragma: no cover - span is always present in practice
            year = None
        meta_year = getattr(meta, "year", None)
        try:
            meta_year = int(meta_year) if meta_year else None
        except (TypeError, ValueError):
            meta_year = None
        if year is None:
            year = meta_year
        try:
            start, span_end = cite.span()
        except Exception:  # pragma: no cover - span is always present in practice
            continue
        found_match = _EyeciteMatch(
            start, f"{volume} {reporter} {page}", case_name, year,
            end=span_end, page=str(page),
        )
        found_match.meta_year = meta_year
        out.append(found_match)
    return out


#: A reporter page number has at most five digits (`CITATION_RE`'s own bound).
_PAGE_DIGITS_MAX = 5


def page_continuation_after(text: str, page_end: int | None, page: str | None) -> str | None:
    """Digits that follow a citation's page number across whitespace — rule S1.

    🔑 The rule was pre-registered before it was written and measured before it
    was wired. The
    defect: `716 F.3d 1079` printed with a space inside the page number,
    `716 F.3d 1 079`, so the matcher stops at `1`, which resolves to *United
    States v. Gomez* while the brief cites *Ridout v. JBS USA*. Both key-level
    wrong-case resolutions in one evaluation round were this shape.

    FIRE iff, from the end of the page group: w = a maximal run of spaces and
    tabs with at most ONE newline, len(w) >= 1; d = a maximal ASCII digit run,
    len(d) >= 1; len(page) + len(d) <= 5; and no form feed in w. Punctuation
    between page and d is not a fire (`1, 079` is a pin cite; `20.160` is the
    other such row in that round, an OCR series collapse this rule cannot see — declared in
    `beacon.coverage`). Returns d, or None.

    Measured 2026-09-07 over 46,319 `CITATION_RE` matches in 799 briefs: 14
    fires (0.030%; ceiling 0.5%). Five sat on a key that was visibly wrong —
    two wrapped page numbers and three pleading line numbers glued into the
    key; the other nine were a running page number or a table-of-authorities
    page under the citation. Two narrowings were visible and NOT taken — a
    continuation alone on its line before a form feed; one followed by a
    letter (`3d Cir.`) — because each is a place for a true positive to hide.
    This function changes no key, resolves nothing, and reads no record.
    """
    if page_end is None or not page:
        return None
    i, newlines = page_end, 0
    while i < len(text) and text[i] in " \t\n":
        if text[i] == "\n":
            newlines += 1
        i += 1
    if i == page_end or newlines > 1:
        return None
    j = i
    while j < len(text) and text[j].isdigit():
        j += 1
    continuation = text[i:j]
    if not continuation or len(page) + len(continuation) > _PAGE_DIGITS_MAX:
        return None
    return continuation


def extract_citations(text: str) -> list[Authority]:
    """Pull reporter citations out of free text, with names and years where present."""
    return _extract_citations_spanned(text)[0]


#: What may stand between two citations of ONE case (parallel citations): commas,
#: spaces, pin pages, page ranges and footnote marks. Anything else, such as a case
#: name or "and", means the next citation is another case. Linear: one class, no
#: nesting, and a length cap.
_PARALLEL_GAP_RE = re.compile(r"[\d\s,\-\u2013\u2014n.]*")
_PARALLEL_GAP_MAX = 40


def _next_case_start(text: str, end: int, bounds: list[tuple[int, int]]) -> int:
    """Where the next citation of ANOTHER case starts after `end`, or len(text).

    🔴 1.0.2. 1.0.0 read a citation's year from the 60 characters after it, so a
    citation with no parenthetical took the year of another case's citation that
    followed within 60 characters ("A v. B, 100 F.3d 1, and C v. D, 200 F.3d 2
    (2d Cir. 1999)" gave 100 F.3d 1 the year 1999). Parallel citations of one case
    are walked over, so they still share the trailing parenthetical.
    """
    cur = end
    for start, stop in bounds:
        if start < cur:
            continue
        gap = text[cur:start]
        if len(gap) <= _PARALLEL_GAP_MAX and _PARALLEL_GAP_RE.fullmatch(gap):
            cur = max(cur, stop)
            continue
        return start
    return len(text)


def _eyecite_year(text: str, match: "_EyeciteMatch", bounds: list[tuple[int, int]]) -> int | None:
    """The eyecite path's year, read only up to the next case's citation."""
    end = match.end if match.end is not None else match.start() + len(match.citation)
    boundary = _next_case_start(text, end, bounds)
    if year_match := YEAR_RE.search(text[end : min(end + 60, boundary)]):
        return int(year_match.group(1))
    # eyecite's year is the fallback only when that year is printed in a
    # parenthetical before the next case's citation. eyecite gave "A v. B, 100
    # F.3d 1, and C v. D, 200 F.3d 2 (2d Cir. 1999)" 1999 for BOTH citations.
    if match.meta_year is not None and any(
        int(m.group(1)) == match.meta_year for m in YEAR_RE.finditer(text[end:boundary])
    ):
        return match.meta_year
    return None


def _extract_citations_spanned(text: str) -> tuple[list[Authority], list[tuple[int, int]]]:
    """`extract_citations`, with each citation's (start, end) in `text`: the volume
    through the page, which is what `beacon.name_binding` reads the caption before."""
    authorities: list[Authority] = []
    spans: list[tuple[int, int]] = []
    seen: set[str] = set()

    # Scan reporter AND Westlaw citations. Fixing `normalize_citation` alone was
    # not enough — that normalizes a citation already in hand, while this is the
    # function that finds them in the first place. Measured 2026-08-10: after the
    # normalize fix the three fabricated WL cites in Gamez ECF 12 were still
    # invisible, because nothing scanned for them.
    # 🔴 EYECITE FIRST, and the order is load-bearing. `sorted` is stable, so a
    # tie on `start()` is broken by position in this list — and an overlapping
    # citation ALWAYS ties, because both matchers point at the same span. With
    # eyecite last, the regex path won every overlap and its truncated name was
    # kept: the pipeline still produced "Nozzi v. Hous" for
    # "Nozzi v. Housing Authority of the City of Los Angeles" after eyecite was
    # added, while the same call in ISOLATION returned the full name.
    #
    # Measured 2026-08-28: adding eyecite moved the benchmark almost not at all
    # until this line changed. A unit test on `extract_citations` passed
    # throughout, because in a short fixture the case name sits adjacent to the
    # citation and the regex path finds it too. The defect only appears where
    # the two disagree, which is real briefs.
    matches = sorted(
        [(m, "eyecite") for m in _eyecite_matches(text)]
        + [(m, "reporter") for m in CITATION_RE.finditer(text)]
        + [(m, "wl") for m in WL_CITATION_RE.finditer(text)]
        + [(m, "neutral") for m in NEUTRAL_CITE_RE.finditer(text)],
        key=lambda pair: pair[0].start(),
    )
    # Where each citation's own text ends, for `_next_case_start`.
    bounds = sorted(
        (
            m.start(),
            (m.end if m.end is not None else m.start())
            if kind == "eyecite"
            else (m.end(3) if kind == "reporter" else m.end()),
        )
        for m, kind in matches
    )
    for match, kind in matches:
        if kind == "wl":
            citation = f"{match.group(1)} WL {match.group(2)}"
        elif kind == "neutral":
            # Neutral cites carry no volume/reporter/page triple to rebuild from;
            # the matched span IS the citation.
            citation = " ".join(match.group(0).split())
        elif kind == "eyecite":
            citation = match.citation
        else:
            citation = f"{match.group(1)} {match.group(2)} {match.group(3)}"
        key = citation.lower().replace(".", "")
        if key in seen:
            continue
        seen.add(key)

        # eyecite carries STRUCTURED parties, so the name needs no proximity
        # heuristic. Measured 2026-08-28: the regex path returned "Nozzi v.
        # Hous" for "Nozzi v. Housing Authority of the City of Los Angeles",
        # and "Inc. v. Shenago" for a plaintiff it dropped entirely — which is
        # why eyecite wins the overlap.
        #
        # 🔴 BUT IT CAN LOSE A LEADING PARTY, and this comment said otherwise
        # until 2026-09-01. Measured on 390 briefs: all 19 cited-side
        # truncations came from eyecite, none from the regex. Its backward scan
        # stops at (a) a token not beginning with a letter — a markdown italic
        # marker, so "*Erie R. Co. v. Tompkins*" reads "R. Co. v. Tompkins";
        # (b) a capitalized abbreviation over four letters ending in a period,
        # read as a sentence end — "Tampa Elec. Co." reads "Co."; and its
        # reassembly (c) drops apostrophe tails and connectives — "Nat'l Lime
        # Ass'n" comes back "Nat' Lime Ass'". Only (c) is repaired here, by
        # `_repair_eyecite_party` in `_eyecite_matches`; (a) is an input-format
        # matter declared in `beacon.coverage`; (b) is eyecite's heuristic and
        # is left as a declared truncation the name check treats as unreadable.
        if kind == "eyecite":
            spans.append((match.start(), match.end))
            authorities.append(
                Authority(
                    citation=citation,
                    case_name=match.case_name,
                    year=_eyecite_year(text, match, bounds),
                    page_continuation=page_continuation_after(text, match.end, match.page),
                )
            )
            continue

        preceding = text[max(0, match.start() - 200) : match.start()]
        following = text[
            match.end() : min(
                match.end() + 60,
                _next_case_start(text, match.end(3) if kind == "reporter" else match.end(), bounds),
            )
        ]

        case_name = None
        if name_matches := list(CASE_NAME_RE.finditer(preceding)):
            last = name_matches[-1]
            # Only attribute the name if it sits adjacent to the citation rather
            # than earlier in the sentence.
            #
            # `last.end()` indexes into `preceding` (a 200-char slice);
            # `match.start()` indexes into the whole document. Comparing them
            # measured the citation's absolute position, so the test failed for
            # every citation beyond ~225 chars into a document — case names were
            # essentially never attached, and CASE_NAME mismatch detection was
            # dead in production. Found 2026-08-10 on a real filing whose brief
            # attributed "Robinson v. Boren" to 841 F.2d 398 (Lowe v. United
            # States); the mismatch passed as a clean citation.
            gap = preceding[last.end():]
            if len(gap) < 25 or (
                len(gap) <= 80 and _ONLY_APPARATUS_RE.match(gap)
            ):
                plaintiff = _with_leading_number(
                    text, max(0, match.start() - 200) + last.start(1), last.group(1)
                )
                case_name = f"{plaintiff} v. {last.group(2)}"

        year = None
        if year_match := YEAR_RE.search(following):
            year = int(year_match.group(1))

        spans.append((match.start(), match.end(3) if kind == "reporter" else match.end()))
        authorities.append(
            Authority(
                citation=citation,
                case_name=case_name,
                year=year,
                # Only a reporter citation has a page group; WL and neutral
                # cites carry no page number for a tail to fall off.
                page_continuation=(
                    page_continuation_after(text, match.end(3), match.group(3))
                    if kind == "reporter"
                    else None
                ),
            )
        )

    return authorities, spans


def bind_quotations(
    sentence: str,
    quotes: list[tuple[int, int]],
    citations: list[tuple[int, int | None]],
) -> list[int | None]:
    """For each quotation's (start, end) in `sentence`, the index of the citation it is
    bound to in `citations` (each citation's (start, end), end possibly None), or None
    when the sentence has no citation.

    The rule, in order:
      1. Inside a parenthetical opened after a citation, as in
         "Smith, 1 F.3d 2, 5 (2d Cir. 1999) ("quoted")": that citation.
      2. Otherwise the first citation that starts after the quotation ends. A brief puts
         the citation after what it quotes: "“…” Ashcroft v. Iqbal, 556 U.S. 662, 678."
      3. Otherwise, with no citation after it, the nearest citation before it:
         "In Smith, 1 F.3d 2, the court said “…”."

    Rule 2 does not cross a sentence the quotation ends. US style puts the period inside the
    marks, and the splitter does not break after `."`, so in "In Smith, 1 F.3d 2, the court
    held that “… exception.” See also Roe v. Doe, 3 F.3d 4." both sentences are one. When
    the quotation ends with . ! or ? inside its marks, a new sentence starts after it, and a
    citation stands before it, the quotation binds forward only when the new sentence reads
    as a bare citation sentence ("Roe v. Doe, 3 F.3d 4, 6." or "Roe, 3 F.3d at 6."); see
    `_is_a_citation_sentence`. Otherwise it binds to the earlier citation. The rule leans
    back when unsure: binding back wrongly reads "not verified"; binding forward wrongly can
    confirm a quotation in a case the brief did not attribute it to.

    ⚠️ Limits. A citation repeated in one sentence is extracted once, at its first place,
    so a quotation before its second place binds by the first. A sentence that breaks this
    convention (a quotation followed by a citation it is not from) binds wrong; the quote
    check then reads "not verified", which accuses nothing in this release.
    """
    out: list[int | None] = []
    for q_start, q_end in quotes:
        before = [i for i, (c_start, _) in enumerate(citations) if c_start < q_start]
        prev = max(before, key=lambda i: citations[i][0]) if before else None
        if prev is not None:
            c_start, c_end = citations[prev]
            between = sentence[(c_end if c_end is not None else c_start) : q_start]
            if between.rfind("(") > between.rfind(")"):
                out.append(prev)
                continue
        after = [i for i, (c_start, _) in enumerate(citations) if c_start >= q_end]
        nxt = min(after, key=lambda i: citations[i][0]) if after else None
        if (
            nxt is not None
            and prev is not None
            and _ends_a_sentence(sentence, q_end)
            and not _is_a_citation_sentence(sentence, q_end, citations[nxt])
        ):
            nxt = None
        out.append(nxt if nxt is not None else prev)
    return out


#: A citation signal opening the sentence after a quotation: that sentence adds authority, it
#: does not name the quotation's source.
_SIGNAL_LEAD_RE = re.compile(r"\s*(?:(?:See|Accord|Contra|But|Compare|Also)\b|Cf\.|E\.g\.)")

#: "In Roe v. Doe, …, the court agreed." opens prose; "In re Doe" is a case name.
_IN_PROSE_LEAD_RE = re.compile(r"\s*In\s+(?!re\b)")

#: A capitalized sentence adverb opening prose: "Thus Roe v. Doe, …".
_ADVERB_LEAD_RE = re.compile(
    r"\s*(?:Thus|Indeed|Likewise|Similarly|Accordingly|Moreover|Further|Furthermore|Here|There"
    r"|Again|Still|Yet|So|Hence|Therefore|Consequently|Notably|Finally|Then|Later|Instead|Rather"
    r"|Nonetheless|Nevertheless|However|Because|Since|When|Where|While|After|Before|Under)\b"
)

#: Lowercase words a case name can hold ("Doe ex rel. Roe", "In re Marriage of Doe", "Doe v.
#: Roe et al.", "de la Cruz", "Doe et ux."). "in" and "the" are left out: they open prose
#: ("This Court in Roe", "Likewise the Ninth Circuit").
_NAME_PARTICLES = frozenset({
    "v", "vs", "of", "and", "for", "de", "del", "della", "la", "le", "van", "von", "der",
    "den", "du", "da", "di", "y", "e", "ex", "rel", "re", "parte", "et", "al", "ux",
})

#: Name phrases with lowercase words, cleared before the word test: "d/b/a", "a/k/a",
#: "f/k/a", "on behalf of", and an in-rem amount ("$10,000 in U.S. Currency").
_NAME_PHRASE_RE = re.compile(r"\b[adf]/[bk]/a\b|\bon behalf of\b|\$[\d,.]+\s+in\b")

#: A first word then a comma ("However, "), unless the comma begins a name suffix
#: ("Smith, Inc. v. Doe", "Doe, Jr. v. Roe").
_WORD_COMMA_LEAD_RE = re.compile(
    r"\s*[A-Z][\w'’-]*,\s+(?!(?:Inc|Ltd|LLC|LLP|PLLC|L\.L\.C|Co|Corp|N\.A|L\.P|P\.C|P\.A|S\.A"
    r"|Jr|Sr|II|III|IV)\b)\S"
)

#: Lowercase words a citation's own tail can hold. A pinpoint ("at 6", "n.3", "passim") may
#: stand alone. Subsequent history needs a head word ("aff'd", "cert.", "amended"); its
#: connector words ("as", "in", "on other grounds", "denied") count only beside a head word,
#: so ", as amended" and "cert. denied" read as history while ", as in Brown." and
#: ", denied." read as prose. Any other word after the citation and outside its
#: parentheticals is prose ("…, agreed.").
_TAIL_PINPOINT_WORDS = frozenset({"at", "n", "nn", "passim"})
_TAIL_HISTORY_HEADS = frozenset({
    "aff'd", "aff’d", "rev'd", "rev’d", "cert", "reh'g", "reh’g", "amended", "vacated",
    "modified", "dismissed", "remanded", "superseded", "abrogated", "overruled", "withdrawn",
})
_TAIL_HISTORY_CONNECTORS = frozenset({
    "as", "in", "on", "by", "for", "of", "and", "part", "other", "grounds", "appeal", "petition",
    "denied",
})

#: A citation signal opening a later part of a string citation, after ";".
_STRING_SIGNAL_RE = re.compile(
    r"\A\s*(?:(?:see|accord|contra|but|compare|also|generally|cf\.|e\.g\.)[\s,]*)+", re.IGNORECASE
)


def _prose_word(words: list[str], allowed: frozenset[str]) -> bool:
    """True when a word starts lowercase, is not in `allowed`, and is not a mixed-case name
    ("eBay")."""
    return any(
        w[0].islower() and w.lower() not in allowed and not any(ch.isupper() for ch in w[1:])
        for w in words
    )


def _strip_parentheticals(text: str) -> str:
    """`text` with each balanced (…) removed, innermost first."""
    prev = None
    while prev != text:
        prev, text = text, re.sub(r"\([^()]*\)", " ", text)
    return text


def _is_a_citation_sentence(sentence: str, q_end: int, citation: tuple[int, int | None]) -> bool:
    """True when the sentence after the quotation ending at `q_end` reads as a bare citation
    sentence for `citation`: no signal, no opening word and comma, no "In" other than "In re",
    no sentence adverb, no prose word before the citation, and no prose word after it.
    Unsure reads False. A word glued to a digit ("3d" in "F.3d") is part of a reporter, not
    a word."""
    c_start, c_end = citation
    lead = sentence[q_end:c_start]
    if (
        _SIGNAL_LEAD_RE.match(lead)
        or _WORD_COMMA_LEAD_RE.match(lead)
        or _IN_PROSE_LEAD_RE.match(lead)
        or _ADVERB_LEAD_RE.match(lead)
    ):
        return False
    if _prose_word(re.findall(r"(?<!\w)[A-Za-z][\w'’-]*", _NAME_PHRASE_RE.sub(" ", lead)), _NAME_PARTICLES):
        return False
    tail = _strip_parentheticals(sentence[c_end if c_end is not None else c_start :])
    # A string citation: each part after ";" must itself read as a citation, once a
    # leading signal ("see also") is removed; a part with prose reads False.
    first, *rest = tail.split(";")
    words = lambda t: re.findall(r"(?<!\w)[A-Za-z][\w'’-]*", _NAME_PHRASE_RE.sub(" ", t))  # noqa: E731
    return _tail_reads_as_citation(words(first), frozenset()) and all(
        _tail_reads_as_citation(words(_STRING_SIGNAL_RE.sub("", part, count=1)), _NAME_PARTICLES)
        for part in rest
    )


def _tail_reads_as_citation(words: list[str], name_words: frozenset[str]) -> bool:
    """True when `words`, from one part of a citation tail, hold no prose: each lowercase word
    is a name word, a pinpoint, a history head word, or a history connector, and a connector
    that is not a name word appears only beside a head word."""
    allowed = name_words | _TAIL_PINPOINT_WORDS | _TAIL_HISTORY_HEADS | _TAIL_HISTORY_CONNECTORS
    if _prose_word(words, allowed):
        return False
    lower = {w.lower() for w in words if w[0].islower()}
    return not (lower & (_TAIL_HISTORY_CONNECTORS - name_words)) or bool(lower & _TAIL_HISTORY_HEADS)


def _ends_a_sentence(sentence: str, q_end: int) -> bool:
    """True when the quotation ending at `q_end` closes with . ! or ? inside its marks and
    a new sentence starts after it."""
    inner = sentence[:q_end].rstrip("\"'”’")
    return inner[-1:] in (".", "!", "?") and bool(re.match(r"\s+[A-Z(\"“]", sentence[q_end:]))


def _reporter_key(reporter: str) -> str:
    """A reporter compared without spaces, periods or case: "U. S." is "U.S."."""
    return re.sub(r"[\s.]", "", reporter).lower()


def short_form_places(
    sentence: str, spans: list[tuple[int, int | None]]
) -> list[tuple[int, int, str, str, str, int]]:
    """Each volume-reporter short form in `sentence` ("477 U.S. at 248") that is not
    inside one of its full citations' `spans`: (start, end, text, volume, reporter key,
    pin page)."""
    out = []
    for m in SHORT_FORM_RE.finditer(sentence):
        if any(s <= m.start() < (e if e is not None else s + 1) for s, e in spans):
            continue
        out.append((m.start(), m.end(), m.group(0), m.group(1), _reporter_key(m.group(2)), int(m.group(3))))
    return out


def resolve_short_form(volume: str, reporter_key: str, pin: int, earlier: list[Authority]) -> Authority | None:
    """The full citation a short form refers to, from `earlier` (the document's full
    citations before it, in order): the same volume and reporter, with its first page at
    or before the pin. Of several, the one whose first page is nearest the pin; of equal
    pages, the latest. None when no full citation fits.

    ⚠️ Limits. Only volume-reporter short forms: `Id.`, `supra` and a Westlaw short form
    are not resolved. A short form whose case is first cited after it refers to nothing.
    """
    best: Authority | None = None
    best_page = -1
    for a in earlier:
        m = re.fullmatch(r"(\d{1,4})\s+(.+?)\s+(\d{1,6})", a.citation.strip())
        if not m or m.group(1) != volume or _reporter_key(m.group(2)) != reporter_key:
            continue
        page = int(m.group(3))
        if page <= pin and page >= best_page:
            best, best_page = a, page
    return best


def extract_claims(
    text: str, *, min_length: int = 40, anchors: dict[str, ClaimAnchor] | None = None
) -> list[Claim]:
    """Segment text into claims, attaching the citations each one relies on.

    A "claim" here is a sentence that cites authority — the unit a verification
    check can actually adjudicate. Sentences with no citation are carried only
    when they are substantive enough to be a legal position worth testing for
    omitted adverse authority.

    `anchors`, when given, is filled with each returned claim's sentence, citation and
    quotation positions in `text`, keyed by claim id (Word write-back reads them). The
    positions come from this call, so they cannot drift from the claims.
    """
    claims: list[Claim] = []

    # 🔑 A DOCUMENT-LEVEL FACT, computed ONCE for the whole text. Whether the
    # text layer lies is a property of the FILE, never of one name: the shape
    # that identifies it (an internal capital) occurs in 686 of 861 briefs, and
    # only its CONCENTRATION separates a broken glyph from `McNamee`. A
    # per-sentence test could not see it. See `beacon.extraction_artefacts`.
    #
    # 🔴 AND EVERY NAME IN SUCH A DOCUMENT IS WITHHELD, not only the ones that
    # show the signature. The same broken
    # map produces substitutions that carry no internal capital at all —
    # `Zwlckler`, `Weiker`, `Gyan`, `OJiveira` (capital after a particle) — and
    # all four were accused on a brief whose printed page
    # refutes each. `suspect_name` (tier two) cannot see them; the document can.
    # The citation itself is still checked; only the NAME comparison is not.
    from beacon.extraction_artefacts import extraction_is_corrupted

    corrupted = extraction_is_corrupted(text)

    sentence_spans = split_sentence_spans(text)
    sentences = [text[a:b] for a, b in sentence_spans]
    # Each claim's sentence and the (start, end) of each citation in it, for
    # `beacon.name_binding`, which reads the caption printed before a citation.
    claim_texts: list[str] = []
    claim_spans: list[list[tuple[int, int]]] = []
    # Every sentence's full citations, found once: a short form ("477 U.S. at 248") is
    # resolved against the full citations given before it anywhere in the document.
    extracted = [_extract_citations_spanned(sentence) for sentence in sentences]

    for index, sentence in enumerate(sentences):
        citations, spans = extracted[index]

        # A sentence bearing a citation is always kept, however short. The length
        # floor exists to filter prose fragments, and must never be the reason a
        # citation goes unchecked.
        if not citations and len(sentence) < min_length and not SHORT_FORM_RE.search(sentence):
            continue

        # EVERY quotation, not the first. `quoted_spans` already enumerated them
        # — it was built for the article-verification path and simply never
        # called from here. Same signature as the unregistered check: implemented,
        # not connected. Measured on Gamez: both fabricated Destfino quotations
        # share one sentence, and the second produced no finding at all.
        kept = [
            (start, end, inner.strip())
            for start, end, inner in quoted_spans(sentence)
            if MIN_QUOTE_CHARS <= len(inner.strip()) <= MAX_QUOTE_CHARS
        ]
        quotes = [inner for _, _, inner in kept]
        # Each quotation is bound to ONE citation, which the quote check alone tries it
        # against (decisions 2026-12-07, "Word-run quotation bugs: full fix now").
        # A short form is bound like a citation (Word run 2026-12-08: "…," Anderson, 477
        # U.S. at 248; see also Twombly, 550 U.S. 544, bound Anderson's quotation to
        # Twombly, where it read confirmed). Its quotation is tried against the full
        # citation the short form refers to, or, when it refers to none, not checked.
        # A sentence whose only citation is a short form is bound too: before, its
        # quotation was bound to nothing, and the sentence was dropped or its quotation
        # read "attributed to no source".
        shorts = short_form_places(sentence, spans) if kept else []
        bound_to: list[str | None] = []
        quote_short: list[str | None] = []
        short_authorities: list[Authority] = []
        if citations or shorts:
            for i in bind_quotations(
                sentence, [(s, e) for s, e, _ in kept], list(spans) + [(s, e) for s, e, *_ in shorts]
            ):
                if i is None or i < len(citations):
                    bound_to.append(None if i is None else citations[i].citation)
                    quote_short.append(None)
                    continue
                s_start, _, s_text, volume, reporter, pin = shorts[i - len(citations)]
                earlier = [a for k in range(index) for a in extracted[k][0]] + [
                    a for a, (c_start, _) in zip(citations, spans, strict=True) if c_start < s_start
                ]
                target = resolve_short_form(volume, reporter, pin, earlier)
                bound_to.append(target.citation if target else None)
                quote_short.append(s_text)
                if target is not None and all(
                    target.citation != a.citation for a in [*citations, *short_authorities]
                ):
                    short_authorities.append(target)
        if not any(quote_short):
            quote_short = []

        # Keep uncited sentences only if they read like asserted positions; they
        # matter for adverse-authority work even though no cite-check applies.
        if not citations and not quote_short and not _looks_like_legal_position(sentence):
            continue

        claim = Claim(
            claim_id=f"c{index + 1}",
            text=sentence,
            cited_authorities=citations,
            quoted_text=quotes[0] if quotes else None,
            quoted_texts=quotes,
            quote_citations=bound_to,
            quote_short_forms=quote_short,
            short_form_authorities=short_authorities,
            locator=f"sentence {index + 1}",
            span=sentence_spans[index],
        )
        if anchors is not None:
            base = sentence_spans[index][0]
            anchors[claim.claim_id] = ClaimAnchor(
                sentence=sentence_spans[index],
                # An eyecite match can end at None: that citation is not placed.
                citations=[
                    CitationAnchor(citation=a.citation, start=base + start, end=base + end)
                    for a, (start, end) in zip(citations, spans, strict=True)
                    if end is not None and end > start
                ],
                quotes=[(base + start, base + end) for start, end, _ in kept],
                quote_citations=bound_to,
            )

        # 🔑 BIND A PROPOSITION ACROSS THE SENTENCE BOUNDARY.
        #
        # The canonical American citation sentence separates them:
        #     "Courts have held X.  Smith v. Jones, 123 F.3d 456."
        # The citation's own sentence then carries nothing, `has_proposition` is
        # False, the holding check answers NOT_APPLICABLE, and the item SILENTLY
        # CLEARS — not flagged, not abstained. Measured at 2.53% [1.64, 3.87] of
        # citations across 50 filed briefs from 7 districts, and 2.6x the rate in
        # judicial opinions: advocates separate them more often than judges do.
        #
        # Isolated by the 2x2 of 2026-08-22, which found the SENTENCE BOUNDARY —
        # not citation position, not quote presence — to be the discriminator.
        # Bind a CASE NAME from the preceding sentence when the citation
        # carries none. Third instance of the sentence-boundary gap.
        # ⛔ ONE NAME CANNOT SERVE A STRING CITE. Binding assigned the same
        # preceding-sentence name to EVERY unnamed citation in the claim, so
        # "Hill v. Ross" was attached to three different citations resolving to
        # three unrelated cases — at most one could be right, and the other two
        # are manufactured name_mismatches. Found on the 50-brief corpus, which
        # the fixture set could never have shown: fixtures carry one citation
        # each. Only bind when exactly ONE citation lacks a name.
        unnamed = [a for a in citations if not a.case_name]
        if len(unnamed) == 1:
            bound_name = _adjacent_case_name(sentences, index)
            if bound_name:
                citations = [
                    a.model_copy(update={"case_name": bound_name})
                    if a is unnamed[0] else a
                    for a in citations
                ]
                claim = claim.model_copy(update={"cited_authorities": citations})

        # 🔑 BIND A QUOTATION FROM THE FOLLOWING SENTENCE. Deliberately
        # narrower than proposition binding: only the IMMEDIATELY next
        # sentence, only when it carries no citation of its own, and only when
        # it reads as attribution to the court. An over-eager binding would
        # attribute a quotation to an authority the author never tied it to.
        if citations and not quotes:
            bound = _adjacent_quotes(sentences, index)
            if bound:
                claim = claim.model_copy(update={"bound_quotes": bound})

        if citations and not claim.has_proposition:
            bound = _nearest_proposition(sentences, index)
            if bound:
                claim = claim.model_copy(update={"bound_proposition": bound})

        claims.append(claim)
        claim_texts.append(sentence)
        claim_spans.append(spans)

    from beacon.name_binding import bind_names

    claims = bind_names(claims, claim_texts, claim_spans)
    if not corrupted:
        return claims
    # Tagged AFTER `bind_names`, never inside the sentence loop: a name can
    # arrive from the caption printed before the citation, not only from the
    # citation's own sentence. `McCray v. Fide. Natl Title Ins. Co.` splits at
    # `Fide.`, so the citation's sentence carries no name and the caption is
    # bound afterwards. The first version of this change tagged inside the loop
    # and left 9 of 33 accusations in these five briefs standing.
    return [
        claim.model_copy(update={"cited_authorities": [
            a.model_copy(update={"extraction_suspect": True}) if a.case_name else a
            for a in claim.cited_authorities
        ]})
        for claim in claims
    ]



#: How far back to look for a proposition the citation is supporting. One
#: sentence covers the canonical form; two covers a short intervening clause.
#: Further than that and the association stops being evidence.
_BIND_LOOKBACK = 2


def _nearest_proposition(sentences: list[str], index: int) -> str | None:
    """The nearest preceding sentence that states something checkable.

    Deliberately conservative: skips captions and headings, skips sentences that
    carry their OWN citation (that proposition belongs to that citation, not this
    one), and stops at the lookback limit rather than reaching across a document.
    An over-eager binding would attribute a proposition its author never attached
    to this authority — the mirror of the defect it fixes, and worse, because it
    would produce confident FLAGS on claims nobody made.
    """
    from beacon.schema import _is_contentful_proposition

    for back in range(1, _BIND_LOOKBACK + 1):
        j = index - back
        if j < 0:
            return None
        candidate = sentences[j].strip()
        if not candidate or is_caption_or_heading(candidate):
            continue
        if extract_citations(candidate):
            return None
        if _is_contentful_proposition(candidate):
            return candidate
    return None


#: Attribution to the cited court, in the sentence right after the citation.
_ATTRIBUTES = re.compile(
    r"^(?:the\s+)?(?:court|justice|majority|panel|opinion|it)\b[^.]{0,40}?"
    r"\b(stated|said|held|wrote|explained|observed|noted|continued|added|put it)\b"
    r"|^(?:as|there|thus)\b[^.]{0,30}\b(stated|put it|explained)\b",
    re.I,
)


def _adjacent_quotes(sentences: list[str], index: int) -> list[str]:
    """Quotations in the next sentence, when it attributes them to the court."""
    if index + 1 >= len(sentences):
        return []
    nxt = sentences[index + 1].strip()
    if not nxt or extract_citations(nxt):
        return []                       # that quote belongs to that citation
    if not _ATTRIBUTES.search(nxt):
        return []                       # not an attribution, just adjacent prose
    return [inner.strip() for _, _, inner in quoted_spans(nxt)
            if MIN_QUOTE_CHARS <= len(inner.strip()) <= MAX_QUOTE_CHARS]


#: A case name in the sentence BEFORE the citation: "The Court addressed this in
#: Smith v. Jones.  See 123 F.3d 456."
#: ⚠️ ABBREVIATION PERIODS BELONG INSIDE A PARTY NAME. Briefs write "Carty v.
#: Metro. Life Ins. Co." and the first version stopped at the period after
#: "Metro", producing "Carty v. Metro" — which shares no token with the corpus's
#: "Carty v. Metropolitan Life Insurance" and reads as a mismatch. Same
#: abbreviation-period family that has cost this project seven times.
#: A terminator is a period followed by whitespace and a non-capital, or by a
#: capital that starts a new sentence rather than continuing a citation.
_CASE_NAME_RE = re.compile(
    r"\b([A-Z][A-Za-z.'’&,\- ]{1,60}?\s+v\.?\s+"
    r"(?:[A-Z][A-Za-z'’&\-]*\.?(?:\s+(?![A-Z][a-z]+\s+v\.)[A-Za-z'’&\-]+\.?){0,6}))"
    r"(?=\s*[,;:]|\s*$|\s+\d)")


def _adjacent_case_name(sentences: list[str], index: int) -> str | None:
    """A case name from the immediately preceding sentence.

    🔑 THE THIRD INSTANCE OF ONE STRUCTURAL GAP, and it was PREDICTED before it
    was measured. `has_proposition` failed across the sentence boundary; quote
    binding failed at the same joint; the call was that anything else
    bound to a citation carries the defect until measured. It does: a brief that
    NAMES the wrong case in one sentence and cites in the next was undetectable,
    because `name_mismatch` had no name to compare.

    Conservative in the same way as the other two: the immediately preceding
    sentence only, and only when that sentence carries no citation of its own —
    otherwise the name belongs to THAT citation, not this one.
    """
    if index - 1 < 0:
        return None
    prev = sentences[index - 1].strip()
    if not prev or extract_citations(prev) or is_caption_or_heading(prev):
        return None
    m = _CASE_NAME_RE.search(prev)
    if not m:
        return None
    name = m.group(1).strip(" ,;")
    # Strip the SENTENCE TERMINATOR only — never an abbreviation period. The
    # pattern now runs to end-of-sentence to keep "Metro. Life Ins. Co."
    # intact, which means it also swallows the closing full stop.
    if name.endswith(".") and prev.rstrip().endswith(".") and \
            m.end() >= len(prev.rstrip()):
        name = name[:-1]
    # ⚠️ The first-party pattern allows spaces, so it swallows the lead-in:
    # "The Court addressed this in Ashcroft v. Global". Token matching tolerates
    # that, but a preamble word can create false AGREEMENT — "The State argued
    # in Smith v. Jones" shares "State" with a resolved "State v. Jones" and the
    # mismatch would go undetected. Trim at the last connective.
    for sep in (" in ", " under ", " from ", " by ", " of ", " see "):
        idx = name.lower().rfind(sep)
        if idx != -1:
            name = name[idx + len(sep):]
    return name.strip(" ,;")

_POSITION_MARKERS = (
    "court",
    "held",
    "holds",
    "requires",
    "must",
    "may not",
    "cannot",
    "is entitled",
    "standard",
    "doctrine",
    "statute",
    "rule",
    "precedent",
    "established",
    "well-settled",
    "well settled",
    "controlling",
)


#: A caption or heading is not an assertion, however many legal words it holds.
#: "IN THE UNITED STATES DISTRICT COURT FOR THE DISTRICT OF FRANKLIN" matched
#: _POSITION_MARKERS on "court" and was carried into the adverse-authority check
#: as a position to find contrary authority for.
_CAPTION_UPPERCASE_RATIO = 0.6
_CAPTION_MIN_CHARS = 20


#: Structural furniture on a filing's front page. A court caption NAMES things —
#: a court, the parties, a docket. It does not ASSERT anything, which is what
#: separates it from an argument heading.
_CAPTION_MARKERS = (
    "in the united states", "in the circuit court", "in the superior court",
    "in the supreme court", "district court for", "court of appeals for",
    "plaintiff", "defendant", "appellant", "appellee", "petitioner",
    "respondent", "case no", "civil action no", "docket no", "cause no",
)

#: Standard section labels. Short, so they fall under the uppercase test's
#: minimum-length gate and have to be named directly.
_SECTION_LABELS = (
    "argument", "statement of facts", "statement of the case", "conclusion",
    "introduction", "table of contents", "table of authorities",
    "preliminary statement", "standard of review", "relief requested",
)

#: An argument heading makes a CLAIM, and a claim needs a verb.
_ASSERTION_MARKERS = (
    " is ", " was ", " are ", " were ", " must ", " should ", " cannot ",
    " does not ", " did not ", " may ", " requires ", " violates ", " fails ",
    " bars ", " permits ", " precludes ", " establishes ", " has ", " have ",
)


def is_court_caption(sentence: str) -> bool:
    """A court caption or party block — as opposed to an ARGUMENT heading.

    🔑 Both are block capitals, so `is_caption_or_heading` cannot separate them:
    it is an uppercase-ratio test and nothing more. That was fine where it is
    used to reject furniture near a citation, and wrong where adverse-authority
    used it to decide what counts as a POSITION — because a point heading is a
    standard place a brief states one, and every heading was being skipped.

    ⚠️ `has_proposition` does NOT cover this: it returns True for
    "IN THE UNITED STATES DISTRICT COURT FOR THE DISTRICT OF FRANKLIN". So the
    filter is genuinely load-bearing and could not simply be removed — searching
    for authority contrary to a court caption returns arbitrary results, and an
    adverse verdict against one is noise pointed at a practitioner.

    This asks the narrower question: does the text NAME structural things
    (a court, the parties, a docket) rather than ASSERT something?
    """
    lowered = " " + " ".join(sentence.lower().split()) + " "
    if lowered.strip(" .:") in _SECTION_LABELS:
        return True
    # ⚠️ ASSERTION WINS OVER PARTY VOCABULARY, and the order matters.
    # "PLAINTIFF CANNOT ESTABLISH A GENUINE ISSUE OF MATERIAL FACT" is an
    # argument heading that happens to name a party. Checking caption markers
    # first classified it as furniture and skipped a real position — the same
    # defect this function exists to fix, one layer in.
    if any(marker in lowered for marker in _ASSERTION_MARKERS):
        return False
    if any(marker in lowered for marker in _CAPTION_MARKERS):
        return True
    # Block capitals, no caption vocabulary, asserting nothing: furniture.
    # Anything NOT in block capitals is ordinary prose and not this function's
    # business -- an over-broad True here would skip body paragraphs.
    return is_caption_or_heading(sentence)


def is_caption_or_heading(sentence: str) -> bool:
    """True for block-capital captions, docket lines and section headings."""
    letters = [c for c in sentence if c.isalpha()]
    if len(letters) < _CAPTION_MIN_CHARS:
        return False
    upper = sum(1 for c in letters if c.isupper())
    return upper / len(letters) >= _CAPTION_UPPERCASE_RATIO


def _looks_like_legal_position(sentence: str) -> bool:
    if is_caption_or_heading(sentence):
        return False
    lowered = sentence.lower()
    return any(marker in lowered for marker in _POSITION_MARKERS)
