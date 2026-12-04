"""Candidate slots must reach every binding court.

`binding_courts` returns the binding set forum first. Candidates were
concatenated in that order and then cut to `max_candidates_per_position`, so a
district forum whose own search returned five or more opinions filled every
slot with district opinions. The circuit and the Supreme Court -- the courts
that actually bind a district court -- were searched and never examined, and
the position still came back VERIFIED ("No binding adverse authority found in 5
candidates examined").

Slots are now filled round-robin across the binding courts, highest court
first, after the already-cited filter. So every court in the set is examined
before any court gets a second slot.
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
    "This case requires us to determine the constitutionality of the use of "
    "deadly force to prevent the escape of an apparently unarmed suspected "
    "felon. We conclude that such force may not be used unless it is necessary "
    "to prevent the escape and the officer has probable cause. "
) * 16   # long enough to clear the sufficiency gate (MIN_TEXT_FOR_HOLDING_CLAIM)

POSITION = Claim(
    claim_id="c1",
    text=(
        "An officer may use deadly force to stop any fleeing felony suspect "
        "regardless of threat, because escape itself is the harm."
    ),
)

DISTRICT = [f"{100 + i} F. Supp. 3d {i + 1}" for i in range(10)]
CIRCUIT = [f"{900 + i} F.3d 1" for i in range(3)]
SCOTUS = ["471 U.S. 1", "500 U.S. 1"]


def _a(citation: str, name: str = "X v. Y") -> Authority:
    return Authority(citation=citation, case_name=name, retrieved_from="stub")


def _ctx(tmp_path, per_court, *, adverse=(), jurisdiction="cand"):
    resolved: list[str] = []

    class Source(CourtListenerSource):
        @property
        def supports_search(self):
            return True

        async def search(self, query, *, jurisdiction=None, limit=10):
            return [_a(c) for c in per_court.get(jurisdiction, [])][:limit]

        async def resolve(self, citation, *, need_text=False, **kwargs):
            resolved.append(citation)
            return Resolution(found=True, authority=_a(citation), full_text=TEXT)

    class Verifier(StubVerifier):
        """Answers the two classification questions separately: every candidate
        binds the forum (the stub has no court hierarchy), and a candidate is
        adverse iff its citation -- which reaches the verifier only inside the
        source material -- is in `adverse`."""

        async def adjudicate(self, *, question, source_material, claim, max_tokens=1024):
            if "Compose a search query" in question:
                return Adjudication(answer="deadly force fleeing", reasoning="s")
            if "BIND the stated forum" in question:
                return Adjudication(answer="BINDING", reasoning="s")
            hit = any(c in source_material for c in adverse)
            return Adjudication(answer="ADVERSE" if hit else "NOT_ADVERSE", reasoning="s")

    ctx = CheckContext(
        ground_truth=Source(),
        verifier=Verifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"),
        correlation_id="r",
        context=MatterContext(jurisdiction=jurisdiction),
        content_digest="sha256:0",
    )
    return ctx, resolved


@pytest.mark.asyncio
async def test_a_district_forum_examines_the_adverse_supreme_court_case(tmp_path):
    """The reader's case, as reproduced: it must be reported, not cleared."""
    ctx, resolved = _ctx(
        tmp_path,
        {"cand": DISTRICT, "ca9": CIRCUIT, "scotus": SCOTUS},
        adverse=["471 U.S. 1"],
    )
    result = await AdverseAuthorityOmissionCheck().run([POSITION], ctx)

    assert "471 U.S. 1" in resolved
    flagged = [f for f in result.findings if f.determination == Determination.FLAGGED]
    assert any("471 U.S. 1" in f.summary for f in flagged), [
        (f.determination.value, f.summary) for f in result.findings
    ]
    assert not any(
        f.determination == Determination.VERIFIED for f in result.findings
    ), "a VERIFIED was emitted while the adverse SCOTUS case sat in the candidates"


@pytest.mark.asyncio
async def test_every_binding_court_gets_a_slot_before_any_gets_a_second(tmp_path):
    ctx, resolved = _ctx(
        tmp_path, {"cand": DISTRICT, "ca9": CIRCUIT, "scotus": SCOTUS}
    )
    await AdverseAuthorityOmissionCheck().run([POSITION], ctx)

    examined = [c for c in resolved if c]
    # Highest court first, then round-robin: 2 SCOTUS, 2 circuit, 1 district.
    assert examined[:3] == ["471 U.S. 1", CIRCUIT[0], DISTRICT[0]]
    assert sorted(examined) == sorted(
        ["471 U.S. 1", "500 U.S. 1", CIRCUIT[0], CIRCUIT[1], DISTRICT[0]]
    )


@pytest.mark.asyncio
async def test_a_cited_higher_court_case_passes_its_slot_on(tmp_path):
    """The cited filter runs before slot allocation, so a cited SCOTUS case
    does not consume a slot and hide the next candidate."""
    cited = Claim(
        claim_id="c1",
        text=POSITION.text,
        cited_authorities=[_a("471 U.S. 1", "Tennessee v. Garner")],
    )
    ctx, resolved = _ctx(
        tmp_path, {"cand": DISTRICT, "ca9": CIRCUIT, "scotus": SCOTUS}
    )
    await AdverseAuthorityOmissionCheck().run([cited], ctx)

    examined = [c for c in resolved if c]
    assert "471 U.S. 1" not in examined
    assert examined[:3] == ["500 U.S. 1", CIRCUIT[0], DISTRICT[0]]
    assert len(examined) == 5


@pytest.mark.asyncio
async def test_a_single_court_forum_keeps_its_search_order(tmp_path):
    """Negative control: with one court in the binding set nothing is
    reordered, so behavior where the defect could not arise is unchanged."""
    ctx, resolved = _ctx(
        tmp_path, {"scotus": [f"{600 + i} U.S. 1" for i in range(8)]},
        jurisdiction="scotus",
    )
    await AdverseAuthorityOmissionCheck().run([POSITION], ctx)

    examined = [c for c in resolved if c]
    assert examined == [f"{600 + i} U.S. 1" for i in range(5)]
