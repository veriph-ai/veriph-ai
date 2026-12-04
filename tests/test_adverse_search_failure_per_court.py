"""A search failure on one binding court must not
erase what the others returned.

The try wrapped the whole per-court loop. With a district forum whose own search
returned four opinions and whose circuit search raised, the check reported "No
search was performed for this position" -- untrue -- and the four opinions were
neither examined nor counted. Each court now fails on its own: the answering
courts' results are examined, the failed courts are named, and an all-cited
position cannot be cleared while a binding court went unsearched.
"""
from __future__ import annotations

import pytest

from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.checks.base import CheckContext
from beacon.groundtruth.courtlistener import (
    CourtListenerSource,
    GroundTruthUnavailable,
    Resolution,
)
from beacon.provenance import AuditLog
from beacon.schema import Authority, Claim, Determination, MatterContext
from beacon.verifier.base import Adjudication, StubVerifier

TEXT = (
    "The court considered whether an officer may enter a curtilage without a "
    "warrant to pursue a misdemeanant and held that no categorical rule applies. "
) * 16   # long enough to clear the sufficiency gate (MIN_TEXT_FOR_HOLDING_CLAIM)

POSITION_TEXT = "Hot pursuit of a misdemeanant always justifies warrantless entry."
DISTRICT = [f"{300 + i} F. Supp. 3d {i + 1}" for i in range(4)]


def _a(citation, name="X v. Y"):
    return Authority(citation=citation, case_name=name, retrieved_from="stub")


def _ctx(tmp_path, *, failing):
    resolved: list[str] = []
    per_court = {"cand": DISTRICT, "ca9": [], "scotus": []}

    class Source(CourtListenerSource):
        @property
        def supports_search(self):
            return True

        async def search(self, query, *, jurisdiction=None, limit=10):
            if jurisdiction in failing:
                raise GroundTruthUnavailable(f"{jurisdiction} search timed out")
            return [_a(c) for c in per_court.get(jurisdiction, [])][:limit]

        async def resolve(self, citation, *, need_text=False, **kwargs):
            resolved.append(citation)
            return Resolution(found=True, authority=_a(citation), full_text=TEXT)

    class Verifier(StubVerifier):
        async def adjudicate(self, *, question, source_material, claim, max_tokens=1024):
            if "Compose a search query" in question:
                return Adjudication(answer="hot pursuit misdemeanor", reasoning="s")
            if "BIND the stated forum" in question:
                return Adjudication(answer="BINDING", reasoning="s")
            return Adjudication(answer="NOT_ADVERSE", reasoning="s")

    ctx = CheckContext(
        ground_truth=Source(),
        verifier=Verifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"),
        correlation_id="r",
        context=MatterContext(jurisdiction="cand"),
        content_digest="sha256:0",
    )
    return ctx, resolved


def _rows(result):
    return [(f.determination.value, f.summary, f.basis or "") for f in result.findings]


@pytest.mark.asyncio
async def test_a_later_court_failing_keeps_the_earlier_courts_results(tmp_path):
    ctx, resolved = _ctx(tmp_path, failing={"ca9"})
    result = await AdverseAuthorityOmissionCheck().run(
        [Claim(claim_id="c1", text=POSITION_TEXT)], ctx
    )
    rows = _rows(result)

    assert resolved == DISTRICT, resolved
    assert not any("No search was performed" in r[2] for r in rows), rows
    partial = [r for r in rows if r[0] == "unverified" and "ca9" in r[2]]
    assert len(partial) == 1 and "FAILED" in partial[0][2], rows


@pytest.mark.asyncio
async def test_an_all_cited_position_is_not_cleared_while_a_binding_court_was_unsearched(tmp_path):
    ctx, resolved = _ctx(tmp_path, failing={"scotus"})
    cited = Claim(
        claim_id="c1",
        text=POSITION_TEXT,
        cited_authorities=[_a(c) for c in DISTRICT],
    )
    result = await AdverseAuthorityOmissionCheck().run([cited], ctx)
    rows = _rows(result)

    assert resolved == []
    assert not any(r[0] == "verified" for r in rows), rows


@pytest.mark.asyncio
async def test_every_court_failing_is_still_not_searched(tmp_path):
    """Negative control: when nothing answered, the old sentence is the true one."""
    ctx, resolved = _ctx(tmp_path, failing={"cand", "ca9", "scotus"})
    result = await AdverseAuthorityOmissionCheck().run(
        [Claim(claim_id="c1", text=POSITION_TEXT)], ctx
    )
    rows = _rows(result)

    assert resolved == []
    assert any(r[1] == "Position not searched — ground truth unavailable" for r in rows), rows
    assert not any(r[0] == "verified" for r in rows), rows
