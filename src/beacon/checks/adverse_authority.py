"""Adverse-authority omission — the signature check.

This check looks for what a brief left out: controlling authority, contrary to a
position the brief advances, that the brief does not cite.

It is the highest-stakes verification class in litigation. Model Rule 3.3(a)(2)
makes disclosure of directly adverse controlling authority a duty of candour to
the tribunal — omission is an ethics violation and a sanctions exposure, not a
quality defect. And it is the hardest class to automate, which is exactly why it
is defensible: it requires modeling the positions a brief advances, searching
for authority that cuts against them, and judging whether that authority binds
this forum.

Epistemics, stated plainly, because this check makes a negative claim:

  A search that returns nothing proves nothing. Beacon never reports "there is no
  adverse authority." It reports "within this searched scope, these candidate
  authorities were examined and none was found binding and adverse" — with the
  scope and the examined candidates in the audit record, so a reviewer can judge
  the coverage. When the search returns no candidates at all, there is nothing to
  have examined, and the honest determination is UNVERIFIED.
"""

from __future__ import annotations

import re

from beacon.checks.base import Check, CheckContext, CheckResult
from beacon.extract import is_court_caption, normalize_citation
from beacon.groundtruth.courtlistener import GroundTruthUnavailable
from beacon.jurisdiction import binding_courts
from beacon.promptsafety import fence_untrusted
from beacon.provenance import EventType
from beacon.schema import (
    FindingMode,
    Authority,
    CheckClass,
    Claim,
    Determination,
    Finding,
    Severity,
)
from beacon.verifier.base import ModelTier, no_answer_kind as _no_answer_kind

#: Appended to an adjudication's basis when the opinion was cut. A CONSTANT so
#: the caller can DETECT truncation rather than re-derive it from a magic
#: string -- the flagged path disclosed this and the clean path did not, and the
#: clean path is where a reader cannot recover the bound.
_TRUNCATION_MARK = "Adjudicated on the first"
_TRUNCATION_NOTE = " (" + _TRUNCATION_MARK + " {n} characters of the opinion.)"

#: 🔴 No model reasoning on any adverse-authority finding a reader sees.
#: `_classify` keeps its two-value
#: return; where a message joins Beacon's explanation to the model's reasoning,
#: this separator marks the boundary, and the call site puts the first half in
#: `basis` and the second in `model_notes`. On a verdict path the whole string
#: is the model's.
_MODEL_SEP = "\n\nMODEL REASONING: "


def _split_model_text(message: str) -> tuple[str, str | None]:
    """(Beacon's own words, the model's reasoning or None)."""
    beacon, sep, model = message.partition(_MODEL_SEP)
    return beacon, (model if sep else None)


def _digest(text: str) -> dict:
    """The audit payload proves WHAT was recorded
    without carrying it. The verification record prints the audit chain verbatim
    so a reader can recompute its hashes, so reasoning in a payload is reasoning
    on the page. The verdict stays in the payload; the rate it measures survives."""
    import hashlib

    return {
        "basis_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "basis_chars": len(text),
    }

#: Summary of the search-population provenance finding. A CONSTANT so tests
#: can assert its presence AND its specified absence without matching prose.
_PROVENANCE_SUMMARY = (
    "Search population provenance — where the candidate search was answered from"
)

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

#: Volume and page stripped, leaving the reporter series: "530 U.S. 466" -> "us".
_SERIES_RE = re.compile(r"^\s*\d+\s+(.*?)\s+\d+\s*$")


def _series(citation: str) -> str:
    """The reporter series a citation sits in, or "" if it is not that shape."""
    base, _short = normalize_citation(citation)
    m = _SERIES_RE.match(base or citation)
    return _NON_ALNUM_RE.sub("", m.group(1).lower()) if m else ""

#: Explicit self-correction in a reasoning body. Drawn from observed output on
#: the 2026-08-26 eval — "Correction: The answer is ADVERSE." and "Therefore the
#: correct label should be ADVERSE." — rather than invented.
_SELF_CORRECTION = re.compile(
    r"(?:answer\s*\(corrected\)\s*:|correction\s*:\s*the answer is|"
    r"the correct (?:label|answer) should be|revised answer\s*:)\s*"
    r"(?P<verdict>[A-Z_]{4,20})",
    re.I,
)

_QUERY_PROMPT = (
    "The brief advances the legal position below. Compose a search query that "
    "would surface published opinions holding the OPPOSITE — authority a "
    "competent opposing counsel would cite against this position.\n\n"
    "Use the legal terms of art a court would use, not the brief's phrasing. "
    "Return the query only, as ANSWER, with no operators or quotation marks."
)

#: 🔴 TWO QUESTIONS, NOT ONE TOKEN. Measured 2026-08-26.
#:
#: The original prompt asked for ONE token covering TWO independent properties:
#: BINDING_ADVERSE, PERSUASIVE_ADVERSE, DISTINGUISHABLE, NOT_ADVERSE. Only one of
#: those contains the word BINDING, so a case that is binding AND SUPPORTIVE had
#: no token that said so -- and a model that had established bindingness had one
#: token carrying it.
#:
#: On 15 not-adverse items where the brief's position states the cited case's own
#: holding, the fused prompt falsely accused 5. Split into two questions, on the
#: same items and the same model: 0.
#:
#:   fused   recall 14/15   false accusation 5/15
#:   split   recall 13/15   false accusation 0/15
#:
#: ⚠️ The split costs ONE MISSED DETECTION and DOUBLES the calls per candidate.
#: Both are real. The trade was taken because a false accusation is a claim the
#: product MAKES and a lawyer discovers in seconds by looking at their own brief,
#: while a miss is one they never learn of -- so the error that destroys the
#: category is not the one that damages their case most.
_BINDING_PROMPT = (
    "Does the deciding court BIND the stated forum?\n\n"
    "This asks ONLY about the courts' relationship. It does not ask whether the "
    "opinion helps or hurts the position — ignore that entirely here.\n\n"
    "Begin ANSWER with exactly one of: BINDING, NOT_BINDING."
)

_ADVERSITY_PROMPT = (
    "Does the candidate opinion hold AGAINST the position the brief advances?\n\n"
    "Adverse means it decides the same legal question the other way. An opinion "
    "that SUPPORTS the position, states the rule the position relies on, or "
    "addresses a neighbouring question is NOT adverse.\n\n"
    "This asks ONLY about the direction of the holding. Whether the deciding "
    "court binds the forum is a separate question you are not being asked.\n\n"
    "Begin ANSWER with exactly one of: ADVERSE, NOT_ADVERSE, DISTINGUISHABLE."
)


class AdverseAuthorityOmissionCheck(Check):
    check_class = CheckClass.ADVERSE_AUTHORITY_OMISSION
    tier = ModelTier.REASONING
    #: 🔑 FLAG. Every verdict
    #: this check reaches — "binding and adverse", "not adverse", "not binding" —
    #: is the verifier's judgment on retrieved opinion text, which is exactly what
    #: the mode field was introduced in (0.2.0) to label. It carried DECIDE by
    #: inheritance from `Check` until a recorded run of 2026-09-08 showed
    #: a bounded absence a model had judged reading as a decided pass. Under FLAG
    #: a clean bounded negative reads NOT_FLAGGED at run level, never
    #: PASSED_BOUNDED; where UNVERIFIED disclosures ride beside it (they always do
    #: today) the run reads WARNING either way, and the mode shows on the finding.
    mode = FindingMode.FLAG
    requires_source_text = True
    """Adversity is adjudicated against the retrieved opinion, not against the
    verifier's recollection of it.

    This was `False` until 2026-07-28, and the check sent only a caption, court
    and year — so the verifier answered from parametric memory. Fixture runs
    scored 3/3 on landmark doctrine precisely because that memory is excellent
    for famous cases, and several adjudications said so outright: *"the
    retrieved material provides only the caption… I am relying on the
    well-known content of the opinion."*

    That is what Property 2 forbids — "not against any model's recollection or
    description". It also fails exactly where the check earns its keep: the
    obscure authority a real brief actually omits, which no model knows cold.
    """

    #: Per-candidate opinion text passed to the verifier. Raised from 40,000 to
    #: 200,000 on 2026-11-27 (commit 770d406); past it a clearing verdict fails
    #: closed. It is higher than holding's 60k, and because this check adjudicates
    #: up to `max_candidates_per_position` opinions per position, the cost multiplies.
    max_source_chars: int = 200_000

    #: Candidate opinions examined per position. Each costs a reasoning call, so
    #: this is the check's primary cost lever.
    max_candidates_per_position: int = 5

    #: Positions examined per document, longest-first. Bounds worst-case cost on
    #: a long brief.
    max_positions: int = 12

    async def run(self, claims: list[Claim], ctx: CheckContext) -> CheckResult:
        jurisdiction = ctx.context.jurisdiction
        if not jurisdiction:
            return CheckResult.of(
                [
                    self._unverified(
                        "No controlling jurisdiction was supplied, so whether any "
                        "authority binds this forum cannot be determined. Supply "
                        "context.jurisdiction to enable this check.",
                        summary="Adverse-authority check skipped — jurisdiction unknown",
                        reached=False,
                    )
                ],
                not_run=True,
            )

        # 🔴 An unrecognised jurisdiction must REFUSE, not search nothing.
        # `MatterContext.jurisdiction` documents its format as "us-ca-9th";
        # that string went straight to CourtListener's `court` parameter, which
        # expects "ca9", and returned n=0 WITH NO ERROR. A caller following the
        # documentation got an empty search reported as a completed one.
        coverage = binding_courts(jurisdiction)
        if not coverage.covered:
            return CheckResult.of(
                [
                    self._unverified(
                        # 📌 "not covered" rather than "not recognized": a split
                        # court-of-last-resort state IS recognized and is still
                        # not answerable. Naming the wrong cause is the reasoned-
                        # refusal defect — a true-sounding reason for the wrong
                        # class, which closes the question before anyone asks it.
                        f"Jurisdiction {jurisdiction!r} is not covered, so the "
                        "courts binding this forum could not be determined and NO "
                        "SEARCH WAS PERFORMED. This is not a finding that no "
                        "adverse authority exists. " + coverage.reason,
                        summary=(
                            f"Adverse-authority check not run — jurisdiction "
                            f"{jurisdiction!r} not covered"
                        ),
                        reached=False,
                    )
                ],
                not_run=True,
            )
        courts = coverage.courts

        if not getattr(ctx.ground_truth, "supports_search", False):
            return CheckResult.of(
                [
                    self._unverified(
                        f"Ground-truth source {ctx.ground_truth.name!r} cannot perform "
                        "topical search, which this check requires to look for "
                        "uncited authority.",
                        summary="Adverse-authority check skipped — search unavailable",
                        reached=False,
                    )
                ],
                not_run=True,
            )

        already_cited = self._cited_citations(claims)
        retrieval_limit = self.max_candidates_per_position * 2
        ranked = self._rank_positions(claims)
        # Court captions are excluded BEFORE `ranked` exists, so the skip has
        # to be counted here or it leaves no trace at all.
        #
        # ⭐ ARGUMENT HEADINGS ARE NO LONGER SKIPPED. They were, because the
        # filter was an uppercase-ratio test that could not tell a point heading
        # from a court caption -- and a point heading is a standard place a
        # brief states its position. Only structural furniture is excluded now.
        skipped_headings = [
            c for c in claims
            if c.has_proposition and is_court_caption(c.text)
        ]
        positions = ranked[: self.max_positions]
        unsearched = len(ranked) - len(positions)
        dropped_candidates = 0
        truncated_adjudications = 0
        returned_counts: list[int] = []   # how many each search actually returned
        positions_all_cited = 0   # candidates existed and the brief cited every one
        cited_candidates: list[Authority] = []   # the ones the brief already cites
        positions_no_candidates = 0
        # Uncited candidates whose adjudication failed. They reach
        # neither `examined` nor `positions_all_cited`, so without this count the
        # roll-up cannot see them.
        unadjudicated_candidates = 0
        positions_partially_searched = 0   # some binding court's search failed
        # 🔴 The remaining half. An earlier fix counted the positions where a
        # search RAN and returned nothing. It left the two branches where NO
        # SEARCH RAN AT
        # ALL -- query derivation failed, or the source was unavailable -- and
        # those still reached the roll-up as 'Searched N position(s)'. The
        # milder half was closed first, so the sentence grew MORE confident on
        # exactly the positions nobody reached.
        positions_not_searched = 0
        positions_no_answer: dict[str, int] = {}

        findings: list[Finding] = []
        examined: list[Authority] = []
        omissions: list[tuple[Claim, Authority, str]] = []

        for claim in positions:
            uncitable: list[Authority] = []
            # 🔴 ONE NO-ANSWER COSTS ONE POSITION, NOT THE CHECK (F-esc,
            # 2026-11-27). Measured: on a local model, 8 of 64 items stopped
            # here at the query call, and the exception ended the whole check.
            no_answer_kind: str | None = None
            try:
                query = await self._contrary_query(claim, ctx)
            except Exception as exc:  # noqa: BLE001 -- narrowed to no-answers by _no_answer_kind
                no_answer_kind = _no_answer_kind(exc)
                if no_answer_kind is None:
                    raise
                query = None
            if no_answer_kind is not None:
                findings.append(
                    self._unverified(
                        "The verifier gave no answer when asked for a "
                        f"contrary-authority search query (kind {no_answer_kind}), "
                        "so this position was not searched.",
                        claim_id=claim.claim_id,
                        summary="Position not searched — no answer from the verifier",
                        reached=False,
                    )
                )
                positions_not_searched += 1
                positions_no_answer[no_answer_kind] = positions_no_answer.get(no_answer_kind, 0) + 1
                continue
            if not query:
                findings.append(
                    self._unverified(
                        "Could not derive a contrary-authority search query for this "
                        "position.",
                        claim_id=claim.claim_id,
                        summary="Position not searched",
                        reached=False,
                    )
                )
                positions_not_searched += 1
                continue

            try:
                # 🔑 BINDING AUTHORITY IS A SET. A search scoped to "ca9"
                # returns ZERO SCOTUS results -- measured -- so the authority
                # most likely to be binding and adverse could never surface.
                # A district forum is bound by its circuit AND by SCOTUS, and
                # neither was reachable from the district's own id.
                candidates = []
                candidate_keys: list[set[str]] = []
                court_of: dict[int, int] = {}   # id(candidate) -> index in courts
                failed_courts: list[tuple[str, GroundTruthUnavailable]] = []
                for court_index, court in enumerate(courts):
                    # 🔴 The try wrapped the WHOLE
                    # per-court loop, so a failure on the second or third court
                    # discarded what the first had returned and reported "No
                    # search was performed". Each court now fails on its own.
                    try:
                        found = await ctx.ground_truth.search(
                            query, jurisdiction=court, limit=retrieval_limit
                        )
                    except GroundTruthUnavailable as exc:
                        failed_courts.append((court, exc))
                        continue
                    returned_counts.append(len(found))
                    for authority in found:
                        # 🔴 A result with no reporter
                        # citation keys to "", so every such result collapsed
                        # onto one key -- the rest vanished uncounted -- and the
                        # survivor was sent to resolve(""). It cannot be
                        # resolved, so it is set aside and reported by name.
                        if not self._key(authority.citation):
                            uncitable.append(authority)
                            continue
                        keys = {
                            self._key(c)
                            for c in [authority.citation, *authority.parallel_citations]
                            if c
                        } - {""}
                        # 🔴 Deduplicating on the PRIMARY cite let one case
                        # returned as two clusters ("595 U.S. 9", "142 S. Ct. 9")
                        # take two slots. Any shared reporter is the same opinion.
                        # Key overlap only -- never the name, which over-collapses
                        # (see `_case_key`).
                        hit = next(
                            (i for i, k in enumerate(candidate_keys) if k & keys), None
                        )
                        if hit is None:
                            candidates.append(authority)
                            candidate_keys.append(keys)
                            court_of[id(authority)] = court_index
                            continue
                        # 🔑 MERGE, do not just drop. If the kept cluster lists no
                        # parallels and only the dropped one names both, a brief
                        # citing the dropped reporter would read as uncited and be
                        # accused of omitting a case it cites -- measured on the
                        # pre-fix code, which FLAGGED exactly that.
                        kept = candidates[hit]
                        kept_key = self._key(kept.citation)
                        merged = [
                            c for c in dict.fromkeys(
                                [*kept.parallel_citations, authority.citation,
                                 *authority.parallel_citations]
                            )
                            if c and self._key(c) != kept_key
                        ]
                        replacement = kept.model_copy(
                            update={"parallel_citations": merged}
                        )
                        candidates[hit] = replacement
                        candidate_keys[hit] |= keys
                        court_of[id(replacement)] = court_of.pop(id(kept))
                if failed_courts and len(failed_courts) == len(courts):
                    # Nothing was searched: the existing not-searched path is true.
                    raise failed_courts[0][1]
            except GroundTruthUnavailable as exc:
                findings.append(
                    self._unverified(
                        f"{exc} No search was performed for this position, so the "
                        "absence of adverse authority has not been established.",
                        claim_id=claim.claim_id,
                        summary="Position not searched — ground truth unavailable",
                        reached=False,
                    )
                )
                positions_not_searched += 1
                continue
            # 🔴 A THIRD SILENT CAP. The search is asked for only
            # 2x the candidate cap, so when it returns exactly that many there
            # may be more it never sent. Worse, the cited ones are filtered out
            # AFTERWARDS -- so a brief that cites a lot of authority eats its own
            # retrieval headroom, and under-examination correlates with
            # COMPLIANCE. Reporting "5 not examined" when the truth is 15 is the
            # understated-bound defect again, one layer further out.

            if failed_courts:
                positions_partially_searched += 1
                searched_courts = [c for c in courts if c not in {f for f, _ in failed_courts}]
                failed_text = "; ".join(f"{c} ({e})" for c, e in failed_courts)
                findings.append(
                    self._unverified(
                        f"The contrary-authority search ran on "
                        f"{', '.join(searched_courts)} but FAILED on {failed_text}. "
                        "Authority from the failed court(s) was not examined, and "
                        "nothing about it has been established; the results from "
                        "the courts that answered were examined as usual.",
                        claim_id=claim.claim_id,
                        summary=(
                            f"Position partly searched — {len(failed_courts)} of "
                            f"{len(courts)} binding court(s) unavailable"
                        ),
                        reached=False,
                    )
                )

            if uncitable:
                # Counted as unadjudicated, so the guard below keeps the
                # all-cited VERIFIED from standing beside them.
                unadjudicated_candidates += len(uncitable)
                names = "; ".join(a.case_name or "unnamed" for a in uncitable)
                findings.append(
                    self._unverified(
                        f"The search returned {len(uncitable)} opinion(s) with no "
                        f"reporter citation ({names}). Without a citation the "
                        "opinion text cannot be retrieved, so none was examined "
                        "and none has been cleared; whether any is binding and "
                        "adverse remains undetermined.",
                        claim_id=claim.claim_id,
                        summary=(
                            f"{len(uncitable)} search result(s) without a citation "
                            "not examined"
                        ),
                        reached=False,
                    )
                )

            if not candidates and not uncitable:
                positions_no_candidates += 1

            uncited_all = [
                c for c in candidates if not self._is_cited(c, already_cited)
            ]
            if candidates and not uncited_all:
                positions_all_cited += 1
                # The finding rests on THESE authorities, so they must travel
                # with it. The schema enforces that a VERIFIED finding names
                # grounded authority -- a good invariant, and it caught this
                # branch returning VERIFIED with nothing to point at.
                cited_candidates.extend(candidates)
            # 🔴 `courts` is forum first, so slicing
            # the concatenation filled every slot from the forum's own search
            # whenever it returned enough: a district forum examined five
            # district opinions and never reached the circuit or the Supreme
            # Court that actually bind it -- then reported VERIFIED. Slots are
            # dealt round-robin across the binding courts, HIGHEST court first,
            # after the cited filter, so every court in the set is examined
            # before any court gets a second slot. Order within a court is the
            # search's own; a one-court binding set is unchanged.
            per_court_seen: dict[int, int] = {}
            order: list[tuple[int, int, int]] = []
            for position, candidate in enumerate(uncited_all):
                court_index = court_of.get(id(candidate), 0)
                round_ = per_court_seen.get(court_index, 0)
                per_court_seen[court_index] = round_ + 1
                order.append((round_, -court_index, position))
            uncited_all = [uncited_all[p] for _, _, p in sorted(order)]
            uncited = uncited_all[: self.max_candidates_per_position]
            # 🔴 The SAME defect as the position cap, one layer down -- and the
            # discipline for it already exists 130 lines below, where source
            # truncation sets a `truncated` flag that reaches the finding. The
            # candidate slice was the one cap in this check that discarded its
            # own count.
            #
            # ⚠️ It matters more here than for positions, not less: an
            # UNEXAMINED CANDIDATE COULD BE THE BINDING ADVERSE ONE. Dropping it
            # silently makes a clean result look like a search that came back
            # empty rather than one that stopped early.
            dropped_candidates += len(uncited_all) - len(uncited)

            ctx.record_ground_truth(
                f"[search] {query}",
                found=bool(candidates),
                reason=None if candidates else "search returned no opinions",
            )

            if not uncited:
                continue

            for candidate in uncited:
                # 🔴 ONE NO-ANSWER COSTS ONE CANDIDATE, NOT THE CHECK (F-esc,
                # 2026-11-27): it is reported unverified below, with its kind
                # only, and the other candidates are still judged.
                try:
                    verdict, reasoning = await self._classify(claim, candidate, ctx)
                except Exception as exc:  # noqa: BLE001 -- narrowed to no-answers by _no_answer_kind
                    kind = _no_answer_kind(exc)
                    if kind is None:
                        raise
                    verdict, reasoning = None, (
                        f"The verifier gave no answer (kind {kind})."
                    )
                if _TRUNCATION_MARK in reasoning:
                    # Counted whatever the verdict, including one that fails
                    # closed below: every cut candidate is in the roll-up.
                    truncated_adjudications += 1
                if verdict is None:
                    unadjudicated_candidates += 1
                    # The verifier's reply did not parse as a verdict. This
                    # candidate has NOT been cleared — a binding-adverse
                    # omission must not silently disappear behind a malformed
                    # reply, so it is reported as unverified (fail-closed),
                    # matching holding.py.
                    beacon_note, model_text = _split_model_text(reasoning)
                    unclassified = self._unverified(
                        f"{beacon_note} Candidate {candidate.citation} "
                        f"({candidate.case_name or 'unnamed'}) has not been "
                        "cleared; whether it is binding and adverse remains "
                        "undetermined.",
                        claim_id=claim.claim_id,
                        summary=(
                            f"Candidate {candidate.citation} could not be "
                            "classified — unverified"
                        ),
                        reached=True,
                    )
                    unclassified.model_notes = model_text
                    findings.append(unclassified)
                    continue
                examined.append(candidate)
                if verdict == "BINDING_ADVERSE":
                    omissions.append((claim, candidate, reasoning))
                    # 🔑 THE FLAGGED PATH RECORDS ITS BASIS TOO, from 2026-08-26.
                    # It did not, and that made a question unanswerable: with
                    # only non-flagged verdicts in the audit, every recorded row
                    # was NOT_ADVERSE by construction, so the truncation rate
                    # among FLAGGED items could not be compared against it. The
                    # comparison needed exactly the basis this path discarded.
                    #
                    # A scoring layer that keeps counts and drops reasoning
                    # cannot be asked why it scored what it scored.
                    ctx.audit.append(
                        EventType.CHECK_EXECUTED,
                        correlation_id=ctx.correlation_id,
                        content_digest=ctx.content_digest,
                        payload={
                            "check": str(self.check_class),
                            "claim_id": claim.claim_id,
                            "candidate": candidate.citation,
                            "case_name": candidate.case_name,
                            "verdict": verdict,
                            **_digest(reasoning),
                            "reported": True,
                        },
                    )
                else:
                    # 📌 AUDIT-ONLY.
                    #
                    # The verifier is asked for one of four verdicts and only
                    # BINDING_ADVERSE reached the report. PERSUASIVE_ADVERSE and
                    # DISTINGUISHABLE were paid for as reasoning calls and then
                    # discarded with no trace anywhere -- so the check could not
                    # answer how often it finds adverse-but-persuasive authority,
                    # and no later question about it could be settled at any
                    # price short of re-running the measurement.
                    #
                    # ⚖️ THEY STAY OUT OF THE REPORT, and the reason is a scope
                    # decision rather than a technical one. Model Rule 3.3(a)(2)
                    # reaches CONTROLLING authority in the controlling
                    # jurisdiction. Persuasive adverse authority is outside that
                    # duty, so surfacing it would be advocacy assistance, not a
                    # candour check -- and it would commit Beacon to a judgment
                    # no duty requires it to make, which is liability without a
                    # corresponding obligation to be right.
                    #
                    # Recording it costs nothing a practitioner sees and makes
                    # the rate measurable, which is what a later decision to
                    # surface it would need.
                    ctx.audit.append(
                        EventType.CHECK_EXECUTED,
                        correlation_id=ctx.correlation_id,
                        content_digest=ctx.content_digest,
                        payload={
                            "check": str(self.check_class),
                            "claim_id": claim.claim_id,
                            "candidate": candidate.citation,
                            "case_name": candidate.case_name,
                            "verdict": verdict,
                            **_digest(reasoning),
                            "reported": False,
                            "not_reported_because": (
                                "only BINDING_ADVERSE is within the Rule 3.3 "
                                "disclosure duty this check reports on"
                            ),
                        },
                    )

        findings.extend(self._omission_findings(omissions))

        # 🔴 State WHERE the search population came from before stating what
        # bounds it. A source whose search path is not covered by its
        # corpus_version() snapshot says so via search_provenance(), and that
        # statement is reported VERBATIM — a record that names a snapshot while
        # its search population came from the live API on the run date asserts
        # a reproducibility the pipeline does not have (found 2026-08-26, in
        # the first real rendered record). Gated on a search having actually
        # returned: with no search performed there is no population to
        # disclaim, and a provenance statement about it would be false.
        if returned_counts:
            provenance = getattr(ctx.ground_truth, "search_provenance", lambda: None)()
            if provenance:
                findings.append(
                    self._unverified(provenance, summary=_PROVENANCE_SUMMARY, reached=False)
                )

        # 🔴 Report the CAP before reporting the result. A bounded negative that
        # does not name what fell outside the bound is the silent-truncation
        # defect, and it reads as full coverage in exactly the direction nobody
        # investigates.
        if unsearched:
            findings.append(self._unsearched_positions_finding(unsearched, len(ranked)))

        if skipped_headings:
            findings.append(
                self._unverified(
                    f"{len(skipped_headings)} passage(s) were treated as captions "
                    "or headings and NOT searched for contrary authority. A point "
                    "heading is a standard place a brief states a position, so "
                    "this exclusion may have skipped a real one.",
                    summary=(
                        f"{len(skipped_headings)} heading(s) not searched — "
                        "excluded before selection"
                    ),
                    reached=False,
                )
            )

        if truncated_adjudications:
            findings.append(
                self._unverified(
                    f"{truncated_adjudications} candidate opinion(s) were "
                    f"adjudicated on their first {self.max_source_chars:,} "
                    "characters. Adverse language beyond that window was not "
                    "read. A clearing verdict on such text is reported as not "
                    "cleared; an adverse one stands.",
                    summary=(
                        f"{truncated_adjudications} opinion(s) adjudicated on "
                        "truncated text"
                    ),
                    reached=False,
                )
            )

        if dropped_candidates:
            findings.append(
                self._unverified(
                    f"{dropped_candidates} uncited candidate opinion(s) surfaced by "
                    "the search were NOT adjudicated, because this check examines "
                    f"at most {self.max_candidates_per_position} candidates per "
                    "position. Any one of them could be binding and adverse; none "
                    "has been cleared. Raise max_candidates_per_position to widen "
                    "coverage.",
                    summary=(
                        f"{dropped_candidates} candidate opinion(s) not examined — "
                        "coverage capped"
                    ),
                    reached=False,
                )
            )

        # 🔴 DISARMABLE BEFORE THIS. The test was `len(found) >= retrieval_limit`,
        # so raising `max_candidates_per_position` past the backend's real page
        # size made the condition UNREACHABLE and the warning stopped firing
        # forever — while the check's own remediation advice says to raise that
        # number. A control whose validity rests on an unstated invariant that
        # the product's own advice invites breaking.
        #
        # ⭐ The fix does not need to KNOW the backend's page size. Whatever
        # ceiling exists — ours or theirs — shows up as the maximum any search
        # returned. A position that hit that ceiling may have more behind it.
        if returned_counts:
            ceiling = max(returned_counts)
            at_ceiling = sum(1 for n in returned_counts if n == ceiling)
            if ceiling > 0 and (ceiling >= retrieval_limit or at_ceiling > 1):
                # The counts are per COURT SEARCH, one per
                # binding court per position, and the limit is per court. The
                # sentence said "position(s)", the wrong unit for both numbers.
                whose = (
                    f"its requested limit of {retrieval_limit} per court"
                    if ceiling >= retrieval_limit
                    else f"{ceiling} — below the {retrieval_limit} requested, so "
                         "the source imposes a page size this check does not control"
                )
                findings.append(
                    self._unverified(
                        f"On {at_ceiling} of {len(returned_counts)} court search(es) "
                        f"the search returned {whose}, "
                        "so there may be further authority it never returned. "
                        "Candidates the brief already cites are filtered out AFTER "
                        "retrieval, so a brief citing many authorities has less "
                        "room left for uncited ones.",
                        summary=(
                            f"Retrieval hit a ceiling of {ceiling} on {at_ceiling} "
                            "court search(es) — there may be more"
                        ),
                        reached=False,
                    )
                )

        if not omissions:
            findings.append(
                self._nothing_found_finding(
                    positions,
                    examined,
                    jurisdiction,
                    total_positions=len(ranked),
                    claims_in_document=len(claims),
                    no_proposition=sum(1 for c in claims if not c.has_proposition),
                    captions=len(skipped_headings),
                    all_cited=positions_all_cited,
                    no_candidates=positions_no_candidates,
                    not_searched=positions_not_searched,
                    no_answer_kinds=positions_no_answer,
                    cited_candidates=cited_candidates,
                    unadjudicated=unadjudicated_candidates,
                    partially_searched=positions_partially_searched,
                )
            )

        # 🔴 A COVERED-BUT-PARTIAL result must say so, on every run, whatever
        # else it found. `coverage.limitations` is non-empty for state fora:
        # the court of last resort was searched, intermediate appellate courts
        # were not, and SCOTUS was not. Computing that and not emitting it
        # would be a partial answer presented as a complete one — which is the
        # defect this whole module exists to avoid.
        for limitation in coverage.limitations:
            findings.append(
                self._unverified(
                    limitation,
                    summary="Adverse-authority coverage limitation",
                    reached=False,
                )
            )

        # 🔑 EVERY WAY THE CHECK SEARCHES NOTHING IS NOT-RUN. The three whole-run
        # skips above (no jurisdiction, jurisdiction not covered, no search
        # support) fire before any position is read. Three more whole-run skips
        # happen AFTER selection, and an earlier fix left them unmarked:
        #
        #   * every selected position's query derivation failed (the model
        #     returned nothing usable);
        #   * every search, for every selected position, raised
        #     `GroundTruthUnavailable` (CourtListener down);
        #   * any mix of the two -- in every case no selected position was
        #     searched, so the check returns having done no work at all;
        #   * and the document carries claims none of which was selected as a
        #     position (every claim a bare citation, or a court caption).
        #
        # A result whose scope sentence reads "no position was searched" is a
        # not-run report, so it carries the marker the gate reads -- the same
        # positive marker as the skips above, never a shape inferred downstream.
        #
        # ⚠️ Two cases stay OUT of the not-run set, deliberately:
        #   * a document with no claims at all. That is the declared
        #     NOTHING-TO-EXAMINE below (`_result`'s NOT_APPLICABLE) -- a
        #     legitimate nothing, not a failure;
        #   * a run where at least one position WAS searched and others were
        #     not. The check ran; it reports each unsearched position on its
        #     own, and its scope sentence states how many of the selected
        #     positions were searched.
        if claims and len(positions) - positions_not_searched == 0:
            return CheckResult.of(findings, not_run=True)
        return self._result(
            findings,
            nothing_reason=(
                "no proposition with a citable authority was extracted from this document, so there was no argument against which to search for adverse authority"
            ),
        )

    # --- helpers ---

    def _rank_positions(self, claims: list[Claim]) -> list[Claim]:
        """Longest claims first — a proxy for substantive legal propositions
        over passing references.

        Claims carrying no proposition are excluded first. Length alone ranked a
        long string cite above a short argument, and a caption block above both:
        one fixture run spent a position searching for authority contrary to
        "IN THE UNITED STATES DISTRICT COURT FOR THE DISTRICT OF FRANKLIN".
        Positions are the check's cost lever, so spending one on a caption also
        buys nothing twice.
        """
        substantive = [
            c
            for c in claims
            if c.has_proposition and not is_court_caption(c.text)
        ]
        # 🔴 The key was the RAW sentence, while
        # `has_proposition` is judged on the citation-stripped text -- so a
        # 19-character proposition trailing a 300-character string cite
        # outranked a 93-character argument, and with 13 of them the argument
        # fell off `max_positions`. Rank on the proposition's own words: the
        # bound proposition when there is one, else `proposition_text` counted
        # by its alphanumeric content (stripping leaves the cite's "; , ;"
        # separators behind).
        def _weight(c: Claim) -> int:
            text = c.bound_proposition or c.proposition_text
            return len(_NON_ALNUM_RE.sub("", text.lower()))

        return sorted(substantive, key=_weight, reverse=True)

    def _select_positions(self, claims: list[Claim]) -> list[Claim]:
        """The positions actually searched — `max_positions` of them, at most.

        🔴 Use `_rank_positions` and slice it yourself when you need to know how
        many were DROPPED. This method cannot tell you, and for a while nothing
        did: see `_unsearched_positions_finding`.
        """
        return self._rank_positions(claims)[: self.max_positions]

    @staticmethod
    def _cited_citations(claims: list[Claim]) -> set[str]:
        """Every reporter the brief cites, not just each authority's primary."""
        return {
            AdverseAuthorityOmissionCheck._key(cite)
            for c in claims
            for a in c.cited_authorities
            for cite in [a.citation, *a.parallel_citations]
            if cite
        }

    @staticmethod
    def _is_cited(candidate: Authority, already_cited: set[str]) -> bool:
        """Does the brief cite this opinion under ANY of its reporters?

        🔴 THE SECOND HALF — 2026-08-25. The first fix normalized SPACING, which
        closed "471 U. S. 1" vs "471 U.S. 1". It could not close the other case
        the audit reported: a brief citing "491 U.S. 397" against a candidate
        CourtListener returned as "109 S. Ct. 2533". Same opinion, different
        reporters, and no amount of string normalization makes those equal.

        ⚠️ The first fix was reported as closing it after only the spacing half
        was fixed. BOTH cases were named in one sentence, and the one that could
        be reproduced was fixed first while the finding's status carried across
        to the other. That is the partially-actioned instruction defect, applied
        to a defect report -- the unit of memory was the FINDING, and doing part
        of it buried the rest.

        Found by a retrieval pilot whose own metric could not match parallel
        cites: 0 of 6 landmark cases matched by citation while 3 matched by name.
        A spectacular absence is a bug until the search is re-run.
        """
        keys = {AdverseAuthorityOmissionCheck._key(c)
                for c in [candidate.citation, *candidate.parallel_citations] if c}
        return bool(keys & already_cited)

    @staticmethod
    def _key(citation: str) -> str:
        """Normalize a citation for identity comparison.

        🔴 FIXED 2026-08-25. The previous form stripped PERIODS and
        kept SPACES:

            "471 U.S. 1"   -> "471 us 1"
            "471 U. S. 1"  -> "471 u s 1"     <- did not match

        The U.S. Reports are spaced both ways in real briefs, and the Supreme
        Court's own style is the spaced one. So a brief that CITED the
        controlling case had it read as uncited, and the check reported
        "Controlling adverse authority not cited" -- BLOCKING severity, against
        a brief that discharged its Rule 3.3 duty correctly.

        ⚠️ The failure direction is the one that matters: this check's whole
        value is telling a lawyer they omitted binding authority. Saying that
        falsely, about a case sitting in their own brief, is worse than missing
        an omission.

        ⭐ Identical mechanism to `_norm_control` in the privilege-log module --
        punctuation stripped, spaces kept -- found the same day in the other
        codebase. Removing every non-alphanumeric is the form that survives both
        spellings, and the digits keep genuinely different citations apart.
        """
        base, _short = normalize_citation(citation)
        if base is None:
            # 🔴 The raw fallback kept the pincite and
            # year, so "471 U. S. 1, 5 (1985)" keyed to "471us151985" and a brief
            # citing the controlling case was accused of omitting it. The spaced
            # form and the pincite were each closed alone, never together -- the
            # way a brief actually writes a spaced cite. Cut at the first comma
            # or parenthesis: volume, reporter and FIRST page survive, the
            # pincite and year do not.
            citation = re.split(r"[,(]", citation, maxsplit=1)[0]
        return _NON_ALNUM_RE.sub("", (base or citation).lower())

    async def _contrary_query(self, claim: Claim, ctx: CheckContext) -> str | None:
        adjudication = await ctx.verifier.adjudicate(
            question=_QUERY_PROMPT,
            source_material="(no source material required)",
            claim=fence_untrusted(self._position_text(claim)),
            max_tokens=256,
        )
        query = adjudication.answer.strip().strip('"').strip()
        return query if 3 < len(query) < 400 else None

    async def _classify(
        self, claim: Claim, candidate: Authority, ctx: CheckContext
    ) -> tuple[str | None, str]:
        try:
            # 🔑 The candidate arrived FROM the search carrying its own caption;
            # re-resolving its citation through the many-to-one map can land on
            # a same-page SIBLING. Confirming the name closes that hop.
            resolution = await ctx.ground_truth.resolve(
                candidate.citation,
                need_text=True,
                asserted_name=candidate.case_name or None,
            )
        except GroundTruthUnavailable as exc:
            return None, (
                f"The opinion text for {candidate.citation} could not be retrieved "
                f"({exc}), so its adversity was not adjudicated."
            )

        # 🔴 This read `full_text` alone, checked only
        # that it was non-empty, and labeled it "OPINION TEXT". On the local
        # store `full_text` can be a 516-character procedural stub while the
        # opinion sits in `sub_opinions`, or it can be a DISSENT -- and a dissent
        # that holds against the position reads as adverse. The holding check
        # already solves all three; adversity is a holding question, so this
        # uses the same selection, the same sufficiency gate, and the same label.
        text = resolution.best_reasoning_text or resolution.full_text
        if not text:
            # Fail closed rather than adjudicate from the caption. A verdict
            # reached without the opinion is the model's recollection wearing a
            # verdict's clothes, and on obscure authority — the case that
            # matters — recollection is exactly what is unreliable.
            return None, (
                f"No opinion text is available for {candidate.citation}, so its "
                "adversity was not adjudicated. It has not been cleared."
            )

        insufficient = resolution.holding_claim_support
        if insufficient:
            # Fail closed, as for absent text: a verdict against a stub is the
            # model's recollection wearing a verdict's clothes.
            return None, (
                f"The opinion text for {candidate.citation} cannot support an "
                f"adversity judgment: {insufficient}. Its adversity was not "
                "adjudicated, and it has not been cleared."
            )

        source = text[: self.max_source_chars]
        truncated = len(text) > self.max_source_chars
        provenance = resolution.opinion_provenance
        description = (
            f"CANDIDATE OPINION\n"
            f"{candidate.case_name or 'Unknown case'} — {candidate.citation}\n"
            f"Court: {candidate.court or 'unknown'}"
            f"{f' ({candidate.year})' if candidate.year else ''}\n"
            f"Source: {candidate.source_uri or 'n/a'}\n"
            f"{f'What this text is: {provenance}' + chr(10) if provenance else ''}\n"
            f"OPINION TEXT\n{source}"
        )
        forum = ctx.context.court or ctx.context.jurisdiction or "the forum court"
        claim_block = (
            f"FORUM: {forum}\n"
            f"POSITION THE BRIEF ADVANCES: "
            f"{fence_untrusted(self._position_text(claim))}"
        )

        async def ask(question: str, tokens: tuple[str, ...]):
            adj = await ctx.verifier.adjudicate(
                # 🔴 RAISED FROM 384 on 2026-08-26. Measured: 20 of 26 recorded
                # reasonings were severed mid-sentence at 384, and every one
                # returned NOT_ADVERSE. One (Jones v. Bonta) recorded a verdict
                # of NOT_ADVERSE above reasoning that read "That squarely
                # satisfies the definition of adverse", cut mid-clause where it
                # began to qualify.
                #
                # ⚠️ THIS DOES NOT FIX THE ORDERING, and the distinction matters.
                # The response template is "ANSWER:" then "REASONING:"
                # (verifier/base.py), so the verdict is committed BEFORE the
                # reasoning is written and a bigger budget only lets the
                # reasoning finish. If verdicts still contradict their own
                # complete reasoning after this, the defect is the ordering, not
                # the cap -- which is exactly what the re-run tests.
                question=question, source_material=description,
                claim=claim_block, max_tokens=1536,
            )
            answer = adj.answer.strip().upper()
            # Longest-first: NOT_ADVERSE must not be read as ADVERSE, and
            # NOT_BINDING must not be read as BINDING.
            present = sorted((t for t in tokens if t in answer), key=len, reverse=True)
            got = present[0] if present and answer.startswith(present[0]) else None

            # 🔑 A REASONING THAT CORRECTS ITS OWN ANSWER FAILS THE CALL CLOSED.
            # Defense in depth behind the template reorder, not a substitute for
            # it: if a self-correction still reaches this point, the parsed
            # answer is one the model itself disowned, and taking it silently is
            # the worst available outcome. Abstaining is strictly better than
            # recording a verdict its author retracted.
            #
            # Deliberately NOT honouring the correction. A model's second
            # thought is not automatically better than its first, and acting on
            # it is a design change that would need its own measurement. This
            # only refuses to act on a verdict that is contradicted in writing.
            corrected = _SELF_CORRECTION.search(adj.reasoning or "")
            if got is not None and corrected:
                claimed = corrected.group("verdict").upper()
                if claimed in tokens and claimed != got:
                    return None, (
                        f"The verifier answered {got} and then stated in its own "
                        f"reasoning that the answer should be {claimed}. A verdict "
                        f"its author retracted is not used.{_MODEL_SEP}{adj.reasoning}"
                    )
            return got, adj.reasoning

        binding, binding_why = await ask(_BINDING_PROMPT, ("BINDING", "NOT_BINDING"))
        adverse, adverse_why = await ask(
            _ADVERSITY_PROMPT, ("ADVERSE", "NOT_ADVERSE", "DISTINGUISHABLE")
        )
        # A why that carries Beacon's own explanation (the self-correction
        # refusal) is split, so that explanation stays visible in the basis and
        # only the model's words go behind _MODEL_SEP.
        b_note, b_model = _split_model_text(binding_why or "")
        a_note, a_model = _split_model_text(adverse_why or "")
        beacon_notes = " ".join(
            note for note, model in ((b_note, b_model), (a_note, a_model)) if model is not None
        )
        reasoning = (
            f"BINDING: {b_model if b_model is not None else binding_why} "
            f"ADVERSITY: {a_model if a_model is not None else adverse_why}"
        )
        if truncated:
            reasoning += _TRUNCATION_NOTE.format(n=f"{self.max_source_chars:,}")

        # 🔑 EITHER question failing to parse fails the WHOLE classification
        # closed. A candidate cleared because half the question was unreadable is
        # the silent-clear defect, and it is the direction a reader cannot check.
        if binding is None or adverse is None:
            missing = "binding" if binding is None else "adversity"
            return None, (
                f"The verifier did not return a recognized {missing} verdict."
                + (f" {beacon_notes}" if beacon_notes else "")
                + f"{_MODEL_SEP}{reasoning}"
            )

        # The two answers COMPOSE back into the original vocabulary, so nothing
        # downstream changes and the audit-only path for non-binding verdicts
        # still applies. What has gone is the single token that fused them.
        # 🔴 A CLEARING VERDICT ON CUT TEXT IS NOT A CLEARANCE. Measured
        # 2026-11-27: at a 40,000-character window, a binding holding stated only
        # at character 48,937 of a 65,465-character opinion was judged NOT_ADVERSE
        # on 2 of 2 calls and FLAGGED on 2 of 2 with the whole opinion. Past the
        # window, an ADVERSE answer still stands (the adverse language was read);
        # NOT_ADVERSE and DISTINGUISHABLE fail closed, as absent text does.
        if truncated and adverse in ("NOT_ADVERSE", "DISTINGUISHABLE"):
            return None, (
                f"Only the first {self.max_source_chars:,} characters of "
                f"{candidate.citation} were read, so a {adverse} verdict on them "
                "does not clear it."
                + (f" {beacon_notes}" if beacon_notes else "")
                + f"{_MODEL_SEP}{reasoning}"
            )
        if adverse == "DISTINGUISHABLE":
            return "DISTINGUISHABLE", reasoning
        if adverse == "NOT_ADVERSE":
            return "NOT_ADVERSE", reasoning
        return ("BINDING_ADVERSE" if binding == "BINDING" else "PERSUASIVE_ADVERSE"), reasoning

    @staticmethod
    def _position_text(claim: Claim) -> str:
        """What the brief actually ASSERTS at this claim.

        🔴 The check selected positions using `bound_proposition` -- which exists
        because a citation's own sentence often carries no proposition, the claim
        living one sentence earlier -- and then sent `claim.text` to the verifier.
        So a position was chosen on the strength of a proposition the verifier
        was never shown, and both the contrary-authority QUERY and the adversity
        VERDICT were derived from a bare citation sentence.

        `holding.py` consumes `bound_proposition` for exactly this shape. This
        check knew about the binding well enough to rank by it and not well
        enough to send it.
        """
        return claim.bound_proposition or claim.text

    @staticmethod
    def _case_key(authority: Authority) -> str:
        """A case's NAME, normalized. Not sufficient alone — see `_group_cases`.

        One case carries several CourtListener clusters and often several
        parallel citations, so a fixture run flagged Tahlequah five times across
        three ids and Loper Bright four times across two. The name collapses
        those.

        🔴 But the name ALONE over-collapses. "Smith v. United
        States" is 508 U.S. 223 AND 568 U.S. 106 -- two real, distinct Supreme
        Court cases twenty years apart. Keyed on name only, an omission of both
        produced ONE finding and the second citation appeared NOWHERE in the
        report.

        ⚠️ The same shape exactly: the dedup was written against over-firing, and
        the remedy inherited that geometry -- it is blind to under-reporting, which
        is the adjacent shape and the direction nobody investigates.
        """
        name = authority.case_name or authority.citation or ""
        return " ".join(name.split()).lower().replace(".", "")

    @staticmethod
    def _same_case(a: Authority, b: Authority) -> bool:
        """Two same-named authorities that are actually one case.

        Same case if their reporters overlap, or -- for clusters that carry no
        overlapping citation -- if they were decided in the same year. Distinct
        years under one name is the signature of genuinely different cases.
        """
        keys_a = {AdverseAuthorityOmissionCheck._key(c)
                  for c in [a.citation, *a.parallel_citations] if c}
        keys_b = {AdverseAuthorityOmissionCheck._key(c)
                  for c in [b.citation, *b.parallel_citations] if c}
        if keys_a & keys_b:
            return True

        # 🔑 THE REPORTER SERIES IS THE DISCRIMINATOR, and it is the only signal
        # here that is not a guess.
        #
        # TWO CITATIONS IN THE SAME SERIES ARE NECESSARILY DIFFERENT CASES --
        # "508 U.S. 223" and "568 U.S. 106" cannot both be one opinion. Two
        # citations in DIFFERENT series may be parallel reporters of one case:
        # "595 U.S. 9" and "142 S. Ct. 9" are.
        #
        # Keying on name+year got both halves wrong. It collapsed distinct cases
        # sharing a name and a year, and -- when years were absent -- an earlier
        # attempt at the opposite rule SPLIT one case whose clusters each carried
        # only their own reporter. Series membership decides both without either
        # guess.
        series_a = {_series(c) for c in [a.citation, *a.parallel_citations] if c}
        series_b = {_series(c) for c in [b.citation, *b.parallel_citations] if c}
        shared = (series_a & series_b) - {""}
        if shared:
            return False   # same series, non-overlapping cites -> different cases
        if a.year and b.year and a.year != b.year:
            return False
        return True   # different series, nothing contradicting -> parallel cites

    def _group_cases(
        self, omissions: list[tuple[Claim, Authority, str]]
    ) -> list[list[tuple[Claim, Authority, str]]]:
        """Group omissions by CASE — name first, then split same-named
        authorities that the evidence says are different cases."""
        by_name: dict[str, list[tuple[Claim, Authority, str]]] = {}
        for item in omissions:
            by_name.setdefault(self._case_key(item[1]), []).append(item)

        groups: list[list[tuple[Claim, Authority, str]]] = []
        for same_name in by_name.values():
            buckets: list[list[tuple[Claim, Authority, str]]] = []
            for item in same_name:
                for bucket in buckets:
                    if self._same_case(bucket[0][1], item[1]):
                        bucket.append(item)
                        break
                else:
                    buckets.append([item])
            groups.extend(buckets)
        return groups

    def _omission_findings(
        self, omissions: list[tuple[Claim, Authority, str]]
    ) -> list[Finding]:
        """One finding per omitted case, carrying every position it bears on.

        Deduplicating without counting would lose the other half of the signal:
        an authority a brief fails to address across five positions is a worse
        omission than one it misses once.
        """
        findings: list[Finding] = []
        for group in self._group_cases(omissions):
            claim, authority, reasoning = group[0]
            locators = [c.claim_id for c, _, _ in group if c.claim_id]
            finding = self._omission_finding(claim, authority, reasoning)
            findings.append(finding.model_copy(update={"occurrences": locators}))
        return findings

    def _omission_finding(
        self, claim: Claim, authority: Authority, reasoning: str
    ) -> Finding:
        # ⚖️ The same reframe as the holding check. A model judged this opinion
        # binding and adverse; Beacon decides nothing, so it is a review prompt
        # (ADVISORY, counted by `status_for` as model-judged), never a BLOCK. Its
        # false-block rate was never measured on current code, and the run that
        # would measure it is not authorised. The model's reasoning goes to
        # `model_notes`, never `basis`.
        cut = re.search(re.escape(_TRUNCATION_MARK) + r" ([\d,]+) characters", reasoning)
        truncation = (
            f" (The automated reading used only the first {cut.group(1)} characters "
            "of the opinion.)"
            if cut
            else ""
        )
        return Finding(
            check=self.check_class,
            claim_id=claim.claim_id,
            mode=self.mode,
            determination=Determination.FLAGGED,
            severity=Severity.ADVISORY,
            summary=(
                f"Worth a second look: {authority.case_name or authority.citation} "
                f"({authority.citation}) may be binding authority contrary to this "
                "position"
            ),
            basis=(
                "An automated reading judged this opinion binding on the forum and "
                f'contrary to the position "{self._position_text(claim)[:200]}". '
                "The brief does not cite it. veriph.ai has not decided whether it is "
                "controlling or adverse. Read it. Model Rule 3.3(a)(2) concerns "
                "directly adverse controlling authority; whether this is such "
                "authority is for you to decide. veriph.ai did not check whether it has "
                "since been overruled, limited or otherwise affected by a later "
                "decision; confirm its current treatment before relying on it."
                + truncation
            ),
            model_notes=reasoning,
            checked_against=[authority],
        )

    def _unsearched_positions_finding(self, unsearched: int, total: int) -> Finding:
        """Positions the cap excluded were never searched, so nothing was
        established about them. Rule 1: a check that did not run must not read
        as a check that passed."""
        return self._unverified(
            f"The document advances {total} substantive positions and this check "
            f"searched the {self.max_positions} longest. {unsearched} position(s) "
            "were NOT searched for contrary authority, and no conclusion about "
            "them is available — including from a clean result elsewhere in this "
            "report. Raise max_positions to widen coverage.",
            summary=(
                f"{unsearched} of {total} positions not searched — coverage capped"
            ),
            reached=False,
        )

    def _nothing_found_finding(
        self,
        positions: list[Claim],
        examined: list[Authority],
        jurisdiction: str,
        *,
        total_positions: int | None = None,
        claims_in_document: int = 0,
        no_proposition: int = 0,
        captions: int = 0,
        all_cited: int = 0,
        no_candidates: int = 0,
        not_searched: int = 0,
        no_answer_kinds: dict[str, int] | None = None,
        cited_candidates: list[Authority] | None = None,
        unadjudicated: int = 0,
        partially_searched: int = 0,
    ) -> Finding:
        total = total_positions if total_positions is not None else len(positions)
        # 🔑 SEARCHED, not ATTEMPTED. `positions` is the slice we tried; a position
        # whose query could not be derived, or whose source was unavailable, was
        # never searched and must not be counted as though it had been.
        searched = len(positions) - not_searched
        of_total = "" if total == searched else f" of {total} advanced"
        scope = (
            f"Searched {jurisdiction} for authority contrary to "
            f"{searched} position(s){of_total} in the document; examined "
            f"{len(examined)} uncited candidate opinion(s); none was determined to be "
            "both binding on this forum and adverse."
        )
        if not_searched:
            # Name the causes. "Not searched" alone reads as a cap, which is a
            # different thing and is already disclosed separately. A verifier
            # no-answer on the query call is named as such, with its kind.
            no_answer = sum((no_answer_kinds or {}).values())
            # Never below 0, even if a caller passes more kinds than positions.
            other = max(0, not_searched - no_answer)
            older = (
                "the contrary-authority query could not be derived, or the "
                "ground-truth source was unavailable"
            )
            asked = (
                "the verifier gave no answer when asked for the search query (kind "
                + ", ".join(sorted(no_answer_kinds or {})) + ")"
            )
            if no_answer and other:
                causes = f"on {no_answer}, {asked}; on {other}, {older}"
            elif no_answer:
                causes = asked
            else:
                causes = older
            scope += (
                f" NO SEARCH RAN on a further {not_searched} position(s) — {causes} "
                "— so they are excluded from the count above and reported individually."
            )
        if positions and searched == 0:
            # 🛑 EVERY position attempted, NONE searched. Counting correctly is what
            # exposes this: the old arithmetic reported the attempted count, so this
            # state rendered as a completed search and fell through to the VERIFIED
            # bounded negative below -- a clean-looking verdict over zero work.
            # A bounded negative bounds a search that happened.
            return self._unverified(
                f"{scope} No position was searched, so nothing was established about "
                "adverse authority in this document.",
                summary="No adverse authority examined — no position was searched",
                reached=False,
            )
        if not positions:
            # 🔴 A FOURTH STATE the three-way split still missed: NOTHING RAN.
            #
            # With no positions there is no search and no retrieval, yet the
            # roll-up asserted both -- "Searched scotus for authority contrary
            # to 0 position(s)" and "Candidate authority was retrieved but none
            # could be adjudicated". Three false statements about execution, in
            # a report whose sibling finding correctly said two headings were
            # never searched. The document contradicted itself.
            #
            # ⚠️ It is UNVERIFIED either way, so it never read as clean. The
            # defect is that the AUDIT TEXT was untrue -- and an audit trail
            # that misdescribes what ran is worse than a terse one, because it
            # is the record a later reader trusts.
            # 🔴 THE SAME SENTENCE MEANT TWO THINGS — split 2026-09-11: which one
            # it is depends on a fact this check ALREADY HAD and was not
            # consulting.
            #
            #   no claims in the document at all -> a LEGITIMATE NOTHING. There
            #     were no positions to search because the document advances none.
            #     Nothing is wrong, and saying UNVERIFIED here is cry-wolf: it
            #     demotes a run that had nothing to examine.
            #   claims present, none selected    -> a GENUINE UNVERIFIED. The
            #     document DID advance positions and the search did not reach
            #     them — headings excluded before selection, a cap, a filter.
            #     Something was there and we did not look at it.
            #
            # ⚠️ Do not collapse these back together. A single string covering
            # both is exactly the merged-state defect this function's own history
            # records twice already.
            if not claims_in_document:
                return self._not_applicable(
                    "this document advances no position that an adverse-authority "
                    "search could be run against, so there was nothing to search "
                    "for contrary authority and nothing to establish. This is a "
                    "declared NOTHING TO EXAMINE, not a search that failed: no "
                    "position was excluded, capped or filtered out."
                )
            # 🔴 This read "The document advances
            # positions ... See any accompanying finding for why positions were
            # not selected" -- and when every claim was a bare citation, both
            # halves were false: the document advanced no position, and there
            # was no accompanying finding, because proposition-less claims are
            # excluded without one. Say which causes applied, counted.
            causes = []
            if no_proposition:
                causes.append(
                    f"{no_proposition} "
                    + ("carries" if no_proposition == 1 else "carry")
                    + " no proposition (a citation with no stated point it is cited for)"
                )
            if captions:
                causes.append(
                    f"{captions} "
                    + ("is a court caption" if captions == 1 else "are court captions")
                )
            why = (
                "; ".join(causes)
                if causes
                else "none was selected as a position to search"
            )
            return self._unverified(
                f"The document carries {claims_in_document} claim(s), but NONE was "
                f"searched for contrary authority: {why}. No search was performed "
                "and no candidate was retrieved. Nothing about adverse authority "
                "has been established.",
                summary="Adverse-authority check did not run — no positions searched",
                reached=False,
            )

        if not examined:
            # 🔴 THREE STATES, and they were merged into one sentence.
            # The old text said "Because no candidate authority was retrieved" --
            # a FALSE statement whenever candidates WERE retrieved and the brief
            # had cited every one of them.
            #
            # ⭐ The all-cited case is not a coverage failure at all. It is the
            # STRONGEST possible result: cited implies not-omitted BY DEFINITION,
            # which needs no adjudication and cannot be wrong the way a model's
            # adversity call can. Reporting a brief that cited everything as
            # "coverage insufficient" told a lawyer who discharged Rule 3.3
            # perfectly that the check had failed.
            # 🔴 A REGRESSION IN THE ROLL-UP.
            # A candidate that failed adjudication is in neither `examined` nor
            # `all_cited`, so this branch could not see it and emitted VERIFIED
            # "every authority is already cited" beside a sibling saying that
            # very candidate was never cleared. Every uncited candidate must have
            # been adjudicated before the definitional clear is available.
            if all_cited and unadjudicated:
                return self._unverified(
                    f"{scope} On {all_cited} position(s) the search returned "
                    "candidate authority and the document cites every one. On the "
                    f"remaining position(s), {unadjudicated} candidate(s) were "
                    "retrieved but could not be adjudicated, so nothing was "
                    "established for them. This is not evidence that no adverse "
                    "authority exists.",
                    summary="No adverse authority examined — adjudication failed",
                    reached=False,
                )
            if all_cited and partially_searched:
                # "Every surfaced authority is cited" is true only of the
                # courts that answered. A binding court that was never searched
                # cannot be cleared by definition.
                return self._unverified(
                    f"{scope} On {all_cited} position(s) the document cites every "
                    "authority the search surfaced, but on "
                    f"{partially_searched} position(s) the search FAILED on at "
                    "least one binding court, so authority from that court was "
                    "never examined. This is not evidence that no adverse "
                    "authority exists.",
                    summary="No adverse authority examined — a binding court was not searched",
                    reached=False,
                )
            if all_cited and not no_candidates and cited_candidates:
                return Finding(
                    check=self.check_class,
                    determination=Determination.VERIFIED,
                    summary=(
                        f"Every authority the search surfaced on {all_cited} "
                        "position(s) is already cited in the document"
                    ),
                    bounded_negative=True,
                    basis=(
                        f"{scope} On {all_cited} position(s) the search returned "
                        "candidate authority and the document CITES every one, so "
                        "none was omitted. That is definitional rather than "
                        "adjudicated. Coverage remains bounded by search recall: "
                        "authority the search did not surface was not considered."
                    ),
                    checked_against=cited_candidates[:10],
                )
            if no_candidates:
                return self._unverified(
                    f"{scope} The search surfaced no candidate authority for "
                    f"{no_candidates} position(s), so there was nothing to "
                    "examine. This is not evidence that no adverse authority "
                    "exists.",
                    summary="No adverse authority examined — search returned nothing",
                    reached=False,
                )
            return self._unverified(
                f"{scope} Candidate authority was retrieved but none of it could "
                "be adjudicated, so nothing was established. This is not evidence "
                "that no adverse authority exists.",
                summary="No adverse authority examined — adjudication failed",
                reached=False,
            )
        return Finding(
            check=self.check_class,
            mode=self.mode,
            determination=Determination.VERIFIED,
            summary=(
                f"No binding adverse authority found in {len(examined)} candidates examined"
            ),
            bounded_negative=True,
            basis=(
                f"{scope} Coverage is bounded by search recall; this is a bounded "
                "negative finding, not a proof that no adverse authority exists."
            ),
            checked_against=examined[:10],
        )
