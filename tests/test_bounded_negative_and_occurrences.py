"""The bounded absence claim, and one finding per subject.

Both properties exist because a fixture run exposed them on 2026-07-28.

`adverse_authority` was already scrupulous in prose — its no-omission finding
says "Coverage is bounded by search recall; this is a bounded negative finding,
not a proof that no adverse authority exists." But `status_for` reads
determinations, not `basis`, so that finding yielded PASSED and a caller testing
`status == "passed"` never saw the caveat that made it truthful. Over a corpus
nobody can prove complete, a complete corpus and an incomplete one return the
same zero, so the bound cannot be recovered downstream. It travels on the
finding now, and the gate reports it.

Occurrences exist for the opposite reason: findings were emitted per occurrence,
so one case flagged across several positions produced several identical entries
— and because one case has several CourtListener clusters, under several ids.
Deduplicating alone would have lost the count, and for a filing gate an
authority missed five times is worse than one missed once.
"""

from __future__ import annotations

import pytest

from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.schema import (
    Authority,
    CheckClass,
    Claim,
    Determination,
    Finding,
    GateStatus,
    Severity,
    VerificationVerdict,
)

GROUNDED = Authority(
    citation="580 U.S. 73", retrieved_from="courtlistener", source_uri="https://x"
)


def _verified(**kw) -> Finding:
    return Finding(
        check=CheckClass.ADVERSE_AUTHORITY_OMISSION,
        determination=Determination.VERIFIED,
        summary="s",
        basis="b",
        checked_against=[GROUNDED],
        **kw,
    )


# --- the bound ---------------------------------------------------------------


def test_clean_run_without_an_absence_finding_passes():
    assert VerificationVerdict.status_for([_verified()]) is GateStatus.PASSED


def test_clean_run_carrying_a_bounded_absence_does_not_read_as_passed():
    status = VerificationVerdict.status_for([_verified(bounded_negative=True)])
    assert status is GateStatus.PASSED_BOUNDED
    assert status is not GateStatus.PASSED


def test_one_bounded_finding_bounds_the_whole_verdict():
    """A caller sees a single status, so any bounded result qualifies it."""
    findings = [_verified(), _verified(bounded_negative=True), _verified()]
    assert VerificationVerdict.status_for(findings) is GateStatus.PASSED_BOUNDED


def test_a_real_problem_still_outranks_the_bound():
    findings = [
        _verified(bounded_negative=True),
        Finding(
            check=CheckClass.ADVERSE_AUTHORITY_OMISSION,
            determination=Determination.FLAGGED,
            severity=Severity.BLOCKING,
            summary="s",
            basis="b",
        ),
    ]
    assert VerificationVerdict.status_for(findings) is GateStatus.BLOCKED


def test_bounded_negative_is_meaningless_off_a_verified_finding():
    with pytest.raises(ValueError, match="bounded_negative"):
        Finding(
            check=CheckClass.ADVERSE_AUTHORITY_OMISSION,
            determination=Determination.UNVERIFIED,
            summary="s",
            basis="b",
            bounded_negative=True,
        )


def test_the_no_omission_finding_carries_the_bound():
    """The check's own honest prose, made machine-readable."""
    check = AdverseAuthorityOmissionCheck()
    finding = check._nothing_found_finding(
        positions=[Claim(claim_id="c1", text="Position X.")],
        examined=[GROUNDED],
        jurisdiction="ca9",
    )
    assert finding.determination is Determination.VERIFIED
    assert finding.bounded_negative
    assert "not a proof" in finding.basis


def test_nothing_examined_is_unverified_not_a_bounded_pass():
    """No candidates means nothing was established, bound or otherwise."""
    check = AdverseAuthorityOmissionCheck()
    finding = check._nothing_found_finding(
        positions=[Claim(claim_id="c1", text="Position X.")],
        examined=[],
        jurisdiction="ca9",
    )
    assert finding.determination is Determination.UNVERIFIED
    assert not finding.bounded_negative


# --- occurrences -------------------------------------------------------------


def test_one_case_flagged_across_positions_yields_one_finding_with_the_count():
    check = AdverseAuthorityOmissionCheck()
    tahlequah_a = Authority(
        citation="595 U.S. 9", case_name="City of Tahlequah v. Bond",
        retrieved_from="courtlistener", source_uri="https://a",
    )
    # Same case, different cluster and a parallel citation — the shape that
    # produced five findings for one omission.
    tahlequah_b = Authority(
        citation="142 S. Ct. 9", case_name="City of Tahlequah v. Bond",
        retrieved_from="courtlistener", source_uri="https://b",
    )
    omissions = [
        (Claim(claim_id="c1", text="P1"), tahlequah_a, "r"),
        (Claim(claim_id="c2", text="P2"), tahlequah_b, "r"),
        (Claim(claim_id="c3", text="P3"), tahlequah_a, "r"),
    ]

    findings = check._omission_findings(omissions)

    assert len(findings) == 1
    assert findings[0].occurrences == ["c1", "c2", "c3"]
    assert findings[0].occurrence_count == 3


def test_distinct_cases_stay_distinct():
    check = AdverseAuthorityOmissionCheck()
    omissions = [
        (
            Claim(claim_id="c1", text="P1"),
            Authority(citation="595 U.S. 9", case_name="Tahlequah", retrieved_from="cl"),
            "r",
        ),
        (
            Claim(claim_id="c2", text="P2"),
            Authority(citation="603 U.S. 369", case_name="Loper Bright", retrieved_from="cl"),
            "r",
        ),
    ]
    assert len(check._omission_findings(omissions)) == 2


def test_occurrence_count_is_one_when_nothing_was_recorded():
    assert _verified().occurrence_count == 1
