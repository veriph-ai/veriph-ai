"""The gate fails closed on a dimension it never heard from.

🔴 Measured 2026-09-11: one
VERIFIED `citation_existence` finding, with `quote_integrity` and `holding_misrepresentation`
emitting nothing whatsoever, returned `passed` — the IDENTICAL value a fully-covered run returns,
with no field in the status to tell them apart. So the missing coverage was not merely unenforced;
it was invisible to every caller downstream.

The acceptance control is the one whose absence let `QuoteIntegrityCheck` ship registered nowhere
on 2026-08-10: **remove a check from the registry and assert the gate stops.**

⚠️ And the condition that makes it a real control rather than a restatement: the removal must
produce SILENCE, not an exception. The error path at `gate.py` has ALWAYS appended an UNVERIFIED
finding for a check that raised, so a control satisfied by an exception proves something that was
already true. That is the vacuous-probe shape — a probe planted where it cannot travel.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from beacon.checks.base import CheckRegistry
from beacon.gate import CITE_CHECK_ARENA, SubmissionGate, default_registry
from beacon.groundtruth.courtlistener import GroundTruthSource, Resolution
from beacon.provenance import AuditLog
from beacon.schema import (
    Authority,
    CheckClass,
    Determination,
    Finding,
    GateStatus,
    VerificationRequest,
)
from beacon.verifier.base import StubVerifier

BRIEF = "The rule is settled. See Jones v. Buchanan, 325 F.3d 520, 527 (4th Cir. 2003)."


class _LocalSource(GroundTruthSource):
    """The one opinion BRIEF cites, held locally. These tests are about which checks emit,
    not about lookups; `CourtListenerSource()` here made the suite call the live service,
    and a run hung six hours on an open connection (2026-10-16)."""

    name = "local-fake"
    TEXT = ("The question presented is whether the officers' entry was reasonable. We hold that it "
            "was not, because no exigency was shown and the record admits no other reading. " * 8)

    async def resolve(self, citation: str, *, need_text: bool = False,
                      asserted_name: str | None = None) -> Resolution:
        if citation.replace(" ", "") != "325F.3d520":
            return Resolution(found=False, unavailable_reason=f"no opinion matched citation {citation!r}")
        return Resolution(
            found=True,
            authority=Authority(citation="325 F.3d 520", case_name="Jones v. Buchanan",
                                court="United States Court of Appeals for the Fourth Circuit",
                                year=2003, retrieved_from="local-fake"),
            full_text=self.TEXT if need_text else None,
            name_confirmed=True,
        )

    async def search(self, query: str, *, jurisdiction: str | None = None, limit: int = 10) -> list[Authority]:
        # Defined so `supports_search` is true, as it is for the live source: a source that cannot
        # search makes the adverse check report a skip, which is not a legitimate nothing.
        return []


def _verify(registry: CheckRegistry, text: str = BRIEF):
    async def go():
        with tempfile.TemporaryDirectory() as d:
            gate = SubmissionGate(
                registry=registry,
                ground_truth=_LocalSource(),
                verifier=StubVerifier(),
                audit=AuditLog(Path(d) / "a.jsonl"),
                # The status rule, for the check set as built. In the release
                # the holding row makes every run WARNING at best;
                # test_holding_not_checked_this_release.py pins that.
                not_checked=frozenset(),
            )
            return await gate.verify(VerificationRequest(output_text=text, checks=None))

    return asyncio.run(go())


# --- the declared arena -------------------------------------------------------


def test_the_arena_is_DECLARED_not_derived_from_what_is_registered() -> None:
    """🔑 If `expected` were derived from `_checks`, an unregistered check would not be EXPECTED
    either, and the silence post-condition would pass it in silence. That is the 2026-08-10 failure
    exactly. The declaration and the registrations must be able to DISAGREE."""
    r = default_registry()
    assert r.expected() == CITE_CHECK_ARENA
    assert set(map(str, CITE_CHECK_ARENA)) == set(r.state()["registered"]), (
        "declared and registered disagree — that IS the finding, not a test bug"
    )
    # The declaration survives removal; that is the whole property.
    r._checks.pop(CheckClass.QUOTE_INTEGRITY)
    assert CheckClass.QUOTE_INTEGRITY in r.expected()


# --- the acceptance control ---------------------------------------------------


def test_REMOVING_A_CHECK_STOPS_THE_GATE() -> None:
    """The control whose absence let QuoteIntegrityCheck ship registered nowhere."""
    r = default_registry()
    r._checks.pop(CheckClass.QUOTE_INTEGRITY)
    verdict = _verify(r)
    assert verdict.status is not GateStatus.PASSED
    assert verdict.status is GateStatus.WARNING
    silent = [
        f for f in verdict.findings
        if f.check is CheckClass.QUOTE_INTEGRITY
        and f.determination is Determination.UNVERIFIED
    ]
    assert silent, "the removed dimension produced no finding naming it"
    assert "produced no finding at all" in silent[0].summary


def test_the_control_fires_on_SILENCE_and_not_on_an_exception() -> None:
    """⚠️ Rule 2, and the condition that stops this control being vacuous.

    A check that RAISES was already fail-closed before today. If the removal above worked by
    raising, this control would prove the old behavior and nothing about the new one. So: assert
    the run completed WITHOUT any check erroring.
    """
    r = default_registry()
    r._checks.pop(CheckClass.QUOTE_INTEGRITY)
    verdict = _verify(r)
    errored = [f for f in verdict.findings if "failed to complete" in (f.summary or "")]
    assert not errored, f"the control was satisfied by the error path, not by silence: {errored}"


def test_the_other_direction_restored_the_gate_does_not_stop() -> None:
    """The other half of rule 2. A control that fires on everything is not a control."""
    verdict = _verify(default_registry())
    unheard = [
        f for f in verdict.findings if "produced no finding at all" in (f.summary or "")
    ]
    assert not unheard, f"a fully-registered arena reported silence: {unheard}"


# --- a legitimate nothing must not cry wolf -----------------------------------


def test_a_brief_with_nothing_to_check_declares_it_rather_than_going_silent() -> None:
    """🔑 A brief that genuinely has nothing to check must NOT fail — it produces a
    surfaced NOT_APPLICABLE and the run completes. The gate fires on silence, never on a
    legitimate nothing.

    ⚠️ Not hypothetical. The first build of the post-condition returned five UNVERIFIED findings on
    an empty document, because five checks had nothing to say and said nothing.
    """
    verdict = _verify(default_registry(), text="Grant the motion.")
    by_check = {f.check: f for f in verdict.findings}
    for c in (CheckClass.CITATION_EXISTENCE, CheckClass.QUOTE_INTEGRITY,
              CheckClass.HOLDING_MISREPRESENTATION, CheckClass.CITATION_DATE):
        assert c in by_check, f"{c} went silent on a document with nothing to examine"
        assert by_check[c].determination is Determination.NOT_APPLICABLE
        assert len(by_check[c].basis) > 40, "a declared nothing must say WHY, not just that"


def test_unheard_ignores_a_dimension_that_DID_emit() -> None:
    """The registry-level unit, both directions."""
    r = CheckRegistry(expected=[CheckClass.QUOTE_INTEGRITY, CheckClass.CITATION_EXISTENCE])
    heard = Finding(
        check=CheckClass.QUOTE_INTEGRITY, claim_id="c1",
        determination=Determination.NOT_APPLICABLE,
        summary="nothing to examine", basis="no quotation was extracted",
    )
    assert r.unheard([heard]) == [CheckClass.CITATION_EXISTENCE]
    assert r.unheard([]) == sorted(
        [CheckClass.CITATION_EXISTENCE, CheckClass.QUOTE_INTEGRITY], key=str
    )


def test_an_empty_declaration_changes_nothing() -> None:
    """Back-compatibility: a registry composed without a declaration expects nothing of a run."""
    r = CheckRegistry()
    assert r.expected() == frozenset()
    assert r.unheard([]) == []


# --- the residual is PUBLISHED, with a date -----------------------------------


def test_the_claim_granularity_residual_is_published_with_a_trigger_and_a_date() -> None:
    """⚠️ Run-level leaves absence a legal state at CLAIM granularity. That gap is honest, which is
    exactly why it needs a date: a limitation that is correct generates no pressure to revisit it.

    Same treatment as the quotation check's 22% corpus class, and the same backstop date on
    purpose, so the two produce ONE review rather than two.
    """
    from beacon.coverage import COVERAGE, CoverageStatus, render_statement

    claim = next(c for c in COVERAGE if "Silence from a check" in c.subject)
    assert claim.status is CoverageStatus.PARTIAL
    s = claim.statement
    assert "per RUN, not per CLAIM" in s
    assert "49 of 50" in s, "state the residual concretely; a reader cannot act on an abstraction"
    assert "DEFERRED, not accepted" in s
    assert "2026-12-01" in s, "the backstop is what stops this being revisited never"
    assert "Silence from a check" in render_statement(), "the claim must REACH the statement"


# --- the two nothings, end to end ---------------------------------------------


def _verify_j(text: str, jurisdiction: str):
    from beacon.schema import MatterContext

    async def go():
        with tempfile.TemporaryDirectory() as d:
            gate = SubmissionGate(
                registry=default_registry(),
                ground_truth=_LocalSource(),
                verifier=StubVerifier(),
                audit=AuditLog(Path(d) / "a.jsonl"),
                # The status rule, for the check set as built. In the release
                # the holding row makes every run WARNING at best;
                # test_holding_not_checked_this_release.py pins that.
                not_checked=frozenset(),
            )
            return await gate.verify(
                VerificationRequest(
                    output_text=text, checks=None,
                    context=MatterContext(jurisdiction=jurisdiction),
                )
            )

    return asyncio.run(go())


def test_a_run_of_only_legitimate_nothings_is_NOTHING_VERIFIED() -> None:
    """⭐ The status means what its name says.

    A document where every dimension legitimately has nothing to examine has verified nothing.
    `passed` would be the lie we spent the day removing, and `warning` would be cry-wolf.

    ⚠️ `scotus` and not `ca9`: a federal circuit carries a standing state-law coverage
    limitation that fires on every run, which is a REAL limitation and correctly demotes.
    """
    verdict = _verify_j("Grant the motion.", "scotus")
    assert verdict.status is GateStatus.NOTHING_VERIFIED
    unverified = [f for f in verdict.findings if f.determination is Determination.UNVERIFIED]
    assert not unverified, f"a legitimate nothing demoted the run: {[f.summary for f in unverified]}"


def test_the_same_string_no_longer_means_two_things() -> None:
    """🔴 The clearest case: `adverse_authority` reported "no
    positions searched" as UNVERIFIED whether the document advanced NO positions (a legitimate
    nothing) or advanced them and had none searched (a real gap). Which one it is depends on a
    fact the check already held and was not consulting.
    """
    from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck

    src = Path(AdverseAuthorityOmissionCheck.__module__.replace(".", "/") + ".py")
    text = (Path("src") / src).read_text(encoding="utf-8")
    assert "if not claims_in_document:" in text
    assert "declared NOTHING TO EXAMINE, not a search that failed" in text
    # The genuine-gap half now states its counted causes instead of
    # "The document advances positions ... see any accompanying finding", which was
    # false when every claim was a bare citation. The split itself is unchanged.
    assert "The document carries {claims_in_document} claim(s), but NONE was" in text
    # The jurisdiction is COVERED here, so an uncovered-forum UNVERIFIED cannot mask the result.
    from beacon.jurisdiction import binding_courts
    assert binding_courts("scotus").covered, "the positive control: this test needs a covered forum"
