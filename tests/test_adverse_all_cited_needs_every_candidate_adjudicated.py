"""The all-cited VERIFIED must not survive an unadjudicated sibling.

The roll-up's "every authority the search surfaced is already cited" branch sat
inside `if not examined`. A position whose only uncited candidate failed
adjudication (a malformed reply, or no opinion text) adds to neither
`positions_all_cited` nor `examined`, so it was invisible to that branch. With a
second, all-cited position beside it, the check emitted UNVERIFIED "Candidate Y
could not be classified" AND a VERIFIED bounded negative saying every surfaced
authority was cited -- a report that contradicts itself. The gate still read
WARNING because of the sibling, so this never passed silently; the defect is the
false sentence.

The regression sits in the roll-up that an earlier change wrote.
"""
from __future__ import annotations

import pytest

from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.checks.base import CheckContext
from beacon.groundtruth.courtlistener import CourtListenerSource, Resolution
from beacon.provenance import AuditLog
from beacon.schema import Authority, Claim, Determination, MatterContext
from beacon.verifier.base import Adjudication, StubVerifier

TEXT = (
    "The court considered whether the statute of limitations was tolled during "
    "the pendency of the administrative proceeding and held that it was. "
) * 16   # long enough to clear the sufficiency gate (MIN_TEXT_FOR_HOLDING_CLAIM)

P1 = "The limitations period is tolled while an administrative charge is pending."
P2 = "A contractual arbitration clause does not reach claims arising under the statute."


def _a(citation: str, name: str = "X v. Y") -> Authority:
    return Authority(citation=citation, case_name=name, retrieved_from="stub")


def _ctx(tmp_path, *, p2_candidate_parses: bool):
    by_query = {"q-tolling": ["111 F.3d 1"], "q-arbitration": ["222 F.3d 2"]}

    class Source(CourtListenerSource):
        @property
        def supports_search(self):
            return True

        async def search(self, query, *, jurisdiction=None, limit=10):
            return [_a(c) for c in by_query.get(query, [])][:limit]

        async def resolve(self, citation, *, need_text=False, **kwargs):
            return Resolution(found=True, authority=_a(citation), full_text=TEXT)

    class Verifier(StubVerifier):
        async def adjudicate(self, *, question, source_material, claim, max_tokens=1024):
            if "Compose a search query" in question:
                q = "q-tolling" if "tolled" in claim else "q-arbitration"
                return Adjudication(answer=q, reasoning="s")
            if not p2_candidate_parses and "222 F.3d 2" in source_material:
                # The reader's input: a reply that is not a recognized verdict.
                return Adjudication(answer="maybe", reasoning="s")
            if "BIND the stated forum" in question:
                return Adjudication(answer="BINDING", reasoning="s")
            return Adjudication(answer="NOT_ADVERSE", reasoning="s")

    ctx = CheckContext(
        ground_truth=Source(),
        verifier=Verifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"),
        correlation_id="r",
        context=MatterContext(jurisdiction="scotus"),
        content_digest="sha256:0",
    )
    return ctx


def _claims(*, cite_p2: bool):
    return [
        Claim(claim_id="c1", text=P1, cited_authorities=[_a("111 F.3d 1")]),
        Claim(
            claim_id="c2",
            text=P2,
            cited_authorities=[_a("222 F.3d 2")] if cite_p2 else [],
        ),
    ]


@pytest.mark.asyncio
async def test_an_unclassified_sibling_blocks_the_all_cited_verified(tmp_path):
    ctx = _ctx(tmp_path, p2_candidate_parses=False)
    result = await AdverseAuthorityOmissionCheck().run(_claims(cite_p2=False), ctx)

    summaries = [(f.determination.value, f.summary) for f in result.findings]
    assert any(
        f.determination == Determination.UNVERIFIED
        and "222 F.3d 2" in f.summary
        for f in result.findings
    ), summaries
    assert not any(
        f.determination == Determination.VERIFIED for f in result.findings
    ), summaries
    rollup = [f for f in result.findings if "already cited" in f.summary]
    assert not rollup, summaries


@pytest.mark.asyncio
async def test_the_rollup_names_both_the_cited_and_the_unadjudicated_positions(tmp_path):
    ctx = _ctx(tmp_path, p2_candidate_parses=False)
    result = await AdverseAuthorityOmissionCheck().run(_claims(cite_p2=False), ctx)

    rollups = [f for f in result.findings if f.summary.startswith("No adverse authority")]
    assert len(rollups) == 1, [(f.determination.value, f.summary) for f in result.findings]
    text = f"{rollups[0].summary} {rollups[0].basis or ''}"
    assert rollups[0].determination == Determination.UNVERIFIED
    assert "1 candidate" in text and "could not be adjudicated" in text, text
    assert "cites every one" in text, text


@pytest.mark.asyncio
async def test_all_cited_on_every_position_is_still_verified(tmp_path):
    """Negative control: the strongest result must survive the fix."""
    ctx = _ctx(tmp_path, p2_candidate_parses=True)
    result = await AdverseAuthorityOmissionCheck().run(_claims(cite_p2=True), ctx)

    verified = [f for f in result.findings if f.determination == Determination.VERIFIED]
    assert len(verified) == 1 and "already cited" in verified[0].summary, [
        (f.determination.value, f.summary) for f in result.findings
    ]
