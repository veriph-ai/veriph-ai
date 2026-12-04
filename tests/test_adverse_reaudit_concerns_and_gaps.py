"""The concerns and test gaps that stayed open.

Three text fixes, each pinned to the exact input that showed it, and five
branches no test reached through `run`. All deterministic: a scripted verifier,
no model, no CourtListener.
"""
from __future__ import annotations

import pytest

from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.checks.base import CheckContext
from beacon.groundtruth.courtlistener import CourtListenerSource, Resolution
from beacon.provenance import AuditLog
from beacon.schema import Authority, Claim, Determination, MatterContext
from beacon.verifier.base import Adjudication, StubVerifier

#: Reads as reasoning, and is long enough to clear the sufficiency gate.
TEXT = (
    "We hold that the statute does not reach this conduct, because the text is "
    "limited to knowing violations and we conclude the legislature meant what it said. "
) * 16
POSITION = "Hot pursuit of a misdemeanant always justifies warrantless entry."
CANDIDATE = "300 F. Supp. 3d 1"


def _a(citation: str) -> Authority:
    return Authority(citation=citation, case_name="X v. Y", retrieved_from="stub")


def _ctx(tmp_path, per_court, *, query="hot pursuit misdemeanor", binding="BINDING",
         adverse="ADVERSE", search=True, jurisdiction="cand"):
    class Source(CourtListenerSource):
        @property
        def supports_search(self):
            return search

        async def search(self, q, *, jurisdiction=None, limit=10):
            return [_a(c) for c in per_court.get(jurisdiction, [])][:limit]

        async def resolve(self, citation, *, need_text=False, **kwargs):
            return Resolution(found=True, authority=_a(citation), full_text=TEXT)

    class Verifier(StubVerifier):
        async def adjudicate(self, *, question, source_material, claim, max_tokens=1024):
            if "Compose a search query" in question:
                return Adjudication(answer=query, reasoning="s")
            if "BIND the stated forum" in question:
                return Adjudication(answer=binding, reasoning="s")
            return Adjudication(answer=adverse, reasoning="s")

    return CheckContext(
        ground_truth=Source(), verifier=Verifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"), correlation_id="r",
        context=MatterContext(jurisdiction=jurisdiction), content_digest="sha256:0",
    )


async def _run(tmp_path, claims, check=None, **kw):
    return (await (check or AdverseAuthorityOmissionCheck()).run(claims, _ctx(tmp_path, **kw))).findings


def _flagged(findings):
    return [f for f in findings if f.determination is Determination.FLAGGED]


# --- the roll-up named positions and a finding that did not exist ---------------


@pytest.mark.asyncio
async def test_c7_bare_citations_say_why_nothing_was_searched(tmp_path):
    claims = [
        Claim(claim_id=f"c{i}", text=f"See 50{i} U.S. {i}.", cited_authorities=[_a(f"50{i} U.S. {i}")])
        for i in range(3)
    ]
    assert not any(c.has_proposition for c in claims)  # the input under test
    findings = await _run(tmp_path, claims, per_court={})
    (roll,) = [f for f in findings if f.summary.startswith("Adverse-authority check did not run")]
    assert roll.determination is Determination.UNVERIFIED
    assert "carries 3 claim(s)" in roll.basis and "3 carry no proposition" in roll.basis, roll.basis
    assert "advances positions" not in roll.basis and "accompanying finding" not in roll.basis, roll.basis


@pytest.mark.asyncio
async def test_c7_mixed_input_counts_each_cause(tmp_path):
    """Pins both counts on a mixed input.

    The all-bare-citation test cannot tell a caption count from a dropped one."""
    caption = Claim(claim_id="h", text="IN THE UNITED STATES DISTRICT COURT FOR THE DISTRICT OF FRANKLIN")
    bare = [
        Claim(claim_id=f"c{i}", text=f"See 50{i} U.S. {i}.", cited_authorities=[_a(f"50{i} U.S. {i}")])
        for i in range(2)
    ]
    assert caption.has_proposition and not any(c.has_proposition for c in bare)  # the input under test
    findings = await _run(tmp_path, [caption, *bare], per_court={})
    (roll,) = [f for f in findings if f.summary.startswith("Adverse-authority check did not run")]
    assert "carries 3 claim(s)" in roll.basis, roll.basis
    assert "2 carry no proposition" in roll.basis, roll.basis
    assert "1 is a court caption" in roll.basis, roll.basis


# --- an omission says currency was not checked -------------------------------------


@pytest.mark.asyncio
async def test_c2_an_omission_says_its_currency_was_not_checked(tmp_path):
    (f,) = _flagged(await _run(tmp_path, [Claim(claim_id="c1", text=POSITION)], per_court={"cand": [CANDIDATE]}))
    assert "overruled" in f.basis and "current treatment" in f.basis, f.basis


# --- the ceiling counts court searches, and the limit is per court ----------------


@pytest.mark.asyncio
async def test_c9_the_ceiling_is_stated_per_court_search(tmp_path):
    limit = AdverseAuthorityOmissionCheck().max_candidates_per_position * 2
    findings = await _run(
        tmp_path, [Claim(claim_id="c1", text=POSITION)], adverse="NOT_ADVERSE",
        per_court={"cand": [f"{300 + i} F. Supp. 3d {i + 1}" for i in range(limit)]},
    )
    (ceiling,) = [f for f in findings if f.summary.startswith("Retrieval hit a ceiling")]
    # cand, ca9 and scotus are searched: 3 court searches for 1 position.
    assert f"On 1 of 3 court search(es)" in ceiling.basis, ceiling.basis
    assert f"its requested limit of {limit} per court" in ceiling.basis, ceiling.basis
    assert "position(s)" not in ceiling.summary, ceiling.summary


@pytest.mark.asyncio
async def test_c9_a_failed_court_search_is_not_in_the_denominator(tmp_path):
    """A search that raised completed nothing."""
    from beacon.groundtruth.courtlistener import GroundTruthUnavailable

    limit = AdverseAuthorityOmissionCheck().max_candidates_per_position * 2
    ctx = _ctx(tmp_path, {"cand": [f"{300 + i} F. Supp. 3d {i + 1}" for i in range(limit)]},
               adverse="NOT_ADVERSE")
    inner = ctx.ground_truth.search

    async def search(q, *, jurisdiction=None, limit=10):
        if jurisdiction == "scotus":
            raise GroundTruthUnavailable("scotus down")
        return await inner(q, jurisdiction=jurisdiction, limit=limit)

    ctx.ground_truth.search = search
    findings = (await AdverseAuthorityOmissionCheck().run([Claim(claim_id="c1", text=POSITION)], ctx)).findings
    (ceiling,) = [f for f in findings if f.summary.startswith("Retrieval hit a ceiling")]
    assert "On 1 of 2 court search(es)" in ceiling.basis, ceiling.basis


# --- a query that cannot be derived, through run -----------------------------------


@pytest.mark.asyncio
async def test_g8_an_underivable_query_is_a_position_not_searched(tmp_path):
    findings = await _run(tmp_path, [Claim(claim_id="c1", text=POSITION)], query="no",
                          per_court={"cand": [CANDIDATE]})
    assert any(f.summary == "Position not searched" and "Could not derive" in f.basis for f in findings)
    assert not any(f.determination is Determination.VERIFIED for f in findings), findings


# --- the two early exits, through run ----------------------------------------------


@pytest.mark.asyncio
async def test_g9_a_source_without_search_skips_and_says_so(tmp_path):
    (f,) = await _run(tmp_path, [Claim(claim_id="c1", text=POSITION)], per_court={}, search=False)
    assert f.determination is Determination.UNVERIFIED and "search unavailable" in f.summary


@pytest.mark.asyncio
async def test_g9_no_jurisdiction_skips_and_says_so(tmp_path):
    (f,) = await _run(tmp_path, [Claim(claim_id="c1", text=POSITION)], per_court={}, jurisdiction=None)
    assert f.determination is Determination.UNVERIFIED and "jurisdiction unknown" in f.summary


# --- DISTINGUISHABLE through run is not reported ---------------------------------


@pytest.mark.asyncio
async def test_g10_a_distinguishable_verdict_is_not_reported(tmp_path):
    findings = await _run(tmp_path, [Claim(claim_id="c1", text=POSITION)], adverse="DISTINGUISHABLE",
                          per_court={"cand": [CANDIDATE]})
    assert not _flagged(findings), findings


@pytest.mark.asyncio
async def test_control_the_same_input_adverse_is_reported(tmp_path):
    """Positive control: the only difference is the verdict."""
    assert _flagged(await _run(tmp_path, [Claim(claim_id="c1", text=POSITION)], per_court={"cand": [CANDIDATE]}))


# --- truncation disclosed on the FLAGGED path ------------------------------------


@pytest.mark.asyncio
async def test_g11_a_flagged_omission_discloses_truncation(tmp_path):
    check = AdverseAuthorityOmissionCheck()
    check.max_source_chars = 500
    (f,) = _flagged(await _run(tmp_path, [Claim(claim_id="c1", text=POSITION)], check=check,
                               per_court={"cand": [CANDIDATE]}))
    assert "used only the first 500 characters" in f.basis, f.basis


# --- one candidate adverse on two positions, through run ---------------------------


@pytest.mark.asyncio
async def test_g12_one_candidate_on_two_positions_is_one_finding(tmp_path):
    claims = [
        Claim(claim_id="c1", text=POSITION),
        Claim(claim_id="c2", text=POSITION.replace("always", "invariably")),
    ]
    flagged = _flagged(await _run(tmp_path, claims, per_court={"cand": [CANDIDATE]}))
    assert len(flagged) == 1, flagged
    assert len(flagged[0].occurrences) == 2, flagged[0].occurrences
