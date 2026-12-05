"""Citation existence — the consumed layer.

This check is deliberately not a differentiator. Citation existence checking
commoditised to free (CourtListener-in-Claude, May 2026), and Beacon consumes it
rather than selling it. It is here because the representational checks need it as
substrate: you cannot meaningfully ask "does this brief characterize Smith
correctly" until you have established that Smith exists and which Smith it is.

The S&C failure mode is what this catches: a citation that is well-formed,
plausibly named, correctly formatted, and entirely invented.
"""

from __future__ import annotations

import re

from beacon import names as _names
from beacon.checks.base import Check, CheckContext, CheckResult
from beacon.groundtruth.courtlistener import MAX_CLAIMANTS_FOR_DISAMBIGUATION
from beacon.schema import (
    Authority,
    CheckClass,
    Claim,
    Determination,
    Finding,
    MismatchReason,
    NameMismatch,
    Severity,
)
from beacon.verifier.base import ModelTier


#: An opinion shorter than this cannot corroborate its own caption, so a
#: disagreement with that caption is not evidence about the filing. Measured
#: 2026-09-03 across 361 name flags: this floor removes 20 false
#: flags, loses 0 genuine detections, and costs 15 of 11,552 confirmations
#: (0.13%). At 2,000 the trade is 27 removed against 30 confirmations lost; at
#: 5,000 genuine detections start to go.
#:
#: ⚠️ "Confirmations": UNIT NOT RECOVERABLE. The 09-03 measurement
#: instrument is lost, and agreeing names are never withheld (pinned in
#: tests/test_caption_corroboration_floor.py), so those figures are kept as the
#: record of what was claimed, not as a cost this rule is known to pay.
#:
#: What 1,000 rests on now: false flags removed (10 / 20 / 27 / 33 at 500 /
#: 1,000 / 2,000 / 5,000) and genuine detections, which start to go only at
#: 5,000. Those columns do NOT select 1,000 over 2,000 — 2,000 removes more
#: and loses none either. 1,000 is the chosen value and the conservative point
#: (a higher floor withholds more disagreements, judged or not), not a measured
#: optimum. Raising it needs a new decision and a new measurement.
CAPTION_CORROBORATION_FLOOR = 1000


def _one_edit(a: str, b: str) -> bool:
    """Whether two different words are one letter apart: one changed, added or dropped."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return any(long_[:i] + long_[i + 1 :] == short for i in range(len(long_)))


def _name_tokens(name: str) -> list[str]:
    return [w for w in (re.sub(r"[^\w']", "", t).lower() for t in name.split()) if w]


def near_miss(cited_name: str, resolved_name: str) -> bool:
    """A near miss in a case name (ruling R2, 2026-12-04).

    True when the names differ in exactly one way: one word is one letter off, or
    the brief's name lacks exactly one word of the record's. Anything more is not a
    near miss. The caller also requires the cited year to equal the record's.
    """
    a, b = _name_tokens(cited_name), _name_tokens(resolved_name)
    if len(a) == len(b):
        diffs = [(x, y) for x, y in zip(a, b) if x != y]
        return len(diffs) == 1 and _one_edit(*diffs[0])
    if len(b) == len(a) + 1:
        return any(b[:i] + b[i + 1 :] == a for i in range(len(b)))
    return False


def _spaces_are_no_name(authority: Authority) -> Authority:
    """A name of spaces only is a missing name, and is not compared."""
    if authority.case_name and not authority.case_name.strip():
        return authority.model_copy(update={"case_name": None})
    return authority


class CitationExistenceCheck(Check):
    check_class = CheckClass.CITATION_EXISTENCE
    tier = ModelTier.FIXED_FORM
    requires_source_text = False

    async def run(self, claims: list[Claim], ctx: CheckContext) -> CheckResult:
        findings: list[Finding] = []

        for claim in claims:
            if not claim.cited_authorities:
                continue

            for cited in claim.cited_authorities:
                resolution = await ctx.ground_truth.resolve(cited.citation)
                ctx.record_ground_truth(
                    cited.citation,
                    found=resolution.found,
                    reason=resolution.unavailable_reason,
                )

                # 🔑 A PAGE NUMBER THAT MAY HAVE LOST ITS TAIL IS NEITHER CONFIRMED
                # NOR ACCUSED. The key as read resolves to SOME opinion — that is
                # exactly how both wrong-case rows were confirmed — or fails to,
                # which would accuse a brief whose citation is merely wrapped.
                # Either branch below would decide on a key the text says is
                # uncertain; the printed page is the arbiter and this check has no
                # page.
                if cited.page_continuation and not resolution.not_applicable:
                    findings.append(self._page_tail_finding(claim, cited, resolution, ctx))
                    continue

                if resolution.not_applicable:
                    findings.append(
                        self._not_applicable(
                            resolution.unavailable_reason or "no existence check applies",
                            claim_id=claim.claim_id,
                            about_citation=cited.citation,
                        )
                    )
                elif resolution.found and resolution.authority is not None:
                    findings.append(
                        self._verified_finding(
                            claim,
                            cited,
                            resolution.authority,
                            ctx,
                            getattr(resolution, "caption_text_chars", None),
                            getattr(resolution, "claimant_count", None),
                            page_candidates=getattr(resolution, "page_candidates", None) or [],
                            page_count=getattr(resolution, "page_count", None),
                            page_truncated=bool(getattr(resolution, "page_truncated", False)),
                            cluster_id=getattr(resolution, "cluster_id", None),
                        )
                    )
                elif getattr(resolution, "ambiguous", False):
                    # The corpus holds the citation under two decisions: reached, and
                    # not confirmed. Not absent (`not_in_corpus` False) and never an
                    # accusation, since nothing says which decision the brief means.
                    findings.append(
                        self._unverified(
                            resolution.unavailable_reason
                            or "two decisions in the corpus match this citation",
                            claim_id=claim.claim_id,
                            about_citation=cited.citation,
                            summary=(
                                f"{cited.citation} not confirmed — the corpus holds two "
                                "different decisions under it"
                            ),
                            reached=True,
                            not_in_corpus=False,
                        )
                    )
                elif resolution.coverage_gap:
                    findings.append(
                        self._unverified(
                            resolution.unavailable_reason
                            or "not found in an incomplete corpus",
                            claim_id=claim.claim_id,
                            about_citation=cited.citation,
                            summary=(
                                f"{cited.citation} not confirmed — absent from an "
                                "incomplete corpus"
                            ),
                            reached=False,
                            not_in_corpus=True,
                        )
                    )
                elif self._is_retrieval_failure(resolution.unavailable_reason):
                    findings.append(
                        self._unverified(
                            resolution.unavailable_reason or "ground truth unreachable",
                            claim_id=claim.claim_id,
                            about_citation=cited.citation,
                            summary=f"Could not confirm {cited.citation} — source unavailable",
                            reached=False,
                        )
                    )
                else:
                    findings.append(self._fabrication_finding(claim, cited, resolution, ctx))

        return self._result(
            findings,
            nothing_reason=(
                "no citation was extracted from this document, so there was no authority whose existence could be checked"
            ),
        )

    @staticmethod
    def _is_retrieval_failure(reason: str | None) -> bool:
        """Distinguish 'the source was down' from 'the source says no'.

        These must not collapse into one another: an unreachable citator is
        UNVERIFIED, while a citator that answers and finds nothing is evidence of
        fabrication. Treating the former as the latter would produce false
        accusations; the reverse would let fabrications through.
        """
        return bool(reason) and "unreachable" in (reason or "")

    @staticmethod
    def _shared_party_tokens(cited: str, resolved: str) -> tuple[str, ...]:
        """Party tokens common to both names.

        Non-empty means subsequent history cannot be ruled out: the same dispute
        under a later caption preserves at least one party by construction.
        Measured on the two real pairs available — Bryan (590 F.3d 767 → 630 F.3d
        805, McPherson/MacPherson) shares 'bryan'; Princeton's own example shape
        (Tinch v. Video Indus. Servs. / Dolberry v. Jakob) shares nothing.
        """
        return tuple(sorted(_names.party_tokens(cited) & _names.party_tokens(resolved)))

    @staticmethod
    def _mismatch_reason(claim: Claim, shared: tuple[str, ...]) -> MismatchReason:
        """Guard 1 — the enumerated reason this mismatch did not escalate.

        🛑 GUARD 3, PRE-REGISTERED BEFORE ANY SCORE EXISTED. The bar
        for FLAGGED is not to be lowered under scoring pressure. The middle state
        maps to DETECTED, so on a CLEAN item carrying benign name variation it
        scores as a false positive and precision takes the hit. That cost was
        accepted knowingly. A future reader who finds this function promoting to
        FLAGGED more readily should check whether a score prompted the change —
        the pre-registration is the whole control, and it binds its author.

        Ordering is deliberate: the cheapest disqualifier first, so a reason is
        always available and the middle state is never bare.

        🔴 THE CONSEQUENCE TERM WAS REMOVED 2026-08-31.

        FLAGGED is for increased-severity instances, and that was implemented here
        as a CONJUNCTION: escalation requires
        evidential strength AND consequence, with consequence being
        `claim.has_proposition`. Measured before it could gate anything:

            structured mode   0 of 1,334 claims excluded — 0.00%, INERT
            extracted mode   19 of 1,984 excluded — 0.96%

        And the deeper reason it cannot work here: `has_proposition` is a property
        of a CLAIM, while the severity question is about a CITATION. 132 of 1,984
        extracted claims carry more than one authority, and inside those a string
        cite sitting beside a proposition-bearing cite is indistinguishable. Wrong
        granularity, not a wrong threshold — no window setting reaches it.

        ⚠️ The requirement is NOT discarded. It is recorded as one the current
        signals cannot meet. Keeping a term that does ~1% of that work while
        carrying its name is worse than not having one: the next reader finds a
        documented consumer and reasonably assumes it functions. That is the exact
        failure this file's own dependency note demonstrated.

        Reinstating it needs citation-granular consequence — the same
        proposition-to-citation attribution pincites need. BLOCKED, not dead.
        """
        # No reverse lookup exists, so we have not established that the cited
        # name resolves anywhere. This is currently EVERY mismatch, and saying so
        # is the point — an unrun search must never read as a search that found
        # nothing.
        if shared:
            return MismatchReason.SUBSEQUENT_HISTORY_SUSPECTED
        return MismatchReason.NOT_SEARCHED

    def _read_page(
        self,
        cited: Authority,
        first: Authority,
        candidates: list[Authority],
        count: int | None,
        truncated: bool,
    ) -> tuple[Authority, str, str] | None:
        """Read the brief's name against EVERY decision the API's page carries.

        None when the rule does not apply: one decision on the page, no name to
        compare, or the first decision returned already agrees (today's behavior).
        Otherwise (resolved, note, verdict), verdict one of "clear", "withhold",
        "accuse". Pre-registered: R1-R4, and T3 for a cut-off page.

        ⚠️ The first-agreeing case on a page of more than 9 stays a clear, as before
        this rule: it occurred 0 times where this rule was measured, and is not
        covered.
        """
        if (
            len(candidates) < 2
            or not cited.case_name
            or not first.case_name
            or self._names_agree(cited.case_name, first.case_name)
        ):
            return None
        n = len(candidates)
        agree = [c for c in candidates if c.case_name and self._names_agree(cited.case_name, c.case_name)]
        # 🔑 The cap is the local path's, measured on the store's claimant sets: a single
        # agreeing name is spurious 0% of the time on 2-9 decisions and 8.67% on 10-29.
        # It has not been measured on API pages.
        if agree and n <= MAX_CLAIMANTS_FOR_DISAMBIGUATION and not truncated:
            # R1 / R2. Several agreeing are one case held as duplicate clusters.
            return agree[0], (
                f" Note: this reporter page carries {n} decisions. The first returned is "
                f"{first.case_name!r}; the brief's name matches {agree[0].case_name!r}, "
                "which was checked instead."
            ), "clear"
        if agree:
            # R3: neither accused nor confirmed.
            size = f"{count} decisions, of which {n} were returned" if truncated and count \
                else f"{n} decisions"
            return first, (
                f" Note: the name {cited.case_name!r} was NOT confirmed. This reporter page "
                f"carries {size}, and on a page that large an agreeing caption "
                f"({agree[0].case_name!r}) may be a coincidence, so it is neither a match "
                "nor a mismatch."
            ), "withhold"
        if truncated:
            # R5, T3: accuse, and say how much of the page was read.
            of = f" of the {count}" if count else ""
            return first, (
                f" The index lists more decisions at this citation than it returned; none "
                f"of the first {n}{of} is named that, and the rest were not read."
            ), "accuse"
        # R4.
        return first, (
            f" This reporter page carries {n} decisions and none of them is named that."
        ), "accuse"

    def _verified_finding(
        self,
        claim: Claim,
        cited: Authority,
        resolved: Authority,
        ctx: CheckContext,
        resolved_text_chars: int | None = None,
        claimant_count: int | None = None,
        *,
        page_candidates: list[Authority] | None = None,
        page_count: int | None = None,
        page_truncated: bool = False,
        cluster_id: int | None = None,
    ) -> Finding:
        name_note = ""
        mismatch = None
        near = False  # ruling R2: a near miss keeps WARNING, with its own wording
        printed: str | None = None
        cited, resolved = _spaces_are_no_name(cited), _spaces_are_no_name(resolved)
        candidates = [_spaces_are_no_name(c) for c in page_candidates or []]
        page = self._read_page(cited, resolved, candidates, page_count, page_truncated)
        if page is not None:
            resolved, page_note, page_verdict = page
        if (
            resolved_text_chars is not None
            and resolved_text_chars < CAPTION_CORROBORATION_FLOOR
            and cited.case_name
            and resolved.case_name
            and not self._names_agree(cited.case_name, resolved.case_name)
        ):
            # 🔴 A CAPTION TOO SHORT TO BE CORROBORATED CANNOT SUPPORT AN
            # ACCUSATION. `294 U.S. 330` resolves to 62 characters — "Mr. Chief
            # Justice Hughes delivered the opinion of the Court." — captioned
            # `Perey v. United States`, where the case is *Perry* and the brief
            # printed *Perry*. The record's own text cannot say which spelling
            # is right, so the disagreement is not evidence about the filing.
            #
            # Measured 2026-09-03, floor 1,000 chars:
            #   false flags removed        20 of 361
            #   genuine detections lost     0 — the one CONFIRMED_ERROR it
            #                                 touches IS the Perey stub, whose
            #                                 caption is the defect
            #   confirmations lost         15 of 11,552 (0.13%) — unit not
            #                                 recoverable
            # A corroboration test (does the body use its own caption?) was
            # measured as the alternative and is WORSE: 11 removed, 3 genuine
            # lost, 95 confirmations lost (same unrecoverable unit). The more
            # principled rule lost on genuine detections.
            #
            # A caption with NO text in the store reports 0 characters and is
            # withheld the same way: no body corroborates it at all. "No text"
            # is a KNOWN store absence, and None, which is "not measured",
            # still never withholds.
            record = (
                "The record holds no opinion text for this decision, only its "
                "caption, so"
                if resolved_text_chars == 0
                else f"The record's opinion is {resolved_text_chars} characters — "
                "too short to corroborate its own caption — so"
            )
            name_note = (
                f" Note: the name {cited.case_name!r} was NOT compared against "
                f"{resolved.case_name!r}. {record} a disagreement with it is "
                "not evidence about this filing."
            )
        elif cited.extraction_suspect and cited.case_name:
            # 🔴 THE NAME WAS NOT READ, SO IT CANNOT BE COMPARED. The document's
            # text layer substitutes one character systematically (a font
            # mapping `tt` to `R`, so *Scott* arrives as `ScoR`), and the
            # standard is the brief AS PRINTED. Five of the twelve
            # blind-check disagreements were this, every one a false
            # CONFIRMED_ERROR against a brief that printed the name correctly.
            # The accusation is withheld and said out loud; nothing is repaired,
            # because `R` -> `tt` is this font's mapping and not a fact about R.
            name_note = (
                f" Note: the name {cited.case_name!r} was NOT compared. This "
                "document's text layer shows a systematic character substitution, "
                "so the extracted name may differ from what the brief prints, and "
                "a mismatch found against it would be an artifact of reading "
                "rather than a defect in the filing."
            )
        elif page is not None and page_verdict != "accuse":
            # The brief's name is on the page (R1/R2), or an agreeing name sits on a
            # page too large or incomplete to trust it (R3): no accusation either way.
            name_note = page_note
        elif (
            page is None
            and cited.case_name
            and resolved.case_name
            and not self._names_agree(cited.case_name, resolved.case_name, f1=True)
            # T3: the R-PC stop fired on a government or court word, and every
            # brief word meets one printed head.
            # The stop still never CLEARs; the accusation is withheld and said out loud.
            and (governed := _printed_caption_government(
                cited.case_name,
                resolved.case_name,
                lambda: _printed_caption_heads(ctx, cluster_id),
            ))
        ):
            name_note = (
                f" Note: the name {cited.case_name!r} was NOT compared against "
                f"{resolved.case_name!r}. The opinion as printed names {governed!r} "
                "as the first party on that side, and the brief names a party the "
                "printed caption also names, but a government or court word "
                "cannot be confirmed from a caption."
            )
        elif (
            cited.case_name
            and resolved.case_name
            # F1 v2: F1 applies HERE ONLY.
            and not self._names_agree(cited.case_name, resolved.case_name, f1=True)
            # R-PC: the opinion's OWN printed caption names the brief's party on
            # that side. Store path only, and never on a page (R1-R5 decide there).
            and not (
                page is None
                and (printed := _printed_caption_rescue(
                    cited.case_name,
                    resolved.case_name,
                    lambda: _printed_caption_heads(ctx, cluster_id),
                ))
            )
        ):
            shared = self._shared_party_tokens(cited.case_name, resolved.case_name)
            mismatch = NameMismatch(
                cited_name=cited.case_name,
                resolved_name=resolved.case_name,
                reason=self._mismatch_reason(claim, shared),
                shared_party_tokens=shared,
            )
            near = (
                cited.year is not None
                and cited.year == resolved.year
                and near_miss(cited.case_name, resolved.case_name)
            )
            # ⭐ SAY THE DENOMINATOR. "None of the 42 decisions on this page
            # carries that name" and "the one decision we hold does not" are
            # very different claims, and until the claims table existed only the
            # second could be made. A reader deciding whether to act on this
            # needs to know which one it is.
            among = ""
            if page is not None:
                among = page_note
            elif claimant_count and claimant_count > 1:
                among = (
                    f" This reporter page carries {claimant_count} decisions and "
                    "none of them is named that."
                )
            name_note = (
                f" Note: the brief names it {cited.case_name!r} but the reporter "
                f"citation resolves to {resolved.case_name!r}.{among} Either the "
                "name or the citation is wrong; this check cannot settle which. "
                f"Not escalated: {mismatch.reason.value}."
            )
            if near:
                name_note = (
                    f" Note: the brief names it {cited.case_name!r}; the record names it "
                    f"{resolved.case_name!r}. The name differs slightly (one letter, or "
                    "one word missing), and the volume, page and year agree. "
                    f"Not escalated: {mismatch.reason.value}."
                )
        if printed is not None and mismatch is None:
            name_note = (
                f" Note: the brief names it {cited.case_name!r}; the record's caption "
                f"is {resolved.case_name!r}. The opinion as printed names "
                f"{printed!r} as the first party on that side, so the names are not "
                "treated as disagreeing."
            )
        if not name_note and not (cited.case_name and resolved.case_name):
            # A name was missing on one side, so only the citation was matched.
            name_note = " Note: the case name was not compared."
        # ⚠️ The mismatch goes in the SUMMARY, not only the basis. A reader
        # scanning summary lines saw "resolves to a real opinion" and moved on.
        summary = f"{cited.citation} resolves to a real opinion"
        if mismatch is not None and near:
            summary += (
                f" — the brief names it {mismatch.cited_name!r}, which differs slightly "
                f"from {mismatch.resolved_name!r}"
            )
        elif mismatch is not None:
            summary += (
                f" — but the brief names it {mismatch.cited_name!r}, "
                f"not {mismatch.resolved_name!r}"
            )
        return Finding(
            check=self.check_class,
            claim_id=claim.claim_id,
            determination=(
                Determination.VERIFIED
                if mismatch is None
                else Determination.VERIFIED_WITH_MISMATCH
            ),
            # WARNING, not blocking. A mismatch is a
            # thing a filer must look at, not a thing that stops a filing.
            severity=None if mismatch is None else Severity.WARNING,
            about_citation=cited.citation,
            name_mismatch=mismatch,
            summary=summary,
            basis=(
                f"Citation {cited.citation} matched {resolved.case_name or 'an opinion'} "
                f"({resolved.court or 'court not stated'}"
                f"{f', {resolved.year}' if resolved.year else ''}) in "
                f"{ctx.ground_truth.name}.{name_note}"
            ),
            checked_against=[resolved],
        )

    def _fabrication_finding(
        self, claim: Claim, cited: Authority, resolution, ctx: CheckContext
    ) -> Finding:
        nearest = ""
        if resolution.candidates:
            listed = "; ".join(
                f"{c.case_name or '?'} ({c.citation})" for c in resolution.candidates[:3]
            )
            nearest = f" Nearest opinions searched: {listed}."
        return Finding(
            check=self.check_class,
            claim_id=claim.claim_id,
            determination=Determination.FLAGGED,
            severity=Severity.BLOCKING,
            about_citation=cited.citation,
            summary=f"{cited.citation} does not resolve to any known opinion",
            basis=(
                f"{resolution.unavailable_reason or 'No matching opinion found'} "
                f"(source: {ctx.ground_truth.name}).{nearest} "
                "A citation that cannot be resolved must not be filed."
            ),
            checked_against=list(resolution.candidates[:3]),
        )

    def _page_tail_finding(
        self, claim: Claim, cited: Authority, resolution, ctx: CheckContext
    ) -> Finding:
        """UNVERIFIED, with both keys named, for a citation whose page number
        is followed by more digits across whitespace in the source text.

        Not VERIFIED: the key as read resolving to some opinion is the defect's
        signature, not evidence against it. Not FLAGGED: a wrapped page number
        is an ordinary citation, and an accusation on it is a false accusation.
        The candidate is a hint for the reader — where pleading line numbers
        glue into the key it is as wrong as the key — and is not looked up.
        """
        continuation = cited.page_continuation
        candidate = cited.page_candidate
        if resolution.found and resolution.authority is not None:
            resolved = resolution.authority
            as_read = (
                f"As read, {cited.citation} resolves to "
                f"{resolved.case_name or 'an opinion'} "
                f"({resolved.court or 'court not stated'}"
                f"{f', {resolved.year}' if resolved.year else ''}) in "
                f"{ctx.ground_truth.name}"
            )
            if cited.case_name and resolved.case_name and not self._names_agree(
                cited.case_name, resolved.case_name
            ):
                as_read += f" — and the brief names it {cited.case_name!r}"
            checked_against = [resolved]
        else:
            as_read = f"As read, {cited.citation} does not resolve in {ctx.ground_truth.name}"
            checked_against = list(getattr(resolution, "candidates", None) or [])[:3]
        return Finding(
            check=self.check_class,
            claim_id=claim.claim_id,
            determination=Determination.UNVERIFIED,
            # Resolved: the key as read was compared with an opinion and not confirmed.
            # Not resolved: the key is not in the corpus, which is how a made-up one looks.
            reached=bool(resolution.found and resolution.authority is not None),
            not_in_corpus=not (resolution.found and resolution.authority is not None),
            about_citation=cited.citation,
            summary=(
                f"{cited.citation} NOT confirmed — its page number may be "
                f"truncated: the text continues {continuation!r} "
                f"(candidate {candidate})"
            ),
            basis=(
                f"The source text reads {cited.citation} followed, across "
                f"whitespace, by the digits {continuation!r}, so the page number "
                f"as read may be the head of {candidate}. {as_read}. The "
                "candidate was not looked up. Neither confirmed nor accused: the "
                "printed page is the arbiter, and this check ran without it. "
                "Check the page; if the citation reads as extracted, the "
                "digits after it are furniture (a line or page number) and the "
                "citation stands."
            ),
            checked_against=checked_against,
        )

    #: Signal words that lead a citation but are not part of the party name.
    _SIGNALS = _names._SIGNALS

    #: " v. ", " v ", " vs. " — the party separator, however the reporter wrote it.
    _V_RE = _names._V_RE

    @classmethod
    def _party_tokens(cls, name: str) -> set[str]:
        return _names.party_tokens(name)

    @staticmethod
    def _initialism_matches(a: set[str], b: set[str]) -> bool:
        return _names.initialism_matches(a, b)

    @classmethod
    def _names_agree(cls, asserted: str, resolved: str, *, f1: bool = False) -> bool:
        """Caption comparison, plus the entity rescue — CONSUMER-SIDE ONLY.

        🔑 One implementation is shared with the RESOLVE path
        (`_apply_name_confirmation`), where it is load-bearing for the
        many-to-one volume-page defect. Behavior and history live in
        `beacon.names`, and THIS METHOD IS WHERE THEY DIVERGE.

        ⛔ The entity rescue must never move into `beacon.names`. The two
        consumers of that function have OPPOSITE hazard directions:

            here                          True -> no mismatch flag
                                          more True = a false CLEAR

            _apply_name_confirmation      True -> name_confirmed, and the
                                          resolved opinion's TEXT IS RETAINED
                                          more True = the wrong case's text
                                          reaches the quotation checks
                                          = a false ACCUSATION

        The pre-registered ethics gate makes the second decisive, so the
        rescue lives here and nowhere else.
        `tests/test_entity_wire_worst_input.py` enforces it.

        🔑 `f1=True` adds rule F1, and ONLY the mismatch decision passes it
        (F1 v2). v1 gave F1 to every caller, and R-P's sibling choice then
        checked a different decision on a shared page. The default is base, so a
        caller added later can only leave a flag standing, never clear one.
        """
        if _names.names_agree(asserted, resolved):
            return True
        if cls._entity_rescue(asserted, resolved):
            return True
        return _normalisation_rescue(asserted, resolved, _RULES_WITH_F1 if f1 else _RULES) is not None

    @classmethod
    def _entity_rescue(cls, asserted: str, resolved: str) -> bool:
        """Can the entity layer account for a caption disagreement?

        Runs ONLY on names `beacon.names` has already rejected, so it can only
        ever remove a flag. Every guard below exists to bound that.

        ⭐ MEASURED BEFORE IT WAS WRITTEN (2026-09-01, 390-brief eval corpus,
        571 resolved pairs): of 110 failing sides in 86 flagged pairs, this
        rescues 0. Not because it cannot fire — `entity_verdict` returns SAME
        on both of its routes under positive control — but because the alias
        store then held two entities. It holds 8 as of 2026-10-03, and the
        0-of-110 figure has NOT been re-measured since it grew. The risk arrives
        with COVERAGE, not with this code, which is why the baseline was pinned
        while it was still free to pin.
        """
        a_parts = cls._V_RE.split(asserted, maxsplit=1)
        b_parts = cls._V_RE.split(resolved, maxsplit=1)

        # No "v." to split on. `beacon.names` fell back to an overall-token
        # rule and still said no. DECLARED ABSENCE: no rescue is attempted
        # here, rather than comparing whole captions as though they were
        # parties. Measured at 0.0% of extracted cited names — the extractor
        # only emits a case name from an "X v. Y" shape — so this costs nothing
        # observable and keeps the whole-caption comparison from existing.
        if len(a_parts) != 2 or len(b_parts) != 2:
            return False

        failing: list[tuple[str, str]] = []
        for a_side, b_side in zip(a_parts, b_parts, strict=True):
            a, b = cls._party_tokens(a_side), cls._party_tokens(b_side)
            if not a or not b:
                # 🔴 A SIDE THAT COULD NOT BE READ BLOCKS THE RESCUE ENTIRELY.
                #
                # `names_agree` skips such a side, so a caption whose other
                # half clears passes with one party never compared. That hole
                # is already open through `initialism_matches` — 21 of 485
                # clears on the eval corpus rest on a single tested party, one
                # of them shared by 762,569 corpus cases — and it is recorded
                # as a strict xfail rather than fixed here.
                #
                # ⭐ This rescue must not WIDEN it. Returning False keeps a
                # half-read caption exactly as flagged as it is today.
                return False
            if (a & b) or cls._initialism_matches(a, b):
                continue
            failing.append((a_side, b_side))

        if not failing:
            return False  # unreachable via `names_agree` False; not assumed

        # Every side that disagreed must be POSITIVELY the same entity.
        # ABSTAIN and DISTINCT are both refusals: absence of a corpus form is a
        # fact about the corpus, never evidence of identity.
        from beacon.entities import EntityVerdict, entity_verdict

        return all(
            entity_verdict(a.strip(" ,."), b.strip(" ,.")) is EntityVerdict.SAME
            for a, b in failing
        )


# ---------------------------------------------------------------------------
# NORMALIZATION RESCUE — CONSUMER-SIDE ONLY, like `_entity_rescue` and for the
# same reason (opposite hazard directions on the resolve path; see
# `CitationExistenceCheck._names_agree`). Pre-registered, with its negatives.
#
# ⛔ ONE RULE AT A TIME. Each rule transforms its input and asks the UNMODIFIED
# `names.names_agree`; rules never compose. Domain-stripping then an initialism
# would make `ibm.com` match *International Business Machines* (MUST_NOT_MATCH).
# ⛔ It runs only after `names_agree` and the entity rescue have said no, so it
# can only ever remove a flag, and only when BOTH sides were read.
# ---------------------------------------------------------------------------

import unicodedata as _ud

_DOMAIN_RE = re.compile(r"(?i)\b([a-z0-9][a-z0-9-]*)\.(?:com|net|org|gov|edu)\b")
_ACRONYM_RE = re.compile(r"(?:\b(?:[A-Z]\.){2,}[A-Z]?\.?)|(?:\b[A-Z]{2,}(?:-[A-Z]{2,})*\b)")
_RUN_STOP = {"and", "for", "the", "of", "on", "at", "to", "&"}
#: Words a longer name may carry outside an acronym's run without naming a
#: different body (`HHS` for *Department of Health and Human Services*).
_RUN_GENERIC = {
    "department", "dept", "united", "states", "secretary", "office", "bureau",
    "agency", "corporation", "corp", "company", "association",
}


def _split(caption: str) -> list[str]:
    return _names._V_RE.split(caption, maxsplit=1)


def _fold(text: str) -> str:
    return "".join(c for c in _ud.normalize("NFKD", text) if not _ud.combining(c))


def _side_agrees(a_side: str, b_side: str) -> bool:
    """`names_agree`'s per-side test, unchanged (a side it cannot read agrees)."""
    (a, a_x), (b, b_x) = _names._tokens_and_expansions(a_side), _names._tokens_and_expansions(b_side)
    if not a or not b:
        return True
    return bool((a | a_x) & (b | b_x)) or _names.initialism_matches(a, b)


def _rule_n1_diacritic(asserted: str, resolved: str) -> bool:
    fa, fb = _fold(asserted), _fold(resolved)
    return (fa, fb) != (asserted, resolved) and _names.names_agree(fa, fb)


def _rule_n2_domain(asserted: str, resolved: str) -> bool:
    if not (_DOMAIN_RE.search(asserted) or _DOMAIN_RE.search(resolved)):
        return False
    sa, sb = _DOMAIN_RE.sub(r"\1", asserted), _DOMAIN_RE.sub(r"\1", resolved)
    if not _names.names_agree(sa, sb):
        return False
    # On a side that carried a domain, the tokens must be EQUAL, not merely
    # intersect — `Amazon.com, Inc.` is not *Amazon Logistics, Inc.*
    for raw_a, raw_b, a_side, b_side in zip(_split(asserted), _split(resolved), _split(sa), _split(sb), strict=True):
        if _DOMAIN_RE.search(raw_a) or _DOMAIN_RE.search(raw_b):
            if _names.party_tokens(a_side) != _names.party_tokens(b_side):
                return False
    return True


def _acronym_covers(short_side: str, long_side: str) -> bool:
    words = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z']*", long_side)]
    words = [w for w in words if len(w) >= 3 and w not in _RUN_STOP and w not in _names._NOISE]
    initials = "".join(w[0] for w in words)
    for m in _ACRONYM_RE.finditer(short_side):
        letters = re.sub(r"[^A-Za-z]", "", m.group(0)).lower()
        if len(letters) < 3:
            continue
        at = initials.find(letters)
        if at < 0:
            continue
        outside = words[:at] + words[at + len(letters):]
        rest = _names.party_tokens(short_side[: m.start()] + " " + short_side[m.end():])
        outside_tokens = _names.party_tokens(" ".join(outside))
        if outside_tokens <= (rest | _RUN_GENERIC) and rest <= _names.party_tokens(long_side):
            return True
    return False


def _rule_n3_initialism(asserted: str, resolved: str) -> bool:
    for a_side, b_side in zip(_split(asserted), _split(resolved), strict=True):
        if _side_agrees(a_side, b_side):
            continue
        if not (_acronym_covers(a_side, b_side) or _acronym_covers(b_side, a_side)):
            return False
    return True


# F1 — A PERIOD-MARKED ABBREVIATION WITH EXACTLY ONE EXPANSION WORD.
# Pre-registered, restricted to single-expansion keys. A side the
# per-side test rejects is rescued when one side writes `Sch.`, `Fla.`, `Ukr.` …
# and the other carries that key's ONE expansion word (or its plural).
#
# ⛔ SINGLE EXPANSION ONLY. A key with two expansion words (`Comm.` -> commission,
# committee) is excluded, so F1 can never widen base's own multi-expansion
# ambiguity. The table half is DERIVED, so a key that later gains a second
# expansion drops out.
from beacon.case_name_abbreviations import ABBREVIATIONS as _ABBREVIATIONS


def _single_expansion(expansions) -> str | None:
    words = {w for e in expansions for w in e.split() if len(w) > 2}
    return next(iter(words)) if len(words) == 1 else None


#: 🔴 HAND-ADDED and IN-SAMPLE. Added from recall; checked 2026-10-13
#: against The Indigo Book 2nd ed. Table T12: 41 of 41 present with the same meaning.
#: 67 of F1's 72 pre-registered clears rest on these. A wrong entry can only clear a
#: flag, never add one.
_F1_GEOGRAPHIC = {
    # states
    "ala": "alabama", "ariz": "arizona", "ark": "arkansas", "cal": "california", "colo": "colorado",
    "conn": "connecticut", "del": "delaware", "fla": "florida", "haw": "hawaii", "ill": "illinois",
    "ind": "indiana", "kan": "kansas", "mass": "massachusetts", "mich": "michigan", "minn": "minnesota",
    "miss": "mississippi", "mont": "montana", "neb": "nebraska", "nev": "nevada", "okla": "oklahoma",
    "tenn": "tennessee", "tex": "texas", "wash": "washington", "wis": "wisconsin", "wyo": "wyoming",
    # cities
    "balt": "baltimore", "bos": "boston", "chi": "chicago", "dall": "dallas", "phila": "philadelphia",
    "phx": "phoenix",
    # countries
    "ukr": "ukraine", "can": "canada", "mex": "mexico", "ger": "germany", "arg": "argentina",
    "braz": "brazil", "venez": "venezuela", "russ": "russia", "isr": "israel", "phil": "philippines",
}
assert not set(_F1_GEOGRAPHIC) & set(_ABBREVIATIONS), "a geographic key collides with the table"

#: ⛔ Keys that became single-expansion ONLY when the table was narrowed to The Indigo
#: Book (2026-10-13). F1 was pre-registered when each of these had two or more
#: meanings, so admitting them would widen F1 past its pre-registered set. They stay
#: out until a ruling admits them. A key that LOST a meaning drops out by derivation.
_F1_NOT_ADMITTED_BY_NARROWING = frozenset(
    {"cent", "comm", "contl", "def", "dist", "exec", "exp", "fed", "guar", "lab", "nat", "pharm", "pub"}
)
_F1_ABBREV = {
    k: w
    for k, v in _ABBREVIATIONS.items()
    if len(k) >= 3 and k not in _F1_NOT_ADMITTED_BY_NARROWING and (w := _single_expansion(v))
}
_F1_ABBREV.update(_F1_GEOGRAPHIC)


def _period_marked(side: str, stem: str) -> bool:
    flat = side.replace("'", "").replace("\u2019", "")
    return re.search(r"(?i)\b" + re.escape(stem) + r"\.", flat) is not None


def _f1_side(a_side: str, b_side: str) -> bool:
    for s_side, o_side in ((a_side, b_side), (b_side, a_side)):
        other = _names.party_tokens(o_side)
        for s in _names.party_tokens(s_side):
            key = s if s in _F1_ABBREV else (s[:-1] if s.endswith("s") and s[:-1] in _F1_ABBREV else None)
            if key is None or len(key) < 3 or not _period_marked(s_side, s):
                continue
            word = _F1_ABBREV[key]
            if any(o == word or o[:-1] == word or o[:-2] == word for o in other):
                return True
    return False


def _rule_f1_single_expansion(asserted: str, resolved: str) -> bool:
    for a_side, b_side in zip(_split(asserted), _split(resolved), strict=True):
        if _side_agrees(a_side, b_side):
            continue
        if not _f1_side(a_side, b_side):
            return False
    return True


_RULES = (
    ("N1", _rule_n1_diacritic),
    ("N2", _rule_n2_domain),
    ("N3", _rule_n3_initialism),
    # N4 (swapped sides) DROPPED under the pre-registered drop rule: it cleared 18
    # MUST_NOT_MATCH positions base rejects (e.g. `Bank of America v. Doe`
    # against `Doe v. Bank of England`). Not rewritten; a rewrite needs a new
    # pre-registration.
    # N5 (ex rel.) HELD: untested by fixture, because
    # `names_agree` already clears every N5 fixture pair. Not shipped.
)
# ⛔ F1 is NOT in `_RULES`: only the mismatch decision reaches it, via `_names_agree(..., f1=True)`.
_RULES_WITH_F1 = _RULES + (("F1", _rule_f1_single_expansion),)


def _normalisation_rescue(asserted: str, resolved: str, rules=_RULES) -> str | None:
    """The first pre-registered rule under which the two captions agree, or None.

    Precondition: both captions split unambiguously and both sides of both carry
    comparable tokens (`names.both_sides_readable`) — a half-read caption is never
    cleared here.
    """
    if not (asserted and resolved and _names.both_sides_readable(asserted, resolved)):
        return None
    for name, rule in rules:
        if rule(asserted, resolved):
            return name
    return None


# ---------------------------------------------------------------------------
# R-PC: THE OPINION'S OWN PRINTED CAPTION. Pre-registered. Reached ONLY from
# the mismatch decision, after F1 has said no, with no page, so it can only ever
# remove a flag.
#
# 🔑 It is NOT office-holder knowledge. `Aviles-Wynkoop v. Neal` resolves to a
# cluster captioned `... v. Robertson`, and the opinion itself prints "KEIA NEAL
# et al., Defendants". The brief cites the case as decided; the record's caption
# moved on. A different official in the same office who is NOT printed there
# (35 CONFIRMED_ERROR among 147 proxy flags) is never cleared.
# ---------------------------------------------------------------------------

_PC_ROLE_RE = re.compile(
    r"\b(?:cross-)?(?:plaintiffs?|defendants?|petitioners?|respondents?|appellants?"
    r"|appellees?|intervenors?|movants?|claimants?)"
    r"(?:-(?:appellants?|appellees?|petitioners?|respondents?))?\b",
    re.IGNORECASE,
)
_PC_V_RE = re.compile(r"(?:^|\s)vs?\.(?=\s)", re.IGNORECASE)
_PC_BLANK_RE = re.compile(r"\n[ \t]*\n")
#: A side-1 line carrying one of these is the court's line, not a party's.
_PC_COURT_LINE_RE = re.compile(
    r"\b(?:court|county|parish|circuit|district|division|department|docket|term)\b",
    re.IGNORECASE,
)
_PC_STATES = frozenset("""
    alabama alaska arizona arkansas california colorado connecticut delaware florida
    georgia hawaii idaho illinois indiana iowa kansas kentucky louisiana maine
    maryland massachusetts michigan minnesota mississippi missouri montana nebraska
    nevada new hampshire jersey mexico york north carolina dakota ohio oklahoma
    oregon pennsylvania rhode island south tennessee texas utah vermont virginia
    washington west wisconsin wyoming columbia puerto rico
""".split())
#: H: a brief side carrying ANY of these is never rescued — the sovereign, a
#: state, or a word of the court's own header.
_PC_EXCLUDED = _PC_STATES | frozenset("""
    united states america people state commonwealth district court circuit appeals
    supreme eastern western northern southern middle central docket civil action
    term argued decided
""".split())


#: v2 (caption header only): a role word is a caption DESIGNATION, not a word in a
#: sentence -- set off before by a comma, colon, slash, section sign, a line break
#: (optionally a pleading line number) or a column gap (N1) ...
_PC_DESIG_BEFORE_RE = re.compile(r"(?:^|[,:/§]|\n[ \t]*\d{0,3}|[ \t]{2})[ \t]*$")
#: ... and after by punctuation, a line break, a column gap, or "and <role word>".
_PC_DESIG_AFTER_RE = re.compile(
    r"^(?:[ \t]*(?:[,.;:/)\-–—§]|\n|$)|[ \t]{2}|[ \t]+and[ \t]+" + _PC_ROLE_RE.pattern + ")",
    re.IGNORECASE,
)
#: The `v.` of a caption starts its line or follows a comma (N2).
_PC_V_BEFORE_RE = re.compile(r"(?:^|\n|,)[ \t]*$")
#: N2: the `v.` lies within this many non-space characters of the first designation.
PRINTED_CAPTION_V_WINDOW = 150
#: A side line carrying a reporter citation is a citation line, not a party's (N4).
_PC_CITE_LINE_RE = re.compile(
    r"\b\d+\s+(?:U\.\s?S\.|S\.\s?Ct\.|L\.\s?Ed|F\.\s?(?:\(?2d\)?|3d|4th|Supp)|So\.|N\.\s?[EW]\.|P\.\s?\d|A\.\s?\d)"
)


def _designation(text: str, m: re.Match) -> bool:
    return bool(_PC_DESIG_BEFORE_RE.search(text[: m.start()])) and bool(_PC_DESIG_AFTER_RE.match(text[m.end():]))


def _no_cite_lines(side: str) -> str:
    return "\n".join(line for line in side.split("\n") if not _PC_CITE_LINE_RE.search(line))


def _printed_sides(text: str) -> tuple[str, str] | None:
    """(side 1, side 2) of the caption an opinion prints at its head, or None.

    Side 1 is the last block of non-blank lines before the first role word, with
    every court-line line dropped. Side 2 runs from the first `v.` after that role
    word to the next role word.

    v2: only a caption HEADER counts. The first role
    word and the next one after `v.` must be designations (N1, N3); the `v.` must
    start its line or follow a comma, within PRINTED_CAPTION_V_WINDOW non-space
    characters (N2); citation lines are dropped from both sides (N4). Every v2
    condition returns None or drops lines, so v2 rescues a subset of what v1 did.
    """
    text = text.replace("\r\n", "\n")
    first = _PC_ROLE_RE.search(text)
    if not first or not _designation(text, first):
        return None
    blocks = [b for b in _PC_BLANK_RE.split(text[: first.start()]) if b.strip()]
    if not blocks:
        return None
    side1 = "\n".join(line for line in blocks[-1].split("\n") if not _PC_COURT_LINE_RE.search(line))
    v = _PC_V_RE.search(text, first.end())
    if not v:
        return None
    v_at = v.start() + (1 if text[v.start()].isspace() else 0)
    if (len(re.sub(r"\s", "", text[first.end(): v_at])) > PRINTED_CAPTION_V_WINDOW
            or not _PC_V_BEFORE_RE.search(text[:v_at])):
        return None
    second = _PC_ROLE_RE.search(text, v.end())
    if not second or not _designation(text, second):
        return None
    return _no_cite_lines(side1), _no_cite_lines(text[v.end(): second.start()])


#: T1: the brief's side must be named by the FIRST-LISTED printed party (the
#: citation-form convention for case names), not by any token on the printed
#: side. A blind read found the side-wide match excusing a co-party (Sierra Club
#: in Appalachian Voices), a lone generic token (`rel`) and the clerk's line.
#: T1d: a private-use bracket or box-drawing glyph is layout, not text.
_PC_GLYPH_RE = re.compile(r"[\ue000-\uf8ff\u2500-\u257f<>]")
#: T1b: the right-hand column of a printed caption (clerk, docket, bracket) starts after a wide gap.
_PC_GAP_RE = re.compile(r"[ \t]{8,}")
#: T1e: a cleaned segment that is header noise, not a party. Note text only on the registered cases.
_PC_NOISE_RE = re.compile(
    r"^(?:nos?\.|d\.\s?c\.\s?no\.|filed\b|clerk\b|opinion\b|summary calendar|[A-Z]{2,4}$|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2},\s+\d{4}$|[\d:]+[-\w]*$)",
    re.IGNORECASE,
)
#: T1c: a brief side made only of these names nobody.
_PC_GENERIC = frozenset("ex rel relator et al".split())


#: T2 option (B): the brief's side must be named by a HEAD of the first printed
#: party -- the text before its first comma, a sovereign's relator, or an
#: office's holder -- tokens as a subset. The T1 blind reader found 13 of 90
#: notes carrying header noise and 13 of 90 brief sides not naming the first
#: party. A head-tie (first word / surname) is T3, after the extractor fix.
#: T2a-2: a segment with no letter or digit (a bracket column, a dash rule) is layout.
_PC_PUNCT_ONLY_RE = re.compile(r"^[\W_]+$")
#: T2b: docket and judge-initial parentheticals, a leading "Civil Action No. x", a leading CAPS-CAPS code.
_PC_PAREN_DOCKET_RE = re.compile(r"\(\s*\d[\d\s\-–/:,]*\d\s*\)")
_PC_PAREN_INITIALS_RE = re.compile(r"\(\s*[A-Z]{2,4}\s*\)")
_PC_CIVIL_ACTION_RE = re.compile(r"^(?:civil action|case|misc\.?)\s+no\.?\s*\S+\s*", re.IGNORECASE)
_PC_LEAD_CODE_RE = re.compile(r"^[A-Z]{2,4}-[A-Z]{2,4}\s+(?=\S)")
#: T2c/T2d: where the head ends and a relator begins.
_PC_RELATOR_RE = re.compile(r",?\s+ex\s+rel\.?\s+|,\s*by\s+and\s+through\s+|,\s*by\s+", re.IGNORECASE)
_PC_SOVEREIGN_RE = re.compile(
    r"^(?:the\s+)?(?:state|people|commonwealth|united\s+states|territory|government|district\s+of)\b", re.IGNORECASE
)
#: T2e: an office whose holder may follow after a comma.
_PC_OFFICE_RE = re.compile(
    r"^(?:the\s+)?(?:governor|secretary|commissioner|director|administrator|attorney\s+general|sheriff|"
    r"warden|mayor|superintendent|treasurer|comptroller|chief)\b",
    re.IGNORECASE,
)
_PC_TITLES_RE = re.compile(
    r"^(?:(?:the\s+)?(?:attorney\s+general|governor|lieutenant|chancellor|dr\.?|judge|hon\.?|sheriff|"
    r"officer|sergeant|captain|detective)\s+)+",
    re.IGNORECASE,
)
_PC_ET_AL_RE = re.compile(r",?\s+et\s+al\.?\s*$", re.IGNORECASE)
#: T2e: a holder is a personal name -- no organization word.
_PC_ORG = frozenset("""alliance association associates fund trustees trust corporation company co corp inc incorporated
    llc ltd lp llp university college city county state department commission board council coalition union bank church
    ministries subsidiaries affiliates america american services force group partners holdings international network
    club committee foundation institute agency authority district school schools society center hospital systems
    industries enterprises insurance people government office bureau administration commonwealth republic nation tribe
    tribes research manufacturers pharmaceutical products technologies partnership""".split())


def _first_printed_party(side: str) -> str:
    """T1a/T2a-b: the first-listed party of a printed side, cleaned; "" if none is left."""
    lines = _PC_GLYPH_RE.sub(" ", side).split("\n")
    # T2a-1: the right-hand column starts where T1b's gap first cuts a line that has text on its left; anything
    # indented to within one gap width of it (the clerk's name centered under FILED) is that column too.
    cuts = []
    for line in lines:
        gap = next((g for g in _PC_GAP_RE.finditer(line.rstrip()) if line[: g.start()].strip()), None)
        if gap:
            cuts.append(gap.end())
    right = min(cuts) - 8 if cuts else None
    segs = []
    for line in lines:
        if not line.strip() or (right is not None and len(line) - len(line.lstrip()) >= right):
            continue
        seg = _PC_GAP_RE.split(line.strip())[0].strip()
        if seg and not _PC_NOISE_RE.search(seg) and not _PC_PUNCT_ONLY_RE.match(seg):
            segs.append(seg)
    text = re.sub(r"-\s+", "-", " ".join(segs))   # a line-break hyphen joins, as printed
    text = _PC_PAREN_INITIALS_RE.sub(" ", _PC_PAREN_DOCKET_RE.sub(" ", text))
    text = _PC_LEAD_CODE_RE.sub("", _PC_CIVIL_ACTION_RE.sub("", text.strip()))
    joined = re.sub(r"\s+", " ", text).strip(" ,")
    return joined.split(";")[0].strip(" ,") if joined else ""


def _pc_words(text: str) -> list[str]:
    return [w for w in text.split() if _names.party_tokens(w)]


def _pc_is_person(text: str) -> bool:
    words = _pc_words(_PC_TITLES_RE.sub("", text.strip()))
    tokens = set().union(*(_names.party_tokens(w) for w in words)) if words else set()
    return 2 <= len(words) <= 5 and not (tokens & _PC_ORG)


def _printed_party_heads(party: str) -> list[str]:
    """T2c-e: the head (before the first comma, or before a relator clause, less "et al."), then a sovereign's
    relator with titles stripped, then an office's holder."""
    found = []
    rel = _PC_RELATOR_RE.search(party)
    comma = party.find(",")
    if rel and (comma < 0 or rel.start() <= comma):
        head = party[: rel.start()]
        if _PC_SOVEREIGN_RE.match(head.strip()):
            relator = re.split(r"[,;]", party[rel.end():], maxsplit=1)[0]
            found.append(_PC_TITLES_RE.sub("", relator.strip()).strip())
    else:
        head = party.split(",", 1)[0]
    head = _PC_ET_AL_RE.sub("", head).strip(" ,")
    found.insert(0, head)
    if _PC_OFFICE_RE.match(head) and "," in party:
        holder = party.split(",", 2)[1].strip()
        if _pc_is_person(holder):
            found.append(holder)
    return found


def _printed_caption_heads(ctx: CheckContext, cluster_id: int | None) -> list[str]:
    read = getattr(ctx.ground_truth, "printed_caption_heads", None)
    return read(cluster_id) if read is not None and cluster_id is not None else []


def _pc_failing_side(asserted: str, resolved: str) -> tuple[int, str] | None:
    """(index, brief side) of the one side that fails, when both names are readable two-sided captions; else None."""
    if not (asserted and resolved and _names.both_sides_readable(asserted, resolved)):
        return None
    a_sides, b_sides = _split(asserted), _split(resolved)
    if len(a_sides) != 2 or len(b_sides) != 2:
        return None
    failing = [i for i in (0, 1) if not _side_agrees(a_sides[i], b_sides[i])]
    if len(failing) != 1:
        return None
    return failing[0], a_sides[failing[0]]


def _printed_caption_government(asserted: str, resolved: str, heads) -> str | None:
    """T3: on a side the R-PC stop refuses, the printed first party one of whose heads every brief word meets, or None.

    Only a STOPPED side is read (a brief side carrying a `_PC_EXCLUDED` word); every
    other side is the rescue's, unchanged. A word meets a head if its stems are all
    head stems, or if it was printed as an abbreviation and one of its table
    expansions (the product's table, as `names_agree` uses it) is a head stem. The
    caller withholds the comparison (ABSTAIN); a stopped side never CLEARs.
    """
    side = _pc_failing_side(asserted, resolved)
    if side is None:
        return None
    i, brief_side = side
    brief = _names.party_tokens(brief_side)
    if not brief or not (brief & _PC_EXCLUDED):
        return None
    words = _pc_words(brief_side)
    if not words:
        return None
    for text in heads():
        sides = _printed_sides(text)
        if sides is None:
            continue
        party = _first_printed_party(sides[i])
        for head in _printed_party_heads(party) if party else []:
            hw = _pc_words(head)
            if not hw:
                continue
            ht = set().union(*(_names.party_tokens(w) for w in hw))
            if ht and all(
                st <= ht or ex & ht
                for st, ex in (_names._tokens_and_expansions(w) for w in words)
            ):
                return party
    return None


def _printed_caption_rescue(asserted: str, resolved: str, heads) -> str | None:
    """The first-listed printed party one of whose heads names the brief's party, or None (T1; T2 (B)).

    `heads` is called only once (a)-(c) hold, so a flag that cannot be rescued
    costs no read of the store.
    """
    side = _pc_failing_side(asserted, resolved)
    if side is None:
        return None
    i, brief_side = side
    brief = _names.party_tokens(brief_side)
    if not brief or brief & _PC_EXCLUDED or not (brief - _PC_GENERIC):
        return None
    for text in heads():
        sides = _printed_sides(text)
        if sides is None:
            continue
        party = _first_printed_party(sides[i])
        for head in _printed_party_heads(party) if party else []:
            words = _pc_words(head)
            if words and brief <= set().union(*(_names.party_tokens(w) for w in words)):
                return party
    return None
