"""`checks_not_run` is read from the gate, never guessed from findings.

🔴 THE OLD RENDERER INFERRED THE SET from the shape of the findings: a run-level
UNVERIFIED finding with no claim-level finding for the same check. Its own
comment called that a proxy. It was wrong in both directions:

  * a filing whose only citations are statutes emitted run-level UNVERIFIED
    rows under CITATION_EXISTENCE, so the citation check — which RAN — was
    reported as not run;
  * a check that ran a search and reported that it returned nothing emitted
    the same shape, so it too was reported as not run.

The gate now records the checks it skipped on
`VerificationVerdict.checks_not_run`, the checks mark their own whole-run
skips on `CheckResult.not_run`, and `_render` reads nothing else.
"""

from __future__ import annotations

import asyncio
import re
import tempfile
from pathlib import Path

from beacon.checks.base import Check, CheckContext, CheckRegistry, CheckResult
from beacon.gate import SubmissionGate, default_registry
from beacon.groundtruth.courtlistener import GroundTruthUnavailable, GroundTruthSource, Resolution
from beacon.mcp_server import _render
from beacon.provenance import AuditLog
from beacon.schema import (
    Authority,
    CheckClass,
    Claim,
    Finding,
    MatterContext,
    VerificationRequest,
)
from beacon.verifier.base import Adjudication, StubVerifier


class _SearchableSource(GroundTruthSource):
    """A source that can search; `search` returns nothing by default."""

    name = "test-source"

    async def resolve(self, citation: str, *, need_text: bool = False,
                      asserted_name: str | None = None) -> Resolution:
        return Resolution(found=False, unavailable_reason="not held")

    async def search(self, query: str, *, jurisdiction: str | None = None,
                     limit: int = 10) -> list[Authority]:
        return []


class _NoSearchSource(GroundTruthSource):
    """A source that cannot search — `supports_search` is False."""

    name = "no-search-source"

    async def resolve(self, citation: str, *, need_text: bool = False,
                      asserted_name: str | None = None) -> Resolution:
        return Resolution(found=False, unavailable_reason="not held")


class _FailingSearchSource(GroundTruthSource):
    """A source whose every search raises — CourtListener down, in effect."""

    name = "failing-search-source"

    async def resolve(self, citation: str, *, need_text: bool = False,
                      asserted_name: str | None = None) -> Resolution:
        return Resolution(found=False, unavailable_reason="not held")

    async def search(self, query: str, *, jurisdiction: str | None = None,
                     limit: int = 10) -> list[Authority]:
        raise GroundTruthUnavailable("the search endpoint did not answer")


class _Raises(Check):
    check_class = CheckClass.CITATION_EXISTENCE

    async def run(self, claims: list[Claim], ctx: CheckContext) -> CheckResult:
        raise RuntimeError("the input text was rejected: 'The rule is settled.'")


def _verify(
    registry: CheckRegistry,
    *,
    source: GroundTruthSource | None = None,
    text: str = "The rule is settled.",
    claims: list[Claim] | None = None,
    jurisdiction: str | None = None,
    checks: list[CheckClass] | None = None,
    verifier: StubVerifier | None = None,
):
    async def go():
        with tempfile.TemporaryDirectory() as d:
            gate = SubmissionGate(
                registry=registry,
                ground_truth=source or _SearchableSource(),
                verifier=verifier or StubVerifier(),
                audit=AuditLog(Path(d) / "a.jsonl"),
            )
            return await gate.verify(
                VerificationRequest(
                    output_text=text,
                    claims=claims or [],
                    context=MatterContext(jurisdiction=jurisdiction),
                    checks=checks,
                )
            )

    return asyncio.run(go())


_PROPOSITION = [Claim(claim_id="c1", text="The officers' entry was reasonable.")]


# --------------------------------------------------- statutes are not "not run"

def test_a_statutes_only_filing_does_not_list_the_citation_check():
    """The citation check RAN; statute rows are UNVERIFIED but not a skip."""
    verdict = _verify(
        default_registry(),
        text="42 U.S.C. § 1983 governs, and 29 C.F.R. § 1604.11 applies.",
    )
    assert CheckClass.CITATION_EXISTENCE not in verdict.checks_not_run
    out = _render(verdict)
    assert "citation_existence" not in out["checks_not_run"]
    assert "citation existence" not in (out["not_run_notice"] or "").lower()


# --------------------------------------------------- each whole-run adverse skip

def test_no_jurisdiction_marks_the_adverse_check_not_run():
    verdict = _verify(
        default_registry(),
        claims=_PROPOSITION,
        jurisdiction=None,
        checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
    )
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION in verdict.checks_not_run
    assert "adverse_authority_omission" in _render(verdict)["checks_not_run"]


def test_a_jurisdiction_it_does_not_cover_marks_the_adverse_check_not_run():
    verdict = _verify(
        default_registry(),
        claims=_PROPOSITION,
        jurisdiction="zz-nowhere",
        checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
    )
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION in verdict.checks_not_run
    assert "adverse_authority_omission" in _render(verdict)["checks_not_run"]


def test_a_source_with_no_search_marks_the_adverse_check_not_run():
    verdict = _verify(
        default_registry(),
        source=_NoSearchSource(),
        claims=_PROPOSITION,
        jurisdiction="ca9",
        checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
    )
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION in verdict.checks_not_run
    assert "adverse_authority_omission" in _render(verdict)["checks_not_run"]


# --------------------------------------------------- and a search that ran does not

def test_a_search_that_ran_is_not_reported_as_not_run():
    """The regression: a search that returned nothing is still a search.

    This is the direction the old shape-based inference got wrong: the check
    emitted a run-level UNVERIFIED row saying the search surfaced nothing, and
    the renderer read that as a check that never ran.
    """
    verdict = _verify(
        default_registry(),
        claims=_PROPOSITION,
        jurisdiction="ca9",
        checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
    )
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION not in verdict.checks_not_run
    out = _render(verdict)
    assert "adverse_authority_omission" not in out["checks_not_run"]
    # The disclosure is still delivered through the findings.
    assert any(
        f["check"] == "adverse_authority_omission"
        for f in out["findings"]
    )


# --------------------------------------------------- a check that raised

def test_a_check_that_raises_is_recorded_as_not_run():
    registry = CheckRegistry(expected={CheckClass.CITATION_EXISTENCE})
    registry.register(_Raises())
    verdict = _verify(
        registry,
        checks=[CheckClass.CITATION_EXISTENCE],
    )
    assert CheckClass.CITATION_EXISTENCE in verdict.checks_not_run
    out = _render(verdict)
    assert "citation_existence" in out["checks_not_run"]


# --------------------------------------------------- the whole-run no-search skips
#
# 🔑 The three skips above fire BEFORE any position is read. A check that
# selects positions and then searches NONE of them ran no more than those did,
# and fix 1 left those paths unmarked. Each test here goes through the real
# gate, so what is asserted is the gate's own record, not a check-level
# property.

_TWO_PROPOSITIONS = [
    Claim(claim_id="c1", text="The floodwaters reached the levee."),
    Claim(claim_id="c2", text="The contract was negotiated in good faith."),
]

#: A verifier whose every answer is too short to be a search query, so query
#: derivation fails for every position it is called on.
_SHORT_ANSWERS = StubVerifier(default=Adjudication(answer="ab", reasoning="r"))


def test_every_position_losing_its_query_marks_the_adverse_check_not_run():
    verdict = _verify(
        default_registry(),
        claims=_TWO_PROPOSITIONS,
        jurisdiction="ca9",
        checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
        verifier=_SHORT_ANSWERS,
    )
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION in verdict.checks_not_run
    assert "adverse_authority_omission" in _render(verdict)["checks_not_run"]


def test_every_search_failing_marks_the_adverse_check_not_run():
    verdict = _verify(
        default_registry(),
        source=_FailingSearchSource(),
        claims=_TWO_PROPOSITIONS,
        jurisdiction="ca9",
        checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
    )
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION in verdict.checks_not_run
    assert "adverse_authority_omission" in _render(verdict)["checks_not_run"]


def test_a_mix_of_failed_queries_and_failed_searches_too():
    """One position loses its query, the other's search raises: still no search.

    The half-and-half run is the easy case to miss: each failure path is
    reported on its own, and neither alone proves that NO position was
    searched. The marker is set on the roll-up, not on either cause.
    """
    verifier = StubVerifier(
        responses={"levee": Adjudication(answer="ab", reasoning="r")},
    )
    verdict = _verify(
        default_registry(),
        source=_FailingSearchSource(),
        claims=_TWO_PROPOSITIONS,
        jurisdiction="ca9",
        checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
        verifier=verifier,
    )
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION in verdict.checks_not_run
    assert "adverse_authority_omission" in _render(verdict)["checks_not_run"]


def test_claims_without_a_selectable_position_mark_the_adverse_check_not_run():
    """Claims the check carried but selected none of: citation sentences with
    no proposition. The document HAD content the search never reached."""
    citation_only = [
        Claim(
            claim_id="c1",
            text="Smith v. Jones, 123 F.3d 456 (2d Cir. 1997).",
            cited_authorities=[Authority(
                citation="123 F.3d 456", case_name="Smith v. Jones",
                court="2d Cir.", year=1997, retrieved_from="t",
            )],
        ),
    ]
    verdict = _verify(
        default_registry(),
        claims=citation_only,
        jurisdiction="ca9",
        checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
    )
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION in verdict.checks_not_run
    assert "adverse_authority_omission" in _render(verdict)["checks_not_run"]


# --------------------------------------------------- the two cases that stay out

def test_a_document_with_no_claims_at_all_is_not_not_run():
    """No claims at all is the DECLARED nothing-to-examine, not a failure: the
    check says so with a NOT_APPLICABLE row and leaves the not-run set alone."""
    from beacon.schema import Determination

    verdict = _verify(
        default_registry(),
        text="",
        claims=[],
        jurisdiction="ca9",
        checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
    )
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION not in verdict.checks_not_run
    assert any(
        f.check is CheckClass.ADVERSE_AUTHORITY_OMISSION
        and f.determination is Determination.NOT_APPLICABLE
        for f in verdict.findings
    ), "the empty document is declared, not silent"


def test_a_run_that_searched_at_least_one_position_is_not_not_run():
    """One of two positions searched: the check RAN.

    It reports the unsearched position on its own, and its scope sentence
    states how many of the selected positions were searched — the partial
    coverage is disclosed, so no not-run marker is needed. Asserted on the
    RENDERED response, with the denominator: the caller reads `1 of 2`, not
    a bare numerator that could be all the check ever attempted.
    """
    verifier = StubVerifier(
        responses={"levee": Adjudication(answer="ab", reasoning="r")},
    )
    verdict = _verify(
        default_registry(),
        claims=_TWO_PROPOSITIONS,
        jurisdiction="ca9",
        checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
        verifier=verifier,
    )
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION not in verdict.checks_not_run
    # the unsearched position is reported one by one ...
    assert any(
        f.summary == "Position not searched" for f in verdict.findings
    )
    # ... and the count of searched positions is stated, not implied.
    assert any(
        "contrary to 1 position(s)" in (f.basis or "") for f in verdict.findings
    )
    # the rendered response carries the same scope sentence, denominator and all
    out = _render(verdict)
    rendered = [
        f for f in out["findings"]
        if f["check"] == "adverse_authority_omission" and f.get("basis")
    ]
    # matched whole: "1 position(s) of 2" alone would also match a run of 20
    assert any(
        re.search(r"1 position\(s\) of 2(?!\d)", f["basis"]) for f in rendered
    ), rendered


def test_a_document_whose_only_claims_are_court_captions_marks_the_check_not_run():
    """The caption variant of "claims, none selected": every claim IS a court
    caption, so the caption filter leaves no position to search — the same
    not-run marker as the citation-sentence variant, from the other exclusion.

    (The document below is the very caption `_rank_positions`' comment
    demonstrates with; `has_proposition` is True for it, which is exactly why
    the filter rather than the proposition test does the excluding.)
    """
    captions = [
        Claim(
            claim_id="c1",
            text="IN THE UNITED STATES DISTRICT COURT FOR THE DISTRICT OF FRANKLIN.",
        ),
    ]
    verdict = _verify(
        default_registry(),
        claims=captions,
        jurisdiction="ca9",
        checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
    )
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION in verdict.checks_not_run
    assert "adverse_authority_omission" in _render(verdict)["checks_not_run"]
    # and the disclosure names the caption cause, not a bare count
    assert any("court caption" in f.basis for f in verdict.findings)
