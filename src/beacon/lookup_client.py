"""The D client: the shipped gate on a remote lookup, with quotations NOT CHECKED.

The lookup returns no opinion text, so D does not check quotations, and says so.
This module does it without touching a shipped path: the shipped gate runs with
the quotation check swapped for one that reports NOT CHECKED, and the verdict
lists the check in `checks_not_run`, as the gate does for every check it skips.

⚠️ The swap is named, not silent: the registry still DECLARES quotation integrity
(the arena is unchanged), and what is registered is the class below, which the
audit's `registry_state` records by name.
"""

from __future__ import annotations

from beacon.checks.base import Check, CheckResult
from beacon.gate import SubmissionGate, default_registry
from beacon.groundtruth.remote_lookup import RemoteLookupSource
from beacon.provenance import AuditLog
from beacon.schema import (
    CheckClass,
    Determination,
    Finding,
    VerificationRequest,
    VerificationVerdict,
)
from beacon.verifier.base import Verifier

D_QUOTE_SUMMARY = (
    "NOT CHECKED with a remote lookup: quotations. The lookup service sends no "
    "opinion text, so veriph.ai did not compare any quotation with its source"
)
D_QUOTE_BASIS = (
    "Citations in this run were looked up in a remote store that returns the "
    "decision's identity and dates but never its text. Without the text no "
    "quotation can be compared, so nothing was found either way. Its absence is "
    "not a pass."
)


class QuoteIntegrityNotChecked(Check):
    """Stands in for QuoteIntegrityCheck under D. Runs nothing; reports NOT CHECKED."""

    check_class = CheckClass.QUOTE_INTEGRITY

    async def run(self, claims, ctx) -> CheckResult:
        return CheckResult.of([
            Finding(
                check=self.check_class,
                determination=Determination.UNVERIFIED,
                reached=False,
                summary=D_QUOTE_SUMMARY,
                basis=D_QUOTE_BASIS,
            )
        ])


class RemoteLookupGate:
    """`SubmissionGate.verify`, plus quotation integrity in `checks_not_run`."""

    def __init__(self, gate: SubmissionGate) -> None:
        self.gate = gate

    async def verify(self, request: VerificationRequest) -> VerificationVerdict:
        verdict = await self.gate.verify(request)
        if CheckClass.QUOTE_INTEGRITY in verdict.checks_not_run:
            return verdict
        return verdict.model_copy(
            update={"checks_not_run": [*verdict.checks_not_run, CheckClass.QUOTE_INTEGRITY]}
        )


def build_remote_gate(
    source: RemoteLookupSource,
    *,
    verifier: Verifier,
    audit: AuditLog,
    statutes=None,
    not_checked=None,
) -> RemoteLookupGate:
    registry = default_registry()
    registry.register(QuoteIntegrityNotChecked())
    return RemoteLookupGate(
        SubmissionGate(
            registry=registry,
            ground_truth=source,
            verifier=verifier,
            audit=audit,
            statutes=statutes,
            not_checked=not_checked,
        )
    )


__all__ = [
    "D_QUOTE_BASIS",
    "D_QUOTE_SUMMARY",
    "QuoteIntegrityNotChecked",
    "RemoteLookupGate",
    "build_remote_gate",
]
