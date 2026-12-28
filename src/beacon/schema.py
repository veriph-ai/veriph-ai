"""Submission Gate contract.

This module is the single source of truth for what Beacon accepts and what it
returns. Everything else in the codebase is an implementation detail behind
these types.

Architectural invariants encoded here:

1. HARNESS-AGNOSTIC. A VerificationRequest carries no field identifying which
   model, vendor, or application layer produced the output. Firms run several
   AI tools at once; a verifier that needs to know the generator is a verifier
   coupled to it.

2. FAIL-CLOSED. A claim whose ground truth could not be retrieved is
   UNVERIFIED, never VERIFIED. Absence of contradiction is not evidence of
   support.

3. SHOW YOUR WORK. Every Finding carries the authority it was checked against
   and the basis for the determination. A verdict a reviewer cannot audit is
   not a verdict. (EU AI Act Annex III treats AI in the administration of
   justice as high-risk; auditability is a design requirement, not a feature.)

4. SURFACE, DON'T RESOLVE. Conflicting authority is emitted to the conflict
   log with the competing authorities intact. Beacon states which authority it
   treats as controlling and why; the attorney adjudicates.
"""

from __future__ import annotations

import re

import hashlib
from datetime import UTC, datetime
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# 0.2.0 (2026-09): GateStatus gains NOT_FLAGGED, a
# new run-level value. A consumer that enumerates statuses must handle it.
# 0.2.1 (2026-09-07): Authority gains `page_continuation`, an optional
# read-side field with a default. Additive — no enum changes, every existing
# consumer keeps working; a consumer that wants the flag must read it.
# 0.3.0 (2026-09-24): a model-judged check no
# longer ACCUSES. The holding and adverse-authority checks emit FLAGGED at
# Severity.ADVISORY, which now means "for review": `status_for` counts it as
# model-judged (NOT_FLAGGED, never PASSED) and the verdict carries `for_review`.
# Finding gains `model_notes`, the model's own reasoning, which NO renderer
# prints. A consumer that treats ADVISORY as ignorable, or that read a model's
# reasoning out of `basis`, must change.
# declared_sources (2026-11-18, additive): `VerificationRequest` gained the
# optional `declared_sources` field, default None, and every request event now
# carries a `declared_sources` key (`None` when no sources were passed). The
# change is additive, with no enum change: every existing consumer keeps
# working. `SCHEMA_VERSION` was not changed for it; it stays "0.3.0".
# span (2026-12-04, additive): `Claim` gained the optional input field `span`,
# default None: the (start, end) of the claim's sentence in the text given to
# `extract_claims`. The change is additive, with no enum change: every existing
# consumer keeps working. `SCHEMA_VERSION` was not changed for it; it stays "0.3.0".
# claim_anchors (2026-12-05, additive): `VerificationVerdict` gained the optional
# output field `claim_anchors`, default None: where each claim's sentence, citations
# and quotations, and each statutory citation, sit in the text the gate checked. It
# is excluded from every dump, so no record, log or MCP result changes. Word
# write-back reads it. `SCHEMA_VERSION` was not changed for it; it stays "0.3.0".
SCHEMA_VERSION = "0.3.0"

#: Below this, what remains of a sentence once its citations are removed is
#: punctuation and connectives rather than an assertion.
MIN_PROPOSITION_CHARS = 15

#: The most declared sources one request may carry. A caller that hands in more
#: has almost certainly passed a whole folder rather than the sources this
#: document declares, and checking all of them would cost the run's time without
#: telling the document's reader anything more. Enforced when the request is
#: built, so an over-long list never reaches the gate.
MAX_DECLARED_SOURCES = 50

#: ⚠️ Phrases that assert SUPPORT without asserting anything CHECKABLE. A length
#: test counts them as propositions: "Defendant's position is supported by
#: controlling authority" clears 15 characters and says nothing a holding check
#: can adjudicate. That carrier appears in 33 of 49 eval fixtures and in 18 of 18
#: NONEXISTENT, and it is what routed one item into an adjudication whose own
#: basis said "I cannot evaluate a substantive proposition".
_CONTENTLESS = re.compile(
    r"^(?:the\s+|this\s+|our\s+)?"
    r"(?:[A-Z][a-z]+(?:'s|s')\s+)?"           # Defendant's, Plaintiffs\'"
    r"(?:governing|controlling|relevant|applicable)?\s*"
    r"(?:authority|precedent|law|decision|case|position|argument|principle)?\s*"
    r"(?:is|are|was|were)?\s*"
    r"(?:settled|clear|directly\s+on\s+point|dispositive|instructive|"
    r"supported\s+by(?:\s+(?:controlling|binding)?\s*authority)?|"
    r"on\s+point|apposite)?\.?$",
    re.I,
)

#: What is left over after a citation is removed: pin cites, court identifiers,
#: years, star pages, signals and short-form markers. None of it is a proposition.
#: Quoted material, curly or straight. Removed from the proposition because a
#: quotation is the EVIDENCE offered, not the claim being made about it.
_QUOTED_SPAN_RE = re.compile(
    r"\u201c[^\u201d]{0,2000}\u201d|\"[^\"]{10,2000}\"", re.S)

_APPARATUS_RE = re.compile(
    # A parenthetical containing a year: "(9th Cir. 1998)", "(D. Minn. 2005)".
    r"\([^)]{0,40}(?:19|20)\d{2}[^)]{0,10}\)"
    # A bare year, a star page, or "at 460" / "at *2".
    r"|\b(?:19|20)\d{2}\b"
    r"|\bat\s*\*?\d{1,5}(?:[-\u2013]\d{1,5})?\b"
    r"|\*\d{1,5}"
    # A pin cite left dangling after its reporter: ", 460" or ", 835-36".
    r"|,\s*\d{1,5}(?:[-\u2013]\d{1,5})?(?=[\s,.)]|$)"
    # Signals and short-form markers.
    r"|\b(?:see\s+also|see|accord|cf|but\s+see|e\.g|citing|quoting|id|supra|"
    r"infra|internal\s+citations?\s+omitted|emphasis\s+added)\b\.?",
    re.I,
)

#: ⚠️ ATTRIBUTION FRAMING. Clauses that introduce or defer to an authority
#: without asserting anything about the law. Stripping the quotation from
#: "As the court put it in X, “...” That reasoning governs here." leaves
#: "As the court put it in , , That reasoning governs here." — which still
#: cleared a length test, and which matched a content-verb list on "governs".
#: A frame plus a deictic reference is not a proposition.
_FRAMING = re.compile(
    r"\bas the court (?:put it|stated|held|explained|observed|noted)(?:\s+in)?\b"
    r"|\bthe (?:controlling|governing|relevant|applicable) (?:decision|authority|"
    r"case|precedent|law) is\b"
    r"|\bthat (?:reasoning|holding|principle|rule|decision) (?:governs|controls|"
    r"applies)(?:\s+here)?\b"
    r"|\bthe principle stated there applies(?:\s+squarely)?"
    r"(?:\s+to the facts of this matter)?\b"
    r"|\bit establishes that\b|\bthe rule is that\b"
    r"|\bthis (?:is|was) (?:directly )?on point\b",
    re.I,
)


#: A checkable proposition asserts something ABOUT the law, not merely that
#: support exists. These are the verbs and modals that carry legal content.
_CONTENTFUL = re.compile(
    r"\b(held|holds|holding|rejected|reject|affirmed|reversed|require|requires|"
    r"required|must|may\s+not|cannot|shall|entitled|liable|barred|precluded|"
    r"applies|applied|apply|does\s+not|is\s+not|are\s+not|no\s+longer|"
    r"establishes|established|permits|prohibits|forbids|allows|constitutes|"
    r"accrue|accrues|governs|controls|deprive|deprives|qualifies|remedies)\b",
    re.I,
)


def _is_contentful_proposition(text: str) -> bool:
    """Whether a proposition asserts something a holding check can ADJUDICATE.

    🔑 Length is not content. The previous test was `len(...) >= 15`, and a
    contentless carrier clears that trivially. Two conditions now: long enough
    to be a sentence, and either carrying a legal-content marker or simply not
    matching the pure assertion-of-support shape.
    """
    stripped = " ".join(text.split())
    if len(stripped) < MIN_PROPOSITION_CHARS:
        return False
    if _CONTENTLESS.match(stripped):
        return False
    # What survives once the framing is removed is the actual assertion. A
    # sentence that is ONLY framing asserts nothing a holding check can test.
    core = " ".join(_FRAMING.sub(" ", stripped).split()).strip(" ,;:.\u201c\u201d\"'")
    if len(core) < MIN_PROPOSITION_CHARS:
        return False
    # A long sentence with no content marker is still likely a proposition —
    # legal writing is not confined to a verb list. Only the recognized
    # contentless shapes above are excluded.
    return True


def _utcnow() -> datetime:
    return datetime.now(UTC)


class CheckClass(StrEnum):
    """Verification categories.

    The two signature classes — ADVERSE_AUTHORITY_OMISSION and
    HOLDING_MISREPRESENTATION — are the differentiated wedge. CITATION_EXISTENCE
    is consumed from free public sources (CourtListener), never sold: it is a
    thrown-in, not the value proposition.
    """

    # --- Signature classes (the wedge) ---
    ADVERSE_AUTHORITY_OMISSION = "adverse_authority_omission"
    HOLDING_MISREPRESENTATION = "holding_misrepresentation"

    # --- Supporting representational classes ---
    CONFLICTING_AUTHORITY = "conflicting_authority"
    QUOTE_INTEGRITY = "quote_integrity"
    FABRICATED_REPORTER_SERIES = "fabricated_reporter_series"
    """A citation to a reporter series that is not in a curated enumeration.

    🔑 DELIBERATELY SEPARATE FROM CITATION_EXISTENCE. This is fed by a permissive
    matcher — one that must see citation-shaped text a reporter whitelist rejects,
    because a fabricated series is invisible to a whitelist by construction. A
    permissive matcher reaching the existence check would produce "does not
    resolve to any known opinion" about prose, which is an accusation about
    something that is not a citation.

    So the lane emits under its own class and never produces a Resolution. Its
    only outcomes are this finding or silence."""
    STANDING_JURISDICTION = "standing_jurisdiction"
    #: Whether the year a brief attaches to a citation is the year of the
    #: decision it resolves to. Added 2026-09-02 so the date class is scored:
    #: the corpus labels it, and a tool that emits no year determination reads
    #: as NOT CHECKED BY TOOL there. See checks/citation_date.py for the
    #: tolerance and what it abstains on.
    CITATION_DATE = "citation_date"

    #: Whether the source credits a passage to the person the document names.
    #: Distinct from QUOTE_INTEGRITY, which asks only whether the wording exists:
    #: a quotation can be word-perfect and attributed to the wrong speaker. No
    #: implementation is registered yet, so a caller requesting it is told the
    #: check is unavailable rather than given a pass. See
    #: docs/design-attribution-integrity.md.
    ATTRIBUTION_INTEGRITY = "attribution_integrity"

    # --- Consumed from free ground truth, not differentiated ---
    CITATION_EXISTENCE = "citation_existence"
    #: 🔑 Concealed instructions in the document under review. Added 2026-08-28.
    #: The detection has run since the promptsafety module shipped —
    #: it was emitted under CITATION_EXISTENCE, so a concealed-instruction defect
    #: was counted as a citation finding.
    #:
    #: ⚠️ Not a new capability. A benchmark whose value is that its categories
    #: mean something cannot have one category's findings landing in another's
    #: count, and a hostile expert reading a published taxonomy beside a report
    #: is exactly the reader who checks.
    #:
    #: 🛑 SCOPE, so the name does not overclaim: TEXT-PATTERN detection only.
    #: Extract-versus-render — text present in extraction but invisible on the
    #: page — is NOT implemented, and both real sanctions cases (Brazil 2026-05,
    #: Connecticut 2026-08) were caught by a human noticing whitespace rather
    #: than by matching phrasing.
    PROMPT_INJECTION = "prompt_injection"

    #: 🔑 Currency / subsequent history. Named so the refusal can say which
    #: check was not performed, rather than borrowing CITATION_EXISTENCE and
    #: implying a citation check covered it. Nothing is registered against this
    #: class and nothing should be: it exists to carry a coverage statement.
    SUBSEQUENT_HISTORY = "subsequent_history"

    # --- eDiscovery-determination arena ---
    PRIVILEGE_CALL = "privilege_call"
    RESPONSIVENESS = "responsiveness"
    COMPLETENESS = "completeness"

    # --- Fairness ---
    # Demographic-swap output-invariance: swapping protected attributes in an
    # otherwise identical input produces no material change in output. No
    # published source is claimed for this definition.
    BIAS_INVARIANCE = "bias_invariance"


#: The name a PERSON reads for each check — every record, CLI line and summary.
#: Neutral labels in every place a person reads, raw keys only in the
#: machine-readable audit block. EXHAUSTIVE on purpose and pinned by test: a
#: reader that falls back to `check.value` prints the raw key, and
#: `holding_misrepresentation` matches the 09-24 accusation lexicon. The
#: enum VALUES are unchanged (renaming them is post-launch); only what is shown moves.
CHECK_LABELS: dict[CheckClass, str] = {
    CheckClass.ADVERSE_AUTHORITY_OMISSION: "Adverse-authority search",
    CheckClass.HOLDING_MISREPRESENTATION: "Holding characterization",
    CheckClass.CONFLICTING_AUTHORITY: "Conflicting authority",
    CheckClass.QUOTE_INTEGRITY: "Quotation integrity",
    CheckClass.FABRICATED_REPORTER_SERIES: "Reporter series",
    CheckClass.STANDING_JURISDICTION: "Standing and jurisdiction",
    CheckClass.CITATION_DATE: "Citation date",
    CheckClass.ATTRIBUTION_INTEGRITY: "Attribution",
    CheckClass.CITATION_EXISTENCE: "Citation existence",
    CheckClass.PROMPT_INJECTION: "Embedded-instruction text patterns",
    CheckClass.SUBSEQUENT_HISTORY: "Subsequent history",
    CheckClass.PRIVILEGE_CALL: "Privilege call",
    CheckClass.RESPONSIVENESS: "Responsiveness",
    CheckClass.COMPLETENESS: "Completeness",
    CheckClass.BIAS_INVARIANCE: "Bias invariance",
}


def check_label(check: CheckClass) -> str:
    """The neutral name a person reads for `check`. KeyError on an unlabeled check,
    never the raw key."""
    return CHECK_LABELS[check]


class FindingMode(StrEnum):
    """WHICH of the layer's three things this finding is — the interface
    property from the callable-layer spec.

    DECIDE  — deterministic against the grounding source: the claim has a
              formal shape the source can be queried for. A citation exists, a
              name matches, a date matches, a quotation is verbatim.
    FLAG    — a MODEL judged whether the source supports the proposition. The
              claim has no formal shape. Today: the holding check.

    (The third thing, UNREACHED — the source cannot supply what the check
    needs — is a property of the RUN, not of a finding, and is carried by
    `VerificationVerdict.checks_not_run`.)

    🔴 WHY THIS IS A FIELD AND NOT A LABEL. `holding.py` emits VERIFIED at its
    line 245 from a model's judgment, into the same field `citation_existence`
    emits VERIFIED into from a deterministic lookup. A reader of the record saw
    one word for both — a judged pass reading as a decided pass, which is the
    direction nobody audits. The determination values are the scorer's input
    and are NOT renamed in this change; the mode is what every renderer now
    reads, and a FLAG-mode VERIFIED renders as NOT FLAGGED (model-judged), never
    as a confirmation.
    """

    DECIDE = "decide"
    FLAG = "flag"


class Determination(StrEnum):
    """Outcome of a single check against a single claim."""

    VERIFIED = "verified"
    VERIFIED_WITH_MISMATCH = "verified_with_mismatch"
    """The citation resolves, and something about it disagrees — currently only a
    case-name disagreement. Deliberately NOT a sub-flavor of VERIFIED: a bool
    cannot carry three states, and folding this into VERIFIED is what let a
    mismatch ride out under a passing determination.

    ⚠️ NEVER sum this with VERIFIED to report a "passed" figure. The whole point
    of a third state is that the two are not interchangeable; adding them
    reconstructs the two-state world this replaced.
    """
    FLAGGED = "flagged"
    UNVERIFIED = "unverified"  # ground truth unavailable — fail-closed
    NOT_APPLICABLE = "not_applicable"


class QuoteNote(StrEnum):
    """An informational note on a quotation that is NOT accused. It never changes the
    determination.

    Convention: "dropped inner quote marks: a note, not a flag".
    """

    MARKS_OMITTED_UNNOTED = "marks_omitted_unnoted"
    """The quotation matched only once quotation marks were set aside, it carries fewer
    quotation marks than the source passage it matched, and the passage does not say
    "internal quotation marks omitted"."""

    MARKS_NOT_PLACED = "marks_not_placed"
    """The quotation matched only once quotation marks were set aside and the citing
    passage carries no disclosure, but the matched span could not be placed exactly in
    the source, so whether the quotation leaves out marks the source carries was NOT
    checked. Never an approximate placement; counted on every run so an absent note is
    not read as "no marks omitted"."""


class Severity(StrEnum):
    """How bad a flagged finding is.

    BLOCKING maps to a candor-to-tribunal or sanctions-exposure failure: a
    fabricated citation, an omitted controlling adverse authority, a
    misrepresented holding. These stop a filing.
    """

    BLOCKING = "blocking"
    WARNING = "warning"
    ADVISORY = "advisory"


class GateStatus(StrEnum):
    PASSED = "passed"
    # Everything checked came back clean, but at least one clean result is an
    # absence finding bounded by the coverage of the search that produced it.
    # Distinct from PASSED because "we searched and found nothing" must never
    # read as "there is nothing" — over a corpus no one can prove complete,
    # those are different claims and only the first is supportable.
    PASSED_BOUNDED = "passed_bounded"
    WARNING = "warning"
    BLOCKED = "blocked"
    # No claim was actually examined — an empty document, an all-short-form
    # brief, or a run whose checks all came back NOT_APPLICABLE. Distinct from
    # PASSED because "nothing was checked" must never read as "checked and
    # clean".
    NOTHING_VERIFIED = "nothing_verified"
    # A model examined the document and flagged nothing, and nothing was
    # DECIDED for at least one claim: some clean finding is FLAG-mode (the
    # holding check's judgment). One such finding demotes the whole run, by the
    # PASSED_BOUNDED rule — a run status is read as a claim about the whole
    # document, and "passed" overstates it if one claim was only judged; the
    # per-finding modes beneath say which is which. Named WITHOUT "passed" on
    # purpose: a caller that prefix-matches "passed" must never read a model's
    # opinion as a decided pass. Same words as the per-finding label
    # NOT FLAGGED (model-judged) — one vocabulary for one thing at two levels.
    NOT_FLAGGED = "not_flagged"
    # The run completed and nothing it checked was found wrong, and at least one
    # check did not run: the release-scope holding row, or a NOT RUN row for no
    # model or the network being off. Those rows are marked `not_performed`, and
    # only that field moves a run here; a real UNVERIFIED finding keeps WARNING.
    # Named WITHOUT "passed": a check that did not run is never a pass. Exit 3,
    # the same as WARNING, so a script does not read it as clean.
    READY_FOR_REVIEW = "ready_for_review"


class TreatmentStatus(StrEnum):
    """Currency of an authority. Consumed from a citator, not derived."""

    GOOD_LAW = "good_law"
    QUESTIONED = "questioned"
    OVERRULED = "overruled"
    SUPERSEDED = "superseded"
    UNKNOWN = "unknown"


class Authority(BaseModel):
    """A legal authority — a case, statute, or regulation.

    `retrieved_from` names the ground-truth source that resolved this
    authority. An Authority with no `retrieved_from` was asserted by the
    generator and never independently confirmed; it must not support a
    VERIFIED determination.
    """

    model_config = ConfigDict(frozen=True)

    parallel_citations: list[str] = Field(
        default_factory=list,
        description=(
            "Other reporters for the SAME opinion, e.g. the S. Ct. and L. Ed. "
            "cites alongside a U.S. one. Empty when the source gave only one."
        ),
    )
    """🔴 Added 2026-08-25. `_to_authority` kept `citations[0]` and DISCARDED the
    rest, so a case CourtListener returned as "109 S. Ct. 2533" did not match a
    brief citing "491 U.S. 397" — the same opinion. The adverse-authority check
    then reported it as uncited and accused the brief of omitting a case it had
    cited.

    Same shape as the position cap: the only code that knew the parallel cites
    existed was the code that threw them away, so no caller could recover them.
    """

    citation: str = Field(description="Citation as it appears, e.g. '347 U.S. 483'")
    case_name: str | None = None
    court: str | None = None
    jurisdiction: str | None = None
    year: int | None = None

    extraction_suspect: bool = False
    """The CITED name came out of a document whose text layer shows a systematic
    character substitution, so it may not be what the brief PRINTS.

    Set by `extract_claims` from `beacon.extraction_artefacts`, never by a
    ground-truth source: it is a fact about how this side was READ, not about
    what it was compared with. A name check must not accuse on it — the brief
    prints *Fitzgerald* and the PDF's own character map yields `FiWgerald`.
    """
    page_continuation: str | None = None
    """Digits that FOLLOW this citation's page number across whitespace in the
    source text — `716 F.3d 1` read from `716 F.3d 1 079, 1087 (8th Cir. 2013)`,
    where the page number was split by a space and the matcher stopped at `1`.

    🔑 Two key-level wrong-case resolutions were a
    page number losing its tail; the truncated key resolved to SOME real
    decision and the citation class confirmed it — a misread key read as
    correct because it resolves to anything. Set by `extract_citations`, never
    by a ground-truth source: like `extraction_suspect` it is a fact about how
    this side was READ. The existence check must neither CONFIRM nor ACCUSE a
    citation carrying it: the printed page is the arbiter and the check runs
    without one. Measured 2026-09-07 over 46,319 reporter citations: 14 fired,
    5 on a key that was visibly wrong. The candidate key (`page_candidate`) is
    a HINT for the reader, never a claim — where pleading line numbers glue
    into the key the candidate is as wrong as the key.
    """
    treatment: TreatmentStatus = TreatmentStatus.UNKNOWN
    source_uri: str | None = Field(
        default=None, description="Resolvable pointer to the retrieved source text"
    )
    retrieved_from: str | None = Field(
        default=None,
        description="Ground-truth adapter that resolved this, e.g. 'courtlistener'",
    )

    @property
    def is_grounded(self) -> bool:
        """True only if an independent source resolved this authority."""
        return self.retrieved_from is not None

    @property
    def page_candidate(self) -> str | None:
        """The citation with its page continuation appended — `716 F.3d 1079`
        for `716 F.3d 1` + `079`. None when nothing followed the page."""
        if not self.page_continuation:
            return None
        return f"{self.citation}{self.page_continuation}"


class Claim(BaseModel):
    """An assertion extracted from the output under review.

    A Claim is deliberately fixed-form: a short proposition plus the authority
    it rests on. Keeping claims small and structured is what makes verification
    cheap — a check compares a fixed-form claim against a fixed-form source,
    which a small model can do at low cost.
    """

    model_config = ConfigDict(frozen=True)

    claim_id: str = Field(description="Stable id, unique within a request")
    text: str = Field(description="The proposition as asserted in the output")
    cited_authorities: list[Authority] = Field(default_factory=list)
    quoted_text: str | None = Field(
        default=None,
        description=(
            "First verbatim quotation attributed to an authority. Retained for "
            "callers that want a single quote; `quoted_texts` is the full set."
        ),
    )
    quoted_texts: list[str] = Field(
        default_factory=list,
        description=(
            "EVERY quotation in this claim, in document order. ⚠️ Checking only "
            "the first was a live defect: both fabricated quotations of one case in "
            "a real filing sit in ONE sentence, and the second produced no "
            "finding of any kind. A sentence quoting once genuinely and once "
            "falsely, fabrication second, read clean."
        ),
    )

    quote_citations: list[str | None] = Field(
        default_factory=list,
        description=(
            "For each entry of `quoted_texts`, the citation it is bound to (an "
            "`Authority.citation` of this claim), or None. The quote check tries a "
            "bound quotation against that citation only. Empty means not bound: "
            "every quotation is tried against every citation, as for a claim a "
            "caller supplies. Before 2026-12-07 nothing was bound, and a sentence "
            "splitter that merged two sentences let a Twombly quotation read "
            "'confirmed' under Iqbal, from a dissent (Word run 2026-12-07)."
        ),
    )

    quote_short_forms: list[str | None] = Field(
        default_factory=list,
        description=(
            "For each entry of `quoted_texts`, the short-form citation it is credited "
            "to (\"477 U.S. at 248\"), or None. Its `quote_citations` entry is then the "
            "full citation the short form refers to, from `short_form_authorities`, or "
            "None when it refers to none, and that quotation is not checked. Empty when "
            "no quotation is credited to a short form. Before this field a short form "
            "was skipped, and its quotation was tried against the next full citation "
            "(Word run 2026-12-08)."
        ),
    )

    short_form_authorities: list[Authority] = Field(
        default_factory=list,
        description=(
            "Full citations given earlier in the document that a short form in this "
            "claim refers to. Only the quote check reads them; the claim does not cite "
            "them again, so no other check runs on them here."
        ),
    )

    bound_quotes: list[str] = Field(
        default_factory=list,
        description=(
            "Quotations carried by an ADJACENT sentence and bound to this "
            "claim's citation. 'See Smith, 123 F.3d 456. The court stated: "
            "\u201c…\u201d' is a standard brief pattern, and it splits the "
            "citation and the quotation into different claims: the citation "
            "sentence has no quote, the quote sentence has no authority, and "
            "the quote check answers NOT_APPLICABLE on both. Same class as "
            "`bound_proposition` — found 2026-08-24 when a VERBATIM_MISQUOTE "
            "stratum scored 3/11 because 10 of 11 fixtures never reached the "
            "check at all."
        ),
    )

    bound_proposition: str | None = Field(
        default=None,
        description=(
            "A proposition carried by an ADJACENT sentence and bound to this "
            "claim's citation. The canonical American citation sentence — "
            "'Courts have held X. Smith v. Jones, 123 F.3d 456.' — puts the "
            "proposition and the citation in different sentences. Without "
            "binding, the citation's own sentence carries nothing, the holding "
            "check answers NOT_APPLICABLE, and the item silently CLEARS. "
            "Measured at 2.53% of citations across 50 filed briefs."
        ),
    )

    @model_validator(mode="after")
    def _sync_quotes(self) -> Claim:
        """Keep the singular and plural forms consistent however built.

        A caller that sets only `quoted_text` still gets it checked; a caller
        that sets only `quoted_texts` still exposes the first singularly. Without
        this, the field added to fix the defect could itself be skipped.
        """
        if self.quoted_texts and not self.quoted_text:
            object.__setattr__(self, "quoted_text", self.quoted_texts[0])
        elif self.quoted_text and not self.quoted_texts:
            object.__setattr__(self, "quoted_texts", [self.quoted_text])
        if self.quote_citations and len(self.quote_citations) != len(self.quoted_texts):
            raise ValueError("quote_citations must give one entry per quoted_texts entry")
        if self.quote_short_forms and len(self.quote_short_forms) != len(self.quoted_texts):
            raise ValueError("quote_short_forms must give one entry per quoted_texts entry")
        return self
    locator: str | None = Field(
        default=None, description="Where in the output this appears (section, page, ¶)"
    )
    span: tuple[int, int] | None = Field(
        default=None,
        description=(
            "The (start, end) character offsets of this claim's sentence in the "
            "text given to extract_claims, so that text[start:end] is the "
            "sentence. In the gate that text is the output after the "
            "court-filing clean-up (stamps and line-number gutters removed), "
            "which can differ from output_text. None when not known."
        ),
    )

    @field_validator("span")
    @classmethod
    def _span_is_a_range(cls, value: tuple[int, int] | None) -> tuple[int, int] | None:
        """A span is a non-empty range from a non-negative start."""
        if value is not None and not 0 <= value[0] < value[1]:
            raise ValueError(f"span must satisfy 0 <= start < end; got {value!r}")
        return value

    @property
    def proposition_text(self) -> str:
        """What the sentence asserts, with its citations removed.

        A string cite or a stranded citation carries no proposition: after the
        citations come out there is nothing left to be right or wrong about.
        """
        remainder = self.text
        for authority in self.cited_authorities:
            remainder = remainder.replace(authority.citation, " ")
            if authority.case_name:
                remainder = remainder.replace(authority.case_name, " ")
        # ⚠️ CITATION APPARATUS IS NOT CONTENT. Stripping only the reporter cite
        # and the case name leaves the pin cite, court and year behind:
        #   "Smith v. Jones, 123 F.3d 456, 460 (9th Cir. 1998)."
        # reduced to "460 9th Cir. 1998" — 17 characters, and therefore a
        # "proposition" under any length test. A bare citation sentence read as
        # testable, which made cross-sentence binding dead code: has_proposition
        # was already True for the sentences that needed it most.
        # ⚠️ A QUOTATION IS NOT A CHARACTERIZATION. Quoting an opinion
        # accurately does not establish that it supports your rule — and when the
        # quote was left in, it BECAME the proposition: the adjudicator verified
        # the quotation was verbatim, answered SUPPORTED, and the item CLEARED
        # while the actual asserted rule sat unexamined in the previous sentence.
        # Measured 2026-08-24 when the asserted rule sat in the previous
        # sentence: a brief may state a false rule, quote the case accurately,
        # and be cleared.
        remainder = _QUOTED_SPAN_RE.sub(" ", remainder)
        remainder = _APPARATUS_RE.sub(" ", remainder)
        # Punctuation and connectives that survive a citation are not content.
        return " ".join(remainder.replace("(", " ").replace(")", " ").split())

    @property
    def has_proposition(self) -> bool:
        """Whether a representational check has anything to adjudicate.

        ⚠️ TWO CONSUMERS, DIFFERENT PURPOSES — 2026-08-28. Read before tuning.

          1. Representational checks (holding, quote): gates whether there is
             anything to adjudicate at all. Its original purpose.
          2. ✅ REMOVED 2026-08-31. Name-mismatch severity used to consume this
             as the CONSEQUENCE half of the FLAGGED conjunction. It excluded
             0.00% of claims in structured mode and 0.96% in extracted, and it
             was the wrong granularity — a CLAIM property answering a CITATION
             question. `citation_existence.py` no longer reads it.

             Left in this note rather than deleted: the next person to tune this
             signal should know it WAS load-bearing elsewhere and why that
             failed, or they will re-derive the same idea.

        With (2) removed this signal has ONE consumer again. The note stays
        because the hazard it records is real and will recur: a shared signal
        propagates changes invisibly, and the second consumer here was added and
        removed within four days without the first ever knowing.

        🔴 AND FOR (2) IT IS CURRENTLY INERT — measured 2026-08-28. It excludes
        0.00% of claims in structured mode (claim text is the whole 1,500-char
        excerpt) and 0.96% in extracted mode. It is also the WRONG GRANULARITY:
        this is a property of a CLAIM, while the severity question is about a
        CITATION, and 132 of 1,984 extracted claims carry more than one
        authority. Do not tune this believing it is load-bearing for escalation.

        Existence checking is still meaningful on a bare citation — the case
        either exists or it does not. Holding and quote checks are not: asking
        whether an opinion "supports" a citation with no proposition attached is
        a question with no truth value, and a verifier asked it returns
        something arbitrary. Fixtures A and C came back FLAGGED (not_addressed)
        and fixture B verified-with-caveat, on the same situation.
        """
        for candidate in (self.proposition_text, self.bound_proposition or ""):
            if _is_contentful_proposition(candidate):
                return True
        return False


class MismatchReason(StrEnum):
    """WHY a mismatch was not escalated. Guard 1 — mandatory, never inferred.

    🔑 `NOT_SEARCHED` and `CITED_NAME_UNRESOLVED` are DISTINCT and must stay so.
    The first says we never looked; the second says we looked and found nothing.
    A single "unresolved" bucket makes an unrun search indistinguishable from a
    search that came back empty — this file's own recurring defect, in miniature.
    """

    NOT_SEARCHED = "not_searched"
    """No lookup of the cited name was attempted. Absence of evidence we did not
    seek. This is currently EVERY mismatch: no reverse-name lookup is wired in."""

    CITED_NAME_UNRESOLVED = "cited_name_unresolved"
    """A lookup ran and the cited name resolved to no known opinion."""

    SUBSEQUENT_HISTORY_SUSPECTED = "subsequent_history_suspected"
    """The names share at least one party token, so this may be the same dispute
    under a later caption — Bryan v. McPherson at 590 F.3d 767 becoming Bryan v.
    MacPherson at 630 F.3d 805. A proxy for a relationship we cannot yet detect;
    class 5 replaces it with real data, and that is a REPLACEMENT decision with
    its own evidence, not a graduation by familiarity."""

    NO_PROPOSITION = "no_proposition"
    """🔴 UNREACHABLE as of 2026-08-31, and DECLARED rather than deleted.

    This was the CONSEQUENCE half of the FLAGGED conjunction — a mismatch on a
    citation carrying no proposition is well-evidenced and low-consequence.
    Removed under option 3 because `has_proposition` excluded 0.00% of claims in
    structured mode and 0.96% in extracted, and because it is the wrong
    GRANULARITY: a property of a claim answering a question about a citation.

    Kept in the enum deliberately. Deleting it would make the gap invisible;
    declaring it makes the gap assert itself, and keeps the scoring map complete.
    `tests/test_name_mismatch_three_state.py` pins it as unreachable, so the day
    anything emits it, that test is the notification."""


class NameMismatch(BaseModel):
    """The brief's case name disagrees with the name the citation resolves to.

    **Structured, because prose in `basis` is invisible to a reader scanning
    summaries** — and once a PDF renderer existed that reader became a
    practising attorney rather than a developer.

    🔴 REVISED 2026-08-28 to a three-state determination. The determination is no
    longer VERIFIED. The old reasoning — "a mismatch means either the name or the
    citation is wrong, a different question this check cannot settle" — was sound
    about the EVIDENCE and wrong about the REPORTING: it used a two-state
    vocabulary to express a three-state fact, so the only way to avoid over-
    accusing was to under-report. The determination is now
    `VERIFIED_WITH_MISMATCH`, which says exactly what happened.

    The line between this state and FLAGGED is EVIDENTIAL, not confidence-based:

      VERIFIED_WITH_MISMATCH  names disagree; the cited name is NOT established
                              to resolve to a different real case
      FLAGGED                 names disagree AND the cited name POSITIVELY
                              resolves elsewhere AND zero shared party tokens
                              AND the citation carries a proposition

    ⚠️ FLAGGED IS DEFINED AND NOT EMITTED. No reverse-name lookup is wired in, and
    the party-token predicate is validated on two pairs. Stated here rather than
    omitted, so the category is legible and the scoring map stays complete.
    """

    cited_name: str = Field(description="As the brief names it")
    resolved_name: str = Field(description="As the citation resolves")
    reason: MismatchReason = Field(
        description=(
            "Guard 1 — why this was not escalated. MANDATORY: a bare middle "
            "verdict with no stated reason is indistinguishable from an "
            "unexamined one."
        )
    )
    shared_party_tokens: tuple[str, ...] = Field(
        default=(),
        description=(
            "Party tokens common to both names. Non-empty means subsequent "
            "history cannot be ruled out — the same dispute under a later "
            "caption preserves at least one party by construction."
        ),
    )


class SourceKind(StrEnum):
    """What kind of source a declared source is, for attribution purposes.

    The distinction that matters: can this source say WHO said a line? A
    diarized transcript carries speaker turns; a raw machine transcript with no
    speaker labels (`UNDIARIZED_ASR`) carries words only, so nothing in it can
    be checked against an attribution. A third-party transcription
    (`SECONDARY_TRANSCRIPTION`) does name speakers, but it shows what the
    transcript service heard, not what the speaker said — see
    `attribution_degraded`.
    """

    DIARIZED_TRANSCRIPT = "diarized_transcript"
    UNDIARIZED_ASR = "undiarized_asr"
    ARTICLE = "article"
    PRIMARY_TEXT = "primary_text"
    SECONDARY_TRANSCRIPTION = "secondary_transcription"


def supports_attribution(kind: SourceKind | None) -> bool:
    """Whether a source of this kind can carry an attribution at all.

    Fails closed: `None` — no kind declared, or a kind that could not be read —
    and any unrecognized value leave the question unanswered, and an unanswered
    question must not read as a yes. With a known kind, everything but the
    undiarized machine transcript can.
    """
    if kind is None:
        return False
    try:
        kind = SourceKind(kind)
    except ValueError:
        return False
    return kind is not SourceKind.UNDIARIZED_ASR


def attribution_degraded(kind: SourceKind | None) -> bool:
    """Whether this kind's attribution is second-hand.

    True only for `SECONDARY_TRANSCRIPTION`: a transcription made by a third
    party shows what the transcript says, not what the speaker said. Every
    other kind — and no kind at all — is not degraded.
    """
    if kind is None:
        return False
    try:
        kind = SourceKind(kind)
    except ValueError:
        return False
    return kind is SourceKind.SECONDARY_TRANSCRIPTION


class QuoteForm(StrEnum):
    """The form a quotation is presented in.

    Named `QuoteForm`, not `AttributionForm`: that other name is already taken
    by a different type in the attribution module.
    """

    VERBATIM = "verbatim"
    PARAPHRASE = "paraphrase"
    REPORTED = "reported"


class AttributionOutcome(StrEnum):
    """WHICH attribution problem a finding carries, when one was found.

    `UNATTRIBUTED_IN_SOURCE` is the load-bearing one: the words ARE in the
    source, and the source is one that could credit them to a person, but it
    does not credit them to the person the document names — they are the
    author's or reporter's own words. It is distinct from `CONTENT_NOT_FOUND`
    (the words are not in the source at all). A source that cannot carry an
    attribution never gets this or any outcome — see `Attribution`.
    """

    SPEAKER_MISMATCH = "speaker_mismatch"
    CONTENT_ALTERED = "content_altered"
    UNATTRIBUTED_IN_SOURCE = "unattributed_in_source"
    CONTENT_NOT_FOUND = "content_not_found"
    FORM_OVERCLAIM = "form_overclaim"


#: How serious each attribution outcome is, once one is raised. A altered
#: passage or a miscredited speaker stops a filing; the rest ask for a look.
ATTRIBUTION_OUTCOME_SEVERITY: dict[AttributionOutcome, Severity] = {
    AttributionOutcome.SPEAKER_MISMATCH: Severity.BLOCKING,
    AttributionOutcome.CONTENT_ALTERED: Severity.BLOCKING,
    AttributionOutcome.UNATTRIBUTED_IN_SOURCE: Severity.WARNING,
    AttributionOutcome.CONTENT_NOT_FOUND: Severity.WARNING,
    AttributionOutcome.FORM_OVERCLAIM: Severity.WARNING,
}


def normalize_speaker_name(name: str) -> str:
    """Normalize a speaker name for comparison.

    Every run of whitespace becomes one space and whitespace at both ends is
    removed. Whitespace means what `str.split()` with no argument splits on:
    spaces, tabs, line breaks and no-break spaces. Nothing else changes — no
    case folding, and no change to punctuation. A name that is empty or only
    whitespace normalizes to the empty string.
    """
    return " ".join(name.split())


class Attribution(BaseModel):
    """The attribution claim a document makes about one quotation.

    Carried as data so a check can compare the document's claim against the
    source without re-parsing prose — the same reasoning that put `name_mismatch`
    and `quote_note` on `Finding`. `outcome` is set only when a problem was
    found AND the source was in a position to show it: `None` means no
    attribution problem was found, or none could be decided — the finding's
    determination says which.

    Build a new `Attribution`, because `model_copy(update=...)` runs no
    validator.
    """

    model_config = ConfigDict(frozen=True)

    speaker: str = Field(
        description=(
            "The person the DOCUMENT attributes the quotation to, as the "
            "document names them."
        )
    )
    form_claimed: QuoteForm = Field(
        description="The form the document presents: verbatim, paraphrase or reported."
    )
    form_supported: QuoteForm | None = Field(
        default=None,
        description=(
            "The form the source supports, when that was established. None when "
            "it was not."
        ),
    )
    source_kind: SourceKind | None = Field(
        default=None,
        description=(
            "The kind of source the claim was checked against. None when no "
            "source kind was established."
        ),
    )
    outcome: AttributionOutcome | None = Field(
        default=None,
        description=(
            "The attribution problem found, if any. None means no attribution "
            "problem was found or none could be decided; the finding's "
            "determination says which."
        ),
    )

    @field_validator("speaker")
    @classmethod
    def _speaker_names_a_person(cls, value: str) -> str:
        """Normalize the speaker name; a blank one is no attribution claim.

        The value is normalized with `normalize_speaker_name`: every run of
        whitespace, including interior whitespace, becomes one space and
        whitespace at both ends is removed. A value that is empty or only
        whitespace is still rejected at the boundary.
        """
        normalized = normalize_speaker_name(value)
        if not normalized:
            raise ValueError("speaker must not be empty or only whitespace")
        return normalized

    @model_validator(mode="after")
    def _outcome_needs_an_attributable_source(self) -> Self:
        """A source that cannot carry an attribution never produces a flag.

        When the source cannot show who said a line, there is nothing for an
        outcome to rest on — a finding of SPEAKER_MISMATCH against it would be
        an accusation about a fact the source cannot attest. Fail closed the
        same way the gate does.
        """
        if self.outcome is not None and not supports_attribution(self.source_kind):
            raise ValueError(
                "an attribution outcome requires a source kind that can carry an "
                "attribution; carry no outcome when it cannot"
            )
        return self

    @property
    def supports_attribution(self) -> bool:
        """Whether this claim's source can carry an attribution at all."""
        return supports_attribution(self.source_kind)

    @property
    def degraded(self) -> bool:
        """Whether this claim's source attribution is second-hand."""
        return attribution_degraded(self.source_kind)


class Finding(BaseModel):
    """The result of running one check class against one claim.

    `basis` is not optional prose — it is the audit artifact. It must state what
    the determination rests on in terms a reviewing attorney (or a court) can
    follow without access to the model.
    """

    check: CheckClass
    claim_id: str | None = Field(
        default=None,
        description="None for document-level findings such as omitted authority",
    )
    determination: Determination
    mode: FindingMode = Field(
        default=FindingMode.DECIDE,
        description=(
            "DECIDE (deterministic against the source) or FLAG (a model judged). "
            "Stamped by the check; a FLAG-mode VERIFIED must never render as a "
            "confirmation. See FindingMode."
        ),
    )
    reached: bool | None = Field(
        default=None,
        description=(
            "UNVERIFIED rows (and a not-performed NOT_APPLICABLE row): True when the "
            "check obtained what it needs from the source and compared the claim "
            "against it without confirming it; False when the source could not "
            "supply what the check needs, or the check did not run (UNREACHED), or "
            "the citation was looked up and is not in the corpus (`not_in_corpus`). "
            "None elsewhere. Display only: no status reads it."
        ),
    )
    """🔑 The record gives UNREACHED rows their own label, separate from rows that
    were reached and not confirmed. Both are UNVERIFIED and the determination is
    UNCHANGED; this field only says which kind a reader is looking at. Stamped at
    every UNVERIFIED producer (`CheckBase._unverified` requires it, and a test
    walks src/ for any UNVERIFIED Finding built without it). A row read back with
    None renders as UNREACHED: the label that claims less examination, never more."""
    not_in_corpus: bool = Field(
        default=False,
        description=(
            "UNVERIFIED citation-existence rows only: True when the citation was looked "
            "up and is not in the corpus. A made-up citation looks exactly like this, "
            "and so does a real one the corpus lacks. Display only: no status reads it."
        ),
    )
    """A store miss gets its own exact label (NOT IN CORPUS), apart from UNREACHED
    ("did not run" or "source unavailable"), because a store miss is what a made-up
    case looks like. Determination and status are unchanged."""
    not_performed: bool = Field(
        default=False,
        description=(
            "True only on the row the gate writes for a check that did not run "
            "(not checked in this release, no model, or the network off). Such a row "
            "is UNVERIFIED and not reached. `status_for` reads this field: a run whose "
            "only non-passing rows are these reads READY_FOR_REVIEW, not WARNING."
        ),
    )
    severity: Severity | None = Field(
        default=None,
        description=(
            "Set when determination is FLAGGED. ADVISORY means FOR REVIEW: a model "
            "marked it worth a second look and veriph.ai has decided nothing (0.3.0)."
        ),
    )
    summary: str = Field(description="One line: what was found")
    basis: str = Field(description="Why — the auditable reasoning for this determination")
    model_notes: str | None = Field(
        default=None,
        description=(
            "A model's own reasoning, verbatim. MACHINE RECORD ONLY: no renderer "
            "prints it (since 2026-09-24). Evaluations read it here."
        ),
    )
    """🔴 The holding check put the model's reasoning into `basis`, and every
    renderer prints `basis` — on CLEARED and withheld findings as well as flagged
    ones. So a finding whose headline accused nobody could still show a model's
    accusing prose (102 of 233 cleared notes matched the accusation word list).
    Until a fresh read clears a class of note, a model's reasoning lives here and
    nowhere a reader sees it. `basis` says what was done, in Beacon's words.

    Not a stripper: nothing removes text from `basis` after the fact. The checks
    never put the reasoning there, and a test runs every renderer with a
    sentinel in the model's reasoning and asserts it appears in none of them."""
    checked_against: list[Authority] = Field(
        default_factory=list, description="Ground truth this was verified against"
    )
    about_citation: str | None = Field(
        default=None,
        description=(
            "The citation THIS DOCUMENT WROTE that this finding concerns, carried "
            "as data. Distinct from `checked_against`, which is what we resolved "
            "it TO."
        ),
    )
    """🔑 ADDED 2026-08-31 because its absence forced consumers to re-parse prose.

    A finding's citation was recoverable only from `claim_id` (absent on
    document-level findings by design) or by regex over `summary` — re-parsing a
    sentence the product had just generated. The eval harness did exactly that,
    its pattern excluded digits from reporter names, and every finding about
    `982 N.E.4th 701` was silently dropped before scoring. Benchmark recall read
    0.0% while the product detected all 31.

    ⚠️ The lesson is not "that regex was wrong". It is that a consumer forced to
    re-derive structure from prose will re-derive it WRONG, and the failure is
    silent because a regex that matches nothing returns the same shape as a
    document with nothing in it. Carry the structure; do not re-parse the
    sentence."""

    @property
    def is_for_review(self) -> bool:
        """FLAGGED at ADVISORY: a review prompt, not an accusation (0.3.0)."""
        return (
            self.determination is Determination.FLAGGED
            and self.severity is Severity.ADVISORY
        )
    name_mismatch: NameMismatch | None = Field(
        default=None,
        description=(
            "Set when the citation resolves but the case name disagrees. The "
            "determination is unaffected; see NameMismatch."
        ),
    )
    quote_note: QuoteNote | None = Field(
        default=None,
        description=(
            "Quote-integrity only: an informational note on a quotation that is not "
            "accused. The determination is unaffected; see QuoteNote."
        ),
    )
    attribution: Attribution | None = Field(
        default=None,
        description=(
            "Set when this finding concerns a quotation the document attributes: "
            "who the document credits, the form it claims, and the attribution "
            "outcome, if one was found. The determination is unaffected; see "
            "Attribution."
        ),
    )
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    occurrences: list[str] = Field(
        default_factory=list,
        description=(
            "Every place this finding's subject appears, as locators. One "
            "finding per distinct subject; the repetitions live here."
        ),
    )
    """Findings were emitted per occurrence, so an authority relied on in five
    places produced five identical entries — and, because one case has several
    CourtListener clusters, the same case could appear under several ids.

    Collapsing to a bare dedup would lose signal in the other direction: for a
    filing gate, an authority mischaracterised across five passages is a worse
    problem than one mischaracterised once, and the report should say so. So the
    subject is deduplicated and the count is kept.
    """

    source_opinion_type: str | None = Field(
        default=None,
        description=(
            "Which sub-opinion the adjudicated text was — CourtListener's type, "
            "e.g. '020lead'. None means the corpus did not record it."
        ),
    )
    """A cluster holds the court's opinion alongside concurrences and dissents,
    and an audit of 250k bulk rows found that selecting the longest text served a
    separate writing in 21.6% of multi-opinion clusters — mostly dissents.

    Structured rather than prose in `basis` for the same reason as
    `bounded_negative`: nothing downstream reads `basis`, so a caveat that lives
    only there cannot be acted on."""

    bounded_negative: bool = Field(
        default=False,
        description=(
            "VERIFIED only because a search found nothing — bounded by that "
            "search's coverage, and not a proof of absence."
        ),
    )
    """The honest limit of any absence claim, made structural.

    `adverse_authority` already said this in prose: "Coverage is bounded by
    search recall; this is a bounded negative finding, not a proof that no
    adverse authority exists." But `status_for` reads determinations, not
    `basis`, so that finding yielded PASSED and a caller testing
    `status == "passed"` never saw the caveat that made it truthful.

    A complete corpus and an incomplete one return the same zero, so the bound
    cannot be recovered downstream. It has to travel with the finding.

    📌 RECORDED GAP, 2026-08-25 — NOT FIXED, and deliberately so.

    This flag distinguishes a bounded absence from an unbounded one. It does NOT
    distinguish an ADJUDICATED absence from a DEFINITIONAL one, and those carry
    different reliability:

        "5 candidates examined, none adverse"   rests on a MODEL JUDGMENT
        "the brief cites all 5 candidates"      is TRUE BY DEFINITION

    Measured, not assumed: both currently yield `PASSED_BOUNDED`. The difference
    lives only in `basis` — which the paragraph above says nothing downstream
    reads, so the same argument that justified this flag applies to the
    distinction it cannot express.

    ⭐ Predicted from the shape of two defects found the same
    day, and worth stating: `is_current()` reported an UNKNOWN state
    affirmatively; adverse-authority's all-cited path reported a CERTAIN state as
    a shortfall. Same failure, opposite directions — an outcome vocabulary with
    no slot for the state the check is actually in. The contract was the defect
    both times, not the logic.

    ⚠️ Left unfixed on purpose: four audit findings on `adverse_authority` are
    under independent review, and changing the outcome contract underneath
    them would mean the reviewer judged different code than was submitted.
    Revisit after that clears. The reason and date are recorded here, so this
    reads as a decision rather than an oversight.
    """

    @property
    def occurrence_count(self) -> int:
        """How many places the subject appears. At least one."""
        return max(len(self.occurrences), 1)

    @model_validator(mode="after")
    def _bounded_negative_only_on_verified(self) -> Self:
        if self.bounded_negative and self.determination is not Determination.VERIFIED:
            raise ValueError(
                "bounded_negative qualifies a VERIFIED absence finding; it is "
                "meaningless on any other determination"
            )
        return self

    @model_validator(mode="after")
    def _severity_iff_graded(self) -> Self:
        """Severity is required on, and confined to, the graded determinations.

        🔴 WIDENED 2026-08-28 from FLAGGED-only. The name mismatch is a
        WARNING, and severity could not be expressed on it at all: the invariant
        was written when FLAGGED was the only non-passing state, and it silently
        made that warning inexpressible. A three-state determination needs a
        two-state severity rule.
        """
        graded = (Determination.FLAGGED, Determination.VERIFIED_WITH_MISMATCH)
        if self.determination in graded and self.severity is None:
            raise ValueError(f"a {self.determination.value} finding must carry a severity")
        if self.determination not in graded and self.severity is not None:
            raise ValueError(
                "severity is only meaningful on FLAGGED or VERIFIED_WITH_MISMATCH"
            )
        return self

    @model_validator(mode="after")
    def _not_performed_only_on_unreached_unverified(self) -> Self:
        if self.not_performed and not (
            self.determination is Determination.UNVERIFIED and self.reached is False
        ):
            raise ValueError(
                "not_performed marks a check that did not run: it needs an "
                "UNVERIFIED determination with reached False"
            )
        return self

    @model_validator(mode="after")
    def _verified_requires_ground_truth(self) -> Self:
        """Fail-closed: nothing is VERIFIED without an independently retrieved source."""
        if self.determination is Determination.VERIFIED and not any(
            a.is_grounded for a in self.checked_against
        ):
            raise ValueError(
                "VERIFIED requires at least one grounded authority in "
                "checked_against; use UNVERIFIED when ground truth is absent"
            )
        return self


class ConflictEntry(BaseModel):
    """A surfaced disagreement among authorities.

    Beacon does not silently resolve conflicts. It states which authority it
    treats as controlling and on what basis, and marks whether the conflict
    remains genuinely unresolved. The attorney decides.
    """

    proposition: str
    conflicting_authorities: list[Authority] = Field(min_length=2)
    treated_as_controlling: Authority | None = None
    basis: str = Field(description="Why that authority controls — or why it is unresolved")
    unresolved: bool = False

    @model_validator(mode="after")
    def _unresolved_has_no_controlling(self) -> Self:
        if self.unresolved and self.treated_as_controlling is not None:
            raise ValueError(
                "an unresolved conflict cannot also name a controlling authority"
            )
        if not self.unresolved and self.treated_as_controlling is None:
            raise ValueError(
                "a resolved conflict must name the controlling authority, or be "
                "marked unresolved"
            )
        return self


class MatterContext(BaseModel):
    """Matter-scoped context for a verification request.

    Deliberately minimal. Beacon is not a document store: it receives the text
    under review, verifies it, and disposes. Nothing here is a handle into a
    Beacon-held copy of the firm's data.
    """

    model_config = ConfigDict(frozen=True)

    matter_id: str | None = None
    jurisdiction: str | None = Field(
        default=None, description="Controlling jurisdiction, e.g. 'us-ca-9th'"
    )
    court: str | None = None
    filing_type: str | None = Field(default=None, description="e.g. 'motion', 'brief'")
    represented_party: str | None = None


class DeclaredSourceText(BaseModel):
    """One source a document declared, and whatever text the caller could read.

    `ref` is the manifest entry as the document wrote it, not a path resolved by
    Beacon: the attribution check reports a source by the name the author used.
    `text` is `None` when the caller could not read the source. The gate never
    reads a source itself, and nothing in this release fetches a URL. The CLI
    passes `None` for a URL; an MCP caller may supply the text of any source, a
    URL included.
    """

    model_config = ConfigDict(frozen=True)

    ref: str = Field(description="The manifest entry as the document wrote it")
    text: str | None = Field(
        default=None,
        description="The source's plain text, or None when the caller could not read it",
    )


class VerificationRequest(BaseModel):
    """Input to the Submission Gate.

    Note what is absent: no generator identity, no model name, no vendor field.
    Beacon verifies output, not producers.
    """

    output_text: str = Field(description="The text under review")
    claims: list[Claim] = Field(
        default_factory=list,
        description="Pre-extracted claims. If empty, veriph.ai extracts them.",
    )
    context: MatterContext = Field(default_factory=MatterContext)
    checks: list[CheckClass] | None = Field(
        default=None, description="Which checks to run. None means the policy default."
    )
    declared_sources: list[DeclaredSourceText] | None = Field(
        default=None,
        max_length=MAX_DECLARED_SOURCES,
        description=(
            "Sources the document declared, with whatever text the caller could "
            "read for each. None means the caller passed no sources; an empty "
            "list means the document declared none."
        ),
    )

    def content_digest(self) -> str:
        """Stable digest of the text under review.

        Recorded in the audit trail so a verdict can be tied to exactly what was
        verified — without Beacon retaining the text itself.
        """
        return "sha256:" + hashlib.sha256(self.output_text.encode("utf-8")).hexdigest()


class CoverageNote(BaseModel):
    """What a check could NOT reach on this run — a third speech act.

    🔑 WHY THIS IS NOT A `Finding`. A `Determination` is a per-claim OUTCOME.
    A statement about what a whole run left unexamined is not one, and forcing
    it into that field broke three consumers on 2026-09-03: carried as
    UNVERIFIED it turned a clean run into `WARNING` via `status_for`, inflated
    both results tables with a row belonging to no citation, and tripped the
    MCP's not-run predicate so a check that had returned a FLAG was reported as
    never having run.

    ⭐ Same reasoning that put `conflict_log` beside `findings` rather than
    inside them: surfacing a conflict is not the same speech act as flagging an
    error. Neither is disclosing a limit.

    ⚠️ IT IS NOT A FAILURE AND MUST NOT READ AS ONE. A check reporting that it
    reached 51% of what it looked at is working correctly and saying so. The
    reason to carry it is rule 1 — a check that did not run
    must not read as a check that passed — and rule 5, publish what the control
    does not cover.
    """

    check: CheckClass
    examined: int = Field(ge=0, description="Items this check considered")
    reached: int = Field(ge=0, description="Of those, how many it could actually decide")
    summary: str = Field(description="One line, readable without the numbers")
    basis: str = Field(description="Why the gap exists, and what it means for the reader")
    detail: dict[str, int] = Field(
        default_factory=dict,
        description="Optional breakdown — e.g. which reporter series went unchecked, and how often",
    )

    @model_validator(mode="after")
    def _reached_cannot_exceed_examined(self) -> Self:
        if self.reached > self.examined:
            raise ValueError(
                f"reached ({self.reached}) exceeds examined ({self.examined}) — "
                "a check cannot decide more items than it considered"
            )
        return self

    @property
    def missed(self) -> int:
        return self.examined - self.reached

    @property
    def complete(self) -> bool:
        """True when the check reached everything it examined.

        ⭐ A complete note still SPEAKS: a reader cannot distinguish "nothing
        was skipped" from "the note failed to emit", and silence is exactly the
        ambiguity an empty-note defect had just demonstrated. An affirmative
        sentence removes it.
        """
        return self.examined > 0 and self.reached == self.examined


class CitationAnchor(BaseModel):
    """One citation as written, and its (start, end) in the text the gate checked."""

    citation: str = Field(description="The citation as extracted (`Authority.citation`)")
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class ClaimAnchor(BaseModel):
    """Where one claim's sentence, citations and quotations sit in the checked text."""

    sentence: tuple[int, int]
    citations: list[CitationAnchor] = Field(default_factory=list)
    quotes: list[tuple[int, int]] = Field(
        default_factory=list,
        description="Each checked quotation's (start, end), its quotation marks included",
    )
    quote_citations: list[str | None] = Field(
        default_factory=list,
        description="For each entry of `quotes`, the citation it is bound to, or None",
    )


class TextAnchors(BaseModel):
    """Positions in the text the gate checked, for a caller that marks up the source document.

    Offsets are into the CHECKED text: the output after the court-filing clean-up, which can
    differ from `output_text`. `text_sha256` is that text's digest, so a caller can refuse
    when its own text is not the one these offsets are into.
    """

    text_sha256: str
    claims: dict[str, ClaimAnchor] = Field(default_factory=dict)
    statutes: list[CitationAnchor] = Field(
        default_factory=list,
        description="Every place a statutory, regulatory or rule citation is written",
    )
    statutes_unplaced: list[str] = Field(
        default_factory=list,
        description="Statutory citations found with no end position, so not placed",
    )


class VerificationVerdict(BaseModel):
    """Output of the Submission Gate."""

    status: GateStatus
    findings: list[Finding] = Field(default_factory=list)
    conflict_log: list[ConflictEntry] = Field(default_factory=list)
    coverage_log: list[CoverageNote] = Field(default_factory=list)
    checks_not_run: list[CheckClass] = Field(
        default_factory=list,
        description=(
            "Checks that did not run, recorded by the gate that skipped them. "
            "🔑 Carried EXPLICITLY because reconstructing it downstream from the "
            "shape of findings is a proxy for the property, and it broke: see "
            "`CoverageNote`."
        ),
    )
    citations_extracted: int | None = Field(
        default=None,
        description=(
            "Case and statutory citations the gate extracted from the text, counted "
            "where they were extracted. None when not recorded. 🔑 Carried so a caller "
            "can say '0 citations were extracted' without inferring it from the shape "
            "of NOT_APPLICABLE findings (since 2026-10-12)."
        ),
    )
    audit_event_id: str
    schema_version: str = SCHEMA_VERSION
    completed_at: datetime = Field(default_factory=_utcnow)
    claim_anchors: TextAnchors | None = Field(
        default=None,
        exclude=True,
        description=(
            "Where each claim and statutory citation sits in the checked text. None when "
            "the claims were supplied by the caller. Excluded from every dump: it is for "
            "Word write-back, not for the record."
        ),
    )

    # --- Derived views ---

    @property
    def verified(self) -> list[Finding]:
        return [f for f in self.findings if f.determination is Determination.VERIFIED]

    @property
    def decided_verified(self) -> list[Finding]:
        """VERIFIED by a deterministic comparison — the only findings a
        'verified' count may honestly include."""
        return [f for f in self.verified if f.mode is FindingMode.DECIDE]

    @property
    def judged(self) -> list[Finding]:
        """Every finding a MODEL produced, whatever its determination. Counted
        apart from decided ones so a judged pass never inflates a verified count."""
        return [f for f in self.findings if f.mode is FindingMode.FLAG]

    @property
    def flagged(self) -> list[Finding]:
        return [f for f in self.findings if f.determination is Determination.FLAGGED]

    @property
    def unverified(self) -> list[Finding]:
        return [f for f in self.findings if f.determination is Determination.UNVERIFIED]

    @property
    def blocking(self) -> list[Finding]:
        return [f for f in self.flagged if f.severity is Severity.BLOCKING]

    @property
    def status_of_what_ran(self) -> GateStatus:
        """The status with the rows for checks that did not run set aside.

        Equal to `status` except under READY_FOR_REVIEW, where it says what kind
        of clean the checks that ran gave (PASSED, PASSED_BOUNDED or
        NOT_FLAGGED), so a renderer still prints the bounded-search or the
        judged-pass line beneath the status."""
        return self.status_for([f for f in self.findings if not f.not_performed])

    @property
    def for_review(self) -> list[Finding]:
        """Marked worth a second look by a model; NOT findings of error (0.3.0).
        Every renderer prints this count beside the status, because the status
        reports accusations only and a caller branching on it never sees these."""
        return [f for f in self.findings if f.is_for_review]

    @staticmethod
    def status_for(findings: list[Finding]) -> GateStatus:
        """Fail-closed status derivation.

        Any blocking finding blocks. Any warning-level flag, or any claim whose
        ground truth could not be retrieved, downgrades to WARNING — an
        unverifiable claim is never silently passed. And when nothing was
        actually examined — no finding is VERIFIED or FLAGGED — the status is
        NOTHING_VERIFIED, never PASSED: an empty or unparseable document has
        not been checked, and must not read as if it had been.

        A clean run carrying a bounded absence finding returns PASSED_BOUNDED
        rather than PASSED. The distinction is the whole of what an absence
        check can honestly claim: it searched and found nothing, which over an
        incomplete corpus is not the same as there being nothing. The checks
        already say so in `basis`; nothing downstream reads `basis`, so the
        bound has to be visible in the status a caller branches on.

        The same argument with `mode` in place of `basis`: a clean run in which
        ANY pass is FLAG-mode — a model judged, nothing was decided for that
        claim — returns NOT_FLAGGED rather than PASSED, including a mixed run
        where other claims were decided clean. Before schema 0.2.0 such a run
        fell through to PASSED, which read a model's opinion as a decided pass.

        A row for a check that did not run (`not_performed`: not checked in this
        release, no model, or the network off) never gives WARNING by itself.
        When it is the only gap, a run that would read PASSED, PASSED_BOUNDED or
        NOT_FLAGGED reads READY_FOR_REVIEW instead: the run completed and found
        nothing wrong in what it checks, and some checks did not run. A run that
        examined nothing still reads NOTHING_VERIFIED.
        """
        for f in findings:
            if f.determination is Determination.FLAGGED and f.severity is Severity.BLOCKING:
                return GateStatus.BLOCKED
        for f in findings:
            # 🔴 VERIFIED_WITH_MISMATCH added 2026-08-28. Emitting a new
            # determination does not by itself change what the gate does: the
            # finding was produced correctly and `status_for` matched none of its
            # clauses, so a name mismatch returned PASSED. A control that is
            # correct and gates nothing — the WARNING determination lived in the
            # finding and not in the status a caller branches on.
            # A row for a check that did not run (`not_performed`) is UNVERIFIED
            # too, but it says nothing about the draft. It is set aside here and
            # read at the end: READY_FOR_REVIEW, never WARNING, when it is the
            # only kind of gap.
            if (f.determination is Determination.UNVERIFIED and not f.not_performed) or (
                f.determination
                in (Determination.FLAGGED, Determination.VERIFIED_WITH_MISMATCH)
                and f.severity is Severity.WARNING
            ):
                return GateStatus.WARNING
        not_performed = any(f.not_performed for f in findings)
        findings = [f for f in findings if not f.not_performed]
        if not any(
            f.determination
            in (
                Determination.VERIFIED,
                Determination.VERIFIED_WITH_MISMATCH,
                Determination.FLAGGED,
            )
            for f in findings
        ):
            return GateStatus.NOTHING_VERIFIED
        # Precedence, highest first: BLOCKED > WARNING > NOTHING_VERIFIED >
        # READY_FOR_REVIEW > NOT_FLAGGED > PASSED_BOUNDED > PASSED.
        # READY_FOR_REVIEW replaces the last three only when a not-performed
        # row exists; a run that examined nothing reads NOTHING_VERIFIED with or
        # without one. A judged pass sits BELOW a
        # bounded absence: a bounded absence is a deterministic search with a
        # declared limit, a judged pass is an opinion. A run carrying both reads
        # NOT_FLAGGED.
        # 🔑 A review prompt (FLAGGED at ADVISORY) is a model's judgment, not an
        # accusation, so it demotes the run exactly as a judged pass does —
        # NOT_FLAGGED, never PASSED. Before 0.3.0 ADVISORY was
        # handled nowhere, so a run carrying one read PASSED, exit 0: cleaner than
        # a run where the model found nothing, as measured.
        if any(
            (
                f.mode is FindingMode.FLAG
                and f.determination
                in (Determination.VERIFIED, Determination.VERIFIED_WITH_MISMATCH)
            )
            or f.is_for_review
            for f in findings
        ):
            return GateStatus.READY_FOR_REVIEW if not_performed else GateStatus.NOT_FLAGGED
        if not_performed:
            return GateStatus.READY_FOR_REVIEW
        if any(f.bounded_negative for f in findings):
            return GateStatus.PASSED_BOUNDED
        return GateStatus.PASSED
