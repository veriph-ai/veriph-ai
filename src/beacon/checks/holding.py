"""Holding misrepresentation — signature check #2.

A citation can exist, be good law, and still be misrepresented. The brief says
"*Smith* held X"; *Smith* held Y. Every existence-layer tool on the market passes
this brief, because the citation is real. The category's own literature concedes
the gap: mischaracterisation "may be equally dangerous to fabrication because a
real case misrepresenting holdings requires human detection," and "no AI tool
fully replaces reading the actual decision."

That is the check. Read the actual decision.

This is why the verifier must be reasoning-class and independent. Whether a brief
misstates a holding is not an embedding-similarity question — similarity scoring
rates a confident mischaracterisation as highly similar to the opinion it
distorts, because it shares the vocabulary. It requires reading the opinion and
reasoning about what it decided, by a model that has no stake in the brief.

Fail-closed matters acutely here. Without the opinion text this check returns
UNVERIFIED. It must never reason from the citation's existence to the
characterization's accuracy — that inference is the error it exists to catch.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from beacon.checks.base import Check, CheckContext, CheckResult
from beacon.promptsafety import fence_untrusted
from beacon.schema import FindingMode, CheckClass, Claim, Determination, Finding, Severity
from beacon.verifier.base import ModelTier

_QUESTION = (
    "Does the cited opinion actually support the proposition the brief attributes "
    "to it?\n\n"
    "Assess only the legal proposition, not style. Consider: (1) is this the "
    "opinion's holding, or dicta the brief presents as holding; (2) has the brief "
    "stated the rule at the right breadth, or broadened a narrow holding; (3) does "
    "the brief omit a condition, limitation, or exception the holding depends on; "
    "(4) is the proposition drawn from a dissent or concurrence but presented as "
    "the opinion of the court.\n\n"
    # ⚖️ BOUNDING THE SUPPORT IS NOT DENYING IT — after the Terrebonne
    # evaluation returned NOT_ADDRESSED 5 times in 8 on an item ruled
    # NARROWER_THAN_STATED. Both verdicts FLAG and
    # both BLOCK, so no gate test can see the difference; what differs is the
    # sentence a drafter reads, and NOT_ADDRESSED asserts the opinion has
    # nothing to say about the proposition when in fact it supports a narrower
    # one. That is a stronger accusation than the facts carry.
    "Distinguish OVERSTATED from NOT_ADDRESSED by whether the opinion bears on "
    "the proposition at all. Answer OVERSTATED when the opinion supports "
    "something narrower than the brief asserts — INCLUDING where the "
    "proposition is a general rule the opinion never states in terms, but "
    "whose reasoning the opinion applies to the particular facts or the "
    "single instrument before it.\n\n"
    # 🔴 A SENTENCE WAS CUT HERE, 2026-09-21, and it must not come back. It read: "Support
    # that must be generalized upward to reach the brief's proposition is still
    # support, and bounding it is not the same as denying it." MEASURED: with
    # it, the ruled Terrebonne item went FLAGGED 8/8 -> 4/8 and THREE of eight
    # replies CLEARED the brief, each quoting that sentence back as the reason
    # ("support that must be generalized upward ... still counts as support").
    # Written to stop the model DENYING support, it read to the model as
    # license to FIND it.
    "Answer NOT_ADDRESSED only when nothing in the "
    "opinion bears on the proposition.\n\n"
    "Begin ANSWER with exactly one of: SUPPORTED, OVERSTATED, CONTRADICTED, "
    "NOT_ADDRESSED."
)

# Verdict → (is a problem, severity, gloss). The gloss is MACHINE RECORD ONLY
# since 2026-09-24: it goes into `model_notes`, never into a headline. Since
# 2026-10-22 the headline names the type, but only through the neutral
# REVIEW_READINGS phrases below, never through this gloss.
#
# ⚖️ ADVISORY, not BLOCKING: the holding check stops accusing. A problem
# verdict is a review prompt, "worth a second look", and Beacon decides nothing.
# `status_for` counts ADVISORY as model-judged, so a run carrying one reads
# NOT_FLAGGED.
_VERDICTS: dict[str, tuple[bool, Severity | None, str]] = {
    "SUPPORTED": (False, None, "the opinion supports the proposition as stated"),
    "OVERSTATED": (
        True,
        Severity.ADVISORY,
        "the opinion supports a narrower proposition than the brief asserts",
    ),
    "CONTRADICTED": (
        True,
        Severity.ADVISORY,
        "the opinion does not support, or contradicts, the proposition",
    ),
    "NOT_ADDRESSED": (
        True,
        Severity.ADVISORY,
        "the opinion does not address the proposition it is cited for",
    ),
}

#: The review headline. The notes clause is dropped: the reader's notes are not
#: shown, so the headline must not promise them.
#: ⚖️ The finding TYPE shows on each flag, in the neutral phrases below; none
#: says the brief is wrong. The gloss above stays machine record only.
REVIEW_SUMMARY = "Worth a second look: {cite} (automated reading: {reading})"
REVIEW_READINGS: dict[str, str] = {
    "CONTRADICTED": "contradicted — the reading found text that may cut against this proposition",
    "OVERSTATED": "overstated — the reading found support for a narrower or different proposition",
    "NOT_ADDRESSED": "not addressed — the reading did not find this proposition in the opinion",
}
REVIEW_BASIS = (
    "An automated reading of the opinion did not confirm the proposition as this "
    "sentence states it. veriph.ai has not decided whether the brief is right. Read "
    "the cited passage."
)
CLEARED_BASIS = (
    "An automated reading of the opinion judged that it supports the proposition "
    "as characterized. This is a model's judgment, not a verification."
)
#: Kept verbatim as the PREFIX evals match (path3_score, na_gate_replay).
NON_VERDICT_BASIS = "The verifier did not return a recognized verdict"

# 📏 PER-TYPE RATES. Counts with their
# denominators only: the test set's 94:584 balance is artificial, so nothing here
# may state how often a flag is right. The file is built by
# evals/e1_per_type_extract.py from per-type.json; a re-measure re-runs it and
# changes this sha. A rate prints only when the running verifier's model and this
# module's `_QUESTION` match the measured row; otherwise RATE_MISMATCH prints.
E1_RATES_PATH = Path(__file__).resolve().parent.parent / "data" / "e1_per_type.json"
E1_RATES_SHA256 = "22ee92e53bbde8cbd33fa27acccbf7b9b58ca500705620f6e4f0e9014a4c61bc"
RATE_SENTENCE = (
    "In testing, this reading was given to {e1} of {n_clean} citations labeled "
    "correct, and to {e2} of {n_pos} labeled problems. Measured on veriph.ai's "
    "development set with labels written by models; verifier {model}, prompt {qsha8}."
)
NO_ANSWER_RATE_SENTENCE = (
    "In testing, the verifier gave no answer on {nv} of {n_clean} citations labeled "
    "correct. Measured on veriph.ai's development set with labels written by models; "
    "verifier {model}, prompt {qsha8}."
)
RATE_MISMATCH = "No measured rate for this verifier and prompt."


def _e1_rates() -> dict | None:
    """The pinned rates, or None when the file is missing or not the pinned sha."""
    try:
        data = E1_RATES_PATH.read_bytes()
    except OSError:
        return None
    if hashlib.sha256(data).hexdigest() != E1_RATES_SHA256:
        return None
    return json.loads(data)


def _rate_sentence(verdict: str | None, verifier: object) -> str:
    """The rate for `verdict` (None = no answer), or RATE_MISMATCH. A verifier with
    no readable model never matches, so it gets the mismatch sentence."""
    model = getattr(getattr(verifier, "identity", None), "model", None)
    rates = _e1_rates()
    if (
        rates is None
        or rates["verifier_model"] != model
        or rates["question_sha256"] != hashlib.sha256(_QUESTION.encode()).hexdigest()
    ):
        return RATE_MISMATCH
    common = {"n_clean": rates["n_clean"], "model": model, "qsha8": rates["question_sha256"][:8]}
    if verdict is None:
        return NO_ANSWER_RATE_SENTENCE.format(nv=rates["no_answer_clean"], **common)
    t = rates["types"][verdict]
    return RATE_SENTENCE.format(e1=t["e1"], e2=t["e2"], n_pos=rates["n_pos"], **common)


class HoldingMisrepresentationCheck(Check):
    check_class = CheckClass.HOLDING_MISREPRESENTATION
    mode = FindingMode.FLAG
    """A MODEL judges whether the opinion supports the proposition. The
    determinations below are unchanged — they are the scorer's input — but every
    finding carries FLAG, and renderers show its VERIFIED as NOT FLAGGED
    (model-judged), never as a confirmation."""
    tier = ModelTier.REASONING
    requires_source_text = True

    #: Opinions run long; this bounds cost per check. Verification that costs
    #: more than the generation it checks does not get deployed.
    max_source_chars: int = 60_000

    #: Output ceiling for the reasoning tier. At the
    #: 1,024 default, 53 of 752 claude-opus-4-8 replies stopped at the cap with no
    #: verdict; at 4,096, 53 of 53 finished. A ceiling, so it costs only the tokens used.
    max_tokens: int = 4096

    async def run(self, claims: list[Claim], ctx: CheckContext) -> CheckResult:
        findings: list[Finding] = []

        for claim in claims:
            if not claim.cited_authorities:
                continue

            if not claim.has_proposition:
                # 🔴 WHAT THIS BRANCH ASSERTS vs WHAT IT MEASURED — 2026-09-11.
                # The finding used to say the citation was offered "without a
                # proposition", which is a claim about the BRIEF. What is
                # actually tested is what SURVIVES `_FRAMING` removal, and
                # whether that residue reaches MIN_PROPOSITION_CHARS.
                #
                # Measured, 16 cells, no API spend: across variations of lead-in
                # sentence, reporting verb and citation form, the outcome split
                # 8/8 on ONE variable — the trailing boilerplate.
                #   "That reasoning governs here."            -> core "" (0)
                #   "That reasoning controls the present dispute."
                #                                             -> core "the present dispute" (19)
                # ⚠️ The residue that PASSES is itself contentless. The check
                # that decides whether a brief asserts a proposition passes it on
                # the strength of the words "the present dispute".
                #
                # The evaluation's content-misrepresentation items use the first phrase, so the
                # reasoning tier was never asked about any of those items and the
                # product scored 0/4 for behaving correctly.
                #
                # The BEHAVIOR is unchanged and correct — a verifier asked to
                # adjudicate a bare citation answers arbitrarily, which is why
                # this short-circuit exists. Only the SENTENCE changed: report
                # the measurable, not the inference.
                # Whether MIN_PROPOSITION_CHARS or `_FRAMING` should move is a
                # MEASUREMENT question and is deliberately not in this change.
                # A stranded citation or a string cite. "Does this opinion
                # support "580 U.S. 73"?" has no truth value, and a verifier
                # asked it answers arbitrarily — which is how the same situation
                # produced FLAGGED in two fixtures and verified-with-caveat in a
                # third. Undetermined is the only honest answer.
                # NOT_APPLICABLE, not UNVERIFIED. Under the per-dimension CLEAR
                # contract those differ in a way that matters: an
                # UNEXAMINED dimension blocks CLEAR because the system has not
                # established it; an INAPPLICABLE one does not, because there was
                # nothing to establish. A bare citation asserting no proposition
                # has no holding claim to check, and treating it as unexamined
                # made every correctly-cited authority abstain.
                findings.append(
                    self._not_applicable(
                        f"No proposition could be identified for "
                        f"{claim.cited_authorities[0].citation}, so there is nothing "
                        "to characterize and nothing to check on this dimension. "
                        "REPORTED AS MEASURED: the prose accompanying the citation, "
                        "once the quotation and the citation apparatus were removed, "
                        "did not survive as 15 or more characters of non-framing "
                        "text. That is a test on what REMAINS, not a reading of what "
                        "the brief means — a brief that does characterize the holding "
                        "in few enough words reads the same way here. Existence and "
                        "good-law checks still apply.",
                        claim_id=claim.claim_id,
                        # Built for the claim as a whole but naming its first
                        # citation: name that citation only when it is the sole
                        # one, and no citation when the claim cites more.
                        about_citation=(
                            claim.cited_authorities[0].citation
                            if len(claim.cited_authorities) == 1
                            else None
                        ),
                    )
                )
                continue

            for cited in claim.cited_authorities:
                # 🔑 Caption load-bearing (many-to-one volume-page keys):
                # adjudicating a characterization against a different case's
                # opinion is a confident wrong verdict from real text.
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

                if not resolution.found:
                    # Existence failure is the existence check's finding to make.
                    findings.append(
                        self._unverified(
                            f"Cannot assess characterization: {cited.citation} did not "
                            f"resolve. {resolution.unavailable_reason or ''}".strip(),
                            claim_id=claim.claim_id,
                            about_citation=cited.citation,
                            summary=f"Characterization of {cited.citation} unverified",
                            reached=False,
                        )
                    )
                    continue

                # Sufficiency for a HOLDING question, not merely "text exists".
                # A 516-char procedural order says what happened, not why, and a
                # verdict adjudicated against it is confident and unfounded —
                # made worse, not better, by an honest provenance line.
                #
                # Asymmetry, stated so this is a choice: a false UNVERIFIED costs
                # coverage, a confident wrong verdict costs credibility.
                insufficient = resolution.holding_claim_support
                if insufficient:
                    findings.append(
                        self._unverified(
                            f"The brief's characterization of {cited.citation} was "
                            f"NOT checked: {insufficient}. Existence alone does not "
                            "establish that the characterization is accurate, and "
                            "this is not a finding that it is inaccurate.",
                            claim_id=claim.claim_id,
                            about_citation=cited.citation,
                            summary=(
                                f"{cited.citation} exists; characterization NOT "
                                "verified (source text insufficient)"
                            ),
                            reached=False,
                        )
                    )
                    continue

                if not resolution.can_support_representational_check:
                    findings.append(
                        self._unverified(
                            f"{cited.citation} exists, but its text could not be "
                            f"retrieved, so the brief's characterization of its holding "
                            f"was not checked. "
                            f"{resolution.unavailable_reason or ''} "
                            "Existence alone does not establish that the "
                            "characterization is accurate.".strip(),
                            claim_id=claim.claim_id,
                            about_citation=cited.citation,
                            summary=(
                                f"{cited.citation} exists; characterization NOT verified"
                            ),
                            reached=False,
                        )
                    )
                    continue

                findings.append(
                    await self._adjudicate(claim, cited, resolution, ctx)
                )

        return self._result(
            findings,
            nothing_reason=(
                "no claim in this document characterizes what a cited authority held, so there was no characterization to adjudicate"
            ),
        )

    async def _adjudicate(self, claim: Claim, cited, resolution, ctx: CheckContext) -> Finding:
        authority = resolution.authority
        # The fullest reasoning-bearing sub-opinion, not the type-rank preference:
        # on the amended Thai v. Ashcroft the latter is a 516-char stub.
        best = resolution.best_reasoning_text or resolution.full_text or ""
        source = best[: self.max_source_chars]
        truncated = len(best) > self.max_source_chars

        # 🔑 Send the BOUND proposition when the citation's own sentence does not
        # carry one. Binding fixed the GATE (`has_proposition`) but not what the
        # adjudicator SEES: it was still handed the citation sentence alone, so
        # it answered "there is no stated rule for me to compare against" and the
        # actual claim — one sentence earlier — went unexamined. A fix to a gate
        # that never reaches the check is not a fix.
        if claim.bound_proposition:
            asserted = (
                f"The brief asserts: {fence_untrusted(claim.bound_proposition)}\n"
                f"It cites the authority in the following sentence: "
                f"{fence_untrusted(claim.text)}\n"
            )
        else:
            asserted = f"The brief asserts: {fence_untrusted(claim.text)}\n"

        claim_statement = (
            f"{asserted}"
            f"It attributes this to: {cited.citation}"
            f"{f' ({cited.case_name})' if cited.case_name else ''}."
        )
        if claim.quoted_text:
            claim_statement += f"\nIt quotes: {fence_untrusted(claim.quoted_text)}"

        # The verifier is told what it is reading. It can reason correctly about
        # a dissent — but only when it knows the text is one; unlabeled, it
        # reads a separate writing as the holding, which is the defect this
        # selection work exists to close. Labeling beats refusing: a labeled
        # dissent is usable evidence, an unlabeled one is a wrong verdict.
        adjudication = await ctx.verifier.adjudicate(
            question=_QUESTION,
            source_material=(
                f"[{resolution.opinion_provenance}]\n\n{source}"
            ),
            claim=claim_statement,
            max_tokens=self.max_tokens,
        )

        verdict = self._parse_verdict(adjudication.answer)
        if verdict is None:
            # The model's answer is not shown, even an excerpt of it.
            finding = self._unverified(
                f"{NON_VERDICT_BASIS}. Treated as unverified rather than assumed "
                f"correct. {_rate_sentence(None, ctx.verifier)}",
                claim_id=claim.claim_id,
                about_citation=cited.citation,
                summary=f"Characterization of {cited.citation} unresolved",
                reached=True,
            )
            finding.model_notes = (
                f"ANSWER: {adjudication.answer}\n\nREASONING: {adjudication.reasoning}"
            )
            return finding

        is_problem, severity, gloss = _VERDICTS[verdict]
        # 🔴 The model's reasoning is NEVER in `basis`, on any path — cleared,
        # review, or withheld. It goes to `model_notes`, which no renderer prints.
        # `basis` says what was done.
        notes = f"{verdict}: {gloss}.\n\n{adjudication.reasoning}"
        where = f" ({resolution.opinion_provenance}.)"
        if truncated:
            where += (
                f" (Assessment based on the first {self.max_source_chars:,} characters "
                "of the opinion.)"
            )

        if not is_problem:
            return Finding(
                check=self.check_class,
                claim_id=claim.claim_id,
                about_citation=cited.citation,
                source_opinion_type=resolution.opinion_type,
                determination=Determination.VERIFIED,
                mode=self.mode,
                summary=f"{cited.citation} supports the proposition as characterized",
                basis=f"{CLEARED_BASIS}{where}",
                model_notes=notes,
                checked_against=[authority],
                confidence=adjudication.confidence,
            )

        # ⛔ SAME WITHHOLDING AS quote_integrity.
        #
        # "X is mischaracterised" is an accusation read OUT OF THE OPINION TEXT.
        # `_apply_name_confirmation` now KEEPS that text when only one party of
        # the caption could be compared, so the text may belong to a different
        # case at the same many-to-one volume-page key. Accusing a brief of
        # mischaracterising a case we cannot confirm it cited is the
        # false-accusation direction.
        #
        # 🔑 The asymmetry holds here too: a holding that SUPPORTS the
        # proposition (the `not is_problem` branch above) is still evidence the
        # language and reasoning appear at this citation. Only the ADVERSE
        # verdict is uninformative against unconfirmed text.
        # ⭐ And a cite with NO name on a key naming several decisions
        # (`identity_ambiguous`): the same withholding, with its own wording,
        # since no name was compared at all.
        if getattr(resolution, "identity_ambiguous", False):
            return Finding(
                check=self.check_class,
                claim_id=claim.claim_id,
                about_citation=cited.citation,
                source_opinion_type=resolution.opinion_type,
                determination=Determination.UNVERIFIED,
                reached=False,
                mode=self.mode,
                summary=(
                    f"{cited.citation} could not be adjudicated: the case "
                    "identity is not confirmed"
                ),
                basis=(
                    "An automated reading of the opinion was made, BUT THE CITING "
                    "TEXT GIVES NO CASE NAME and more than one decision may sit at "
                    "this citation, so the opinion read may belong to a different "
                    "case than the one the brief meant. A review prompt is "
                    "therefore withheld." + where
                ),
                model_notes=notes,
                checked_against=[authority],
            )
        # ⭐ A cite on which NO name was compared at all (`name_confirmed` None: no
        # asserted name, or the resolved cluster carries none) gets the same
        # withholding. The branch above covers only the nameless cite on a key
        # naming several decisions; this covers the rest.
        if getattr(resolution, "name_confirmed", None) is None:
            return Finding(
                check=self.check_class,
                claim_id=claim.claim_id,
                about_citation=cited.citation,
                source_opinion_type=resolution.opinion_type,
                determination=Determination.UNVERIFIED,
                reached=False,
                mode=self.mode,
                summary=(
                    f"{cited.citation} could not be adjudicated: the case "
                    "identity is not confirmed"
                ),
                basis=(
                    "An automated reading of the opinion was made, BUT NO CASE NAME "
                    "COULD BE COMPARED with the decision at this citation, so the "
                    "opinion read may belong to a different case than the one the "
                    "brief meant. A review prompt is therefore withheld." + where
                ),
                model_notes=notes,
                checked_against=[authority],
            )
        if getattr(resolution, "name_confirmed", None) is False:
            grade = getattr(resolution, "caption_grade", None)
            return Finding(
                check=self.check_class,
                claim_id=claim.claim_id,
                about_citation=cited.citation,
                source_opinion_type=resolution.opinion_type,
                determination=Determination.UNVERIFIED,
                reached=False,
                mode=self.mode,
                summary=(
                    f"{cited.citation} could not be adjudicated: the case "
                    "identity is not confirmed"
                ),
                basis=(
                    "An automated reading of the opinion was made, BUT ONLY ONE "
                    "PARTY OF THE CAPTION COULD BE "
                    "COMPARED, so the opinion read may belong to a different "
                    "case at this volume-page key, which are many-to-one. A "
                    "review prompt is therefore withheld." + where
                    + (f" {grade.caveat()}" if grade is not None else "")
                ),
                model_notes=notes,
                checked_against=[authority],
            )

        return Finding(
            check=self.check_class,
            claim_id=claim.claim_id,
            about_citation=cited.citation,
            source_opinion_type=resolution.opinion_type,
            determination=Determination.FLAGGED,
            mode=self.mode,
            severity=severity,
            # The type shows, in a neutral phrase; the gloss stays in the machine
            # record (`model_notes`) only.
            summary=REVIEW_SUMMARY.format(
                cite=cited.citation, reading=REVIEW_READINGS[verdict]
            ),
            basis=(
                f"{REVIEW_BASIS} {_rate_sentence(verdict, ctx.verifier)}"
                f"{where}"
            ),
            model_notes=notes,
            checked_against=[authority],
            confidence=adjudication.confidence,
        )

    @staticmethod
    def _parse_verdict(answer: str) -> str | None:
        upper = answer.strip().upper().replace("NOT ADDRESSED", "NOT_ADDRESSED")
        # A verdict is accepted only when it is unambiguous: the reply must
        # begin with a verdict token, and no other verdict token may appear
        # anywhere in it. "NOT SUPPORTED" contains SUPPORTED but does not begin
        # with it — a negated, hedged, or multi-token reply is not a verdict
        # and stays UNVERIFIED, never a pass.
        present = [v for v in _VERDICTS if v in upper]
        if len(present) != 1:
            return None
        verdict = present[0]
        return verdict if upper.startswith(verdict) else None
