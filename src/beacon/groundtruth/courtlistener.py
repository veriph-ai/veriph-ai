"""CourtListener ground-truth adapter.

Deterministic ground truth. Beacon *consumes* citation data; it does
not rebuild a citator. Citation existence checking commoditised to free in May
2026 when Free Law Project shipped CourtListener as a native MCP connector — so
there is no business in "does this cite exist," and building a citation database
would add cost, licensing exposure, and a copyright-litigation surface (cf.
Thomson Reuters v. ROSS) for no differentiation. CourtListener is free public
data. Beacon's value is the representational layer on top.

API access tiers, measured against the live v4 API:

  No token     /api/rest/v4/search/          refused with HTTP 401 on 2026-11-26 and
                                             2026-11-27; a check that needs it reports
                                             UNREACHED. (On 2026-07-22 it answered.)

  Token        /api/rest/v4/citation-lookup/  authoritative citation resolution
               /api/rest/v4/opinions/         full opinion TEXT
               /api/rest/v4/clusters/         cluster detail

This split has a hard consequence. Holding-misrepresentation and quote-integrity
require the opinion's actual text. Without a token Beacon cannot retrieve it, and
so — per fail-closed — it must return UNVERIFIED. It must never downgrade to
"the citation exists, so the characterization is probably fine." That inference
is precisely the error the layer exists to catch.

A token is free with any CourtListener account. Set COURTLISTENER_API_TOKEN.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import unescape

from beacon import legacy_names
from beacon.caption_grade import CaptionGrade, grade_captions
from beacon.names import both_sides_readable, names_agree
from beacon.reporter_universe import (
    PINNED_AT,
    PINNED_VERSION,
    SeriesVerdict,
    classify_series,
    installed_version,
)

from pathlib import Path
from typing import Any

import httpx

from beacon import netpolicy
from beacon.groundtruth import courtlistener_quota
from beacon.extract import is_wl_citation, law_citation_kind, normalize_citation
from beacon.groundtruth.local_store import (
    LocalOpinionStore,
    canonical_key,
    canonical_reporter,
    is_court_opinion,
    nm_candidate_keys,
    opinion_rank,
)
from beacon.schema import Authority, TreatmentStatus



#: "982 N.E.4th 701, 702 (1st Cir. 1981)" -> "N.E.4th". Volume and page are
#: digits; whatever sits between them is the reporter series.
_SERIES_RE = re.compile(r"^\s*\d{1,4}\s+(.+?)\s+\d{1,5}\b")


def _series_of(citation: str) -> str | None:
    match = _SERIES_RE.match(citation or "")
    return match.group(1).strip() if match else None


#: A base citation, "208 Cal. App. 3d 202": volume, reporter, page, nothing else.
_VOL_REPORTER_PAGE_RE = re.compile(r"^\s*(\d+)\s+(.+?)\s+(\d+)\s*$")


def _reporter_tokens(reporter: str) -> list[str]:
    """"Cal.App.3d" and "Cal. App. 3d" give the same tokens; "US" and "U.S." do not."""
    return re.findall(r"[a-z0-9]+", reporter.lower().replace("'", ""))

class GroundTruthUnavailable(RuntimeError):
    """The source could not be reached.

    Distinct from "the source answered and had nothing." Collapsing the two
    lets an outage masquerade as a clean result — for adverse authority that
    means reporting "no adverse authority found" when nothing was searched,
    which is the precise overclaim this check exists to avoid making.
    """


SOURCE_NAME = "courtlistener"
API_ROOT = "https://www.courtlistener.com/api/rest/v4"
WEB_ROOT = "https://www.courtlistener.com"


_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t]*\n\s*\n\s*")


def _to_plain_text(raw: str) -> str:
    """Reduce an opinion body to plain prose.

    CourtListener serves whichever representation a given opinion happens to
    have: `plain_text` for some, Harvard XML or lawbox HTML for others. Brown v.
    Board, for instance, comes back as XML. Passing markup to the verifier costs
    tokens for tags that carry no legal content and dilutes the text the model is
    supposed to reason about — both of which matter when the question is whether
    a brief accurately states what an opinion held.
    """
    if "<" not in raw:
        return raw.strip()
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    text = text.replace("</p>", "\n\n").replace("<br>", "\n").replace("<br/>", "\n")
    text = _TAG_RE.sub(" ", text)
    text = unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    return _WS_RE.sub("\n\n", text).strip()


#: How many listed sub-opinions the API path reads looking for the court's own
#: (`CourtListenerSource._read_court_opinion`). Text fetches are metered (about
#: 100 an hour), and a cluster rarely lists more separate writings than this.
MAX_OPINIONS_READ = 6


def _opinion_ids(listed: list) -> list[int]:
    """The opinion ids of a search result's `opinions` or a cluster's `sub_opinions`,
    in the API's order, skipping any entry with no id."""
    ids = [_coerce_opinion_id(v) for v in listed]
    return [i for i in ids if i is not None]


def _coerce_opinion_id(value: object) -> int | None:
    """Extract an opinion id from whatever shape the API returned.

    CourtListener is inconsistent here by design: the search endpoint nests
    opinion objects (`{"id": 105221}`), while citation-lookup returns
    `sub_opinions` as hyperlinked resource URIs
    (`".../api/rest/v4/opinions/105221/"`). Assuming one shape silently breaks
    the other path — and because resolution failures are caught and reported as
    "ground truth unreachable," the symptom is a token that appears not to work
    rather than a parser that does not.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, dict):
        return _coerce_opinion_id(value.get("id"))
    if isinstance(value, str):
        for segment in reversed(value.rstrip("/").split("/")):
            if segment.isdigit():
                return int(segment)
    return None


#: Below this many characters the stored text is an order or summary, not an
#: opinion, and a quotation missing from it proves nothing. Crude by design —
#: see `Resolution.absence_claim_support`. Destfino (22,790) and Monell (95,343)
#: clear it comfortably; the amended Thai (516) and Lowe (187) do not.
MIN_TEXT_FOR_ABSENCE_CLAIM = 1_000

#: Backstop floor for a HOLDING claim. Higher than the absence floor on purpose:
#: judging a characterization needs the reasoning, not just enough text to search.
MIN_TEXT_FOR_HOLDING_CLAIM = 2_000

#: Markers of a court reasoning rather than disposing. Deliberately common
#: phrases — the test is "does this read as an opinion", not "is it well argued".
_READS_AS_REASONING = re.compile(
    r"\b(?:because|therefore|accordingly|we\s+(?:hold|conclude|reason|find|agree|"
    r"disagree)|the\s+court\s+(?:held|reasoned|concluded|found)|"
    r"we\s+are\s+not\s+persuaded|in\s+our\s+view|it\s+follows\s+that|"
    r"the\s+question\s+(?:is|presented)|reasoning|rationale)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class Resolution:
    """Outcome of resolving one citation against ground truth.

    `full_text` is None when the source could not supply the opinion body. A
    caller that needs text for a representational check must treat None as
    "cannot verify," not as "nothing to see."
    """

    found: bool
    authority: Authority | None = None
    full_text: str | None = None
    unavailable_reason: str | None = None
    candidates: list[Authority] = field(default_factory=list)
    opinion_id: int | None = field(default=None)
    """Source-internal id for the opinion body, when the source exposes one."""

    opinion_ids: list[int] = field(default_factory=list)
    """Every sub-opinion id the API listed for the cluster, in the API's order.

    🔴 The API's order is not the court's. In a live run on 2026-12-05 the search
    result for *Ashcroft v. Iqbal*, 556 U.S. 662, listed Justice Breyer's
    1,517-character dissent first, and the text read for every quotation from Iqbal
    was that dissent. The API path walks this list for the opinion of the court
    (`_read_court_opinion`); empty means the source listed none."""

    not_applicable: bool = False
    """Set when the citation cannot be resolved in principle rather than in
    fact — a short-form back-reference, for instance. Never a fabrication."""

    cluster_id: int | None = field(default=None)
    """Opinion-cluster id, when resolution came from the local bulk store. Text
    for a locally-resolved citation is keyed by this rather than by opinion id."""

    claimant_count: int | None = field(default=None)
    """How many clusters claim this citation key, when the local store could say.

    None means unknown — an older corpus with no `citation_claims` table, or a
    resolution that asserted no name. A name check that FLAGS should say this
    number, because "none of 42 decisions on this page carries that name" and
    "the one decision we hold does not" are very different claims.
    """

    page_candidates: list[Authority] = field(default_factory=list)
    """EVERY result on the API's search page that bears this citation, in the order
    returned, when there is more than one. `authority` is the first of them.

    A cert-denial page in U.S. carries dozens of decisions, and the first returned is
    not the one the brief names (*Matthews* was 7th of 10). The name check reads the
    whole page. Empty on the local path, which has its own claimant table."""

    page_count: int | None = field(default=None)
    """The index's own `count` for the search, when the API supplied it."""

    page_truncated: bool = False
    """True when the API said more results exist than it returned (`next` non-null):
    a name absent from `page_candidates` may still be on the page."""

    several_decisions: bool = False
    """True when the key names more than one DIFFERENT decision: another decision bears
    the citation and its caption is missing or does not agree with the chosen one's.
    Set on both paths (the API's bearing results; the local store's claimants).

    Read only when the citing text asserts NO name: then nothing can say which of them
    the brief meant, and `_apply_name_confirmation` sets `identity_ambiguous`."""

    identity_ambiguous: bool = False
    """True when the citing text gives NO name and the key names several different
    decisions, or the API page was cut off: the case in hand may not be the one the
    brief meant.

    ⭐ The asymmetry, for a cite with no name: the TEXT IS KEPT, so a
    quotation FOUND in it is still evidence and still feeds the sibling rule, and the
    checks withhold only what text of a possibly different case cannot support: a
    quotation "not found", an adverse holding, a year. An earlier approach withheld
    the text instead, which also withheld a verification that was holding back 3
    sibling accusations.

    Deliberately NOT `name_confirmed = False`: its consumers explain that state as a
    caption only half compared, and here no name was compared at all. Set on
    text-requesting resolves; existence does not read it."""

    caption_text_chars: int | None = field(default=None)
    """Length of the resolved authority's own opinion text, when the local store
    supplied it. A caption whose opinion is too short to corroborate it cannot
    support a name accusation — see `checks/citation_existence`."""

    decided_year: int | None = field(default=None)
    """The decision year read from the opinion's OWN head (`beacon.decided_line`,
    its regexes verbatim) — the third date source, D. Set only when text
    was loaded; None when the head carries no single anchored year."""

    decided_line: str | None = field(default=None)
    """Whether the opinion's Decided line was read: "read" (a year came back),
    "none" (no Decided line was found in the texts read) or "unread" (the line
    could not be read). None means not stated, by a resolution built
    elsewhere; the year row then behaves as it did before the field existed.
    Set where `decided_year` is."""

    year_evidence: int | None = field(default=None)
    """The decision year the cluster's OWN Westlaw / Lexis keys carry, from the
    local store's `cluster_year_evidence` table (rebuild of 2026-09-02). None
    when the store predates that table, the cluster has no such key, or its keys
    disagree. `clusters.year` disagrees with this in 0.66% of clusters; the date
    check treats the two as corroborating only when they agree within a year."""

    neighbourhood: int | None = field(default=None)
    """Citations the corpus holds in this reporter+volume, when the lookup missed.

    🔑 **Which KIND of abstention this is.** A miss in a populated neighborhood
    is evidence about the citation; a miss in an empty one is evidence about the
    corpus. Measured 2026-08-21: the fabricated-citation stratum and the
    withheld-real-citation stratum both returned ABSTAIN on every item, so the
    product's output could not distinguish "strike this citation" from "go check
    Westlaw" — different actions for a practitioner.

    **It does not change the outcome.** Fail-closed still abstains. It tells the
    reader what they are looking at. None means the citation did not parse —
    unknown, not zero."""

    sibling_clusters: list[tuple[int, str]] = field(default_factory=list)
    """Other clusters plausibly the SAME case, for DISCLOSURE only.

    A case often exists at more than one citation — *Thai v. Ashcroft* is
    366 F.3d 790 and 389 F.3d 967. A quotation from one, checked against the
    other, is absent innocently. **Never resolved against**: `case_name` is the
    only join the corpus offers and 18,612 clusters share one caption, so
    matching across them would produce a false CLEAR — worse than the false FLAG
    it would prevent."""

    sub_opinions: list[tuple[str, str | None]] = field(default_factory=list)
    """EVERY sub-opinion of the cited cluster, as (text, opinion_type), best first.

    ⚠️ **`full_text` is ONE opinion and cannot answer a question about the CASE.**
    Measured 2026-08-21 on the amended *Thai v. Ashcroft* (389 F.3d 967): the
    cluster holds a 516-character `020lead` stub, a 22,550-character
    `010combined` opinion, and a 21,445-character `040dissent`. `full_text` is the
    stub — type rank prefers `020lead` (1) over `010combined` (3), and length only
    breaks ties *within* a type, so a placeholder outranked the opinion.

    A brief quoting that case correctly could match none of the 516 characters the
    check could see. Empty means the corpus predates the sub-opinion reload —
    **treat it as unknown, never as "this cluster has one opinion."**"""

    opinion_type: str | None = field(default=None)
    """Which sub-opinion `full_text` is — CourtListener's type, e.g. `020lead`.

    None means unknown, which is not the same as "the majority". A cluster holds
    the court's opinion alongside concurrences and dissents, and adjudicating a
    brief's characterization against a separate writing produces a confident
    wrong verdict from correctly-retrieved text. A check that cannot establish
    which opinion it read must say so."""

    name_confirmed: bool | None = None
    """Whether the CALLER'S asserted case name matches the resolved cluster's.

    🔴 Added 2026-08-26 for the many-to-one volume-page defect: `430 So.2d 597`
    resolves to *Behe v. Kirkley* while a citing text names *Hiatt v. Vaughn* —
    `citation_map` stores ONE cluster per volume-page key, and cert/writ-denial
    pages host dozens of cases. A resolve that returns the stored cluster
    without confirming the caption is returning a guess with the confidence of
    a lookup.

    None: no asserted name was supplied, or the resolution carries no name to
    compare — UNKNOWN, not confirmed. True: the captions agree under the loose
    both-sides rule AND both sides were actually comparable. False: EITHER they
    disagree — in which case the attribution is NOT RESOLVED and requested text
    has been withheld so no textual check can run against a possibly-different
    case — OR only one party could be compared, in which case the text IS KEPT
    and the checks withhold their ACCUSATION instead.

    ⚠️ AMENDED 2026-09-01. False used to mean only the first of those. A
    half-read caption returned True and retained text, which defeated the
    withholding this field exists for — 21 of 485 clears on the eval corpus,
    one decided by a party shared by 762,569 corpus captions. Consumers must
    branch on `full_text is None` to tell the two Falses apart, or read
    `caption_grade.sides_compared`."""
    caption_grade: "CaptionGrade | None" = None
    """How likely the cited and resolved captions denote the same case, 1–5.

    🔴 ADDED 2026-09-01 because `name_confirmed` was SET IN TWO PLACES AND READ
    BY NONE. The only enforcement was nulling `full_text`, so the choice was all
    the text or none of it — and three checks consume that text without being
    able to see whether the identity was confirmed.

    `sides_compared < 2` is the untunable safety fact. The grade is resolution
    for the reader and gates nothing.
    """

    coverage_gap: bool = False
    """Set when the source answered and had nothing, but the miss cannot be read
    as fabrication. A citation index stores case-START pages only, so a missed
    volume-page pair may be an interior pincite page (which a complete index
    would never hold), or a decision outside the corpus (WL/LEXIS-only, very
    recent, state trial courts) — or fabricated. The index alone cannot
    distinguish these. (Corrected 2026-07-24: an earlier version of this note
    claimed the corpus itself had per-page gaps, citing 122 F.3d 191 / 516
    F.3d 1024 as real-but-absent cites. Those pages are interior pincites; the
    case-start citations 122 F.3d 185/192 and 516 F.3d 1021 are all present.)"""

    ambiguous: bool = False
    """Set when the corpus files two DIFFERENT decisions under the keys a written
    citation may mean, so nothing can say which the brief cites: today, an
    unpadded New Mexico cite whose short and padded keys sit on different clusters
    (`local_store.nm_candidate_keys`). `found` is False. It is not a coverage gap
    and not an absence: the corpus holds the citation twice, not zero times.
    The existence check reads it as UNVERIFIED and never FLAGGED."""

    @property
    def can_support_representational_check(self) -> bool:
        return self.found and bool(self.full_text)

    @property
    def holding_claim_support(self) -> str | None:
        """Why this text cannot support a claim about the HOLDING, or None.

        ⚠️ **A different question from `absence_claim_support`, and a stricter
        one.** "Long enough that a missing quotation means something" is not "long
        enough to judge how a case was characterized" — the second needs the
        court's *reasoning*, not merely enough text for a string search to be
        meaningful.

        **The test is structural rather than a length threshold**: *does the
        retrieved text contain reasoning at all, or only a disposition?* A
        516-character `020lead` entry is a procedural order — it
        says what happened, not why — and adjudicating a brief's characterization
        against it returns a confident verdict from text that cannot support one.
        Length is kept only as a backstop, because it happens to catch the same
        case while the category test is what explains it.

        🔑 **The asymmetry, stated so the current behavior is a choice rather
        than an accident: a false UNVERIFIED costs coverage; a confident wrong
        verdict costs credibility.** Set the gate high and be wrong in the
        direction that is visible and correctable.
        """
        text = self.best_reasoning_text
        if not text:
            return "no source text was retrieved"
        if len(text) < MIN_TEXT_FOR_HOLDING_CLAIM:
            return (
                f"the fullest opinion the corpus holds for this citation is "
                f"{len(text):,} characters — an order or summary rather than a "
                "reasoned opinion, so it cannot show how the case was decided"
            )
        if not _READS_AS_REASONING.search(text):
            return (
                "the retrieved text records a disposition without reasoning — it "
                "says what the court did, not why, so a characterization of its "
                "holding cannot be checked against it"
            )
        return None

    @property
    def best_reasoning_text(self) -> str | None:
        """The sub-opinion most able to answer a holding question.

        **Not the type-rank preference.** Type rank asks "which opinion is the
        court's", which is the right question for provenance and the wrong one
        for sufficiency: on the amended *Thai v. Ashcroft* it prefers a
        516-character `020lead` stub over a 22,550-character `010combined`
        opinion. **A check that reads the stub reasons about a case it cannot
        see.** Longest reasoning-bearing text wins; provenance is reported
        separately by `opinion_provenance`.
        """
        candidates = [(t, m) for t, m in self.sub_opinions] or [
            (self.full_text or "", None)
        ]
        reasoning = [
            (t, m) for t, m in candidates if t and _READS_AS_REASONING.search(t)
        ]
        pool = reasoning or candidates
        if not pool:
            return None

        # ⚠️ Longest-wins alone loses the answer when the longest text is ALSO the
        # one truncation cuts. On *United States v. Pack*, 612 F.3d 341, the
        # `020lead` opinion is 67,893 chars with the disputed language at 54,121 —
        # inside the check's 60,000-char window — while `010combined` is 98,807
        # with the same language at 70,620, outside it. Longest-wins picked the
        # second, the check never saw the sentence, and reported it absent.
        #
        # Flipping to rank-wins re-breaks *Thai v. Ashcroft*, whose `020lead` is a
        # 516-char stub. So: prefer the highest-RANKED opinion that is actually
        # SUBSTANTIVE, and fall back to longest when none is. A stub loses on
        # substance; a real lead opinion wins on provenance.
        substantive = [
            (t, m) for t, m in pool
            if len(t) >= MIN_TEXT_FOR_HOLDING_CLAIM
        ]
        if substantive:
            def _rank(pair):
                _, meta = pair
                return opinion_rank(meta)
            best_rank = min(_rank(x) for x in substantive)
            top = [t for t in substantive if _rank(t) == best_rank]
            return max(top, key=lambda pair: len(pair[0]))[0]
        return max(pool, key=lambda pair: len(pair[0]))[0]

    @property
    def absence_claim_support(self) -> str | None:
        """Why this text cannot carry a *negative* claim, or None if it can.

        ⚠️ **Finding something and failing to find something need different
        evidence, and `can_support_representational_check` only licenses the
        first.** It is `found and bool(full_text)` — any non-empty string. A match
        against a stub is still a real match; a *miss* against a stub is not a
        real absence.

        Two ways the corpus cannot support "this quotation is not in the case":

        1. **The stored text is a stub.** `opinion_text` holds ONE row per
           cluster, and 17.6% of a 200,000-row sample are under 500 characters —
           orders and summaries rather than opinions. Measured: the amended
           *Thai v. Ashcroft* (389 F.3d 967) stores 516 characters, and
           `841 F.2d 398` — a citation in the Gamez brief Beacon actually ran —
           stores 187. A brief quoting either correctly would have been FLAGGED.
        2. **The sub-opinion is unknown or a separate writing.** `opinion_provenance`
           has said this in prose since the 21.6% finding; nothing acted on it.
           A quotation from a dissent is not absent from the case merely because
           the majority text does not contain it.

        The threshold is deliberately crude. **It is a floor below which absence
        is meaningless, not an estimate of completeness** — the corpus cannot
        establish completeness at all, which is why a completeness requirement is not
        satisfiable in the check alone.
        """
        if not self.full_text and not self.sub_opinions:
            return "no source text was retrieved"
        # With the whole case in hand, sufficiency is a property of the SET.
        # A 516-char lead stub beside a 22,550-char combined opinion is a
        # supportable absence claim; the stub alone is not.
        best = max(
            (len(t) for t, _ in self.sub_opinions),
            default=len(self.full_text or ""),
        )
        if best < MIN_TEXT_FOR_ABSENCE_CLAIM:
            return (
                f"the corpus holds only {best:,} characters for this "
                "citation — an order or summary rather than a full opinion, so a "
                "quotation missing from it is not evidence the case does not "
                "contain it"
            )
        if self.sub_opinions:
            # The whole case was consulted, so "which sub-opinion is this" no
            # longer threatens the claim — that objection existed only because
            # one opinion stood in for all of them.
            return None
        from beacon.groundtruth.local_store import is_court_opinion

        if not self.opinion_type:
            return (
                "the corpus did not record which sub-opinion this text is, so it "
                "may be a concurrence or dissent; a quotation from the opinion of "
                "the court would be missing from it for an innocent reason"
            )
        if not is_court_opinion(self.opinion_type):
            return (
                f"the retrieved text is a separate writing ({self.opinion_type}), "
                "not the opinion of the court"
            )
        return None

    @property
    def opinion_provenance(self) -> str:
        """One clause naming what was read, for a finding's basis."""
        if self.sub_opinions:
            # The whole case was consulted, so "which sub-opinion is this" no
            # longer threatens the claim — that objection existed only because
            # one opinion stood in for all of them.
            return None
        from beacon.groundtruth.local_store import is_court_opinion

        if not self.opinion_type:
            return (
                "the sub-opinion this text represents was not recorded by the "
                "corpus, so it may be a concurrence or dissent rather than the "
                "opinion of the court"
            )
        if is_court_opinion(self.opinion_type):
            return f"read against the opinion of the court ({self.opinion_type})"
        return (
            f"read against a SEPARATE WRITING ({self.opinion_type}), not the "
            "opinion of the court"
        )


def _store_is_older(exc: BaseException | None) -> bool:
    """True when a sub-text read failed only because the store has no such table."""
    import sqlite3

    return isinstance(exc, sqlite3.OperationalError) and str(exc).startswith(
        "no such table"
    )


def decided_from_texts(
    text: str | None, subs: list, sub_error: BaseException | None
) -> tuple[int | None, str]:
    """The Decided-line year and state, by the one rule the local paths share.

    `subs` are the sub-opinion texts read (empty when the read failed), and
    `sub_error` the exception that read raised, or None. `decided_year_from_texts`
    is read from `beacon.decided_line` at call time.
    - "read": it returned a year;
    - "none": it returned None and every read worked, or the sub-text read
      failed only because the store is older (no such table);
    - "unread": it raised, or the sub-text read failed otherwise and the main
      text gave no year.
    """
    from beacon.decided_line import decided_year_from_texts

    try:
        year = decided_year_from_texts([t for t, _ in subs] or [text])
    except Exception:  # a head that cannot be read is no evidence
        return None, "unread"
    if year is not None:
        return year, "read"
    if sub_error is None or _store_is_older(sub_error):
        return None, "none"
    return None, "unread"


def _several_decisions(chosen: str | None, others: list[str | None]) -> bool:
    """True when any OTHER decision at the key is not the chosen one's case.

    A missing caption on either side counts as different: nothing shows it is the
    same case. Several decisions that all agree are duplicate clusters of one case.
    """
    return any(not chosen or not o or not names_agree(chosen, o) for o in others)


def _flag_nameless_on_multi_case_key(resolution: Resolution) -> Resolution:
    """A cite with NO name, on a key naming several different decisions, is flagged
    `identity_ambiguous`; nothing is removed.

    A cut-off API page counts too: the decisions it did not return cannot be ruled
    out. A NAMED cite is decided by its name, including on a cut-off page.
    """
    if resolution.found and (resolution.several_decisions or resolution.page_truncated):
        resolution.identity_ambiguous = True
    return resolution


def _apply_name_confirmation(
    resolution: Resolution, asserted_name: str | None
) -> Resolution:
    """Make the caption comparison LOAD-BEARING at the one place resolves pass.

    Volume-page keys are many-to-one and the corpus stores one cluster per
    key, so a caller that knows what the citing text CALLS the case must have
    that name checked — and on disagreement the resolution must abstain from
    the attribution rather than hand back its best candidate with text.
    """
    if asserted_name is None:
        return _flag_nameless_on_multi_case_key(resolution)
    if not resolution.found:
        return resolution
    resolved_name = resolution.authority.case_name if resolution.authority else None
    if not resolved_name:
        return resolution  # nothing to compare: UNKNOWN, never confirmed
    resolution.caption_grade = grade_captions(asserted_name, resolved_name)
    if names_agree(asserted_name, resolved_name):
        # ⭐ THE ASYMMETRY.
        #
        # `names_agree` SKIPS a side it cannot read, so a half-read caption
        # clears on its other half with one party never compared — 21 of 485
        # clears on the eval corpus, one decided by a party shared by 762,569
        # corpus captions.
        #
        # 🔑 The answer is NOT to withhold the text. All 21 are correct
        # resolves, and withholding costs 4.3% of quotation coverage — Erie at
        # 44,782 chars, Chevron at 57,218 — to close a hole with no observed
        # harm.
        #
        # A quotation check against unconfirmed text is ASYMMETRIC:
        #   FOUND     -> still evidence the language appears at this citation
        #   NOT FOUND -> no evidence at all, and it is reported AGAINST a brief
        #
        # So the text is kept and the ACCUSATION is withheld. `name_confirmed`
        # stays False when only one side was comparable, and the checks that
        # consume the text now read it.
        resolution.name_confirmed = both_sides_readable(asserted_name, resolved_name)
        return resolution
    resolution.name_confirmed = False
    had_text = bool(resolution.full_text) or bool(resolution.sub_opinions)
    # ⛔ The text of the WRONG case must not reach a textual check: verifying a
    # quotation against *Behe* when the brief cites *Hiatt* manufactures a
    # false "quotation not found" — the false-accusation direction.
    resolution.full_text = None
    resolution.sub_opinions = []
    resolution.opinion_type = None
    resolution.unavailable_reason = (
        f"NOT RESOLVED: the corpus's case at this citation is "
        f"{resolved_name!r}, but the citing text names {asserted_name!r}. "
        "Volume-page keys are many-to-one (cert- and writ-denial pages host "
        "dozens of cases per page) and the corpus stores one cluster per key, "
        "so WHICH case sits at this citation could not be settled"
        + (
            "; its opinion text was therefore withheld rather than checked "
            "against a possibly different case"
            if had_text
            else ""
        )
        + ". This is not evidence the citation is fabricated — verify it "
        "directly."
    )
    return resolution


class GroundTruthSource(ABC):
    """A source of authoritative legal text."""

    name: str

    def corpus_version(self) -> dict[str, object]:
        """Identify the corpus this source answered from.

        ⚠️ **Every abstention Beacon emits reads "absent from an incomplete
        corpus" — a statement that means nothing without naming WHICH corpus.**
        The audit record logged only `self.name`, a bare string, so a record said
        "checked against CourtListener" and could not say which CourtListener. A
        re-run six months later against a grown corpus produces different results
        with nothing to explain the difference.

        This is the reproducibility property, recorded at the one place it has to
        be. Sources that genuinely cannot
        identify a snapshot say so rather than returning something plausible.
        """
        return {"source": self.name, "snapshot": "unidentified"}

    def search_provenance(self) -> str | None:
        """Where topical SEARCH is answered from, stated for the record.

        🔴 The defect this exists for: with a local store attached and
        `local_authoritative=True`, `corpus_version()` names a snapshot — and
        `search()` still goes to the live API, which that flag never governed.
        Two runs of the same brief on different days can then differ while
        carrying identical provenance headers: the record asserts a
        reproducibility the search path does not have.

        None means the search population IS bound to `corpus_version()` (or
        the source cannot search at all) and there is nothing to disclaim. A
        non-None statement is emitted VERBATIM as a document-scoped finding by
        the adverse-authority check, so the split — which half of the run the
        snapshot covers — appears in the record itself, not in a code comment.
        """
        return None

    @abstractmethod
    async def resolve(
        self,
        citation: str,
        *,
        need_text: bool = False,
        asserted_name: str | None = None,
    ) -> Resolution:
        """Resolve a citation. Never raises on a miss — returns found=False.

        `asserted_name` is what the CITING TEXT calls the case, when the
        caller knows it. Supplying it makes the caption comparison
        load-bearing: on disagreement the resolution reports
        `name_confirmed=False`, withholds opinion text, and states NOT
        RESOLVED — because volume-page keys are many-to-one and an
        unconfirmed resolve is a guess with the confidence of a lookup."""

    async def search(
        self,
        query: str,
        *,
        jurisdiction: str | None = None,
        limit: int = 10,
    ) -> list[Authority]:
        """Topical search for authorities matching a legal proposition.

        Required by adverse-authority-omission, which must look for authority the
        brief did *not* cite — a search problem, not a lookup problem. Sources
        that cannot search return an empty list, and the check degrades to
        UNVERIFIED rather than silently reporting "no adverse authority found."
        """
        return []

    @property
    def supports_search(self) -> bool:
        return type(self).search is not GroundTruthSource.search


def _retry_after_seconds(value: str | None) -> float | None:
    """A `Retry-After` in seconds, or None when absent or not a number of seconds."""
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


class _LedgerTransport(httpx.AsyncBaseTransport):
    """The network transport of the client CourtListenerSource builds for itself, counted.

    Every HTTP request that leaves this machine through it takes one slot in the
    CourtListener ledger first (`courtlistener_quota.account`), retries included, so one
    count covers every process on this machine that uses the same ledger. A request the
    ledger refuses is not sent: the lookup reads NOT CHECKED (W-S1a, W-S1b), never FLAGGED.
    A 429's `Retry-After` is written to the ledger, so other processes wait for it too.

    The slot is taken here and not in `_request`, so only a request that really leaves
    takes one: an injected client (a test's stub, or a recorded replay) never reaches this
    transport, and a local-store answer or a cached opinion sends nothing. `_RateLimiter`
    still spaces this source's requests; the ledger adds the shared hour and day.
    """

    def __init__(self, inner: httpx.AsyncBaseTransport | None = None) -> None:
        self._inner = inner if inner is not None else httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        # `account` may sleep to space requests and takes a file lock, so it runs in a
        # worker thread, never on the event loop.
        try:
            await asyncio.to_thread(courtlistener_quota.account)
        except courtlistener_quota.QuotaStop as exc:
            raise GroundTruthUnavailable(courtlistener_quota.stop_text(exc)) from exc
        response = await self._inner.handle_async_request(request)
        if response.status_code == 429:
            wait = _retry_after_seconds(response.headers.get("Retry-After"))
            if wait is not None:
                await asyncio.to_thread(courtlistener_quota.record_server_wait, wait,
                                        str(request.url.copy_with(query=None)))
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


class _RateLimiter:
    """Minimum-interval throttle. CourtListener is a free nonprofit service;
    Beacon should not be the reason its rate limits tighten."""

    def __init__(self, min_interval: float) -> None:
        self._min_interval = min_interval
        self._last = 0.0
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            elapsed = time.monotonic() - self._last
            if elapsed < self._min_interval:
                await asyncio.sleep(self._min_interval - elapsed)
            self._last = time.monotonic()


#: 🔴 THE CAP. Caption disambiguation "is not a leniency change" because the
#: comparison is untouched and only the candidate set is completed. That is true
#: on a small page and FALSE on a large one, and the difference is measurable.
#:
#: `names_agree` is permissive by design — disagreement is strong evidence,
#: agreement is weak — so among many candidates an UNRELATED caption can be the
#: only one that "agrees", and resolving to it converts a correct FLAG into a
#: false CLEAR against the wrong case.
#:
#: Measured 2026-09-03: 250 real case names from the eval corpus tested against
#: 12 sampled pages in each size band, counting how often a name unrelated to
#: the page matched EXACTLY ONE claimant and would therefore have resolved:
#:
#:     claimants   spurious single match
#:      2 – 3        0.00%   (3,000 trials)
#:      4 – 9        0.00%   (3,000 trials)
#:     10 – 29       8.67%
#:     30 – 99       9.30%
#:    100 – 400     16.33%
#:
#: So the rule is applied only where it was measured to be safe. Above the cap
#: the map's own choice stands — today's behavior — and the finding still
#: reports how many decisions the page carries, so the accusation keeps the
#: larger denominator without the resolution taking the risk.
#:
#: ⚠️ Cost is small and known: of the 1,093 multi-claimant keys in the labelled
#: evaluation set, 991 carry 2 claimants and about 21 carry more than 8.
#: The corpus's largest page carries 400.
MAX_CLAIMANTS_FOR_DISAMBIGUATION = 9


def resolve_cache_key(
    citation: str, need_text: bool, asserted_name: str | None
) -> tuple[str, bool, str | None]:
    """The key under which a resolution is cached.

    ⚠️ A TUPLE, NOT A JOINED STRING. This was
    `f"{citation}|{need_text}|{asserted_name}"` until 2026-09-03, when a
    review observed that a delimiter-joined key is not injective: a pipe
    inside any field can MOVE A FIELD BOUNDARY and build the same string as a
    different triple —

        ("172 F.3d 867",                         False, "Ayers v. Hilliard|True|X")
        ("172 F.3d 867|False|Ayers v. Hilliard", True,  "X")

    both join to `172 F.3d 867|False|Ayers v. Hilliard|True|X`.

    🔑 NOTHING WAS EVER WRONG. Neither of those is an input this system can
    receive; no reporter citation or case caption contains a pipe. The reason to
    change it was never that a bug existed — it is that a cache which can serve
    one question's answer to ANOTHER is a correctness bug rather than a
    performance one, the third field is free text lifted from a brief, and a
    tuple cannot collide at all. The next field to join this key may not be as
    safe as these three happened to be, and with a tuple that reasoning does not
    have to be done again.

    ⭐ It is a named function so the property is testable AS A PROPERTY OF THE
    KEY. A test routed through `resolve()` could only exercise it with a
    pipe-bearing citation — an input already argued to be impossible — which
    would protect a scenario that cannot happen instead of the invariant that
    matters.
    """
    return (citation, need_text, asserted_name)


def _parse_form(s: str) -> str:
    """The form of a citation the existence check PARSES; messages keep the citation as written.

    An earlier run declined 348 citations as "does not parse" only because (A) a line break or doubled
    space sat inside them (``182 F. Supp.\n3d 220``) or (B) the series ordinal was spaced (``163 F. 3d 1000``).
    The (B) pattern is taken verbatim from the measurement script, so the measurement and the fix cannot
    drift apart; a test asserts they accept the same population. Applied in ``_precheck`` ONLY: the name
    binder and the adverse-authority check call ``normalize_citation`` on the raw string and are unchanged.
    """
    s = " ".join(s.split())
    return re.sub(r"\b(F|P|So|S\.W|N\.E|N\.W|A|S\.E)\.\s+(\d(?:d|th))\b", r"\1.\2", s)


#: How long a CourtListener response may take once connected, by default. Raised from 20 s on
#: 2026-12-06 (decisions, "Product CourtListener timeout: 60 s default, user-configurable"): a
#: lookups-on Word run lost two citations to read timeouts at 20 s.
DEFAULT_READ_TIMEOUT_S = 60.0
#: The bounds a user may set with TIMEOUT_ENV, in seconds. Any other value, or one that is
#: not a number, stops the run before any lookup, as an invalid BEACON_NETWORK does.
MIN_READ_TIMEOUT_S = 5.0
MAX_READ_TIMEOUT_S = 300.0
#: Connecting stays short, so an unreachable host still fails fast (or the read timeout, if lower).
CONNECT_TIMEOUT_S = 10.0
TIMEOUT_ENV = "BEACON_COURTLISTENER_TIMEOUT"


class TimeoutSettingInvalid(netpolicy.NetworkSettingInvalid):
    """TIMEOUT_ENV is set but is not a number from MIN to MAX. A subclass of the invalid
    BEACON_NETWORK error, so every place that stops a run for that setting stops it for
    this one, with one line, before anything is sent."""


def read_timeout_setting() -> tuple[float, str]:
    """The read timeout in seconds, and where it came from: "default" or "environment".
    Raises `TimeoutSettingInvalid` for any other value. Read at every call."""
    raw = os.environ.get(TIMEOUT_ENV)
    if raw is None or not raw.strip():
        return DEFAULT_READ_TIMEOUT_S, "default"
    try:
        value = float(raw)
    except ValueError:
        value = float("nan")
    if not (MIN_READ_TIMEOUT_S <= value <= MAX_READ_TIMEOUT_S):  # NaN fails this too
        raise TimeoutSettingInvalid(
            f"{TIMEOUT_ENV} must be a number of seconds from {MIN_READ_TIMEOUT_S:g} to "
            f"{MAX_READ_TIMEOUT_S:g} (unset means {DEFAULT_READ_TIMEOUT_S:g}); got {raw!r}"
        )
    return value, "environment"


def courtlistener_timeout() -> httpx.Timeout:
    """The timeout every CourtListener request in the product uses."""
    read, _ = read_timeout_setting()
    return httpx.Timeout(read, connect=min(CONNECT_TIMEOUT_S, read))


def timeout_sentence() -> str:
    """doctor's line, naming the setting's source. An invalid setting raises."""
    read, source = read_timeout_setting()
    if source == "environment":
        return f"CourtListener timeout: {read:g} s (from {TIMEOUT_ENV})"
    return f"CourtListener timeout: {read:g} s (the default; set {TIMEOUT_ENV} to change it)"


class CourtListenerSource(GroundTruthSource):
    """Free public citation ground truth.

    Retrieved text is held in a bounded in-memory cache for the life of the
    process and never written to disk. Beacon is not a shadow store: it fetches
    what a check needs, uses it, and lets it go.
    """

    name = SOURCE_NAME

    def __init__(
        self,
        api_token: str | None = None,
        *,
        client: httpx.AsyncClient | None = None,
        min_interval: float = 1.1,
        cache_size: int = 256,
        max_backoff: float = 20.0,
        on_throttle: Callable[[str, float, int], None] | None = None,
        opinion_cache_dir: str | os.PathLike[str] | None = None,
        prefer_citation_lookup: bool = False,
        local_store: LocalOpinionStore | None = None,
        local_authoritative: bool = False,
    ) -> None:
        self._token = api_token
        self._client = client
        self._owns_client = client is None
        self._limiter = _RateLimiter(min_interval)
        self._cache: dict[tuple[str, bool, str | None], Resolution] = {}
        self._cache_size = cache_size
        self.max_backoff = max_backoff
        self.on_throttle = on_throttle
        self._prefer_citation_lookup = prefer_citation_lookup
        self._local_store = local_store
        #: True only when `shipped_source` opened the store for this source; then
        #: `aclose` closes it. A store the caller passed in stays the caller's.
        self._owns_local_store = False
        #: When True, a citation absent from the local store is treated as not
        #: found, with no API fallback — fully offline. Sound only when the local
        #: corpus is complete for the citations in play (it covers essentially all
        #: published US case law). When False, a local miss falls through to the
        #: API, so the store is an accelerator and the API a backstop.
        self._local_authoritative = local_authoritative
        self._opinion_cache = (
            Path(opinion_cache_dir)
            if opinion_cache_dir
            else Path(os.environ.get("BEACON_OPINION_CACHE", str(legacy_names.opinion_cache())))
            .expanduser()
        )
        #: Count of opinion-text fetches that actually hit the network (cache
        #: misses). The daily quota is spent only on these, so a caller that
        #: needs to stay under it — a corpus pre-warm, say — watches this rather
        #: than the total call count.
        self.opinion_fetches = 0
        #: Set when a request got a 429 on its last retry. Every later request on
        #: this source is refused without being sent.
        self._rate_limited = False
        self._rate_limit_retries = 4
        #: Count of requests refused because `_rate_limited` was set. Starts at 0.
        self.skipped_after_rate_limit = 0

    @property
    def has_token(self) -> bool:
        return bool(self._token)

    def is_opinion_cached(self, opinion_id: int) -> bool:
        # The text and its type; a text cached without its type is fetched again.
        return (self._cached_opinion_path(opinion_id).exists()
                and self._cached_type_path(opinion_id).exists())

    async def __aenter__(self) -> CourtListenerSource:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
        if self._owns_local_store and self._local_store is not None:
            self._local_store.close()
            self._owns_local_store = False

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=courtlistener_timeout(),
                headers={"User-Agent": netpolicy.user_agent()},
                transport=_LedgerTransport(),
            )
        return self._client

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Token {self._token}"} if self._token else {}

    async def _request(
        self, method: str, url: str, *, retries: int = 4, **kwargs: Any
    ) -> httpx.Response:
        """Issue a throttled request, backing off on 429.

        CourtListener rate-limits the citation-lookup endpoint to roughly 60
        requests per minute. Exceeding it returns 429, which surfaces through
        Beacon's fail-closed path as UNVERIFIED — the safe outcome, but one that
        silently measures nothing if it happens across a whole corpus. Honor
        Retry-After rather than treating throttling as an outage.
        """
        # Network off wins over everything, including the rate-limit stop below:
        # nothing is resolved, no client is built and nothing is sent.
        if not netpolicy.lookups_enabled():
            raise GroundTruthUnavailable(netpolicy.NETWORK_OFF)
        if self._rate_limited:
            self.skipped_after_rate_limit += 1
            raise GroundTruthUnavailable(
                netpolicy.RATE_LIMITED.format(retries=self._rate_limit_retries)
            )

        response: httpx.Response | None = None
        for attempt in range(retries + 1):
            await self._limiter.acquire()
            response = await self._get_client().request(method, url, **kwargs)
            if response.status_code != 429:
                return response
            if attempt == retries:
                # The first final 429 goes back to the caller. Every later
                # request on this source is refused unsent.
                self._rate_limited = True
                self._rate_limit_retries = retries
                return response
            retry_after = response.headers.get("Retry-After")
            try:
                delay = float(retry_after) if retry_after else 2.0 * (2**attempt)
            except ValueError:
                delay = 2.0 * (2**attempt)
            delay = min(delay, self.max_backoff)
            # Announce it. A silent multi-minute sleep inside a verification run
            # is indistinguishable from a hang, and during a corpus evaluation it
            # quietly turns a measurement into a stall.
            if self.on_throttle is not None:
                self.on_throttle(url, delay, attempt + 1)
            await asyncio.sleep(delay)
        assert response is not None
        return response

    async def resolve(
        self,
        citation: str,
        *,
        need_text: bool = False,
        asserted_name: str | None = None,
    ) -> Resolution:
        # ⚠️ asserted_name is part of the key: the SAME citation with a
        # different asserted caption is a different question, and serving one
        # answer for both would let a cached confirmation clear a mismatch.
        cache_key = resolve_cache_key(citation, need_text, asserted_name)
        if cached := self._cache.get(cache_key):
            return cached

        try:
            # asserted_name reaches the LOCAL path so a caption can choose among
            # the decisions a reporter page carries. It is already part of the
            # cache key above, so this cannot serve one caption's answer to
            # another's question.
            resolution = await self._resolve_uncached(
                citation, need_text=need_text, asserted_name=asserted_name
            )
        except netpolicy.NetworkSettingInvalid:
            # An invalid setting is a usage error, never a lookup failure: it
            # must stop the run rather than read as "the source was unreachable".
            raise
        except GroundTruthUnavailable as exc:
            # Fail closed. The `unreachable` prefix is load-bearing: the
            # existence check reads it to tell a source that was NOT ASKED from
            # one that answered no (checks/citation_existence.py).
            resolution = Resolution(
                found=False,
                unavailable_reason=f"ground truth unreachable: {exc}",
            )
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            # Fail closed. A retrieval failure is never a pass.
            resolution = Resolution(
                found=False,
                unavailable_reason=f"ground truth unreachable: {self._refusal_words(exc)}",
            )

        # Applied BEFORE caching so the confirmed/withheld state is what the
        # keyed entry holds — the key carries asserted_name, so entries for
        # different captions never share an object.
        resolution = _apply_name_confirmation(resolution, asserted_name)

        if len(self._cache) >= self._cache_size:
            self._cache.pop(next(iter(self._cache)))
        self._cache[cache_key] = resolution
        return resolution

    def corpus_version(self) -> dict[str, object]:
        """The local store's actual contents, or an explicit "live API" marker.

        The API path cannot be pinned: CourtListener changes under us and offers
        no snapshot identifier. Saying `"live"` with the date is the honest
        answer; inventing a version would be worse than admitting there is none.
        """
        if self._local_store is None:
            return {
                "source": self.name,
                "snapshot": "live-api",
                "reproducible": False,
                "note": (
                    "Resolved against the live CourtListener API, which offers no "
                    "snapshot identifier. Results are NOT reproducible from this "
                    "record alone."
                ),
            }
        # ⚠️ Identity, not inventory — and it must be INSTANT. The first version
        # called `stats()`, which runs three COUNT(*) over 10M rows and took over
        # seven minutes. That would have turned a 0.2s, $0.00 verification into a
        # seven-minute one on every run: a provenance field that degrades the
        # product it documents is not worth having.
        #
        # Size and mtime identify a snapshot uniquely and cost one stat(2) call.
        # Row counts are for humans and belong in `beacon-verify doctor`, not on
        # the hot path.
        version: dict[str, object] = {
            "source": self.name,
            "snapshot": "local-store",
            "reproducible": True,
        }
        path = getattr(self._local_store, "_path", None)
        if path is None:
            version["store"] = "path unavailable"
            return version
        try:
            stat = Path(path).stat()
        except OSError:
            version["store"] = "unreadable"
            return version
        version["store_bytes"] = stat.st_size
        version["store_mtime"] = datetime.fromtimestamp(
            stat.st_mtime, tz=UTC
        ).isoformat()
        # The snapshot id goes beside every result, not only beside
        # baselines. Reads a cached manifest, so it stays on the hot path;
        # a stale sidecar yields `snapshot_id: None` rather than a wrong id,
        # and `snapshot_stale` says the comparison is not valid.
        from beacon.groundtruth.local_store import snapshot_manifest

        try:
            manifest = snapshot_manifest(path)
        except OSError:
            manifest = {"snapshot_id": None, "stale": True}
        version["snapshot_id"] = manifest.get("snapshot_id")
        version["snapshot_stale"] = manifest.get("stale", True)
        if manifest.get("stale"):
            version["reproducible"] = False
            version["note"] = (
                "the corpus snapshot could not be identified, so this result "
                "cannot be compared against any other run (§6)"
            )
        # 🔴 `reproducible: True` above covers RESOLUTION and TEXT only.
        # `search()` has no local branch — it answers from the live API even
        # with the store attached — so the honest live-api statement, which was
        # reachable only in the no-store case, must ship alongside the snapshot
        # rather than be displaced by it. Found when a rendered record tied a
        # live-API search population to a snapshot id (2026-08-26).
        version["search"] = {
            "source": "live-api",
            "reproducible": False,
            "note": (
                "Topical search is answered by the live CourtListener API, "
                "which offers no snapshot identifier. The search population "
                "is bound to the run date, not to snapshot_id."
            ),
        }
        return version

    def printed_caption_heads(self, cluster_id: int | None) -> list[str]:
        """The opinion's own opening text, for the name check's R-PC rule.

        Empty on the API path (no store, or no cluster id): the rule then
        cannot fire and a name flag stands, which is the safe direction.
        """
        if self._local_store is None or cluster_id is None:
            return []
        return self._local_store.printed_caption_heads(cluster_id)

    def search_provenance(self) -> str:
        """The live-API search population, disclaimed — see the base docstring.

        Stated by the SOURCE because only the source knows which of its paths
        the snapshot covers; the check reports it verbatim, the exporter
        renders it verbatim, and no layer in between is allowed to compose a
        reproducibility claim of its own.
        """
        if self._local_store is not None:
            return (
                "The candidate search was answered by the live CourtListener "
                "API on the run date; the API offers no snapshot identifier, "
                "so the SEARCH POPULATION is bound to the run date and is NOT "
                "reproducible from the corpus snapshot named in this record. "
                "Citation resolution and the opinion texts adjudicated WERE "
                "read from the local snapshot and are bound to it."
            )
        return (
            "The candidate search was answered by the live CourtListener API "
            "on the run date; the API offers no snapshot identifier, so the "
            "search population is bound to the run date and is not "
            "reproducible from this record."
        )

    async def _resolve_uncached(
        self, citation: str, *, need_text: bool, asserted_name: str | None = None
    ) -> Resolution:
        # Local store first — offline and unmetered. It resolves existence and
        # metadata from the bulk citations + clusters tables and, once opinions
        # are loaded, supplies text too, all without an API call.
        if self._local_store is not None:
            local = self._resolve_local(
                citation, need_text=need_text, asserted_name=asserted_name
            )
            if local is not None:
                return local

        # Resolution goes through the search endpoint regardless of whether a
        # token is held. citation-lookup is CourtListener's own parser and is
        # marginally better on malformed input, but it is metered far more
        # tightly, and the quota is worth spending on opinion TEXT — which
        # nothing else can supply — rather than on resolution, which
        # `citation:("...")` answers exactly.
        if self._prefer_citation_lookup and self._token:
            resolution = await self._lookup_by_citation(citation)
        else:
            resolution = await self._search_by_citation(citation)

        if not resolution.found or not need_text:
            return resolution

        if not self._token:
            resolution.unavailable_reason = (
                "opinion text requires a CourtListener API token "
                "(free with any account; set COURTLISTENER_API_TOKEN). "
                "Existence confirmed; textual claims cannot be verified."
            )
            return resolution

        if resolution.opinion_id:
            await self._read_court_opinion(resolution)
            if not resolution.full_text:
                resolution.unavailable_reason = "opinion record carried no text body"
            elif is_court_opinion(resolution.opinion_type):
                # D, the opinion's own Decided line, by the rule the store path uses. Only
                # the court's own opinion: a dissent or concurrence kept because none of the
                # first MAX_OPINIONS_READ was the court's is not read for the year. Before
                # this, D was never set in API mode, so every year read UNVERIFIED
                # (decisions 2026-12-06, "green must work with API lookups").
                resolution.decided_year, resolution.decided_line = decided_from_texts(
                    resolution.full_text, [], None
                )
        return resolution

    async def _read_court_opinion(self, resolution: Resolution) -> None:
        """Set `full_text`, `opinion_type` and `opinion_id` to the opinion of the court.

        The API lists a cluster's sub-opinions in its own order, which can put a
        dissent first (see `Resolution.opinion_ids`). Each listed opinion is read
        in that order until one is the court's own (`is_court_opinion`); later ones
        are not fetched, so a cluster whose first opinion is the court's costs one
        text fetch, as before. When none of the first MAX_OPINIONS_READ is the
        court's, the first text read is kept with its type, so the absence and
        provenance gates name it as a separate writing or an unknown one.
        """
        ids = resolution.opinion_ids or [resolution.opinion_id]
        first: tuple[int, str, str | None] | None = None
        for opinion_id in ids[:MAX_OPINIONS_READ]:
            text, opinion_type = await self._fetch_opinion(opinion_id)
            if not text:
                continue
            if is_court_opinion(opinion_type):
                resolution.full_text, resolution.opinion_type = text, opinion_type
                resolution.opinion_id = opinion_id
                return
            if first is None:
                first = (opinion_id, text, opinion_type)
        if first is not None:
            resolution.opinion_id, resolution.full_text, resolution.opinion_type = first

    def _resolve_local(
        self, citation: str, *, need_text: bool, asserted_name: str | None = None
    ) -> Resolution | None:
        """Resolve against the local bulk store, or None to fall through to the API.

        Short forms and non-citations are handled the same way the API path
        handles them — a determination, not a fall-through. A genuine miss returns
        a not-found Resolution when the store is authoritative, or None (fall
        through to the API) when it is only an accelerator.
        """
        assert self._local_store is not None
        early, base = self._precheck(citation)
        if early is not None:
            return early

        # `lookup` is the citation the store is asked about; `base` stays the
        # citation as written, for the reader. They differ only for an unpadded
        # New Mexico cite, which may mean either of two store keys.
        lookup = base
        candidates = nm_candidate_keys(canonical_key(base))
        if len(candidates) == 2:
            short_hit, padded_hit = (self._local_store.resolve(k) for k in candidates)
            if short_hit and padded_hit and short_hit.cluster_id != padded_hit.cluster_id:
                return Resolution(
                    found=False,
                    ambiguous=True,
                    unavailable_reason=(
                        f"{base} is written without zero padding, and the CourtListener "
                        "corpus files two different decisions under its padded and "
                        "unpadded forms, so veriph.ai cannot tell which one the brief "
                        "means. Existence is not confirmed; check this citation directly."
                    ),
                )
            # One present: that one. Both on one decision, or neither: the padded
            # key, which is also where a miss reads its neighbourhood.
            lookup = candidates[0] if (short_hit and not padded_hit) else candidates[1]

        hit = self._local_store.resolve(lookup)

        # 🔑 A VOLUME-AND-PAGE KEY CAN NAME SEVERAL DECISIONS, and `citation_map`
        # holds exactly one. Measured 2026-09-02 over the 7,967 keys the
        # labelled evaluation set resolves: 1,093 keys are claimed by more than one
        # cluster and 152 of those are genuinely different decisions on one page
        # — one page carries 24 dispositions and another 42.
        #
        # ⭐ THIS IS NOT A LENIENCY CHANGE, which is why it needs no worst-input
        # case. The comparison is untouched; the CANDIDATE SET is completed.
        # Today the brief is checked against the one caption the store happens
        # to hold; with the claims table it is checked against every decision on
        # the page, so "none of 42 captions matches" is strictly stronger
        # evidence of a wrong name than "the one we hold does not match" — the
        # same verdict on a larger denominator.
        claimants = (
            self._local_store.claimants(lookup) if (asserted_name and hit is not None) else []
        )
        if 1 < len(claimants) <= MAX_CLAIMANTS_FOR_DISAMBIGUATION:
            agreeing = [
                c for c in claimants
                if c.case_name and names_agree(asserted_name or "", c.case_name)
            ]
            if len(agreeing) == 1 and agreeing[0].cluster_id != hit.cluster_id:
                # The brief names a decision on this page that the map does not
                # hold. Exactly one — several agreeing means duplicate clusters
                # for one case, where the map's choice is already right and
                # switching would only churn.
                hit = agreeing[0]
        if hit is None:
            if self._local_authoritative:
                # Absence here is not, by itself, proof of fabrication — but not
                # for the reason a prior version of this comment gave. (That
                # version claimed the corpus had per-page gaps, citing 122 F.3d
                # 191 and 516 F.3d 1024 as real-but-absent; those are interior
                # pincite pages, which a citation index never stores, and the
                # case-start cites 122 F.3d 185/192 and 516 F.3d 1021 are all
                # present. Corrected 2026-07-24.) The real ambiguity: a missed
                # volume-page pair may be a pincite-page reference, or a
                # decision genuinely outside the corpus (WL/LEXIS-only, very
                # recent, state trial courts) — or fabricated. The index alone
                # cannot distinguish these cases, so the miss is reported as
                # unconfirmed rather than as a fabrication flag. Whether a
                # well-formed full citation missing from a near-complete
                # case-start index should escalate beyond UNVERIFIED is a
                # product decision.
                if is_wl_citation(base):
                    # A Westlaw cite has no volume-page pair, so the pincite
                    # reasoning below does not apply — and coverage is materially
                    # thinner here than for reporter citations. The corpus holds
                    # ~1.27M WL entries against a far larger universe of
                    # unpublished decisions, so a miss is weak evidence. Reported
                    # as unconfirmed with the coverage named, never as fabrication:
                    # unpublished decisions are exactly where a fabricated cite is
                    # most likely AND where the index is least complete, and
                    # conflating those is the Princeton false-accusation error.
                    return Resolution(
                        found=False,
                        coverage_gap=True,
                        unavailable_reason=(
                            f"{base} is an unpublished (Westlaw) citation and was "
                            "not found in the CourtListener corpus. Coverage of "
                            "unpublished decisions is partial — absence is weak "
                            "evidence here and does not establish fabrication. "
                            "**Existence could not be confirmed; verify this "
                            "citation directly.**"
                        ),
                    )
                # WHICH KIND of miss. A populated reporter+volume means the
                # corpus covers this vintage and simply does not hold this cite;
                # an empty one means the corpus cannot speak to it at all.
                # Without this the fabricated-citation and withheld-real-citation
                # strata produce identical output — measured 2026-08-21, 14 and
                # 13 items, all ABSTAIN — and a reader cannot tell "strike this"
                # from "go check Westlaw".
                nb = self._local_store.neighbourhood_count(lookup)
                if nb is None:
                    where = (
                        "veriph.ai could not determine whether the corpus covers "
                        "this reporter and volume at all."
                    )
                elif nb == 0:
                    where = (
                        "⚠️ The corpus holds NO citations in this reporter and "
                        "volume, so it cannot speak to this citation either way. "
                        "This is a gap in veriph.ai's coverage, NOT a signal about "
                        "the citation — check it in Westlaw or Lexis."
                    )
                else:
                    where = (
                        f"The corpus holds {nb:,} other citations in this "
                        "reporter and volume, so it does cover this vintage and "
                        "does not hold this one. That is worth checking directly "
                        "— but a citation index stores case-start pages, so an "
                        "interior pincite would also miss."
                    )
                return Resolution(
                    found=False,
                    coverage_gap=True,
                    neighbourhood=nb,
                    unavailable_reason=(
                        f"{base} was not found in the CourtListener corpus. A "
                        "citation index stores case-start pages, so this page may "
                        "be an interior pincite, or the decision may be outside "
                        "the corpus (unpublished, very recent, or commercial-"
                        "database-only) — absence alone does not establish "
                        f"fabrication, and existence could not be confirmed. {where}"
                    ),
                )
            return None  # accelerator mode: let the API have a look

        authority = Authority(
            citation=base,
            case_name=hit.case_name,
            year=hit.year,
            treatment=TreatmentStatus.UNKNOWN,
            source_uri=f"{WEB_ROOT}/opinion/{hit.cluster_id}/",
            retrieved_from=SOURCE_NAME,
        )
        resolution = Resolution(found=True, authority=authority, cluster_id=hit.cluster_id)
        resolution.caption_text_chars = hit.caption_text_chars
        resolution.claimant_count = len(claimants) or None
        if asserted_name is None:
            # R-P: a nameless resolve, which is how the existence check asks, still
            # hands back EVERY decision on the page, so the page rule
            # (`CitationExistenceCheck._read_page`) runs on the local path as it does on
            # the API's. The claims table is complete for a key, so nothing is cut off.
            # `claimant_count` is left as it was: this completes a candidate set and
            # changes no count anyone already reads.
            page = self._local_store.claimants(lookup)
            if len(page) > 1:
                page.sort(key=lambda c: c.cluster_id != hit.cluster_id)
                resolution.page_candidates = [
                    Authority(
                        citation=base,
                        case_name=c.case_name,
                        year=c.year,
                        treatment=TreatmentStatus.UNKNOWN,
                        source_uri=f"{WEB_ROOT}/opinion/{c.cluster_id}/",
                        retrieved_from=SOURCE_NAME,
                    )
                    for c in page
                ]
                resolution.page_count = len(page)
                resolution.page_truncated = False
        if asserted_name is None and need_text:
            # A nameless cite asks nothing of the claimants above, so read them
            # here, only to know whether the key names several different decisions.
            resolution.several_decisions = _several_decisions(
                hit.case_name,
                [c.case_name for c in self._local_store.claimants(lookup)
                 if c.cluster_id != hit.cluster_id],
            )
        try:
            resolution.year_evidence = self._local_store.year_evidence(hit.cluster_id)
        except Exception:  # an older store has no evidence table: None, never a guess
            resolution.year_evidence = None
        if need_text:
            text = self._local_store.opinion_text(hit.cluster_id)
            # Every sub-opinion, so a negative claim can consult the whole case.
            # Older corpora have no `opinion_texts` table; an empty list there is
            # "unknown", and the absence gate treats it that way.
            sub_error: Exception | None = None
            try:
                resolution.sub_opinions = self._local_store.opinion_texts(hit.cluster_id)
            except Exception as exc:
                resolution.sub_opinions = []
                sub_error = exc
            resolution.decided_year, resolution.decided_line = decided_from_texts(
                text, resolution.sub_opinions, sub_error
            )
            try:
                resolution.sibling_clusters = self._local_store.sibling_clusters(
                    hit.cluster_id
                )
            except Exception:
                resolution.sibling_clusters = []
            if text:
                resolution.full_text = text
                resolution.opinion_type = self._local_store.opinion_type(hit.cluster_id)
            else:
                resolution.unavailable_reason = (
                    f"{base} exists in the local corpus but its opinion text is not "
                    "loaded; the characterization was not checked."
                )
        return resolution

    def _precheck(self, citation: str) -> tuple[Resolution | None, str | None]:
        """Guards every resolution path must apply. Returns (early_result, base).

        **Three resolution paths existed and only two carried these guards.** The
        third — `_lookup_by_citation` — turned an unresolved Westlaw cite into a
        BLOCKING fabrication finding against a real unpublished decision, and had
        no short-form or statute guard at all. Found 2026-08-10. The
        guards live here so that adding a fourth path cannot silently omit them.
        """
        base, is_short_form = normalize_citation(_parse_form(citation))
        if is_short_form:
            return Resolution(
                found=False,
                not_applicable=True,
                unavailable_reason=(
                    f"{citation!r} is a short-form citation referring back to a full "
                    "citation earlier in the document. It carries no volume-page pair "
                    "of its own and cannot be resolved in isolation; it is not "
                    "evidence of fabrication."
                ),
            ), None
        if base is None:
            kind = law_citation_kind(citation)
            if kind is not None:
                return Resolution(
                    found=False,
                    coverage_gap=True,
                    unavailable_reason=(
                        f"{citation!r} is a {kind}. veriph.ai's ground truth is "
                        "CourtListener, which holds case law only; the citation "
                        "index contains no U.S.C. or C.F.R. entries at all. This "
                        "authority was NOT CHECKED, and its absence here is a "
                        "property of the corpus rather than evidence about the "
                        "citation."
                    ),
                ), None
            # 🔑 BEFORE declining: is this unparseable because the reporter series
            # DOES NOT EXIST?
            #
            # The guard below exists so we never accuse on something we cannot
            # parse. On this failure mode it pointed the wrong way: every
            # fabricated citation in the LePhantomCite split uses an invented
            # ordinal series — 982 N.E.4th 701, 475 F.6th 972 — and all of them
            # were returning "no existence check applies". An impossible series is
            # EVIDENCE OF fabrication, not absence of evidence.
            #
            # ⚠️ It must not simply be inverted: "55 Ind. App. 455" is real and
            # also fails to parse. The distinction is "a reporter we do not know"
            # versus "a reporter that is not in a curated enumeration of every
            # American reporter" — and `reporter_universe` refuses to answer at
            # all once that enumeration is unmaintained. See its module docstring.
            series = _series_of(citation)
            if classify_series(series) is SeriesVerdict.NOT_IN_ENUMERATION:
                return Resolution(
                    found=False,
                    unavailable_reason=(
                        f"{citation!r} cites reporter series {series!r}, which is "
                        f"not in the installed {installed_version()} — a curated "
                        "enumeration of American reporters maintained by Free Law "
                        "Project; the series treated as impossible were last verified "
                        f"on {PINNED_AT.isoformat()} against reporters_db "
                        f"{PINNED_VERSION}. This is not a "
                        "failure to find the case: the series is not in that list "
                        "as of that date."
                    ),
                ), None
            return Resolution(
                found=False,
                not_applicable=True,
                unavailable_reason=(
                    f"{citation!r} does not parse as a reporter citation, so no "
                    "existence check applies."
                ),
            ), None
        return None, base

    def _wl_coverage_gap(self, base: str, candidates: list | None = None) -> Resolution:
        """An unresolved unpublished cite is a coverage gap, never a fabrication."""
        return Resolution(
            found=False,
            coverage_gap=True,
            candidates=candidates or [],
            unavailable_reason=(
                f"{base} is an unpublished (Westlaw) citation and was not "
                "found in the CourtListener corpus. Coverage of unpublished "
                "decisions is partial — absence is weak evidence here and "
                "does not establish fabrication. **Existence could not be "
                "confirmed; verify this citation directly.**"
            ),
        )

    async def _search_by_citation(self, citation: str) -> Resolution:
        """Token-free path. Resolves a citation via the indexed citation field.

        The query form matters enormously. A bare quoted search — `q="347 U.S.
        483"` — is a *full-text* search and returns every opinion that cites
        Brown v. Board (2,905 of them), none of which is Brown itself. Resolving
        against that result set reports real cases as unresolvable, which is the
        most damaging error this system can make: a false accusation of
        fabrication against a correctly cited authority.

        `citation:("347 U.S. 483")` queries the indexed citation field and
        returns the one opinion that bears it.
        """
        early, base = self._precheck(citation)
        if early is not None:
            return early
        assert base is not None

        # The index does not match "529 US 803" or "639 Fed. Appx. 1023" (0 of 10
        # such searches), so a real case was reported fabricated.
        # Spacing-only variants ("394 So.2d 678") were found 7 of 7 and are sent
        # as written.
        queried = self._query_form(base)
        response = await self._request(
            "GET",
            f"{API_ROOT}/search/",
            params={"q": f'citation:("{queried}")', "type": "o"},
            headers=self._auth_headers(),
        )
        response.raise_for_status()
        payload = response.json()
        results = payload.get("results") or []

        # The index answers "208 Cal.App.3d 202" with "208 Cal. App. 3d 202"; a
        # comparator that kept internal spaces discarded that hit and reported the
        # case fabricated (7 citations). Volume and page stay exact.
        key = self._cite_key(queried)
        exact = next(
            (
                self._to_authority(record)
                for record in results
                if any(self._cite_key(c) == key for c in (record.get("citation") or []))
            ),
            None,
        )

        if exact is not None:
            matched = next(
                r
                for r in results
                if any(self._cite_key(c) == key for c in (r.get("citation") or []))
            )
            opinions = matched.get("opinions") or []
            bearing = [
                self._to_authority(r)
                for r in results
                if any(self._cite_key(c) == key for c in (r.get("citation") or []))
            ]
            count = payload.get("count")
            ids = _opinion_ids(opinions)
            return Resolution(
                found=True,
                authority=exact,
                opinion_id=ids[0] if ids else None,
                opinion_ids=ids,
                page_candidates=bearing if len(bearing) > 1 else [],
                page_count=count if isinstance(count, int) else None,
                page_truncated=bool(payload.get("next")),
                several_decisions=_several_decisions(
                    bearing[0].case_name, [a.case_name for a in bearing[1:]]
                ),
            )

        # Nothing bore this citation. Gather near-misses so the finding can say
        # what *was* searched rather than only what was absent.
        candidates = await self._nearest(base)
        if is_wl_citation(base):
            return self._wl_coverage_gap(base, candidates)
        return Resolution(
            found=False,
            candidates=candidates,
            unavailable_reason=(
                f"no opinion in the CourtListener corpus bears the citation "
                f"{citation!r}. Note that CourtListener's coverage of state trial "
                "courts and very recent opinions is incomplete, so this is strong "
                "but not conclusive evidence of a fabricated or miscited authority; "
                "confirm before relying on it. The page may be inside an opinion; the "
                "search cannot tell."
            ),
        )

    async def _nearest(self, citation: str) -> list[Authority]:
        """Best-effort 'did you mean' set. Never allowed to fail the resolution."""
        try:
            response = await self._request(
                "GET",
                f"{API_ROOT}/search/",
                params={"q": citation, "type": "o"},
                headers=self._auth_headers(),
            )
            response.raise_for_status()
        except (httpx.HTTPError, GroundTruthUnavailable):
            # For an HTTP error, a "did you mean" set that could not be read
            # never fails the resolution. `NetworkSettingInvalid` is a
            # ValueError, so it is not caught here and still stops the run.
            return []
        return [
            self._to_authority(record)
            for record in (response.json().get("results") or [])[:3]
        ]

    async def _lookup_by_citation(self, citation: str) -> Resolution:
        """Authenticated path. CourtListener's own citation parser and matcher."""
        early, base = self._precheck(citation)
        if early is not None:
            return early
        assert base is not None

        response = await self._request(
            "POST",
            f"{API_ROOT}/citation-lookup/",
            data={"text": citation},
            headers=self._auth_headers(),
        )
        response.raise_for_status()
        entries = response.json()
        if not entries:
            if is_wl_citation(base):
                return self._wl_coverage_gap(base)
            return Resolution(
                found=False, unavailable_reason=f"citation {citation!r} not recognized"
            )

        entry = entries[0]
        clusters = entry.get("clusters") or []
        if entry.get("status") != 200 or not clusters:
            if is_wl_citation(base):
                return self._wl_coverage_gap(base)
            return Resolution(
                found=False,
                unavailable_reason=(
                    f"citation {citation!r} parsed but matched no opinion "
                    f"(status {entry.get('status')}); possible fabrication"
                ),
            )

        cluster = clusters[0]
        authority = self._to_authority(cluster)
        ids = _opinion_ids(cluster.get("sub_opinions") or [])
        return Resolution(found=True, authority=authority, opinion_id=ids[0] if ids else None,
                          opinion_ids=ids)

    async def search(
        self,
        query: str,
        *,
        jurisdiction: str | None = None,
        limit: int = 10,
    ) -> list[Authority]:
        """Topical opinion search, optionally restricted to a jurisdiction.

        `jurisdiction` is a CourtListener court id (e.g. "scotus", "ca9"). The
        restriction matters for adverse-authority work: authority is only
        *binding* if it comes from a court that binds the forum, so an unfiltered
        search surfaces persuasive noise the check would have to discard anyway.
        """
        params: dict[str, Any] = {"q": query, "type": "o", "order_by": "score desc"}
        if jurisdiction:
            params["court"] = jurisdiction
        try:
            response = await self._request(
                "GET", f"{API_ROOT}/search/", params=params, headers=self._auth_headers()
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise GroundTruthUnavailable(
                f"search against {self.name} failed: {type(exc).__name__}: {exc}"
            ) from exc
        results = (response.json().get("results") or [])[:limit]
        return [self._to_authority(r) for r in results]

    def _cached_opinion_path(self, opinion_id: int) -> Path:
        return self._opinion_cache / f"{opinion_id}.txt"

    def _refusal_words(self, exc: Exception) -> str:
        """The reason a lookup failed, in words a user can act on.

        CourtListener answered a token-less search with 401 in a live run on
        2026-12-05, and the reason printed was httpx's own text, with its developer
        link. A refused token is named as such; any other failure keeps the
        exception's name and text.
        """
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if isinstance(exc, httpx.HTTPStatusError) and status in (401, 403):
            if not self._token:
                return (f"CourtListener refused the lookup without a token (HTTP {status}). "
                        "Lookups need a free CourtListener token: run veriph-ai token, "
                        "or set COURTLISTENER_API_TOKEN")
            return (f"CourtListener rejected the token (HTTP {status}). Check it was "
                    "copied whole: run veriph-ai token")
        return f"{type(exc).__name__}: {exc}"

    def _cached_type_path(self, opinion_id: int) -> Path:
        """CourtListener's type for a cached opinion, beside its text. A text cached
        before 2026-12-05 has no type file and is fetched once more to learn it."""
        return self._opinion_cache / f"{opinion_id}.type"

    async def _fetch_opinion_text(self, opinion_id: int) -> str | None:
        """The opinion body only; see `_fetch_opinion`."""
        return (await self._fetch_opinion(opinion_id))[0]

    async def _fetch_opinion(self, opinion_id: int) -> tuple[str | None, str | None]:
        """Retrieve an opinion body, caching it on disk permanently.

        This cache is deliberate, and it does not breach the no-shadow-store
        invariant. That rule exists to keep *client* material — briefs, privileged
        content, work product — from accumulating in a vendor's storage. A
        published court opinion is public law: immutable, freely redistributable,
        and identical for every user. Caching it is the same act as keeping a
        reporter volume on the shelf.

        It is also a hard operational requirement. CourtListener meters opinion
        text at roughly 100/hour and 250/day. Without a cache, a single brief with
        forty citations consumes a sixth of a firm's daily allowance, and a corpus
        evaluation is impossible outright.
        """
        cached = self._cached_opinion_path(opinion_id)
        cached_type = self._cached_type_path(opinion_id)
        if cached.exists() and cached_type.exists():
            return (cached.read_text(encoding="utf-8") or None,
                    cached_type.read_text(encoding="utf-8").strip() or None)

        self.opinion_fetches += 1
        response = await self._request(
            "GET", f"{API_ROOT}/opinions/{opinion_id}/", headers=self._auth_headers()
        )
        if response.status_code == 404:
            return None, None
        response.raise_for_status()
        record = response.json()
        opinion_type = record.get("type") if isinstance(record.get("type"), str) else None
        for field_name in (
            "plain_text",
            "html_with_citations",
            "html",
            "html_lawbox",
            "html_columbia",
            "xml_harvard",
        ):
            if text := record.get(field_name):
                plain = _to_plain_text(text)
                try:
                    from beacon.private_files import make_dirs, open_private

                    make_dirs(cached.parent)
                    with open_private(cached, "w", encoding="utf-8") as fh:
                        fh.write(plain)
                    with open_private(cached_type, "w", encoding="utf-8") as fh:
                        fh.write(opinion_type or "")
                except OSError:
                    pass  # a cache that cannot be written must not fail the check
                return plain, opinion_type
        return None, opinion_type

    @staticmethod
    def _normalise(citation: str) -> str:
        return " ".join(citation.split()).lower().replace(".", "").strip()

    @classmethod
    def _cite_key(cls, citation: str) -> str:
        """Volume and page exact; the reporter without spaces or periods.

        Removing spaces from the reporter adds no collision across reporters_db's
        editions: the 9 that exist are period-only pairs ("ND"/"N.D."), which
        `_normalise` already joined.
        """
        m = _VOL_REPORTER_PAGE_RE.match(citation)
        if m is None:
            return cls._normalise(citation)
        volume, reporter, page = m.groups()
        return f"{volume}|{re.sub(r'[\s.]', '', reporter.lower())}|{page}"

    @staticmethod
    def _query_form(base: str) -> str:
        """The citation as the index spells it, when the brief's reporter differs
        from it in letters ("US", "Fed. Appx."). eyecite's canonical reporter is
        the map the local store keys on, so both paths agree by construction."""
        m = _VOL_REPORTER_PAGE_RE.match(base)
        if m is None:
            return base
        volume, reporter, page = m.groups()
        canonical = canonical_reporter(reporter)
        if _reporter_tokens(canonical) == _reporter_tokens(reporter):
            return base
        return f"{volume} {canonical} {page}"

    def _to_authority(self, record: dict[str, Any]) -> Authority:
        citations = record.get("citation") or []
        primary = citations[0] if citations else (record.get("citation_string") or "")
        date_filed = record.get("dateFiled") or record.get("date_filed") or ""
        year: int | None = None
        if isinstance(date_filed, str) and len(date_filed) >= 4 and date_filed[:4].isdigit():
            year = int(date_filed[:4])

        url = record.get("absolute_url")
        return Authority(
            citation=primary,
            parallel_citations=[c for c in citations if c and c != primary],
            case_name=record.get("caseName") or record.get("case_name"),
            court=record.get("court") or record.get("court_citation_string"),
            jurisdiction=record.get("court_id"),
            year=year,
            # CourtListener is not a citator. Beacon does not infer good-law
            # status from the mere existence of an opinion record.
            treatment=TreatmentStatus.UNKNOWN,
            source_uri=f"{WEB_ROOT}{url}" if url else None,
            retrieved_from=SOURCE_NAME,
        )


class _UnsearchedSource(GroundTruthSource):
    """Resolve through the start source, but refuse every topical search.

    Built when `BEACON_DATA_ROOT` names no usable local search index and
    `BEACON_NETWORK` is off. Its `resolve` is the source the shipped path would
    otherwise use, so a citation the local store holds still resolves; its
    `search` raises with the reason the index could not be used, so the
    adverse-authority check reports NOT SEARCHED rather than a silent miss.
    """

    def __init__(self, resolve_from: GroundTruthSource, reason: str) -> None:
        self.resolve_from = resolve_from
        self.reason = reason
        self.name = resolve_from.name

    def corpus_version(self) -> dict[str, object]:
        return self.resolve_from.corpus_version()

    def search_provenance(self) -> str | None:
        return getattr(self.resolve_from, "search_provenance", lambda: None)()

    async def resolve(
        self,
        citation: str,
        *,
        need_text: bool = False,
        asserted_name: str | None = None,
    ) -> Resolution:
        return await self.resolve_from.resolve(
            citation, need_text=need_text, asserted_name=asserted_name
        )

    async def search(
        self,
        query: str,
        *,
        jurisdiction: str | None = None,
        limit: int = 10,
    ) -> list[Authority]:
        raise GroundTruthUnavailable(self.reason)

    def __getattr__(self, attr: str):
        # Only reached for attributes not defined here: anything else a caller
        # asks of the resolving source.
        return getattr(self.__dict__["resolve_from"], attr)


async def close_shipped_source(source: GroundTruthSource) -> None:
    """Close what `shipped_source` opened: the HTTP client, the read-only store and a
    local search index, through the wrapper it may return. Safe to call twice.

    A read-only SQLite connection left open holds the store file: on Windows nothing
    can delete, replace or rename it (or its -wal) until the connection closes.
    """
    parts = [source]
    for attr in ("resolve_from", "search_from"):
        inner = getattr(source, attr, None)
        if inner is not None:
            parts.append(inner)
    for part in parts:
        aclose = getattr(part, "aclose", None)
        if aclose is not None:
            await aclose()
        close = getattr(part, "close", None)
        if close is not None:
            close()


def shipped_source(api_token: str | None) -> tuple[GroundTruthSource, dict[str, object]]:
    """The ground truth the shipped CLI and MCP server build, and a statement of it.

    When a local store is present, use it
    in authoritative mode — the configuration behind every figure in `evals/`.
    When none is present, the CourtListener API alone,
    exactly as before. A store that is named or found but not usable raises
    `StoreInvalid`; it is never created and never replaced by another.

    The adverse search has three cases. (1) `BEACON_DATA_ROOT` names a folder and the
    local search index there builds without an `init_error`: resolution still goes
    through the store/API source, but search is answered from that LOCAL index
    (`SplitSource`), and the snapshot gate runs inside each search. (2) No usable local
    index, with `BEACON_NETWORK` on: the search goes to the CourtListener API, as
    before. (3) No usable local index, with `BEACON_NETWORK` off: the source resolves
    from the store/API source but every search raises `GroundTruthUnavailable` with a
    reason that names `BEACON_NETWORK` and whether the index was unconfigured or
    unusable, without building a client. The statement dict's `"search"` key says which
    of the three this run got.
    """
    # An invalid setting stops the run before anything is built or sent.
    enabled = netpolicy.lookups_enabled()
    read_timeout_setting()
    courtlistener_quota.tier_setting()
    courtlistener_quota.ledger_setting()

    import sqlite3

    from beacon.groundtruth.local_store import (
        STORE_VALIDATED,
        StoreInvalid,
        resolve_store_path,
    )

    path = resolve_store_path()
    if path is None:
        source = CourtListenerSource(api_token=api_token)
        # The API is named only when lookups are on. With lookups off nothing is
        # sent, so naming the API as the source was untrue (1.0.0 did, on every
        # run without a store).
        statement: dict[str, object] = {
            "store": None,
            "mode": "api",
            "statement": (
                (
                    "store: none — citations resolved through the CourtListener API; "
                    "accuracy figures measured with a local store do not describe this mode"
                )
                if enabled
                else (
                    "store: none — lookups are off, so no lookup source was used and "
                    "citations were not checked against case law"
                )
            ),
        }
    else:
        # 🔑 READ-ONLY. A shipped run never writes the store: no WAL switch, no schema
        # change, no -wal/-shm created. So a store on a read-only file or directory now
        # WORKS, where before 2026-10-12 it was refused because the open was read-write.
        # Any other open failure still refuses with the path rather than a traceback.
        try:
            store = LocalOpinionStore(path, read_only=True)
        except sqlite3.OperationalError as e:
            raise StoreInvalid(path, f"could not be opened read-only ({e})") from e
        source = CourtListenerSource(
            api_token=api_token,
            local_store=store,
            local_authoritative=True,
        )
        source._owns_local_store = True
        version = source.corpus_version()
        snapshot = version.get("snapshot_id") or "unidentified"
        statement = {
            "store": str(path),
            "mode": "authoritative",
            "snapshot_id": version.get("snapshot_id"),
            "snapshot_stale": version.get("snapshot_stale"),
            "validated": STORE_VALIDATED,
            "statement": f"store: {path} (snapshot {snapshot}), authoritative; validated: {STORE_VALIDATED}",
        }

    # --- adverse search: the local index, the API, or nothing --------------
    data_root = os.environ.get("BEACON_DATA_ROOT")
    if data_root:
        from beacon.groundtruth.local_search import LocalSearchSource, SplitSource

        local = LocalSearchSource()
        if local.init_error is None:
            statement["search"] = "local index"
            return SplitSource(resolve_from=source, search_from=local), statement
        if enabled:
            statement["search"] = "CourtListener API"
            return source, statement
        statement["search"] = "not searched"
        return (
            _UnsearchedSource(
                source, netpolicy.SEARCH_NOT_USABLE.format(error=local.init_error)
            ),
            statement,
        )

    if enabled:
        statement["search"] = "CourtListener API"
        return source, statement
    statement["search"] = "not searched"
    return _UnsearchedSource(source, netpolicy.SEARCH_NOT_CONFIGURED), statement
