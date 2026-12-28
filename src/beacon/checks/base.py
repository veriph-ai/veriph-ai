"""Check-class framework.

A check takes a claim (or a whole document), consults ground truth, and returns
Findings. Checks are the pluggable unit: the same engine serves both application
arenas — cite-check/brief verification and eDiscovery-determination verification
(privilege, responsiveness) — because an arena is a set of registered checks, not
a different product.

Two rules every check obeys:

  FAIL CLOSED. If ground truth cannot be retrieved, emit UNVERIFIED with the
  reason. Never emit VERIFIED on the strength of an absent contradiction.

  SHOW YOUR WORK. Every Finding carries `basis` — the auditable reason — and
  `checked_against` — the authorities consulted. A finding a reviewing attorney
  cannot follow is not usable in front of a court.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass, field

from beacon.groundtruth.courtlistener import GroundTruthSource
from beacon.provenance import AuditLog, EventType
from beacon.schema import (
    CheckClass,
    Claim,
    ConflictEntry,
    CoverageNote,
    Determination,
    Finding,
    FindingMode,
    MatterContext,
)
from beacon.verifier.base import ModelTier, Verifier


@dataclass(slots=True)
class CheckContext:
    """Everything a check needs to do its job."""

    ground_truth: GroundTruthSource
    verifier: Verifier
    audit: AuditLog
    correlation_id: str
    context: MatterContext
    content_digest: str

    def record_ground_truth(
        self, citation: str, *, found: bool, reason: str | None = None
    ) -> None:
        self.audit.append(
            EventType.GROUND_TRUTH_RETRIEVED
            if found
            else EventType.GROUND_TRUTH_UNAVAILABLE,
            correlation_id=self.correlation_id,
            content_digest=self.content_digest,
            payload={
                "citation": citation,
                "source": self.ground_truth.name,
                "found": found,
                **({"reason": reason} if reason else {}),
            },
        )


@dataclass(slots=True)
class CheckResult:
    """What a check produces.

    Conflict entries are returned alongside findings rather than encoded as
    findings, because surfacing a conflict is not the same speech act as flagging
    an error: a conflict is information for the attorney to adjudicate, not an
    assertion that something is wrong.
    """

    findings: list[Finding]
    conflicts: list[ConflictEntry]
    coverage: list[CoverageNote] = field(default_factory=list)
    """What the check could not reach — a THIRD channel, for the same reason
    conflicts are a second one. See `CoverageNote`: a determination is a
    per-claim outcome, and a statement about the whole run is not one."""

    not_run: bool = False
    """True when this check did NOT run at all for the whole document.

    🔑 A positive marker from the only party that knows: the check itself. The
    gate records it on `VerificationVerdict.checks_not_run` rather than
    reconstructing the set downstream from the shape of the findings, which
    was a proxy for the property and broke — a statutes-only filing looked
    like a check that never ran, and a check that disclosed partial coverage
    looked like one that never ran either. `reached=False` is NOT this: it
    marks an individual unreachable input and statute rows carry it too. A
    check sets this only where it declines to run on the whole document."""

    @classmethod
    def of(
        cls,
        findings: list[Finding],
        conflicts: list[ConflictEntry] | None = None,
        coverage: list[CoverageNote] | None = None,
        *,
        not_run: bool = False,
    ) -> CheckResult:
        return cls(
            findings=findings,
            conflicts=conflicts or [],
            coverage=coverage or [],
            not_run=not_run,
        )


class Check(ABC):
    """One verification category."""

    check_class: CheckClass
    tier: ModelTier = ModelTier.FIXED_FORM
    """Model class this check needs. Most checks are fixed-form and cheap; only
    representational judgment escalates to a reasoning model."""

    requires_source_text: bool = False

    mode: FindingMode = FindingMode.DECIDE
    """DECIDE unless the check is a MODEL's judgment. The helpers below stamp it
    on every finding they build, so a check's abstentions carry its mode too."""
    """True if the check needs the opinion body, not merely its existence."""

    @abstractmethod
    async def run(self, claims: list[Claim], ctx: CheckContext) -> CheckResult:
        """Execute against the claims in scope."""

    # --- Finding constructors, so every check reports consistently ---

    def _unverified(
        self,
        reason: str,
        *,
        claim_id: str | None = None,
        summary: str | None = None,
        about_citation: str | None = None,
        reached: bool,
        not_in_corpus: bool = False,
    ) -> Finding:
        """`reached` has NO default: True when
        the claim was compared against what the source supplied and not confirmed, False
        when the source could not supply what this check needs (UNREACHED). Each caller
        states which; a default would silently label every new site one way."""
        return Finding(
            check=self.check_class,
            claim_id=claim_id,
            about_citation=about_citation,
            determination=Determination.UNVERIFIED,
            mode=self.mode,
            reached=reached,
            not_in_corpus=not_in_corpus,
            summary=summary or "Could not verify — ground truth unavailable",
            basis=reason,
        )

    def _result(
        self, findings: list[Finding], *, nothing_reason: str
    ) -> "CheckResult":
        """Return a result, declaring a LEGITIMATE NOTHING rather than going quiet.

        🔴 Where a check ran
        and legitimately had nothing to examine, that is FLAGGED FOR THE USER,
        not passed silently. The gate's silence post-condition fails closed on a
        dimension it never heard from — so a check that examined nothing must SAY
        so, or a brief with no citations in it would fail.

        ⚠️ That is not hypothetical; it is what the first build of the
        post-condition did. An empty document returned WARNING with five
        UNVERIFIED findings, because five checks had nothing to say and said
        nothing. **The gate fires on SILENCE, never on a legitimate nothing** —
        and the difference between them is a sentence only the check can write.

        RUN-level: one declaration per run, not per claim. A check that emits on
        49 of 50 claims satisfies this while having gone quiet on one; that
        residual is deferred and published in `beacon.coverage`, not closed.
        """
        if findings:
            return CheckResult.of(findings)
        return CheckResult.of([self._not_applicable(nothing_reason)])

    def _not_applicable(
        self,
        reason: str,
        *,
        claim_id: str | None = None,
        about_citation: str | None = None,
    ) -> Finding:
        # The reason goes in the SUMMARY, not only the basis. Seven of these
        # appeared in one run on a real filing, reading "Check not applicable to this claim"
        # — identical, uninformative, and indistinguishable from each other in a
        # scanned list. A reader who reads only summaries learns nothing, and
        # here it is seven lines of nothing.
        first = reason.strip()
        first = first[0].upper() + first[1:] if first else "no reason given"
        return Finding(
            check=self.check_class,
            claim_id=claim_id,
            about_citation=about_citation,
            determination=Determination.NOT_APPLICABLE,
            mode=self.mode,
            summary=f"Not applicable: {first[:100]}",
            basis=reason,
        )


class CheckRegistry:
    """Maps check classes to implementations.

    Arena selection is registry composition: register the cite-check classes for
    brief verification, the privilege/responsiveness classes for
    eDiscovery-determination verification, or both.
    """

    def __init__(self, expected: "Iterable[CheckClass] | None" = None) -> None:
        self._checks: dict[CheckClass, Check] = {}
        # 🔴 DECLARED, never derived from `self._checks`. Deriving the expected
        # set from what is registered would inherit the exact defect it exists to
        # catch: on 2026-08-10 `QuoteIntegrityCheck` was registered NOWHERE, so a
        # registration-derived expectation would not have expected it, and the
        # silence post-condition would have passed a brief a court sanctioned.
        #
        # An arena is a CLAIM about what Beacon checks. Registration is the
        # attempt to honor it. They must be able to DISAGREE, or nothing can
        # notice when they do.
        self._expected: frozenset[CheckClass] = frozenset(expected or ())

    def register(self, check: Check) -> Check:
        self._checks[check.check_class] = check
        return check

    def get(self, check_class: CheckClass) -> Check | None:
        return self._checks.get(check_class)

    def all(self) -> list[Check]:
        return list(self._checks.values())

    def state(self) -> dict[str, object]:
        """Which checks are actually wired, for the audit record.

        🛑 **The log recorded what was REQUESTED, never what was REGISTERED.**
        On 2026-08-10 `QuoteIntegrityCheck` was implemented and registered
        nowhere: the gate ran, logged `"requested_checks": "default"`, returned
        WARNING on a brief a court had sanctioned, and detected 0 of 4. **Every
        audit record from that period is accurate and misleading — an affidavit
        built from them would have been true.**

        That is the whole argument for recording this. The failure mode in this
        codebase is a capability that exists and is not called, and it is
        invisible in every other signal the system emits. Five instances so far;
        the audit record caught none of them, because it did not record the one
        fact that would have.
        """
        registered = sorted(str(c) for c in self._checks)
        # ⚠️ `CheckClass` members are DECLARED classes, not implemented ones —
        # `privilege_call` and `responsiveness` belong to the eDiscovery arena and
        # have no implementation here. Calling the difference
        # "implemented_but_not_registered" was asserting from the label, which is
        # the exact error this field exists to catch. Named for what it is.
        #
        # Implemented-vs-registered is enforced by
        # `tests/test_registry_completeness.py`, which discovers real Check
        # subclasses instead of reading the enum.
        return {
            "registered": registered,
            "declared_not_registered": sorted(
                {str(c) for c in CheckClass} - set(registered)
            ),
        }

    def resolve(self, requested: list[CheckClass] | None) -> list[Check]:
        """Resolve requested classes to registered checks, preserving order.

        Unregistered requests are dropped here and surfaced by the gate, so a
        caller asking for a check Beacon cannot perform never receives a silent
        pass.
        """
        if requested is None:
            return self.all()
        return [self._checks[c] for c in requested if c in self._checks]

    def missing(self, requested: list[CheckClass] | None) -> list[CheckClass]:
        """Classes the CALLER asked for that this registry cannot perform.

        ⚠️ UNCHANGED, deliberately, and it is not the guard that was wrong. Its
        denominator is `requested` because its question is about the request:
        "did the caller ask for something we cannot do?" That is still worth
        answering and `gate.py` still surfaces it.

        🔑 What was wrong was using it as the ONLY post-condition. A caller who
        asks for nothing is told nothing is missing — rule 8 with the input
        supplied by the party the guard exists to protect against. `unheard()`
        is the answer to that, and it asks a different question entirely.
        """
        if requested is None:
            return []
        return [c for c in requested if c not in self._checks]

    def expected(self) -> frozenset[CheckClass]:
        """The dimensions a run must be HEARD FROM on. Owned here, not requested.

        Empty for a registry composed without a declaration, which keeps every
        existing caller's behavior identical.
        """
        return self._expected

    def unheard(self, findings: "Iterable[Finding]") -> list[CheckClass]:
        """Expected dimensions that emitted NOTHING — the silence post-condition.

        ⭐ This subsumes three situations that looked separate, because it stops
        asking "was it requested?" and asks "did I hear from it?":

          1. the caller requested nothing at all,
          2. an expected check was not among the requested ones,
          3. 🔴 a check RAN and emitted nothing — the case observed on 2026-09-11,
             which `missing()` cannot see by construction.

        A check that ERRORS is NOT in this set and must not be: `gate.py` already
        appends an UNVERIFIED finding for it, so it has been heard from. That
        path was already fail-closed and is unchanged.

        Absence is not a
        legal state, and a legitimate nothing-to-examine is flagged for the user
        rather than passed silently. The loud nothing is `NOT_APPLICABLE`, which
        satisfies this post-condition. The unexplained nothing is what it fails.
        """
        heard = {f.check for f in findings}
        return sorted(self._expected - heard, key=str)
