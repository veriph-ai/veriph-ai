"""`checks_not_run` — the notice that a check's silence is not a pass.

🔴 THIS FILE EXISTS BECAUSE THE NOTICE HAD NO TEST AT ALL. It is one of the
few outputs whose whole job is to stop an absence being read as a pass, and
nothing exercised it until a real collision was found by hand.

The collision: `citation_date` began emitting a run-level UNVERIFIED finding
disclosing which citations it could not check against their reporter series.
`_render` identified not-run checks by SHAPE — run-level plus UNVERIFIED — so
the same run reported the check as not run, under a notice saying its absence
was not a pass, while carrying a FLAGGED date finding in the very list beside
it. A disclosure of PARTIAL coverage was read as TOTAL absence.

⭐ THE FIX IS A POSITIVE MARKER, NOT A BETTER INFERENCE. The gate now records a
check it skipped in `VerificationVerdict.checks_not_run`, and `_render` reads
that field and nothing else. These tests therefore set the field the way the
gate does (a stated correction to the "do not weaken a test" rule —
each test keeps its question); the gate-side behaviour is tested against real
runs in `test_mcp_checks_not_run_from_gate.py`.
"""

from __future__ import annotations

from beacon.mcp_server import _render
from beacon.schema import (
    CheckClass,
    Determination,
    Finding,
    Severity,
    GateStatus,
    VerificationVerdict,
)


def _verdict(
    findings: list[Finding],
    checks_not_run: list[CheckClass] | None = None,
) -> VerificationVerdict:
    return VerificationVerdict(
        status=GateStatus.WARNING,
        findings=findings,
        conflict_log=[],
        checks_not_run=checks_not_run or [],
        audit_event_id="test",
    )


def _run_level(check: CheckClass, summary: str) -> Finding:
    return Finding(
        check=check, claim_id=None, determination=Determination.UNVERIFIED,
        summary=summary, basis="b",
    )


def _per_claim(check: CheckClass, determination: Determination) -> Finding:
    return Finding(
        check=check, claim_id="c1", determination=determination,
        severity=Severity.WARNING if determination is Determination.FLAGGED else None,
        summary="s", basis="b", about_citation="410 U.S. 113",
    )


# ---------------------------------------------------- the positive control

def test_a_check_that_produced_nothing_else_is_reported_as_not_run():
    """⭐ WITHOUT THIS, THE TEST BELOW PROVES NOTHING.

    A guard that suppresses everything would pass a "not reported" assertion
    perfectly. This is the arm that shows the notice still fires on the case it
    was built for: the gate recorded a check it skipped, and that record
    reaches the caller. The check also emitted the run-level finding it
    accompanies.
    """
    out = _render(_verdict(
        [_run_level(CheckClass.ADVERSE_AUTHORITY_OMISSION, "not available")],
        checks_not_run=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
    ))
    assert out["checks_not_run"] == ["adverse_authority_omission"]
    # The notice's words are W1 (MCP tidy 4b).
    assert "Nothing in the findings shows that they pass" in out["not_run_notice"]


# ---------------------------------------------------- the regression

def test_a_check_that_returned_verdicts_is_never_reported_as_not_run():
    """A check that produced claim-level findings RAN, whatever else it emitted.

    The gate does not put a check in `checks_not_run` merely because it also
    emitted a run-level UNVERIFIED disclosure, so the renderer has nothing to
    suppress here.
    """
    out = _render(_verdict([
        _per_claim(CheckClass.CITATION_DATE, Determination.FLAGGED),
        _run_level(CheckClass.CITATION_DATE, "1 of 2 dated citations were not checked"),
    ]))
    assert out["checks_not_run"] == []


def test_the_two_are_distinguished_within_one_verdict():
    """🔑 THE CASE THAT MATTERS, and neither test above covers it alone.

    Both shapes present at once: one check genuinely absent, another running
    and disclosing partial coverage. Reading the explicit set rather than any
    shape keeps the two apart.
    """
    out = _render(_verdict(
        [
            _per_claim(CheckClass.CITATION_DATE, Determination.FLAGGED),
            _run_level(CheckClass.CITATION_DATE, "1 of 2 dated citations were not checked"),
            _run_level(CheckClass.ADVERSE_AUTHORITY_OMISSION, "not available"),
        ],
        checks_not_run=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
    ))
    assert out["checks_not_run"] == ["adverse_authority_omission"]


def test_the_partial_coverage_note_is_still_delivered_to_the_reader():
    """⚠️ SUPPRESSING THE NOTICE MUST NOT SUPPRESS THE DISCLOSURE.

    The guard changes how the note is CLASSIFIED, not whether it is carried. If
    the fix for a mislabelled disclosure were to drop the disclosure, that
    would be the worse defect of the two.
    """
    note = _run_level(CheckClass.CITATION_DATE, "1 of 2 dated citations were not checked")
    out = _render(_verdict([_per_claim(CheckClass.CITATION_DATE, Determination.FLAGGED), note]))
    assert any(
        f.get("summary") == note.summary
        for f in out["findings"]
    ), "the coverage note must still reach the reader through findings"


# ------------------------------------- the notice is prose, so it names checks neutrally

def test_the_notice_names_checks_by_label_and_the_list_keeps_the_key():
    """The notice is read by a person, so it carries the
    neutral label. `checks_not_run` is machine data and keeps the raw key."""
    from beacon.schema import check_label

    out = _render(_verdict(
        [_run_level(CheckClass.ADVERSE_AUTHORITY_OMISSION, "not available")],
        checks_not_run=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
    ))
    assert out["checks_not_run"] == ["adverse_authority_omission"]
    assert check_label(CheckClass.ADVERSE_AUTHORITY_OMISSION) in out["not_run_notice"]
    assert "adverse_authority_omission" not in out["not_run_notice"]
    assert out["status_reason"].startswith("Nothing blocks this filing")


# ------------------------------------- the gate-level half: a real partial run
#
# The unit tests above set `checks_not_run` by hand, which is exactly what
# makes them able to isolate the renderer. They cannot show the property the
# renderer relies on END TO END: that a real check which ran with PARTIAL
# coverage reaches the caller unmarked. This one runs the gate for real.

def test_a_gate_run_with_partial_coverage_is_never_reported_not_run(tmp_path):
    """The real `CitationDateCheck`, two dated citations, one the ground truth
    resolves and one it does not.

    The check ran — it grades one date and discloses, per citation, the year
    it could not check. The gate records no skip, and the rendered response
    carries neither the key nor the label in its not-run notice.
    """
    import asyncio
    import tempfile
    from pathlib import Path

    from beacon.checks.base import CheckRegistry
    from beacon.checks.citation_date import CitationDateCheck
    from beacon.gate import SubmissionGate
    from beacon.groundtruth.courtlistener import GroundTruthSource
    from beacon.provenance import AuditLog
    from beacon.schema import Authority, Claim, MatterContext, VerificationRequest
    from beacon.verifier.base import StubVerifier

    class _HalfResolved(GroundTruthSource):
        """Resolves the first dated citation, holds nothing under the second."""

        name = "half-resolved-source"

        async def resolve(self, citation: str, *, need_text: bool = False,
                          asserted_name: str | None = None):
            from beacon.groundtruth.courtlistener import Resolution

            if citation != "471 U.S. 1":
                return Resolution(found=False, unavailable_reason=f"not held: {citation}")
            return Resolution(
                found=True,
                authority=Authority(
                    citation="471 U.S. 1",
                    case_name="Richmond Newspapers, Inc. v. Virginia",
                    court="U.S.", year=1980, retrieved_from=self.name,
                ),
                decided_year=1980,
                name_confirmed=True,
            )

    draft = Claim(
        claim_id="c1",
        text="The access was upheld. Richmond Newspapers, 471 U.S. 1; see also 999 F.3d 9 (2020).",
        cited_authorities=[
            Authority(citation="471 U.S. 1",
                      case_name="Richmond Newspapers, Inc. v. Virginia",
                      court="U.S.", year=1980, retrieved_from="half-resolved-source"),
            Authority(citation="999 F.3d 9", case_name="A Later Circle", year=2020,
                      court="9th Cir.", retrieved_from="half-resolved-source"),
        ],
    )

    async def go() -> VerificationVerdict:
        with tempfile.TemporaryDirectory() as d:
            registry = CheckRegistry()
            registry.register(CitationDateCheck())
            gate = SubmissionGate(
                registry=registry,
                ground_truth=_HalfResolved(),
                verifier=StubVerifier(),
                audit=AuditLog(Path(d) / "a.jsonl"),
            )
            return await gate.verify(VerificationRequest(
                output_text=draft.text,
                claims=[draft],
                context=MatterContext(),
                checks=[CheckClass.CITATION_DATE],
            ))

    verdict = asyncio.run(go())
    # one date graded, one disclosed as uncheckable: partial coverage, in the
    # findings, from a check that ran. Asserted BY CITATION — the graded one
    # reached a determination from the ground truth; the other was disclosed
    # as uncheckable, not merely left out.
    graded = [
        f for f in verdict.findings
        if f.about_citation == "471 U.S. 1"
        and f.determination is Determination.VERIFIED
    ]
    uncheckable = [
        f for f in verdict.findings
        if f.about_citation == "999 F.3d 9"
        and f.determination is Determination.UNVERIFIED
    ]
    assert len(graded) == 1 and graded[0].claim_id == "c1"
    assert len(uncheckable) == 1 and "could not be checked" in uncheckable[0].basis
    assert uncheckable[0].reached is False

    assert CheckClass.CITATION_DATE not in verdict.checks_not_run
    out = _render(verdict, None)
    assert "citation_date" not in out["checks_not_run"]
    assert "citation date" not in (out["not_run_notice"] or "").lower()
    # the rendered response carries both, determinations intact
    rendered_c1 = [
        f for f in out["findings"]
        if f["check"] == "citation_date" and f.get("claim_id") == "c1"
    ]
    assert any(f["determination"] == "verified" for f in rendered_c1)
    assert any(f["determination"] == "unverified" for f in rendered_c1)
