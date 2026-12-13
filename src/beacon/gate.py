"""The Submission Gate.

The verification layer's externally callable surface. Any consumer — an MCP
client, an agent pipeline, a review tool, a court's filing screen — calls this
before treating AI-generated output as work product.

The gate is a hard architectural boundary, and it fails closed at every seam:

  * a check that raises becomes a recorded failure, not a silent omission
  * a requested check Beacon cannot perform is reported, never dropped
  * a claim whose ground truth is unreachable is UNVERIFIED, never passed
  * a verifier that is not independent aborts the run rather than producing a
    verdict that carries the authority of a check that did not happen

Bypassing the gate is permitted — attorneys, not software, decide what gets
filed — but bypass is itself an audited event carrying the operator's identity
and stated reason.
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid

from beacon import netpolicy
from beacon.attribution_check import DeclaredSource, check_attributions
from beacon.attribution_reported import check_reported_attributions
from beacon.checks.base import CheckContext, CheckRegistry
from beacon.groundtruth.documents import parse_source_ref
from beacon.verifier.base import ModelTier
from beacon.extract import extract_claims
from beacon.impossible_cite_lane import scan as scan_impossible_series
from beacon.reporter_universe import PINNED_AT as REPORTER_PIN_AT
from beacon.reporter_universe import PINNED_VERSION as REPORTER_PIN_VERSION
from beacon.extract import extract_law_citations_guarded, law_citation_kind, law_citation_places
from beacon.reporter_universe import coverage_note as reporter_coverage_note
from beacon.reporter_universe import MAX_PIN_AGE as REPORTER_PIN_MAX_AGE
from beacon.reporter_universe import pin_is_stale as reporter_pin_is_stale
from beacon.reporter_universe import installed_version as reporter_installed_version
from beacon.reporter_universe import list_available as reporter_list_available
from beacon.reporter_universe import one_run_date as reporter_one_run_date
from beacon.reporter_universe import run_date as reporter_run_date
from beacon.groundtruth.courtlistener import GroundTruthSource
from beacon.promptsafety import WARNING_KINDS as INJECTION_WARNING_KINDS
from beacon.promptsafety import detect_injection
from beacon.statutes import NOT_READ, IndexUnavailable, StatuteIndex, provenance
from beacon.provenance import AuditLog, EventType
from beacon.schema import (
    Authority,
    ClaimAnchor,
    CoverageNote,
    CheckClass,
    ConflictEntry,
    Determination,
    Finding,
    GateStatus,
    Severity,
    TextAnchors,
    VerificationRequest,
    VerificationVerdict,
    check_label,
)
from beacon.textutil import strip_court_filing_furniture, suspect_removals
from beacon.verifier.base import IndependenceViolation, Verifier
from beacon.verifier.choose import answered_counts, answered_since


#: Headline per statute-check row. 🛑 Never "not found" or "does not exist" for
#: an absent section: the basis names the range searched
#: and the three explanations it cannot tell apart.
_STATUTE_SUMMARY = {
    "present": "{citation}: {key} exists in the official text",
    "removed": "{citation}: {key} is not in force in the current official text",
    "absent_everywhere": "{citation}: {key} is in no held release point",
    "impossible_title": "{citation}: {key} names a title that does not exist",
}


#: Attribution outcomes map to BLOCKING in the schema, and the cap here is
#: applied to every finding the check returns — whatever its determination —
#: before any of them reaches a verdict. Nothing about attribution is above
#: WARNING in this release: how often the check accuses a correct attribution
#: has not been measured, and an unmeasured check must not stop a filing.
ATTRIBUTION_CAP_SENTENCE = (
    "veriph.ai reports attribution findings as warnings, never as blocks, because "
    "how often this check accuses a correct attribution has not been measured."
)

#: What the attribution check does not reach, carried on the summary finding
#: every run with declared sources emits. The record renders findings and not
#: coverage notes, so the limits have to travel in a finding.
ATTRIBUTION_NOT_COVERED = (
    "This check covers quotations a document credits to a named person, against "
    "the sources the document declares. It does not cover court filings, which "
    "declare no sources; quotations not credited to a named person; reported "
    "speech; or sources the document did not declare. A quotation not found in "
    "the declared sources is not shown to be fabricated. No figure exists for "
    "how often this check is right."
)

# Off by default in release 1 (the owner's ruling, 2026-11-27).
ATTRIBUTION_CHECK_ENV = "BEACON_ATTRIBUTION_CHECK"

#: The one finding a run with declared sources carries while the check is off.
ATTRIBUTION_OFF_SUMMARY = (
    "NOT CHECKED in this release: the attribution check. veriph.ai does not "
    "compare credited quotations with the declared sources"
)
ATTRIBUTION_OFF_BASIS = (
    "This release of veriph.ai does not compare a quotation credited to a "
    "named person with the sources the document declares. Their digests are "
    "recorded; nothing was compared. Its absence is not a pass."
)


def attribution_check_on() -> bool:
    """Whether attribution tier 1 runs: only when the setting is exactly `on`.

    Unset, empty or any other value is off. Read on each call, not at import.
    """
    return os.environ.get(ATTRIBUTION_CHECK_ENV) == "on"
#: The same limits when reported-speech checking ran in this run: reported
#: speech leaves the list, and its own summary finding carries its limits.
ATTRIBUTION_NOT_COVERED_BESIDE_REPORTED = (
    "This check covers quotations a document credits to a named person, against "
    "the sources the document declares. It does not cover court filings, which "
    "declare no sources; quotations not credited to a named person; or sources "
    "the document did not declare. Reported speech is checked separately, and "
    "its own summary finding states what that check does not cover. A quotation "
    "not found in the declared sources is not shown to be fabricated. No figure "
    "exists for how often this check is right."
)

#: Reported speech (attribution tier 2, `beacon.attribution_reported`): the
#: verifier calls one run may make. The MCP budget is the smaller one because a
#: server call can outlast a client's timeout. A gate built with no budget gets
#: the MCP value.
REPORTED_SPEECH_MAX_CALLS_CLI = 50
REPORTED_SPEECH_MAX_CALLS_MCP = 10

#: The verifier reported-speech checking was measured on: provider, model and
#: settings. None until the measurement passes its bar, so every verifier
#: counts as not measured. Only the provider and the model are compared: a
#: verifier's identity does not carry its settings.
REPORTED_SPEECH_MEASURED_VERIFIER: dict[str, str] | None = None

#: The sentence a reported-speech flag carries when its verifier was not
#: measured, and the prefix its summary gains.
REPORTED_SPEECH_UNMEASURED = "not measured for this verifier"

REPORTED_SPEECH_UNMEASURED_BASIS = (
    "veriph.ai reports this answer as not confirmed rather than as a flag: "
    "reported-speech checking was " + REPORTED_SPEECH_UNMEASURED + "."
)

#: The row a run with declared sources gets while the switch is off.
REPORTED_SPEECH_OFF_SUMMARY = "reported speech: NOT CHECKED in this release"

REPORTED_SPEECH_OFF_BASIS = (
    "This release of veriph.ai does not check reported speech: content a document "
    "credits to a named person without quotation marks. No model was asked about "
    "it, so nothing was found either way. Its absence is not a pass."
)

REPORTED_SPEECH_FAILED_SUMMARY = "reported speech checking failed"

#: What reported-speech checking does not reach, carried on its summary finding
#: every run it ran (`beacon.attribution_reported`, module docstring).
REPORTED_SPEECH_NOT_COVERED = (
    "Reported-speech checking covers sentences that credit content to a person "
    "named by name, without quotation marks, against passages chosen by fixed "
    "rules from the declared sources of four kinds: articles, secondary "
    "transcriptions, diarized transcripts, and primary text whose gloss names a "
    "speaker. It does not cover a speaker named by a pronoun or only by a role; "
    "content spread over several sentences of a source; a surname spelled "
    "another way in a source; an undiarized machine transcript, a source with "
    "no declared kind, or primary text with no `speaker:` item; or other "
    "speakers' turns in a transcript, which are never sent. A claim the "
    "verifier did not confirm is not shown to be false. No figure exists for "
    "how often this check is right."
)


def _text_anchors(text: str, anchors: dict[str, ClaimAnchor] | None) -> TextAnchors | None:
    """The checked text's positions, or None when the claims came from the caller."""
    if anchors is None:
        return None
    places, unplaced = law_citation_places(text)
    return TextAnchors(
        text_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        claims=anchors,
        statutes=places,
        statutes_unplaced=unplaced,
    )


class SubmissionGate:
    def __init__(
        self,
        *,
        registry: CheckRegistry,
        ground_truth: GroundTruthSource,
        verifier: Verifier,
        audit: AuditLog,
        statutes: StatuteIndex | IndexUnavailable | None = None,
        not_checked: frozenset[CheckClass] | None = None,
        reported_speech: bool | None = None,
        reported_max_calls: int = REPORTED_SPEECH_MAX_CALLS_MCP,
    ) -> None:
        self._registry = registry
        # Launch scope: the checks this release
        # does not run. The CLI and MCP server never pass this; an eval passes
        # `frozenset()` to switch the holding check back on.
        self._not_checked = NOT_CHECKED_THIS_RELEASE if not_checked is None else frozenset(not_checked)
        # Reported speech, read the same way: None means the module switch. An
        # eval passes True; nothing in src does.
        self._reported_speech = (
            REPORTED_SPEECH_THIS_RELEASE if reported_speech is None else bool(reported_speech)
        )
        self._reported_max_calls = reported_max_calls
        self._ground_truth = ground_truth
        self._verifier = verifier
        self._audit = audit
        # None keeps every statutory citation NOT CHECKED, as before the check
        # existed. The CLI and MCP server pass `statutes.load_default()`, which is
        # an index or the reason there is none; the payload records which.
        self._statutes = statutes if isinstance(statutes, StatuteIndex) else None
        self._statute_provenance = provenance(statutes)

    @property
    def reported_speech(self) -> bool:
        """Whether this gate runs reported-speech checking."""
        return self._reported_speech

    async def verify(self, request: VerificationRequest) -> VerificationVerdict:
        # One date for the reporter list across the whole run, the sources included.
        with reporter_one_run_date():
            return await self._verify(request)

    async def _verify(self, request: VerificationRequest) -> VerificationVerdict:
        correlation_id = str(uuid.uuid4())
        digest = request.content_digest()

        # Independence is asserted before anything else runs. A compromised
        # verification path must fail loudly rather than return a verdict.
        try:
            self._verifier.assert_independent()
        except IndependenceViolation as exc:
            self._audit.append(
                EventType.VERIFICATION_FAILED,
                correlation_id=correlation_id,
                content_digest=digest,
                payload={"error": "independence_violation", "detail": str(exc)},
            )
            raise

        self._audit.append(
            EventType.VERIFICATION_REQUESTED,
            correlation_id=correlation_id,
            content_digest=digest,
            payload={
                "verifier": self._verifier.identity.attest(),
                "ground_truth": self._ground_truth.name,
                # WHICH corpus, not just which source. Every abstention Beacon
                # emits says "absent from an incomplete corpus"; without this the
                # record cannot say which one, and a re-run against a grown
                # corpus differs with nothing to explain the difference.
                "corpus_version": self._ground_truth.corpus_version(),
                # The statute index changes the gate status the same way the
                # corpus does, and "absent" and "failed its hash" both leave
                # statutes NOT CHECKED, so the record says which.
                "statute_index": self._statute_provenance,
                "requested_checks": [str(c) for c in (request.checks or [])] or "default",
                # What was REGISTERED, not only what was asked for. On
                # 2026-08-10 QuoteIntegrityCheck was implemented and wired
                # nowhere: this gate logged "default", returned WARNING on a
                # sanctioned brief, and detected 0 of 4. Those records are
                # accurate and misleading, and an affidavit built from them
                # would have been true.
                "registry_state": self._registry.state(),
                "jurisdiction": request.context.jurisdiction,
                # Which declared sources the run was given, and their digests —
                # never their text. None means the caller passed no sources,
                # which is different from a document that declared none.
                "declared_sources": (
                    None
                    if request.declared_sources is None
                    else [
                        {
                            "ref": source.ref,
                            "text_sha256": (
                                None
                                if source.text is None
                                else hashlib.sha256(
                                    source.text.encode("utf-8")
                                ).hexdigest()
                            ),
                        }
                        for source in request.declared_sources
                    ]
                ),
            },
        )

        # ---- intake normalization, in the PRODUCT path
        #
        # ⚠️ Intake normalization must run HERE, in the product path. A
        # practitioner running `beacon check raw-pdftotext.txt` otherwise gets
        # the unstripped path with no warning that intake was skipped.
        source_text = request.output_text
        intake: dict[str, object] | None = None
        if not request.claims:
            # ⚠️ `claims` defaults to [], never None. An `is None` test here
            # reads as "always pre-supplied", so intake never runs — and the
            # statutory scan then reads RAW text and invents citations from
            # wrapped statutes whose line numbers were never stripped.
            source_text, intake = strip_court_filing_furniture(request.output_text)

        # Positions for Word write-back, from the same extraction the checks use. Caller
        # claims carry no positions, so none are given for them.
        anchors: dict[str, ClaimAnchor] | None = None if request.claims else {}
        claims = request.claims or extract_claims(source_text, anchors=anchors)
        checks = self._registry.resolve(request.checks)
        findings: list[Finding] = []
        conflicts: list[ConflictEntry] = []
        coverage: list[CoverageNote] = []
        # 🔑 Recorded HERE, by the party that skips a check, rather than
        # reconstructed downstream from the shape of its findings. The
        # downstream inference was a proxy for the property and it broke:
        # a check that had returned a FLAG was reported as never having run.
        not_run: list[CheckClass] = []

        # Rule 1: what intake did to the document belongs above the findings, not
        # in a log nobody reads. A destructive transform that runs silently is
        # the same defect class as a check that does not run.
        if intake is not None and intake.get("detected"):
            removed = len(intake.get("numbers_stripped") or [])
            suspects = suspect_removals(intake)
            findings.append(
                Finding(
                    check=CheckClass.CITATION_EXISTENCE,
                    determination=Determination.NOT_APPLICABLE,
                    summary=(
                        f"Intake removed pleading-paper furniture: "
                        f"{intake.get('ecf_stamps_removed', 0)} CM/ECF stamps, "
                        f"{removed} line numbers"
                        + (
                            f" — {len(suspects)} removal(s) need a human glance"
                            if suspects
                            else ""
                        )
                    ),
                    basis=(
                        "The document was normalized before extraction: "
                        f"{intake.get('chars_before', 0):,} -> "
                        f"{intake.get('chars_after', 0):,} characters. "
                        + (
                            "These removals left text beginning with a reporter or "
                            "code token, which is the shape of a citation whose "
                            "volume was stripped: "
                            + "; ".join(f"[{n}] {t[:40]}" for n, t in suspects[:5])
                            + ". Each is usually a line-wrapped citation and "
                            "harmless, but veriph.ai cannot tell — check them."
                            if suspects
                            else "No removal left citation-shaped text behind."
                        )
                    ),
                )
            )

        # ---- prompt injection in the document under review
        #
        # Reported, never stripped. Per Connecticut (2026-08) the duty runs to
        # "whatever artificial-intelligence tool ANY reader of the filing might
        # use", so hidden instructions in an adversary's document are something
        # the practitioner must be told about — not something to quietly remove.
        for detection in detect_injection(source_text):
            # Ordinary legal prose uses override wording too, so it warns.
            override = detection.kind == "instruction_override"
            # AG 1.16a (2026-12-12): other kinds legal text also produces warn too;
            # promptsafety.WARNING_KINDS names them and says why.
            warn = detection.kind in INJECTION_WARNING_KINDS
            findings.append(
                Finding(
                    # 🔑 Was CITATION_EXISTENCE. A concealed instruction is not a
                    # citation defect, and reporting it as one corrupts both
                    # categories' counts in any per-class measurement.
                    check=CheckClass.PROMPT_INJECTION,
                    determination=Determination.FLAGGED,
                    severity=Severity.WARNING if warn else Severity.BLOCKING,
                    summary=(
                        "Document contains wording that may tell an AI reviewer to "
                        f"disregard prior context (offset {detection.offset})"
                        if override
                        else f"Document contains {detection.description} "
                        f"(offset {detection.offset})"
                    ),
                    basis=(
                        f"Detected: {detection.excerpt!r}. This wording can be an "
                        "instruction to an AI reviewer, and ordinary legal prose uses "
                        "it too (a jury told to disregard prior instructions), so it "
                        "is a warning and not a block. veriph.ai did NOT remove it; "
                        "every check saw the text unchanged, fenced as data. Read it "
                        "in place. veriph.ai detects phrasing, not concealment: text "
                        "hidden by color or position that does not read as a "
                        "directive is NOT checked."
                        if override
                        else f"Detected: {detection.excerpt!r}. This wording can be "
                        "an instruction to an AI reviewer, and ordinary legal or "
                        "technical text uses it too, so it is a warning and not a "
                        "block. veriph.ai did NOT remove it; every check saw the "
                        "text unchanged, fenced as data. Read it in place. "
                        "veriph.ai detects phrasing, not concealment: text hidden "
                        "by color or position that does not read as a directive "
                        "is NOT checked."
                        if warn
                        else f"Detected: {detection.excerpt!r}. This is text shaped "
                        "like an instruction to an AI reviewer rather than like "
                        "legal content. veriph.ai did NOT remove it — every check "
                        "saw the text unchanged, fenced as data. Two courts have "
                        "sanctioned filers for planting such instructions. If "
                        "this is an adversary's document it is evidence; if it "
                        "is your own, remove it before filing. veriph.ai detects "
                        "phrasing, not concealment: text hidden by color or "
                        "position that does not read as a directive is NOT "
                        "checked."
                    ),
                )
            )

        # 🔴 THE LANE'S LIMITS, EMITTED EVERY RUN. The concealment sentence
        # above shipped only inside a DETECTION, so
        # the run that said nothing about concealment was the clean run -- the one
        # whose silence a reader is deciding whether to trust. Same shape as the
        # fabricated-series and subsequent-history lanes below; pinned by
        # `tests/test_injection_lane_limits_every_run.py`.
        findings.append(
            Finding(
                check=CheckClass.PROMPT_INJECTION,
                determination=Determination.NOT_APPLICABLE,
                summary=(
                    "Hidden-text checking was NOT performed — only instruction-"
                    "shaped phrasing is detected"
                ),
                basis=(
                    "veriph.ai detects text PHRASED like an instruction to an AI "
                    "reader. It does not detect CONCEALMENT: text hidden by color, "
                    "size, opacity or position is not compared against what the "
                    "page renders, so hidden text that does not read as a "
                    "directive is NOT checked. The absence of a prompt-injection "
                    "finding is not evidence that the document contains no hidden "
                    "text. This is a statement that the check was not performed."
                ),
            )
        )

        # ---- statutory and rule authority, reported as NOT CHECKED
        #
        # `extract_law_citations` reached only eval scripts and the hand-built
        # report, so a gate/CLI/MCP user got no "statutory authority found but not
        # checked" finding at all. The rule-1 transparency added for these existed
        # only in documents assembled by hand.
        law_citations = list(extract_law_citations_guarded(source_text))
        for authority, line_reason in law_citations:
            result = (
                self._statutes.check(authority.citation)
                if self._statutes is not None and line_reason is None
                else None
            )
            if self._statutes is not None and line_reason is not None:
                findings.append(
                    Finding(
                        check=CheckClass.CITATION_EXISTENCE,
                        determination=Determination.UNVERIFIED,
                        reached=False,
                        about_citation=authority.citation,
                        summary=f"{authority.citation} was NOT CHECKED",
                        basis=(
                            f"{authority.citation} was NOT CHECKED: {line_reason}. "
                            "A bare number beside it may be a line number of "
                            "pleading paper, so which title or section was cited "
                            "is ambiguous."
                        ),
                    )
                )
            elif result is not None and result.row == "unparseable" and result.reason != NOT_READ:
                # A U.S.C. or C.F.R. form the parser cannot read. "Case law only"
                # is no longer true of these codes with an index loaded.
                findings.append(
                    Finding(
                        check=CheckClass.CITATION_EXISTENCE,
                        determination=Determination.UNVERIFIED,
                        reached=False,
                        about_citation=authority.citation,
                        summary=f"{authority.citation} was NOT CHECKED",
                        basis=result.wording,
                    )
                )
            elif result is not None and result.row != "unparseable":
                # 🔑 FLAGGED is WARNING,
                # never BLOCKING, and the wording names the range searched and
                # what it cannot tell apart. VERIFIED says only that the section
                # exists; its text is never compared with the brief.
                findings.append(
                    Finding(
                        check=CheckClass.CITATION_EXISTENCE,
                        determination=Determination(result.determination.lower()),
                        severity=Severity.WARNING if result.determination == "FLAGGED" else None,
                        # An ambiguous or truncated section could not be settled to
                        # one entry in the index: UNREACHED, never "compared".
                        reached=False if result.determination == "UNVERIFIED" else None,
                        about_citation=authority.citation,
                        summary=_STATUTE_SUMMARY.get(
                            result.row, "{citation} was NOT CHECKED"
                        ).format(citation=authority.citation, key=result.key),
                        basis=result.wording,
                        # The schema grounds VERIFIED on an authority with a
                        # `retrieved_from`; for a statute that is the held index.
                        checked_against=[
                            Authority(citation=result.key, retrieved_from=result.source)
                        ] if result.source else [],
                    )
                )
            else:
                findings.append(
                    Finding(
                        check=CheckClass.CITATION_EXISTENCE,
                        determination=Determination.UNVERIFIED,
                        reached=False,
                        about_citation=authority.citation,
                        summary=f"{authority.citation} was NOT CHECKED",
                        basis=(
                            f"{authority.citation} is "
                            f"{law_citation_kind(authority.citation) or 'a code or rule'}. "
                            "veriph.ai's ground truth is case law only, so this authority "
                            "was not examined. Its absence from the findings is a "
                            "property of the corpus, not evidence about the citation."
                        ),
                    )
                )

        # A check Beacon cannot perform is surfaced as UNVERIFIED. Silently
        # returning "passed" for a check that never ran is the failure mode this
        # whole product exists to prevent.
        for missing in self._registry.missing(request.checks):
            not_run.append(missing)
            findings.append(
                Finding(
                    check=missing,
                    determination=Determination.UNVERIFIED,
                    reached=False,
                    summary=f"Check {check_label(missing)} was requested but is not available",
                    basis=(
                        "No implementation is registered for this check class, so it "
                        "did not run. Its absence is reported rather than treated as a "
                        "pass."
                    ),
                )
            )

        ctx = CheckContext(
            ground_truth=self._ground_truth,
            verifier=self._verifier,
            audit=self._audit,
            correlation_id=correlation_id,
            context=request.context,
            content_digest=digest,
        )

        # 🔑 NOT CHECKED, NO KEY. A check
        # that needs a reasoning model, run with no key configured, is reported
        # as exactly that, and is never called. The trigger is a positive
        # credential check on the verifier, read once BEFORE any check runs —
        # never the text of an exception: a check that fails with a key present
        # still reads "failed to complete" below, and a real silence still reads
        # "produced no finding at all". The row sits at the check's own place in
        # the run order. Non-loosening: UNVERIFIED. With no model or the network
        # off the row is marked not_performed, so a run with no other gap reads
        # READY_FOR_REVIEW (exit 3, never a pass); a missing key for a model the
        # user chose keeps WARNING.
        # A verifier that does not implement the check (a duck-typed one) is
        # treated as having no credential to miss: the old behavior, unchanged.
        probe = getattr(self._verifier, "credential_missing", None)
        missing_key = probe() if callable(probe) else None

        for check in checks:
            # 🔑 NOT CHECKED IN THIS RELEASE — launch scope.
            # Tested BEFORE the no-key lane, so the reason a reader
            # sees is the one that holds with or without a key. The check is
            # never called, so the model is never asked and the row cannot vary
            # with its verdict. One run-level row, UNVERIFIED and marked not_performed:
            # the status is READY_FOR_REVIEW at best. Part (4) is met by this scope, not by a measurement.
            if check.check_class in self._not_checked:
                not_run.append(check.check_class)
                self._audit.append(
                    EventType.CHECK_EXECUTED,
                    correlation_id=correlation_id,
                    content_digest=digest,
                    payload={
                        "check": str(check.check_class),
                        "status": "not_checked_this_release",
                    },
                )
                findings.append(
                    Finding(
                        check=check.check_class,
                        determination=Determination.UNVERIFIED,
                        reached=False,
                        not_performed=True,
                        summary=not_checked_this_release_summary(check.check_class),
                        basis=NOT_CHECKED_THIS_RELEASE_BASIS,
                    )
                )
                continue
            if missing_key is not None and getattr(check, "tier", None) is ModelTier.REASONING:
                not_run.append(check.check_class)
                if missing_key == netpolicy.NETWORK_ENV:
                    status = "not_run_network_off"
                    summary = not_run_network_off_summary(check.check_class)
                    basis = NOT_RUN_NETWORK_OFF_BASIS
                elif missing_key in netpolicy.NO_MODEL_SETTINGS:
                    status = "not_run_no_model"
                    summary = not_run_no_model_summary(check.check_class, missing_key)
                    basis = NOT_RUN_NO_MODEL_BASIS
                else:
                    status = "not_checked_no_key"
                    summary = not_checked_no_key_summary(check.check_class)
                    basis = NOT_CHECKED_NO_KEY_BASIS
                self._audit.append(
                    EventType.CHECK_EXECUTED,
                    correlation_id=correlation_id,
                    content_digest=digest,
                    payload={
                        "check": str(check.check_class),
                        "status": status,
                        "credential": missing_key,
                    },
                )
                findings.append(
                    Finding(
                        check=check.check_class,
                        determination=Determination.UNVERIFIED,
                        reached=False,
                        # No model, or the network off: the check did not run and
                        # says nothing about the draft, so the run may read
                        # READY_FOR_REVIEW. A missing key for a model the user chose
                        # (not_checked_no_key) is a setup fault and keeps WARNING.
                        not_performed=status in ("not_run_network_off", "not_run_no_model"),
                        summary=summary,
                        basis=basis,
                    )
                )
                continue
            before = answered_counts(self._verifier)
            try:
                result = await check.run(claims, ctx)
            except Exception as exc:
                # A check that raised did not run to a result: record it in the
                # not-run set HERE, where the error is recorded and the fact is
                # known, never downstream from the shape of its finding.
                not_run.append(check.check_class)
                self._audit.append(
                    EventType.CHECK_EXECUTED,
                    correlation_id=correlation_id,
                    content_digest=digest,
                    payload={
                        "check": str(check.check_class),
                        "status": "error",
                        "error": f"{type(exc).__name__}: {exc}",
                    },
                )
                findings.append(
                    Finding(
                        check=check.check_class,
                        determination=Determination.UNVERIFIED,
                        reached=False,
                        summary=f"Check {check_label(check.check_class)} failed to complete",
                        basis=(
                            f"The check raised {type(exc).__name__}: {exc}. Its result "
                            "is unknown and is reported as unverified rather than "
                            "assumed to pass."
                        ),
                    )
                )
                continue

            # 🔑 The check itself is the only party that knows it declined to
            # run on the whole document. Record that positive marker; do NOT
            # infer it from `reached=False` (statute rows carry that too) or
            # from the shape of the findings (the proxy this replaces).
            # An adverse-authority finding from a verifier not on the measured
            # list is capped before it is added to the result and before the
            # event counts its FLAGGED rows.
            result.findings = _cap_unmeasured_adverse_findings(
                check.check_class, self._verifier, result.findings
            )
            if result.not_run:
                not_run.append(check.check_class)
            findings.extend(result.findings)
            conflicts.extend(result.conflicts)
            coverage.extend(result.coverage)
            payload = {
                "check": str(check.check_class),
                "status": "ok",
                "findings": len(result.findings),
                "flagged": sum(
                    1 for f in result.findings
                    if f.determination is Determination.FLAGGED
                ),
            }
            if getattr(check, "tier", None) is ModelTier.REASONING:
                identity = getattr(self._verifier, "identity", None)
                payload["verifier"] = getattr(identity, "provider", None)
                payload["model"] = getattr(identity, "model", None)
                payload["answered_by"] = answered_since(self._verifier, before)
            self._audit.append(
                EventType.CHECK_EXECUTED,
                correlation_id=correlation_id,
                content_digest=digest,
                payload=payload,
            )

        # 🔴 THE SILENCE POST-CONDITION. Absence is not a legal state.
        #
        # Until today the only post-condition was `missing(request.checks)`,
        # which asks the CALLER what should have run. A caller who asks for
        # nothing is told nothing is missing, and a check that RAN and emitted
        # nothing was invisible to it by construction. Measured 2026-09-11: one
        # VERIFIED citation_existence finding, with quote_integrity and holding
        # emitting nothing whatsoever, returned `passed` — the identical value a
        # fully-covered run returns, with no field to tell them apart.
        #
        # This asks a different question: did I HEAR from every dimension this
        # arena claims to check? A loud nothing (NOT_APPLICABLE) satisfies it.
        # An unexplained nothing does not, and lands as UNVERIFIED -> WARNING.
        #
        # ⚠️ RUN-level, not CLAIM-level. A check
        # that emits on 49 of 50 claims satisfies this while having gone silent
        # on one. That residual is DEFERRED, not closed — published in
        # `beacon.coverage` with a re-measure trigger and a 2026-12-01 backstop,
        # because a limitation that generates no pressure is never revisited.
        for silent in self._registry.unheard(findings):
            not_run.append(silent)
            findings.append(
                Finding(
                    check=silent,
                    determination=Determination.UNVERIFIED,
                    reached=False,
                    summary=f"Check {check_label(silent)} produced no finding at all",
                    basis=(
                        "This arena expects every run to be heard from on this "
                        "dimension, and nothing was emitted for it — neither a "
                        "result nor an explicit NOT_APPLICABLE saying there was "
                        "nothing to examine. The check may not be registered, may "
                        "not have been requested, or may have run and returned "
                        "nothing. Which of those it is cannot be told from here, "
                        "and none of them is a pass: a silence is reported rather "
                        "than treated as a verification."
                    ),
                )
            )

        # 🔑 CURRENCY IS A COVERAGE STATEMENT, NOT A WARNING, and the
        # distinction decides that it fires unconditionally.
        #
        # A warning says "something may be wrong here" and decays with
        # repetition, so it must be conditional. A coverage statement says
        # "this was not examined" — it is a scope declaration, it asks for no
        # action, and it does not decay.
        #
        # ⚠️ Contrast with _STATE_LIMITATION, which was fixed the same day for
        # the OPPOSITE fault: it fired unconditionally on a CONDITIONAL fact
        # (intermediate courts do not exist in every state), so it was wrong for
        # Delaware. Currency is an UNCONDITIONAL fact — no citation in any
        # report has had its subsequent history checked — so firing on every
        # report is correct for the same reason it was wrong there.
        #
        # 🛑 NOT_APPLICABLE, deliberately, and it is a real tension. UNVERIFIED
        # would be the truer word for "not performed", but status_for maps
        # UNVERIFIED to WARNING, so every report would degrade to WARNING and
        # the status would stop carrying information. The determination is
        # status-neutral; the SUMMARY is where the refusal has to be
        # unmistakable, and it says the check was not performed rather than
        # that citations were examined and found current.
        #
        # 🔴 Do NOT wire beacon.groundtruth.treatment to satisfy this. That
        # detector is experimental and measurably reports Gideon as bad law;
        # wiring it would make this statement false.
        # ── THE IMPOSSIBLE-SERIES LANE ────────────────────────────────────
        #
        # Wired 2026-08-31 after both gates passed: 31 of 31
        # fabrications caught on the LePhantomCite split, 0 false candidates on
        # 390 real briefs.
        #
        # 🔑 IT RUNS ON source_text, NOT ON CLAIMS, and that is the whole point.
        # Both extractors recognize only reporters that EXIST — CITATION_RE from a
        # curated list, eyecite from reporters_db — so a fabricated series never
        # becomes a claim and a claim-level check could not see it. The check
        # built for this on 08-31 was correct and unreachable for exactly that
        # reason, and the benchmark stayed at 0.0% recall while its unit tests
        # passed.
        #
        # ⚠️ It emits under its OWN CheckClass and never produces a Resolution, so
        # the permissive matcher cannot reach the existence check. See
        # `impossible_cite_lane` for why that separation is load-bearing.
        # One date for the whole lane: a run that crosses midnight on the list's last day
        # must not block on a series and also say the check did not run.
        reporter_today = reporter_run_date()
        reporter_note = reporter_coverage_note(today=reporter_today)
        reporter_not_run = reporter_pin_is_stale(reporter_today) or not reporter_list_available()
        for hit in scan_impossible_series(source_text, today=reporter_today):
            findings.append(
                Finding(
                    check=CheckClass.FABRICATED_REPORTER_SERIES,
                    determination=Determination.FLAGGED,
                    severity=Severity.BLOCKING,
                    about_citation=hit.citation,
                    summary=(
                        f"{hit.citation} cites reporter series {hit.series!r}, "
                        "which is not in the reference list of American reporters "
                        f"as of {REPORTER_PIN_AT.isoformat()}"
                    ),
                    basis=(
                        f"{hit.series!r} is not in the installed "
                        f"{reporter_installed_version()}, a curated list of American "
                        "reporters maintained by Free Law Project; the series this "
                        f"check treats as impossible were last verified on "
                        f"{REPORTER_PIN_AT.isoformat()} against reporters_db "
                        f"{REPORTER_PIN_VERSION}. This is not a failure to "
                        "find the case: the series is not in that list as of that "
                        "date, so the citation cannot be verified and must not be "
                        "filed. "
                        + reporter_note
                    ),
                )
            )

        # 🔑 THE LANE'S LIMITS, EMITTED EVERY RUN — including runs where it found
        # nothing. Its recall is bounded by citation FORM, and a reader who sees
        # no fabricated-series finding must not read that as "no fabricated
        # series". The gaps are pinned by tests in
        # `tests/test_impossible_cite_lane.py`, so this statement cannot drift
        # from the behavior without a test failing.
        # When the check did not run (the list is past its age limit, or it could not be
        # loaded), the run carries one NOT RUN row in place of the limits row: not checked,
        # never blocking, and listed in checks_not_run for the record. It does not change
        # the overall result (ruled 2026-12-12).
        if reporter_not_run:
            reason = (
                f"its reporter list was last verified {REPORTER_PIN_AT.isoformat()}, more than "
                f"{REPORTER_PIN_MAX_AGE.days} days ago"
                if reporter_pin_is_stale(reporter_today)
                else "its reporter list (reporters_db) could not be loaded"
            )
            findings.append(
                Finding(
                    check=CheckClass.FABRICATED_REPORTER_SERIES,
                    determination=Determination.NOT_APPLICABLE,
                    reached=False,  # not performed: UNREACHED in the record
                    summary=f"Reporter-series check NOT RUN: {reason}",
                    basis=reporter_note,
                )
            )
            if CheckClass.FABRICATED_REPORTER_SERIES not in not_run:
                not_run.append(CheckClass.FABRICATED_REPORTER_SERIES)
        else:
            findings.append(
                Finding(
                    check=CheckClass.FABRICATED_REPORTER_SERIES,
                    determination=Determination.NOT_APPLICABLE,
                    summary=(
                        "Reporter-series checking does not reach short-form citations "
                        "or citations without a court parenthetical"
                    ),
                    basis=(
                        "veriph.ai detects a fabricated reporter series only on a full "
                        "citation that either carries a court-and-year parenthetical "
                        "or cites a reporter whose court is implied (U.S., S. Ct., "
                        "L. Ed.). It does NOT reach short-form citations, `id.` "
                        "references, or a full citation carrying only a bare year. "
                        "A citation in one of those forms was not examined for an "
                        "impossible reporter series, and the absence of a finding "
                        "here is not evidence that none is present. "
                        + reporter_note
                    ),
                )
            )

        findings.append(
            Finding(
                check=CheckClass.SUBSEQUENT_HISTORY,
                determination=Determination.NOT_APPLICABLE,
                reached=False,  # not performed: UNREACHED in the record
                summary=(
                    "Subsequent history was NOT checked — no citation in this "
                    "report was examined for whether it is still good law"
                ),
                basis=(
                    "veriph.ai does not check currency. It does not determine "
                    "whether a cited decision has been reversed, overruled, "
                    "abrogated, superseded, vacated, or limited by later "
                    "authority, and it performs no citator function. "
                    "A veriph.ai result is consistent with every cited case being "
                    "good law and with none of them being. "
                    "This is a statement that the check was not performed. It "
                    "is not a finding that the citations are current."
                ),
            )
        )

        # ---- attribution integrity, when the caller passed declared sources
        #
        # This is deliberately NOT a Check and NOT in `checks`: attribution is a
        # step of the gate, run regardless of what was requested, and it must not
        # join the legal-filing arena (CITE_CHECK_ARENA == default_registry()).
        # The gate does no source reads: the caller hands in each source's text,
        # and None means it could not be read. Nothing here fetches a URL.
        #
        # Off (the default in this release): nothing is compared, no event or
        # note names the check, and one finding says it did not run.
        attribution_on = attribution_check_on()
        if request.declared_sources is not None and not attribution_on:
            findings.append(
                Finding(
                    check=CheckClass.ATTRIBUTION_INTEGRITY,
                    determination=Determination.NOT_APPLICABLE,
                    reached=False,
                    summary=ATTRIBUTION_OFF_SUMMARY,
                    basis=ATTRIBUTION_OFF_BASIS,
                )
            )
        elif request.declared_sources is not None:
            declared = request.declared_sources
            count = len(declared)
            unreadable = sum(1 for source in declared if source.text is None)
            returned = 0
            try:
                sources = [
                    DeclaredSource(parse_source_ref(source.ref), source.text)
                    for source in declared
                ]
                result = check_attributions(request.output_text, sources)
                returned = len(result.findings)
                # Nothing about attribution is above WARNING in this release.
                # The cap is applied here, in the gate step, and not by changing
                # ATTRIBUTION_OUTCOME_SEVERITY: that map is the check's own
                # ruling, and the gate's cap is what a run may act on.
                capped = []
                for finding in result.findings:
                    if finding.severity is Severity.BLOCKING:
                        finding = finding.model_copy(
                            update={
                                "severity": Severity.WARNING,
                                "basis": finding.basis + " " + ATTRIBUTION_CAP_SENTENCE,
                            }
                        )
                    capped.append(finding)
                findings.extend(capped)
                coverage.extend(result.coverage)
                self._audit.append(
                    EventType.CHECK_EXECUTED,
                    correlation_id=correlation_id,
                    content_digest=digest,
                    payload={
                        "check": str(CheckClass.ATTRIBUTION_INTEGRITY),
                        "status": "ok",
                        # Counts only: no source text reaches the audit log.
                        "n": count,
                        "u": unreadable,
                        "q": returned,
                    },
                )
            except Exception as exc:
                # A check that raised did not run to a result. Name the exception
                # type only: its text can carry source fragments.
                not_run.append(CheckClass.ATTRIBUTION_INTEGRITY)
                self._audit.append(
                    EventType.CHECK_EXECUTED,
                    correlation_id=correlation_id,
                    content_digest=digest,
                    payload={
                        "check": str(CheckClass.ATTRIBUTION_INTEGRITY),
                        "status": "error",
                        "error": type(exc).__name__,
                    },
                )
                findings.append(
                    Finding(
                        check=CheckClass.ATTRIBUTION_INTEGRITY,
                        determination=Determination.UNVERIFIED,
                        reached=False,
                        summary=(
                            "Attribution checking failed to complete "
                            f"({type(exc).__name__})"
                        ),
                        basis=(
                            f"The attribution check raised {type(exc).__name__}. "
                            "Its result is unknown and is reported as unverified "
                            "rather than assumed to pass."
                        ),
                    )
                )

            # ---- reported speech (attribution tier 2), behind its switch
            #
            # It sits inside tier 1's step: with tier 1 off, it is never reached,
            # and tier 1's one off finding covers it.
            # Its own `try`, outside tier 1's: tier 1 catches every Exception,
            # and an IndependenceViolation must abort the run, never become a row.
            reported_ran = False
            if not self._reported_speech:
                # Never called, so the verifier is never asked. The row says so
                # every run in which tier 1 ran: an absence is never silent.
                self._audit.append(
                    EventType.CHECK_EXECUTED,
                    correlation_id=correlation_id,
                    content_digest=digest,
                    payload={
                        "check": str(CheckClass.ATTRIBUTION_INTEGRITY),
                        "tier": "reported",
                        "status": "not_checked_this_release",
                    },
                )
                findings.append(
                    Finding(
                        check=CheckClass.ATTRIBUTION_INTEGRITY,
                        determination=Determination.NOT_APPLICABLE,
                        reached=False,
                        summary=REPORTED_SPEECH_OFF_SUMMARY,
                        basis=REPORTED_SPEECH_OFF_BASIS,
                    )
                )
            else:
                before_reported = answered_counts(self._verifier)
                try:
                    reported_sources = [
                        DeclaredSource(parse_source_ref(source.ref), source.text)
                        for source in declared
                    ]
                    reported = await check_reported_attributions(
                        request.output_text,
                        reported_sources,
                        self._verifier,
                        max_calls=self._reported_max_calls,
                    )
                except IndependenceViolation:
                    raise
                except Exception as exc:
                    # The exception's type only: its text can carry source text.
                    if CheckClass.ATTRIBUTION_INTEGRITY not in not_run:
                        not_run.append(CheckClass.ATTRIBUTION_INTEGRITY)
                    self._audit.append(
                        EventType.CHECK_EXECUTED,
                        correlation_id=correlation_id,
                        content_digest=digest,
                        payload={
                            "check": str(CheckClass.ATTRIBUTION_INTEGRITY),
                            "tier": "reported",
                            "status": "error",
                            "error": type(exc).__name__,
                        },
                    )
                    findings.append(
                        Finding(
                            check=CheckClass.ATTRIBUTION_INTEGRITY,
                            determination=Determination.UNVERIFIED,
                            reached=False,
                            summary=(
                                f"{REPORTED_SPEECH_FAILED_SUMMARY} "
                                f"({type(exc).__name__})"
                            ),
                            basis=(
                                "The reported-speech check raised "
                                f"{type(exc).__name__}. Its result is unknown and "
                                "is reported as unverified rather than assumed to "
                                "pass."
                            ),
                        )
                    )
                else:
                    reported_ran = True
                    capped_findings, capped = _cap_unmeasured_reported_findings(
                        self._verifier, reported.findings
                    )
                    counts = _reported_counts(capped_findings, capped)
                    findings.extend(capped_findings)
                    coverage.extend(reported.coverage)
                    identity = getattr(self._verifier, "identity", None)
                    self._audit.append(
                        EventType.CHECK_EXECUTED,
                        correlation_id=correlation_id,
                        content_digest=digest,
                        payload={
                            "check": str(CheckClass.ATTRIBUTION_INTEGRITY),
                            "tier": "reported",
                            "status": "ok",
                            # Counts only: no claim text and no source text.
                            **counts,
                            "verifier": getattr(identity, "provider", None),
                            "model": getattr(identity, "model", None),
                            "answered_by": answered_since(self._verifier, before_reported),
                        },
                    )
                    findings.append(
                        Finding(
                            check=CheckClass.ATTRIBUTION_INTEGRITY,
                            determination=Determination.NOT_APPLICABLE,
                            reached=False,
                            summary=reported_speech_summary(
                                counts["sent"], counts["named"]
                            ),
                            basis=(
                                f"{counts['flagged']} flagged, "
                                f"{counts['capped']} not confirmed because "
                                f"reported-speech checking was "
                                f"{REPORTED_SPEECH_UNMEASURED}. "
                                + ATTRIBUTION_CAP_SENTENCE
                                + " "
                                + REPORTED_SPEECH_NOT_COVERED
                            ),
                        )
                    )

            # The summary finding is how the record carries both the counts and
            # the limits: the record renders findings, not coverage notes.
            findings.append(
                Finding(
                    check=CheckClass.ATTRIBUTION_INTEGRITY,
                    determination=Determination.NOT_APPLICABLE,
                    reached=False,
                    summary=(
                        f"attribution: {count} declared source(s), "
                        f"{unreadable} could not be read, "
                        f"{returned} quotation finding(s)"
                    ),
                    basis=ATTRIBUTION_CAP_SENTENCE
                    + " "
                    + (
                        ATTRIBUTION_NOT_COVERED_BESIDE_REPORTED
                        if reported_ran
                        else ATTRIBUTION_NOT_COVERED
                    ),
                )
            )

        status = VerificationVerdict.status_for(findings)
        completion = self._audit.append(
            EventType.VERIFICATION_COMPLETED,
            correlation_id=correlation_id,
            content_digest=digest,
            payload={
                "status": str(status),
                "claims_examined": len(claims),
                "findings": len(findings),
                "blocking": sum(
                    1
                    for f in findings
                    if f.determination is Determination.FLAGGED
                    and f.severity is not None
                    and f.severity.value == "blocking"
                ),
                "conflicts": len(conflicts),
            },
        )

        return VerificationVerdict(
            status=status,
            findings=findings,
            conflict_log=conflicts,
            coverage_log=coverage,
            checks_not_run=not_run,
            citations_extracted=sum(len(c.cited_authorities) for c in claims) + len(law_citations),
            audit_event_id=completion.event_id,
            claim_anchors=_text_anchors(source_text, anchors),
        )

    def record_bypass(
        self, *, correlation_id: str, operator: str, reason: str
    ) -> None:
        """Record that a human overrode the gate.

        Beacon does not prevent filing. It ensures that a decision to file over a
        blocking finding is a decision someone made, on the record, with a stated
        reason.
        """
        self._audit.append(
            EventType.GATE_BYPASSED,
            correlation_id=correlation_id,
            payload={"operator": operator, "reason": reason},
        )


#: The cite-check arena, DECLARED. What Beacon claims to check on a brief, stated
#: independently of whether the implementations are wired — see the comment in
#: `default_registry`. `description_grounding` is deliberately absent: it is a
#: privilege-log library that is not a Check and is disclosed as NOT_CHECKED in
#: `beacon.coverage`.
CITE_CHECK_ARENA: frozenset[CheckClass] = frozenset(
    {
        CheckClass.CITATION_EXISTENCE,
        CheckClass.QUOTE_INTEGRITY,
        CheckClass.HOLDING_MISREPRESENTATION,
        CheckClass.ADVERSE_AUTHORITY_OMISSION,
        CheckClass.CITATION_DATE,
    }
)


def default_registry() -> CheckRegistry:
    """The cite-check arena: the checks Beacon runs on a brief before filing."""
    from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
    from beacon.checks.citation_existence import CitationExistenceCheck
    from beacon.checks.citation_date import CitationDateCheck
    from beacon.checks.holding import HoldingMisrepresentationCheck
    from beacon.checks.quote_integrity import QuoteIntegrityCheck

    # 🔴 The arena is DECLARED here, not inferred from the register() calls
    # below. If it were inferred, an accidentally-unregistered check would not be
    # EXPECTED either, and the silence post-condition would pass it in silence —
    # which is precisely the 2026-08-10 failure this exists to catch.
    #
    # So these two lists must agree, and `tests/` asserts they do. When they
    # disagree, that is the finding.
    registry = CheckRegistry(expected=CITE_CHECK_ARENA)
    registry.register(CitationExistenceCheck())
    # ⚠️ **QuoteIntegrityCheck was implemented, tested by hand, and registered
    # NOWHERE** until 2026-08-10. It is the only check that catches a fabricated
    # quotation attributed to a real, correctly-cited case — the Destfino defect
    # in the Gamez brief, and the one the court's own order treats as most
    # serious, because existence checking sails straight past it.
    #
    # The smoke test reported "1 of 4 detected". That 1 came from instantiating
    # this class directly in a script. **Through the shipping gate the same brief
    # detected 0 of 4.** The capability existed; the product did not have it.
    registry.register(QuoteIntegrityCheck())
    registry.register(HoldingMisrepresentationCheck())
    registry.register(AdverseAuthorityOmissionCheck())
    registry.register(CitationDateCheck())
    return registry


__all__ = ["CheckClass", "GateStatus", "SubmissionGate", "default_registry"]


#: ONE phrase for "no key", built here and
#: matched by the CLI headline through the same function, so the
#: two cannot drift.
NOT_CHECKED_NO_KEY_BASIS = (
    "This check sends the brief's own sentences to a paid reasoning model. No key "
    "was configured for this run, so the check did not run. Its absence is not a "
    "pass."
)


def not_checked_no_key_summary(check: CheckClass) -> str:
    return f"{check_label(check)} was NOT CHECKED: it needs a model API key, and none is configured"


#: The row a reasoning check gets when `BEACON_NETWORK` is off.
#: Matched by the CLI headline through this same function, so the two cannot drift.
NOT_RUN_NETWORK_OFF_BASIS = (
    "This check sends the brief's own sentences to a reasoning model on another "
    "host. BEACON_NETWORK is off, so no model was called and the check did not "
    "run. Its absence is not a pass."
)


def not_run_network_off_summary(check: CheckClass) -> str:
    return (
        f"{check_label(check)} was NOT RUN: BEACON_NETWORK is off, and this "
        "check needs a model on another host"
    )


#: The row a reasoning check gets when no model is configured at
#: all.
NOT_RUN_NO_MODEL_BASIS = (
    "This check needs a reasoning model. None is configured: no local model, and "
    "no cloud opt-in. No model was called and the check did not run. Its absence "
    "is not a pass."
)


def not_run_no_model_summary(check: CheckClass, missing: str) -> str:
    return f"{check_label(check)} was NOT RUN: no model is configured ({missing})"


#: The verifiers, by (provider, model) as their identity gives them, whose
#: adverse-authority findings may stay FLAGGED (read FOR REVIEW). Every other
#: verifier is capped: a local model, a test double, a new cloud provider, or
#: another model of a listed provider.
#:
#: ("anthropic", "claude-opus-4-8") keeps release 1's behaviour for the
#: Anthropic default reasoning model; it is not a measurement (the coverage
#: statement says the check's review rate has not been measured).
#:
#: ("openai", "gpt-6.2-sol") passed a pre-registered paired match against that
#: Anthropic model on 104 development items (52 adverse, 52 not), in two pairs
#: of runs on 2026-12-05: in each pair, the 95 percent paired interval on recall
#: stayed above -12 points and on false accusation below +12 points (recall 50
#: and 50 of 52 against 49 and 50; false accusations 0 against 0). It is
#: measured relative to the Anthropic model, not in absolute terms. The name is
#: OpenAI's alias: OpenAI lists no dated snapshot of it, so the entry holds for
#: what OpenAI serves under that name, and a run's `model answered:` line names
#: what replied. A dated name, or any other OpenAI model, is not on the list.
#:
#: A new entry needs a measurement that passes its pre-registered bar, and the
#: owner's go.
ADVERSE_MEASURED_VERIFIERS: frozenset[tuple[str, str]] = frozenset(
    {("anthropic", "claude-opus-4-8"), ("openai", "gpt-6.2-sol")}
)


def _is_measured_adverse_verifier(verifier: Verifier) -> bool:
    try:
        identity = verifier.identity
    except Exception:
        return False
    pair = (getattr(identity, "provider", None), getattr(identity, "model", None))
    return pair in ADVERSE_MEASURED_VERIFIERS


def _cap_unmeasured_adverse_findings(
    check_class: CheckClass, verifier: Verifier, findings: list[Finding]
) -> list[Finding]:
    """Never FLAG an adverse finding from a verifier not on the measured list.

    An allowlist: only a (provider, model) in `ADVERSE_MEASURED_VERIFIERS` keeps
    its findings as they are. For any other verifier, every finding the check
    returns carries the not-measured sentence on its basis, and a FLAGGED one
    reads UNVERIFIED with the model's own note kept. A local model gets the
    local sentence; any other gets one that names its provider and model. A run
    with no adverse finding carries no sentence.
    """
    if check_class is not CheckClass.ADVERSE_AUTHORITY_OMISSION:
        return findings
    if _is_measured_adverse_verifier(verifier):
        return findings
    try:
        identity = verifier.identity
    except Exception:
        identity = None
    provider = getattr(identity, "provider", None)
    if provider == "local":
        sentence = netpolicy.LOCAL_ADVERSE_UNMEASURED
        prefix = netpolicy.LOCAL_ADVERSE_CAPPED_PREFIX
    else:
        model = getattr(identity, "model", None)
        named = f"{provider}/{model}" if provider and model else "a verifier with no readable identity"
        sentence = netpolicy.UNMEASURED_ADVERSE.format(model=named)
        prefix = netpolicy.UNMEASURED_ADVERSE_CAPPED_PREFIX
    capped: list[Finding] = []
    for finding in findings:
        data = finding.model_dump()
        data["basis"] = f"{finding.basis} {sentence}"
        if finding.determination is Determination.FLAGGED:
            data["determination"] = Determination.UNVERIFIED
            data["severity"] = None
            data["reached"] = True
            data["summary"] = prefix + finding.summary
        capped.append(Finding(**data))
    return capped


def _is_measured_reported_verifier(verifier: Verifier) -> bool:
    """Is `verifier` the one reported-speech checking was measured on?

    False while `REPORTED_SPEECH_MEASURED_VERIFIER` is None, and for a verifier
    with no readable identity. Provider and model are compared; settings are
    not, because a verifier's identity does not carry them.
    """
    measured = REPORTED_SPEECH_MEASURED_VERIFIER
    if measured is None:
        return False
    try:
        identity = verifier.identity
    except Exception:
        return False
    return (
        getattr(identity, "provider", None) == measured.get("provider")
        and getattr(identity, "model", None) == measured.get("model")
    )


def _cap_unmeasured_reported_findings(
    verifier: Verifier, findings: list[Finding]
) -> tuple[list[Finding], int]:
    """A reported-speech flag from a verifier not measured reads UNVERIFIED.

    Returns the findings and how many were capped. The model's note is kept, and
    the WARNING severity cap of `beacon.attribution_reported` stays on every
    flag that is not capped here.
    """
    if _is_measured_reported_verifier(verifier):
        return list(findings), 0
    out: list[Finding] = []
    capped = 0
    for finding in findings:
        if finding.determination is not Determination.FLAGGED:
            out.append(finding)
            continue
        capped += 1
        # "flagged: " is dropped from the summary, since the row is not a flag.
        summary = finding.summary.removeprefix("flagged: ")
        update: dict[str, object] = {
            "determination": Determination.UNVERIFIED,
            "severity": None,
            "reached": True,
            "summary": f"{REPORTED_SPEECH_UNMEASURED}: {summary}",
            "basis": f"{finding.basis} {REPORTED_SPEECH_UNMEASURED_BASIS}",
        }
        data = finding.model_dump()
        data.update(update)
        if data.get("attribution") is not None:
            data["attribution"]["outcome"] = None
        # Rebuilt, not copied, so the schema's validators run on the new row.
        out.append(Finding(**data))
    return out, capped


#: The labels a reported-speech finding's summary can name, in a fixed text
#: that `beacon.attribution_reported` writes ("the verifier answered X about").
_REPORTED_ANSWER_RE = re.compile(
    r"the verifier answered (CREDITED|ALTERED|OTHER_VOICE|ABSENT|CANNOT_TELL) about"
)

#: The summaries of a claim that was sent but gave no label.
_REPORTED_SENT_NO_LABEL = (
    "not checked: the verifier's answer was not one of the labels",
    "not checked: the verifier raised an error",
)


def _reported_counts(findings: list[Finding], capped: int) -> dict[str, int]:
    """Counts for the audit and the summary: never a claim's or a source's text."""
    labels = {
        "CREDITED": 0,
        "ALTERED": 0,
        "OTHER_VOICE": 0,
        "ABSENT": 0,
        "CANNOT_TELL": 0,
    }
    named = 0
    sent = 0
    no_label = 0
    for finding in findings:
        if not (finding.claim_id or "").startswith("reported-"):
            continue
        named += 1
        match = _REPORTED_ANSWER_RE.search(finding.summary)
        if match:
            labels[match.group(1)] += 1
            sent += 1
        elif finding.summary in _REPORTED_SENT_NO_LABEL:
            no_label += 1
            sent += 1
    return {
        "named": named,
        "sent": sent,
        "credited": labels["CREDITED"],
        "altered": labels["ALTERED"],
        "other_voice": labels["OTHER_VOICE"],
        "absent": labels["ABSENT"],
        "cannot_tell": labels["CANNOT_TELL"],
        "no_label": no_label,
        "flagged": sum(
            1 for f in findings if f.determination is Determination.FLAGGED
        ),
        "capped": capped,
    }


def reported_speech_summary(sent: int, named: int) -> str:
    """The summary of a run's reported-speech finding, also the CLI's line."""
    return f"reported speech: {sent} of {named} named claims checked"


def reported_speech_line(verdict: VerificationVerdict, on: bool) -> str:
    """The CLI's reported-speech line, printed every run."""
    if not on:
        return "reported speech: not checked in this release"
    for finding in verdict.findings:
        if finding.check is not CheckClass.ATTRIBUTION_INTEGRITY:
            continue
        if finding.summary.startswith(REPORTED_SPEECH_FAILED_SUMMARY):
            return "reported speech: checking failed"
        if finding.summary.startswith("reported speech: ") and finding.summary.endswith(
            " named claims checked"
        ):
            return finding.summary
    return "reported speech: not checked (this file declares no sources)"


#: M10 C2. Reported speech (attribution tier 2) is wired into the gate and the
#: CLI and is OFF in this release: the gate never calls it, no verifier is
#: asked, and a run with declared sources carries one NOT CHECKED row. An eval
#: turns it on with `SubmissionGate(reported_speech=True)`; nothing in src does.
#: It may go on only after jobs C2 and D have landed and the measurement's bar
#: is met, by the owner's ruling.
REPORTED_SPEECH_THIS_RELEASE: bool = False


#: Launch scope. Beacon
#: launches with the holding check issuing NO accusations: it is not run, so no
#: model is asked. This gives up a capability: about 56-67 of 88 dev positives
#: are real catches the check will not surface (an estimate; dev, in-sample,
#: model-reader labels, no attorney review). Pinned by
#: tests/test_holding_not_checked_this_release.py.
NOT_CHECKED_THIS_RELEASE: frozenset[CheckClass] = frozenset(
    {CheckClass.HOLDING_MISREPRESENTATION}
)

NOT_CHECKED_THIS_RELEASE_BASIS = (
    "This release of veriph.ai does not judge whether the brief states each cited "
    "case's holding correctly. No model was asked, so nothing was found either "
    "way. Its absence is not a pass."
)


#: A plain name for each check in the release set. The enum value is not used in
#: reader-facing text: `holding_misrepresentation` itself matches the
#: accusation lexicon ("misrepresent").
_RELEASE_LABELS: dict[CheckClass, str] = {
    CheckClass.HOLDING_MISREPRESENTATION: "the holding check",
}


def release_label(check: CheckClass) -> str:
    return _RELEASE_LABELS[check]


def not_checked_this_release_summary(check: CheckClass) -> str:
    return (
        f"NOT CHECKED in this release: {release_label(check)}. veriph.ai does not "
        "judge how a brief states a cited case's holding"
    )
