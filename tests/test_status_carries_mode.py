"""The run-level status carries the DECIDE/FLAG distinction:

  1. a mixed run — decided passes and judged passes, nothing flagged — reads
     NOT_FLAGGED, by the PASSED_BOUNDED rule (one weaker finding demotes the whole);
  2. precedence: BLOCKED > WARNING > NOTHING_VERIFIED > NOT_FLAGGED >
     PASSED_BOUNDED > PASSED.

Before schema 0.2.0 a run whose only passes were a model's judgment fell
through `status_for` to PASSED."""

from __future__ import annotations

from test_gate import REAL_CITE, StubGroundTruth, _claim, _gate

from beacon.coverage import render_statement
from beacon.schema import (
    SCHEMA_VERSION,
    Authority,
    CheckClass,
    Determination,
    Finding,
    FindingMode,
    GateStatus,
    Severity,
    VerificationRequest,
    VerificationVerdict,
)
from beacon.verifier.base import Adjudication, StubVerifier

GROUNDED = Authority(citation="978 F.3d 842", case_name="A v. B", year=2020, retrieved_from="courtlistener")


def _finding(determination=Determination.VERIFIED, *, mode=FindingMode.DECIDE, **kw) -> Finding:
    check = CheckClass.HOLDING_MISREPRESENTATION if mode is FindingMode.FLAG else CheckClass.CITATION_EXISTENCE
    return Finding(check=check, claim_id="c1", determination=determination, mode=mode,
                   summary="s", basis="b", checked_against=[GROUNDED], **kw)


DECIDED = _finding()
JUDGED = _finding(mode=FindingMode.FLAG)
status_for = VerificationVerdict.status_for


# --- the clause ---------------------------------------------------------------


def test_a_judged_only_clean_run_reads_not_flagged_never_passed():
    status = status_for([JUDGED])
    assert status is GateStatus.NOT_FLAGGED
    assert status is not GateStatus.PASSED


def test_decision_1_a_mixed_run_reads_not_flagged():
    """One judged pass demotes the whole run — the PASSED_BOUNDED rule."""
    assert status_for([DECIDED, JUDGED]) is GateStatus.NOT_FLAGGED
    assert status_for([JUDGED, DECIDED, DECIDED]) is GateStatus.NOT_FLAGGED


def test_positive_control_a_decided_only_clean_run_still_passes():
    assert status_for([DECIDED]) is GateStatus.PASSED
    assert status_for([DECIDED, DECIDED]) is GateStatus.PASSED


# --- decision 2: precedence ---------------------------------------------------


def test_a_judged_pass_beside_a_bounded_absence_reads_not_flagged():
    """Judged sits BELOW bounded: a bounded absence is a deterministic search
    with a declared limit; a judged pass is an opinion."""
    bounded = _finding(bounded_negative=True)
    assert status_for([bounded]) is GateStatus.PASSED_BOUNDED, "unchanged on its own"
    assert status_for([bounded, JUDGED]) is GateStatus.NOT_FLAGGED
    assert status_for([JUDGED, bounded]) is GateStatus.NOT_FLAGGED


def test_everything_above_not_flagged_still_wins():
    blocking = _finding(Determination.FLAGGED, mode=FindingMode.FLAG, severity=Severity.BLOCKING)
    assert status_for([JUDGED, blocking]) is GateStatus.BLOCKED
    unverified = Finding(check=CheckClass.HOLDING_MISREPRESENTATION, claim_id="c2",
                         determination=Determination.UNVERIFIED, mode=FindingMode.FLAG, summary="s", basis="b")
    assert status_for([JUDGED, unverified]) is GateStatus.WARNING
    nothing = Finding(check=CheckClass.CITATION_DATE, claim_id="c3", determination=Determination.NOT_APPLICABLE,
                      summary="s", basis="b")
    assert status_for([nothing]) is GateStatus.NOTHING_VERIFIED


# --- the property the name protects -----------------------------------------


def test_the_value_cannot_be_prefix_matched_as_passed():
    assert "passed" not in GateStatus.NOT_FLAGGED.value
    assert not str(GateStatus.NOT_FLAGGED).startswith("passed")


def test_schema_version_bumped_for_the_new_value():
    # 0.2.0 carried NOT_FLAGGED; 0.2.1 (2026-09-07) added Authority.page_continuation,
    # an additive field. The pin is a floor: the value this file exists for must
    # never be reached by a version that predates it.
    assert tuple(int(x) for x in SCHEMA_VERSION.split(".")) >= (0, 2, 0)


def test_the_coverage_statement_carries_the_precedence():
    rendered = render_statement()
    assert "NOT_FLAGGED" in rendered
    assert "BLOCKED, then WARNING, then NOTHING_VERIFIED, then NOT_FLAGGED, then PASSED_BOUNDED, then PASSED" in rendered


# --- through the gate ---------------------------------------------------------


def _supported() -> StubVerifier:
    return StubVerifier(default=Adjudication(answer="SUPPORTED", reasoning="the opinion says so"))


async def test_a_holding_pass_through_the_gate_reads_not_flagged(tmp_path):
    verdict = await _gate(tmp_path, StubGroundTruth(), _supported()).verify(
        VerificationRequest(
            output_text="X is always required. Brown v. Board of Education, 347 U.S. 483.",
            claims=[_claim("X is always required.", REAL_CITE)],
            checks=[CheckClass.HOLDING_MISREPRESENTATION],
        )
    )
    assert verdict.status is GateStatus.NOT_FLAGGED
    assert [f.mode for f in verdict.verified] == [FindingMode.FLAG]
    assert verdict.schema_version == SCHEMA_VERSION


async def test_a_mixed_run_through_the_gate_reads_not_flagged(tmp_path):
    verdict = await _gate(tmp_path, StubGroundTruth(), _supported()).verify(
        VerificationRequest(
            output_text="X is always required. Brown v. Board of Education, 347 U.S. 483.",
            claims=[_claim("X is always required.", REAL_CITE)],
            checks=[CheckClass.CITATION_EXISTENCE, CheckClass.HOLDING_MISREPRESENTATION],
        )
    )
    assert verdict.status is GateStatus.NOT_FLAGGED
    assert {f.mode for f in verdict.verified} == {FindingMode.DECIDE, FindingMode.FLAG}, "both kinds present"


async def test_positive_control_existence_alone_through_the_gate_still_passes(tmp_path):
    verdict = await _gate(tmp_path, StubGroundTruth(), _supported()).verify(
        VerificationRequest(
            output_text="X is always required. Brown v. Board of Education, 347 U.S. 483.",
            claims=[_claim("X is always required.", REAL_CITE)],
            checks=[CheckClass.CITATION_EXISTENCE],
        )
    )
    assert verdict.status is GateStatus.PASSED


# --- the command line -------------------------------------------------------


def test_the_cli_exit_code_map_covers_every_status():
    """A new GateStatus member with no exit code is a KeyError at the end of a
    run — a crash no test exercised when NOT_FLAGGED was added. The map is
    module-level so this can be asserted."""
    from beacon.cli import EXIT_CODES

    assert set(EXIT_CODES) == set(GateStatus), sorted(set(GateStatus) - set(EXIT_CODES), key=str)


def test_a_judged_only_run_does_not_exit_zero():
    """Exit 0 is the prefix-match failure in exit-code form: a CI gate must not
    read a judged-only run as a decided pass. Distinct from WARNING (3) and
    NOTHING_VERIFIED (4) too — something was examined, by a model."""
    from beacon.cli import EXIT_CODES

    assert EXIT_CODES[GateStatus.NOT_FLAGGED] == 5
    assert EXIT_CODES[GateStatus.NOT_FLAGGED] not in {EXIT_CODES[GateStatus.PASSED], EXIT_CODES[GateStatus.PASSED_BOUNDED], EXIT_CODES[GateStatus.WARNING], EXIT_CODES[GateStatus.NOTHING_VERIFIED], EXIT_CODES[GateStatus.BLOCKED]}
