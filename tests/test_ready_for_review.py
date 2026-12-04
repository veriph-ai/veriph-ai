"""READY_FOR_REVIEW: a clean run whose only gaps are checks that did not run.

The owner ruled on 2026-12-01 that a clean full run must not read WARNING, an alarm,
because the holding check does not run in this release. A row the gate writes for a
check that did not run is marked `not_performed`; when those rows are the only gap,
the run reads READY_FOR_REVIEW, exit 3. A real unverified result, a warning flag and
a blocking flag read as before.

Pinned here:
  * the status rule, as a truth table over hand-made findings;
  * the schema accepts the marker only on an unreached UNVERIFIED row;
  * the gate marks exactly the rows for a check not checked in this release, for no
    model, and for the network off; a missing key for a chosen model is not marked;
  * the exit code, the lead sentence, and the lines that print beneath the status.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

import pytest
from test_gate import REAL_CITE, StubGroundTruth, _claim

from beacon import cli, netpolicy
from beacon.checks.base import Check, CheckRegistry
from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.gate import SubmissionGate
from beacon.groundtruth.courtlistener import GroundTruthSource
from beacon.provenance import AuditLog
from beacon.schema import (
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
from beacon.verification_record import STATUS_LEADS, status_line
from beacon.verifier.base import ModelTier, StubVerifier

CE = CheckClass.CITATION_EXISTENCE
HOLDING = CheckClass.HOLDING_MISREPRESENTATION
ADVERSE = CheckClass.ADVERSE_AUTHORITY_OMISSION
LEAD = (
    "The run completed and found nothing wrong in what it checks. Holdings are "
    "not checked in this release; confirm them before relying on the citations."
)


def _grounded():
    return [Authority(citation="1 U.S. 1", retrieved_from="courtlistener")]


def verified(**kw):
    return Finding(check=CE, claim_id="c1", determination=Determination.VERIFIED,
                   checked_against=_grounded(), summary="s", basis="b", **kw)


def bounded():
    return verified(bounded_negative=True)


def judged():
    return Finding(check=ADVERSE, determination=Determination.VERIFIED, mode=FindingMode.FLAG,
                   checked_against=_grounded(), summary="s", basis="b")


def flagged(severity):
    return Finding(check=CE, claim_id="c1", determination=Determination.FLAGGED,
                   severity=severity, summary="s", basis="b")


def unverified(reached=False):
    return Finding(check=CE, claim_id="c1", determination=Determination.UNVERIFIED,
                   reached=reached, summary="s", basis="b")


def not_run(check=HOLDING):
    return Finding(check=check, determination=Determination.UNVERIFIED, reached=False,
                   not_performed=True, summary="s", basis="b")


def not_applicable():
    return Finding(check=CE, determination=Determination.NOT_APPLICABLE, summary="s", basis="b")


S = GateStatus
TABLE = [
    # (other findings, marked rows, status)
    ([verified()], 1, S.READY_FOR_REVIEW),
    ([verified()], 2, S.READY_FOR_REVIEW),
    ([verified()], 0, S.PASSED),
    ([bounded()], 1, S.READY_FOR_REVIEW),
    ([bounded()], 0, S.PASSED_BOUNDED),
    ([verified(), judged()], 1, S.READY_FOR_REVIEW),
    ([verified(), judged()], 0, S.NOT_FLAGGED),
    ([verified(), flagged(Severity.ADVISORY)], 1, S.READY_FOR_REVIEW),
    ([verified(), flagged(Severity.ADVISORY)], 0, S.NOT_FLAGGED),
    ([verified(), unverified(reached=False)], 1, S.WARNING),
    ([verified(), unverified(reached=True)], 1, S.WARNING),
    ([verified(), flagged(Severity.WARNING)], 1, S.WARNING),
    ([verified(), flagged(Severity.BLOCKING)], 1, S.BLOCKED),
    ([verified(), unverified(), flagged(Severity.BLOCKING)], 1, S.BLOCKED),
    ([not_applicable()], 1, S.NOTHING_VERIFIED),
    ([], 1, S.NOTHING_VERIFIED),
    ([not_applicable()], 0, S.NOTHING_VERIFIED),
]


@pytest.mark.parametrize(("others", "marked", "want"), TABLE)
def test_the_status_rule(others, marked, want):
    findings = others + [not_run(HOLDING), not_run(ADVERSE)][:marked]
    assert VerificationVerdict.status_for(findings) is want
    # Order must not matter.
    assert VerificationVerdict.status_for(list(reversed(findings))) is want


def test_a_mismatch_at_warning_severity_still_reads_warning():
    mismatch = Finding(check=CE, claim_id="c1", determination=Determination.VERIFIED_WITH_MISMATCH,
                       severity=Severity.WARNING, checked_against=_grounded(),
                       summary="s", basis="b")
    assert VerificationVerdict.status_for([mismatch, not_run()]) is S.WARNING


def test_an_unmarked_unreached_row_is_a_real_gap():
    """The rule reads the marker, never `reached`: an UNREACHED lookup keeps WARNING."""
    assert VerificationVerdict.status_for([verified(), unverified(reached=False)]) is S.WARNING


@pytest.mark.parametrize(
    "kw",
    [
        dict(determination=Determination.VERIFIED, checked_against=_grounded()),
        dict(determination=Determination.UNVERIFIED, reached=True),
        dict(determination=Determination.UNVERIFIED, reached=None),
        dict(determination=Determination.NOT_APPLICABLE),
        dict(determination=Determination.FLAGGED, severity=Severity.WARNING),
    ],
)
def test_the_schema_refuses_the_marker_anywhere_but_an_unreached_unverified_row(kw):
    with pytest.raises(ValueError, match="not_performed"):
        Finding(check=CE, not_performed=True, summary="s", basis="b", **kw)


def test_the_marker_defaults_to_false():
    assert unverified().not_performed is False


def test_status_of_what_ran_sets_the_marked_rows_aside():
    v = VerificationVerdict(status=S.READY_FOR_REVIEW, findings=[bounded(), not_run()],
                            audit_event_id="e")
    assert v.status_of_what_ran is S.PASSED_BOUNDED


# --- the gate marks exactly the rows for checks that did not run -------------------


class _Reasoning(Check):
    """A reasoning-tier check that must never run in these tests."""

    check_class = ADVERSE
    tier = ModelTier.REASONING

    async def run(self, claims, ctx):
        raise AssertionError("a reasoning check ran with no model")


class _Missing(StubVerifier):
    def __init__(self, missing):
        super().__init__()
        self._missing = missing

    def credential_missing(self):
        return self._missing


def _run(missing, not_checked=frozenset()):
    registry = CheckRegistry()
    registry.register(CitationExistenceCheck())
    registry.register(_Reasoning())

    async def go():
        with tempfile.TemporaryDirectory() as d:
            gate = SubmissionGate(registry=registry, ground_truth=StubGroundTruth(),
                                  verifier=_Missing(missing), audit=AuditLog(Path(d) / "a.jsonl"),
                                  not_checked=not_checked)
            return await gate.verify(VerificationRequest(
                output_text=f"X is required. Brown v. Board, {REAL_CITE}.",
                claims=[_claim("X is required.", REAL_CITE)],
                checks=[CE, ADVERSE],
            ))

    return asyncio.run(go())


@pytest.fixture(autouse=True)
def _network_on(monkeypatch):
    monkeypatch.setenv("BEACON_NETWORK", "on")


@pytest.mark.parametrize("missing", sorted(netpolicy.NO_MODEL_SETTINGS) + [netpolicy.NETWORK_ENV])
def test_no_model_or_network_off_rows_are_marked_and_the_run_reads_ready_for_review(missing):
    v = _run(missing)
    adverse = [f for f in v.findings if f.check is ADVERSE]
    assert len(adverse) == 1 and adverse[0].not_performed is True
    assert [f.determination for f in v.findings if f.check is CE] == [Determination.VERIFIED]
    assert v.status is S.READY_FOR_REVIEW


def test_a_missing_key_for_a_chosen_model_is_not_marked_and_reads_warning():
    v = _run("ANTHROPIC_API_KEY")
    adverse = [f for f in v.findings if f.check is ADVERSE]
    assert len(adverse) == 1 and adverse[0].not_performed is False
    assert v.status is S.WARNING


def test_the_release_row_is_marked():
    registry = CheckRegistry()
    registry.register(CitationExistenceCheck())

    class _Holding(_Reasoning):
        check_class = HOLDING

    registry.register(_Holding())

    async def go():
        with tempfile.TemporaryDirectory() as d:
            gate = SubmissionGate(registry=registry, ground_truth=StubGroundTruth(),
                                  verifier=StubVerifier(), audit=AuditLog(Path(d) / "a.jsonl"))
            return await gate.verify(VerificationRequest(
                output_text=f"X is required. Brown v. Board, {REAL_CITE}.",
                claims=[_claim("X is required.", REAL_CITE)],
                checks=[CE, HOLDING],
            ))

    v = asyncio.run(go())
    rows = [f for f in v.findings if f.check is HOLDING]
    assert len(rows) == 1 and rows[0].not_performed is True
    assert v.status is S.READY_FOR_REVIEW


def test_a_check_that_was_called_and_failed_is_not_marked():
    """With a credential present the reasoning check is called, and it raises: the
    gate's error row is a real gap, unmarked, and the run reads WARNING."""
    v = _run(None)
    assert not any(f.not_performed for f in v.findings)
    assert [f.determination for f in v.findings if f.check is ADVERSE] == [Determination.UNVERIFIED]
    assert v.status is S.WARNING


# --- exit code, lead, and what prints ----------------------------------------------


def test_ready_for_review_exits_3_and_every_status_has_an_exit_code():
    assert cli.EXIT_CODES[S.READY_FOR_REVIEW] == 3
    assert set(cli.EXIT_CODES) == set(GateStatus)


def test_the_lead_is_the_owner_sentence_verbatim():
    assert STATUS_LEADS[S.READY_FOR_REVIEW] == LEAD
    assert set(STATUS_LEADS) == set(GateStatus)


class _NoGroundTruth(GroundTruthSource):
    name = "test-placeholder"

    async def resolve(self, citation, **kwargs):
        raise AssertionError("no check should resolve in this test")


def _cli(monkeypatch, tmp_path, verdict):
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "a.jsonl"))
    doc = tmp_path / "d.txt"
    doc.write_text("Some text.", encoding="utf-8")

    async def fixed(self, request):
        return verdict

    monkeypatch.setattr(SubmissionGate, "verify", fixed)
    monkeypatch.setattr(cli, "shipped_source", lambda *a, **k: (_NoGroundTruth(), {"statement": ""}))
    return asyncio.run(cli.check(doc, None, None))


def test_the_cli_prints_the_status_and_exits_3(monkeypatch, tmp_path, capsys):
    v = VerificationVerdict(status=S.READY_FOR_REVIEW, findings=[verified(), not_run()],
                            citations_extracted=1, audit_event_id="e")
    code = _cli(monkeypatch, tmp_path, v)
    out = capsys.readouterr().out
    assert code == 3
    assert out.splitlines()[0] == "STATUS: READY_FOR_REVIEW" == status_line(v)


@pytest.mark.parametrize(
    ("others", "line"),
    [
        ([bounded()], "Clean, but bounded"),
        ([verified(), judged()], "Not flagged, not decided"),
    ],
)
def test_the_line_for_what_ran_still_prints_under_ready_for_review(
    monkeypatch, tmp_path, capsys, others, line
):
    findings = others + [not_run()]
    v = VerificationVerdict(status=VerificationVerdict.status_for(findings), findings=findings,
                            citations_extracted=1, audit_event_id="e")
    assert v.status is S.READY_FOR_REVIEW
    _cli(monkeypatch, tmp_path, v)
    assert line in capsys.readouterr().out


def test_the_readme_lists_the_status_with_its_exit_code_and_sentence():
    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
    assert f"- **READY_FOR_REVIEW** (exit code 3): {LEAD}" in readme
    assert "reads READY_FOR_REVIEW at best, never PASSED" in readme
    assert "reads WARNING at best" not in readme


def test_the_mcp_status_list_names_every_value():
    """The `verify_filing` description's list of statuses, read as that sentence alone:
    a value named elsewhere in the description does not count as listed."""
    from test_mcp_descriptions_are_true import _tool_descriptions

    desc = " ".join(_tool_descriptions()["verify_filing"].split())
    rest = desc.split("Returns a status of ", 1)[1]
    assert "plus a " in rest
    listed = rest.split("plus a ", 1)[0]
    for value in GateStatus:
        assert value.value in listed, value.value
