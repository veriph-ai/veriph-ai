"""A separate lane for citations whose REPORTER SERIES cannot exist.

⚠️ NOT WIRED INTO ANYTHING. Built 2026-08-31 to be MEASURED, under two gates that
must both pass before it goes near production. Importing this module changes no
behavior; nothing in `beacon.checks` or `beacon.gate` reads it.

## Why a separate lane rather than a change to extraction

`beacon.reporter_universe` can tell an impossible reporter series from a real one,
and production cannot reach it. Both extractors recognize only reporters that
EXIST — `CITATION_RE` from a curated list, `eyecite` from `reporters_db` — so a
fabricated series is invisible by construction. You cannot detect an impossible
series with an extractor that only extracts possible ones.

The obvious fix is a permissive matcher. The hazard is equally obvious: a bare
`\\d+ word \\d+` matches ordinary prose, and prose reaching the existence check
produces "does not resolve to any known opinion" — an accusation about something
that is not a citation. That is the false-accusation class this codebase's
normalization defects run four-for-four toward.

    🔑 GATE ONE, non-negotiable: this lane's only possible outputs are
    IMPOSSIBLE_SERIES or ABSTAIN. It never feeds the existence check, so it
    cannot manufacture a "does not exist" verdict about prose. The permissive
    matcher's characteristic error is a false CANDIDATE, and a candidate this
    lane rejects never becomes a finding.

⭐ This is the suppressor/revealer distinction. The two changes withdrawn this week
were suppressors — they made the system CLEAR more, and a false clear is silent
and absent from every metric by construction. This makes the system SEE more; its
errors are visible because they get checked.

## What must be measured before wiring — GATE TWO, both measurements

    first    how many of the 31 known fabrications the lane catches
    second   how many NON-CITATIONS it matches in prose lawyers actually wrote

The second decides whether it ships. It is the measurement that killed the two
previous proposals, and the first alone is exactly the number that would have
shipped the fuller-name-forms change as "false positives 21 to 20".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from beacon.reporter_universe import SeriesVerdict, classify_series


class LaneVerdict(StrEnum):
    """Two outcomes and nothing else. There is deliberately no "not found"."""

    IMPOSSIBLE_SERIES = "impossible_series"
    """The middle token is a reporter series absent from a curated enumeration."""

    ABSTAIN = "abstain"
    """Everything else: a real series, an undetermined one, a shape that is not a
    citation, or a stale enumeration. This lane never says a citation is absent
    from the corpus — that question belongs to the existence check, which this
    lane does not feed."""


@dataclass(frozen=True)
class LaneHit:
    citation: str
    series: str
    verdict: LaneVerdict


#: volume · SOMETHING · page. Deliberately permissive in the middle — that is the
#: entire point, since a whitelist is what makes fabrications invisible.
#:
#: The middle is bounded rather than free: at most four tokens, no digits, and it
#: must carry a period or an uppercase letter. Reporter abbreviations essentially
#: all do ("F.4th", "N.E.2d", "Ind. App."); the prose that produced false matches
#: in testing ("30 or 60", "5 of 10") does not.
#: 🔴 The middle MUST admit digits. The first version used `[A-Za-z.\'’]+`, which
#: forbade them — and every reporter series contains one: F.3d, N.E.4th,
#: F. Supp. 2d. It matched nothing on the entire corpus, and only a positive
#: control on a constructed fabrication caught it. A lane that returns zero
#: because its pattern cannot match looks exactly like a lane that found nothing.
#:
#: 🔴 THREE RESTRICTIONS, added 2026-10-12 after the lane BLOCKED 125 of 684 dev BRIEFS
#: under rules R1-R3. Gate two was
#: measured on 390 short segments; full briefs carry line breaks and tables of
#: authorities, which the segments did not.
#:   R1  a MATCH THAT CROSSES A LINE BREAK IS DROPPED, never re-matched. Otherwise a
#:       table-of-authorities page number ending one line became the volume and the
#:       next entry's case name became the series. A FILTER on the pattern's matches,
#:       not a narrower pattern: the first version put horizontal-only whitespace IN
#:       the pattern, and the scan then found a shorter, different match at the same
#:       place (2 new hits on 684 dev briefs, a preregistered STOP).
#:       The dropped match's text stays consumed, so R1 can only REMOVE hits. It acts
#:       before the reporter checks, so a cross-line match that is not even a hit is
#:       consumed exactly as before. Known cost: a fabrication wrapped across a line
#:       is missed.
#:   R2  a series token is never a bare number, so "123 F.3d 456 n. 7" cannot match as
#:       series "F.3d 456 n." and page 7. In the pattern, not after it, so the shorter
#:       real match ("123 F.3d 456") is still found.
#:   R3  a series token is never "v." or "vs." (any case): that separates a case name.
_TOKEN = r"(?![0-9]+(?![A-Za-z0-9.'’]))(?!(?i:vs?)\.?(?![A-Za-z0-9.'’]))[A-Za-z0-9.'’]+"
_SHAPED = re.compile(
    rf"\b(\d{{1,4}})\s+((?=[^\s]*[A-Za-z]){_TOKEN}(?:\s+{_TOKEN}){{0,3}})\s+(\d{{1,5}})\b"
)
_LINE_BREAK = re.compile(r"[\r\n\f\v\u2028\u2029]")

#: Words that pass the shape test but are never reporter series. Each entry earns
#: its place by having actually matched during measurement — this list is a record
#: of observed false candidates, not a guess at what might match.
_NOT_A_REPORTER = frozenset(
    {
        "at", "in", "of", "or", "and", "to", "the", "no", "nos", "id", "see",
        "para", "paras", "pp", "p", "ch", "art", "cl", "ex", "fig", "tbl",
        "section", "sections", "part", "parts", "note", "notes", "rule", "rules",
        "page", "pages", "line", "lines", "col", "cols", "vol", "vols",
        "u.s.c", "usc", "c.f.r", "cfr", "stat", "fed", "r", "civ", "crim",
        # AG 1.1c (2026-12-12): "28 U.S.C.A. 1361" is in the 08-31 record below and
        # was BLOCKED in a real run; the annotated codes are statutes, never series.
        "u.s.c.a", "usca", "u.s.c.s", "uscs",
    }
)


def _is_reporterish(series: str) -> bool:
    """Cheap rejections before the enumeration is consulted at all."""
    bare = series.strip().strip(".,;:")
    if not bare:
        return False
    tokens = [t.strip(".,;:").lower() for t in bare.split()]
    if any(t in _NOT_A_REPORTER for t in tokens if t):
        return False
    # A reporter series carries a period or an internal capital. "Ind App" is
    # tolerated; "or", "the court" and "Smith" are not.
    # 🔴 AG 1.1a (outside audit, 2026-12-12): this line also accepted any word whose
    # FIRST letter is a capital, against the comment above, so "2020 Plaintiff filed 2"
    # became a series and borrowed the next sentence's "(2d Cir. 1997)". Removed. Cost:
    # a fabricated one-word series with no period and no inner capital ("123 Fake 456")
    # is no longer caught; pinned in tests/test_impossible_cite_lane.py.
    return "." in bare or any(c.isupper() for c in bare[1:])


#: ⭐ POSITIVE IDENTIFICATION AS A CASE CITATION — the parenthetical must name a
#: COURT, not merely a year.
#:
#: `volume · token · page` is the general form of a LEGAL citation, not the
#: specific form of a CASE citation. The first measurement made that plain: all 27
#: false candidates were real citations of other kinds — record cites (6 ROA 129),
#: law reviews (90 Cal. L. Rev. 1889), statutes, transcripts, a treatise. The
#: matcher was not over-firing on noise; it was finding a universe wider than the
#: one this lane reasons about.
#:
#: So the fix is positive identification, NOT an exclusion list. Requiring a court
#: token is derivable from FORM and does not depend on which strings happened to
#: appear in one corpus — which an exclusion list would.
#:
#: A bare year is deliberately NOT enough: "(2002)" follows a law-review cite as
#: readily as a case, and requiring only a year left five periodicals in the second
#: measurement.
#: 🔴 AG 1.1c (2026-12-12): the D-type tokens need a leading \b. Without it "D"
#: matched the last letter of AMENDED, REVISED, HUD or DOD, so "(AMENDED 2020)" read
#: as a court. Only those tokens get it: a boundary on all of them also lost
#: "(5thCir. 2020)" (found in review). Cost: a D-type token glued to the letters
#: before it ("(xN.D. Cal.)") no longer counts.
_COURT_TOKEN = (
    r"(?:Cir|Ct|App|Sup|Dist|Bankr|Super|Comm|Cl"
    r"|\b(?:D|S\.?D|N\.?D|E\.?D|W\.?D|C\.?D|M\.?D))\b"
)
_COURT_YEAR = re.compile(rf"\(\s*[^)]*{_COURT_TOKEN}[^)]*(?:19|20)\d{{2}}\s*\)")

#: How far past the page to look for it. A pin cite and a comma fit comfortably.
_PARENTHETICAL_WINDOW = 60

#: 🔴 THE COURT-TOKEN REQUIREMENT STRUCTURALLY EXCLUDES THE HIGHEST AUTHORITY.
#:
#: A court token is absent from Supreme Court citations BY CONVENTION — the
#: reporter implies the court, so "410 U.S. 113 (1973)" carries a bare year. So
#: requiring one excluded exactly the citations most likely to be fabricated for
#: rhetorical effect and most damaging when they are. A fake Supreme Court case is
#: the archetypal sanctions fact pattern.
#:
#: ⭐ The escape is derivable from the SAME enumeration, with no new source: strip a
#: trailing ordinal, and ask whether the BASE is a reporter whose court is implied.
#: "U.S.9th" reduces to "U.S.", which is known; the full form is not. That is an
#: impossible ordinal extension of a court-implied reporter, and it needs no
#: parenthetical to identify it as a case citation — nothing but a case is cited
#: to U.S. or S. Ct. at all.
#:
#: ⚠️ Safe against real forms because the enumeration is consulted FIRST:
#: "L. Ed. 2d" is a real reporter, classifies KNOWN, and never reaches this path.
_COURT_IMPLIED = frozenset({"us", "sct", "led", "led2d"})
_TRAILING_ORDINAL = re.compile(r"^(.*?)\s*\d+(?:st|nd|rd|th|d)$")


def _is_court_implied_extension(series: str) -> bool:
    """An impossible ordinal extension of a reporter whose court is implied."""
    match = _TRAILING_ORDINAL.match(series.strip())
    if not match:
        return False
    base = re.sub(r"[^a-z0-9]", "", match.group(1).lower())
    return base in _COURT_IMPLIED


#: R4 (2026-10-12): "2nd"/"3rd" is a variant SPELLING of a real series, not a different
#: series. Standard citation form writes "2d"/"3d"; briefs often do not. The rewrite cannot clear a
#: fabrication: "F.7nd" becomes "F.7d", which is still not in the enumeration.
_ORDINAL_VARIANT = re.compile(r"(?<=\d)(?:nd|rd)\b", re.IGNORECASE)


def _is_ordinal_variant_of_known(series: str, today: date | None = None) -> bool:
    rewritten = _ORDINAL_VARIANT.sub("d", series)
    return rewritten != series and classify_series(rewritten, today=today) is SeriesVerdict.KNOWN


def scan(text: str, *, today: date | None = None) -> list[LaneHit]:
    """Every citation-shaped span whose series is absent from the enumeration.

    Returns only IMPOSSIBLE_SERIES hits. Abstentions are not returned because
    there is nothing downstream to do with them — this lane exists to surface one
    class and to be silent otherwise.
    """
    hits: list[LaneHit] = []
    seen: set[str] = set()
    for match in _SHAPED.finditer(text or ""):
        if _LINE_BREAK.search(match.group(0)):  # R1: drop, never re-match
            continue
        volume, series, page = match.group(1), match.group(2).strip(), match.group(3)
        if not _is_reporterish(series):
            continue
        if classify_series(series, today=today) is not SeriesVerdict.NOT_IN_ENUMERATION:
            continue
        if _is_ordinal_variant_of_known(series, today):
            continue
        # Positive identification as a CASE citation. Everything else abstains.
        window = text[match.end() : match.end() + _PARENTHETICAL_WINDOW]
        if not (
            _COURT_YEAR.search(window) or _is_court_implied_extension(series)
        ):
            continue
        citation = f"{volume} {series} {page}"
        key = citation.lower().replace(".", "")
        if key in seen:
            continue
        seen.add(key)
        hits.append(LaneHit(citation, series, LaneVerdict.IMPOSSIBLE_SERIES))
    return hits


# ═══════════════════════════════════════════════════════════════════════════
# GATE TWO, MEASURED 2026-08-31 on the 390 LePhantomCite excerpts
# ═══════════════════════════════════════════════════════════════════════════
#
#     fabrications caught      31 of 31   (100%)
#     non-fabrication hits     27         🔴 FAILS THE GATE
#
# ⚠️ THE NON-FABRICATION COUNT IS WHAT DECIDES, and it does not pass. Every one of the 27 is a
# real thing a lawyer wrote; NONE is a case-law citation:
#
#     record cites        6 ROA 129 · 10 ROA 568 · 12 ROA 671        (8 hits)
#     statutes            28 U.S.C.A. 1361 · 6 Del. C. 1304
#     regulations         75 FR 32
#     law reviews         84 Oregon Law Review 227 · 90 Cal. L. Rev. 1889 ·
#                         49 ALA.L.REV. 1 · 62 Bus. Law. 1233
#     treatises           5 Moore's Federal Practice 23
#     transcripts         2013 Tr. 39 · 2013 Tr. 80
#     LEXIS / U.S.C.C.A.N. 1984 DOLWH LEXIS 14 · 1990 U.S.C.C.A.N. 3336
#     genuine prose       "8 Is Insufficient 1" · "110 N. College Avenue Suite 700" ·
#                         "107 Patent depend from Claim 1" · "365 ATH per month. 79"
#     OCR damage          353 S.E.2 19   (a mangled S.E.2d)
#
# 🔑 So the lane would report that "ROA" is a reporter series that does not exist.
# That is an accusation about a record citation, and it is the false-accusation
# class this design was built to avoid. The separate lane contains the blast
# radius — none of these reaches the existence check — but a verdict a reader sees
# is still a verdict, and 27 wrong ones against 31 right ones is not shippable.
#
# ⭐ The direction is strong and the failures are CLASSIFIABLE, which is the useful
# half: statutes, regulations, law reviews, record cites and transcripts are
# recognized citation FORMS, not arbitrary prose. Only about five of the 27 are
# genuinely unstructured text.
#
# 🛑 NOT TUNED FURTHER HERE, deliberately. Adding exclusions until the
# non-fabrication hits reach zero on this corpus is fitting the filter to the
# measurement set, and the next
# corpus would expose whatever the exclusions happened to miss. Any exclusion list
# must be derived from citation FORM — `law_citation_kind` already recognizes
# statutes and regulations — rather than from the strings that happened to appear
# in these 390 excerpts.


# ═══════════════════════════════════════════════════════════════════════════
# GATE TWO, RE-MEASURED after positive case-citation identification
# ═══════════════════════════════════════════════════════════════════════════
#
#     fabrications caught      31 of 31   (100%)
#     non-fabrication hits      0         ✅ PASSES
#
# The progression, kept because the middle row is the instructive one:
#
#     no positive test          31/31   27 false candidates
#     bare-year parenthetical   31/31    6   (five periodicals + one OCR case)
#     COURT-and-year            31/31    0
#
# 🛑 A PERFECT RESULT ON BOTH MEASUREMENTS IS THE SHAPE THAT SHOULD DRAW SCRUTINY, so here
# is what it is conditional on. All 31 fabrications in this corpus carry a
# court-and-year parenthetical — measured, not assumed: 31 with a court token, 0
# with a bare year, 0 with neither.
#
#     ⚠️ THAT IS A PROPERTY OF HOW PRINCETON INJECTED THEM, NOT OF FABRICATION.
#     A fabricated Supreme Court cite — "982 U.S.9th 701 (1981)" — carries no
#     court token, and this lane MISSES IT BY CONSTRUCTION. The 100% catch rate is
#     recall against one citation style that happens to be uniform here.
#
# So the honest claim is: on full case citations carrying a court parenthetical,
# this lane caught every fabricated series and produced no false candidate on 390
# real briefs. It says nothing about fabrications in other citation forms — short
# cites, `id.`, bare-year Supreme Court style — and a corpus whose injector varied
# the style would score it lower.
#
# ⭐ One non-fabrication hit from the previous run deserves recording rather than counting:
# "353 S.E.2" is OCR damage in a real brief — a mangled S.E.2d, not a fabricated
# series and not nothing. The court-token test now excludes it. Same shape as
# Bonano/Bonanno: the tool right about something the corpus does not label.
#
# STILL NOT WIRED. Gate two passing is a precondition for wiring, not the decision
# to wire.
