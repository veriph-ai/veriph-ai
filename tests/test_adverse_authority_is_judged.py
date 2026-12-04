"""Adverse-authority is FLAG mode.

Every verdict the check reaches is the verifier's judgment on retrieved opinion
text. It carried DECIDE by inheritance until the Morneault capture showed a
bounded absence a model had judged carrying the decided mode. Under FLAG a clean
bounded negative reads NOT_FLAGGED at run level
and never PASSED_BOUNDED — and where UNVERIFIED disclosures ride beside it, as
they do in every adverse-authority run today, the run reads WARNING either way.
The last test reads the committed capture so that sentence is pinned to the
artifact rather than asserted.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.schema import (
    Authority,
    CheckClass,
    Determination,
    Finding,
    FindingMode,
    GateStatus,
    VerificationVerdict,
)

GROUNDED = Authority(citation="465 U.S. 783", case_name="Calder v. Jones", year=1984, retrieved_from="courtlistener")
CAPTURE = Path(__file__).resolve().parent.parent / "evals" / "captures" / "morneault-beats-1-and-4.json"


def _bounded(mode: FindingMode) -> Finding:
    return Finding(
        check=CheckClass.ADVERSE_AUTHORITY_OMISSION,
        claim_id="c1",
        determination=Determination.VERIFIED,
        mode=mode,
        summary="No binding adverse authority found in 3 candidates examined",
        basis="b",
        checked_against=[GROUNDED],
        bounded_negative=True,
    )


def test_the_check_is_flag_mode() -> None:
    assert AdverseAuthorityOmissionCheck.mode is FindingMode.FLAG
    assert AdverseAuthorityOmissionCheck().mode is FindingMode.FLAG


def test_a_judged_bounded_negative_reads_not_flagged_never_passed_bounded() -> None:
    assert VerificationVerdict.status_for([_bounded(FindingMode.FLAG)]) is GateStatus.NOT_FLAGGED


def test_positive_control_the_same_finding_decided_reads_passed_bounded() -> None:
    """The mode is the only difference, so the mode is what moves the status."""
    assert VerificationVerdict.status_for([_bounded(FindingMode.DECIDE)]) is GateStatus.PASSED_BOUNDED


def test_the_demo_capture_beat_4_reads_warning_under_either_mode() -> None:
    """Beat 4 of the committed capture carries five UNVERIFIED disclosures beside
    its bounded negative; WARNING outranks NOT_FLAGGED and PASSED_BOUNDED alike,
    so the mode does not change what the demo's beat 4 reads."""
    if not (Path(__file__).resolve().parents[1] / "evals").is_dir():
        pytest.skip("evals/ is not in this tree (a release)")
    beat = json.loads(CAPTURE.read_text())["beats"]["4"]
    assert beat["status"] == "warning", "the artifact this test is pinned to"
    dets = [f["determination"] for f in beat["findings"]]
    assert dets.count("verified") == 1 and dets.count("unverified") == 5, dets
    for mode in (FindingMode.FLAG, FindingMode.DECIDE):
        findings = [
            Finding(
                check=CheckClass.ADVERSE_AUTHORITY_OMISSION,
                claim_id="c1",
                determination=Determination(f["determination"]),
                mode=mode,
                summary=f["summary"],
                basis="b",
                checked_against=[GROUNDED] if f["determination"] == "verified" else [],
                bounded_negative=bool(f.get("bounded_negative")),
            )
            for f in beat["findings"]
        ]
        assert VerificationVerdict.status_for(findings) is GateStatus.WARNING, mode
