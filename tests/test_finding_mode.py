"""FindingMode — the callable-layer spec's interface property (2026-09-05).

A caller must be able to tell, from the record alone, whether a finding was
DECIDED against the source or a model FLAGGED it. The determination values are
unchanged (the scorer's input); the mode is what every renderer reads, and a
FLAG-mode VERIFIED never renders as a confirmation.
"""
from __future__ import annotations

from beacon.checks.holding import HoldingMisrepresentationCheck
from beacon.checks.citation_date import CitationDateCheck
from beacon.internal_summary import _finding_block as summary_block
from beacon.schema import (
    Authority, CheckClass, Determination, Finding, FindingMode, GateStatus, Severity, VerificationVerdict,
)
from beacon.verification_record import _finding_block as record_block

GROUNDED = [Authority(citation="978 F.3d 842", case_name="A v. B", year=2020, retrieved_from="courtlistener")]


def _verified(mode: FindingMode) -> Finding:
    return Finding(check=CheckClass.HOLDING_MISREPRESENTATION if mode is FindingMode.FLAG else CheckClass.CITATION_EXISTENCE,
                   claim_id="c1", determination=Determination.VERIFIED, mode=mode, summary="s", basis="b",
                   checked_against=GROUNDED)


def test_mode_defaults_to_decide_so_every_existing_check_is_unchanged():
    assert Finding(check=CheckClass.CITATION_DATE, claim_id="c", determination=Determination.UNVERIFIED,
                   summary="s", basis="b").mode is FindingMode.DECIDE


def test_the_holding_check_declares_flag_and_its_abstentions_carry_it():
    assert HoldingMisrepresentationCheck.mode is FindingMode.FLAG
    assert CitationDateCheck.mode is FindingMode.DECIDE
    f = HoldingMisrepresentationCheck()._unverified("no text", claim_id="c", reached=False)
    assert f.mode is FindingMode.FLAG, "helpers stamp the check's mode, so abstentions carry it too"


def test_a_flag_mode_verified_never_renders_as_a_confirmation_in_either_document():
    judged = _verified(FindingMode.FLAG)
    for block in (record_block, summary_block):
        head = block(judged)[0]
        assert head.startswith("**FLAG · NOT FLAGGED (model-judged)**"), head
        assert "VERIFIED" not in head


def test_a_decide_mode_verified_still_renders_verified():
    """⭐ POSITIVE CONTROL: the renderer distinguishes, it does not blanket."""
    decided = _verified(FindingMode.DECIDE)
    for block in (record_block, summary_block):
        assert block(decided)[0].startswith("**DECIDE · VERIFIED**")


def test_the_mcp_response_shows_not_flagged_and_keeps_the_schema_value_beneath():
    from beacon.mcp_server import _render
    v = VerificationVerdict(status=GateStatus.PASSED, findings=[_verified(FindingMode.FLAG), _verified(FindingMode.DECIDE)],
                            conflict_log=[], audit_event_id="t")
    views = {f["check"]: f for f in _render(v)["findings"]}
    judged = views["holding_misrepresentation"]; decided = views["citation_existence"]
    assert judged["determination"] == "not_flagged" and judged["mode"] == "flag" and judged["schema_determination"] == "verified"
    assert decided["determination"] == "verified" and decided["mode"] == "decide" and "schema_determination" not in decided


def test_verified_counts_include_decided_findings_only():
    from beacon.mcp_server import _summarise
    v = VerificationVerdict(status=GateStatus.PASSED, findings=[_verified(FindingMode.FLAG), _verified(FindingMode.DECIDE)],
                            conflict_log=[], audit_event_id="t")
    assert len(v.verified) == 2 and len(v.decided_verified) == 1 and len(v.judged) == 1
    s = _summarise(v)
    assert "1 finding(s) verified" in s and "1 finding(s) model-judged" in s


def test_the_coverage_statement_carries_the_mapping():
    from beacon.coverage import COVERAGE
    claim = next(c for c in COVERAGE if c.subject.startswith("Model-judged"))
    assert "NOT FLAGGED" in claim.statement and "DECIDE-mode findings only" in claim.statement


def test_every_explicit_finding_in_holding_carries_the_stamp():
    """Kills the mutation that deletes one `mode=self.mode`: a site falling
    back to the DECIDE default renders a model's verdict as a deterministic
    one, and no rendering test reaches every site. Read as code, not text —
    a docstring mentioning Finding( is not a site."""
    import ast
    from pathlib import Path

    import beacon.checks.holding as holding_module

    tree = ast.parse(Path(holding_module.__file__).read_text(encoding="utf-8"))
    sites = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "Finding"
    ]
    # 4 since K1 (2026-09-28): the identity_ambiguous withholding, stamped.
    # 5 since (d1) (2026-10-04): the no-name-compared withholding, stamped.
    assert len(sites) == 5, "positive control: the five explicit sites — extend this if one is added, and stamp it"
    for call in sites:
        kw = {k.arg: k.value for k in call.keywords}
        assert "mode" in kw, f"Finding( at holding.py:{call.lineno} carries no mode"
        v = kw["mode"]
        assert (isinstance(v, ast.Attribute) and v.attr == "mode"
                and isinstance(v.value, ast.Name) and v.value.id == "self"), \
            f"holding.py:{call.lineno} stamps something other than self.mode"


async def test_a_flagged_holding_finding_built_through_the_check_is_model_judged(tmp_path):
    """Through the check, not a hand-built Finding: the verifier says
    OVERSTATED, the check reaches its FLAGGED site, and both documents render
    the result as model-judged."""
    from test_gate import REAL_CITE, StubGroundTruth, _claim, _gate

    from beacon.schema import VerificationRequest
    from beacon.verifier.base import Adjudication, StubVerifier

    verifier = StubVerifier(default=Adjudication(answer="OVERSTATED", reasoning="narrower than asserted"))
    verdict = await _gate(tmp_path, StubGroundTruth(), verifier).verify(
        VerificationRequest(
            output_text="X is always required. Brown v. Board of Education, 347 U.S. 483.",
            claims=[_claim("X is always required.", REAL_CITE)],
            checks=[CheckClass.HOLDING_MISREPRESENTATION],
        )
    )
    [f] = verdict.flagged
    assert f.determination is Determination.FLAGGED
    assert f.mode is FindingMode.FLAG
    # G2 (schema 0.3.0): a holding FLAGGED is a review prompt and never reads
    # FLAGGED to a person; the determination beneath is unchanged.
    assert f.is_for_review
    for block in (summary_block(f), record_block(f)):
        text = "\n".join(block)
        assert "FOR REVIEW (model-judged)" in text
        assert "FLAGGED" not in text
