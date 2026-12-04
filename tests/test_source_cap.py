"""The adverse check's source window, and what a verdict on cut text may do.

2026-11-27, commit 770d406: the 40,000-character window is fixed in release 1, not
listed as a known limit. Measured the same day: a binding holding stated only at
character 48,937 of a 65,465-character opinion was judged NOT_ADVERSE on 2 of 2 calls
at the old window and FLAGGED on 2 of 2 with the whole opinion.

The window is now 200,000 characters (99.6% of 39,335 published federal appellate
opinions from 2015 fit in it). Past it, a clearing verdict (NOT_ADVERSE or
DISTINGUISHABLE) fails closed: the candidate is not cleared. An ADVERSE verdict on
cut text still flags, because the adverse language was read.

All deterministic: a scripted verifier, no model, no CourtListener.
"""
from __future__ import annotations

import pytest

from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.checks.base import CheckContext
from beacon.groundtruth.courtlistener import CourtListenerSource, Resolution
from beacon.provenance import AuditLog
from beacon.schema import Authority, Claim, Determination, MatterContext
from beacon.verifier.base import Adjudication, StubVerifier

#: Reads as reasoning, and is long enough to clear the sufficiency gate (about 2,600 characters).
TEXT = (
    "We hold that the statute does not reach this conduct, because the text is "
    "limited to knowing violations and we conclude the legislature meant what it said. "
) * 16
POSITION = "Hot pursuit of a misdemeanant always justifies warrantless entry."
CANDIDATE = "300 F. Supp. 3d 1"


def _a(citation: str) -> Authority:
    return Authority(citation=citation, case_name="X v. Y", retrieved_from="stub")


def _ctx(tmp_path, *, adverse, seen):
    class Source(CourtListenerSource):
        @property
        def supports_search(self):
            return True

        async def search(self, q, *, jurisdiction=None, limit=10):
            return [_a(CANDIDATE)]

        async def resolve(self, citation, *, need_text=False, **kwargs):
            return Resolution(found=True, authority=_a(citation), full_text=TEXT)

    class Verifier(StubVerifier):
        async def adjudicate(self, *, question, source_material, claim, max_tokens=1024):
            if "Compose a search query" in question:
                return Adjudication(answer="hot pursuit misdemeanor", reasoning="s")
            seen.append(source_material)
            if "BIND the stated forum" in question:
                return Adjudication(answer="BINDING", reasoning="s")
            return Adjudication(answer=adverse, reasoning="s")

    return CheckContext(
        ground_truth=Source(), verifier=Verifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"), correlation_id="r",
        context=MatterContext(jurisdiction="cand"), content_digest="sha256:0",
    )


async def _run(tmp_path, *, adverse, cap=None):
    check = AdverseAuthorityOmissionCheck()
    if cap is not None:
        check.max_source_chars = cap
    seen: list[str] = []
    result = await check.run([Claim(claim_id="c1", text=POSITION)], _ctx(tmp_path, adverse=adverse, seen=seen))
    return result.findings, seen


def _uncleared(findings):
    return [f for f in findings
            if f.determination is Determination.UNVERIFIED and "has not been cleared" in f.basis]


def test_the_window_is_200000_characters():
    assert AdverseAuthorityOmissionCheck.max_source_chars == 200_000
    assert AdverseAuthorityOmissionCheck().max_source_chars == 200_000


@pytest.mark.asyncio
@pytest.mark.parametrize("verdict", ["NOT_ADVERSE", "DISTINGUISHABLE"])
async def test_a_clearing_verdict_on_cut_text_does_not_clear(tmp_path, verdict):
    assert len(TEXT) > 500  # the input under test: the text IS cut
    findings, _ = await _run(tmp_path, adverse=verdict, cap=500)
    assert not any(f.determination is Determination.FLAGGED for f in findings)
    (f,) = _uncleared(findings)
    assert f"Only the first 500 characters of {CANDIDATE} were read" in f.basis, f.basis
    assert f"a {verdict} verdict on them does not clear it" in f.basis, f.basis


@pytest.mark.asyncio
async def test_an_adverse_verdict_on_cut_text_still_flags(tmp_path):
    findings, _ = await _run(tmp_path, adverse="ADVERSE", cap=500)
    flagged = [f for f in findings if f.determination is Determination.FLAGGED]
    assert len(flagged) == 1, findings
    assert not _uncleared(findings), findings


@pytest.mark.asyncio
async def test_text_under_the_window_is_sent_whole_and_clears(tmp_path):
    """Positive control for the two tests above: the same input, uncut, clears."""
    assert len(TEXT) < AdverseAuthorityOmissionCheck.max_source_chars
    findings, seen = await _run(tmp_path, adverse="NOT_ADVERSE")
    assert seen and all(TEXT in s for s in seen), [len(s) for s in seen]
    assert not _uncleared(findings), findings
    assert not any("Only the first" in f.basis for f in findings), findings


@pytest.mark.asyncio
async def test_cut_text_sends_exactly_the_window(tmp_path):
    _, seen = await _run(tmp_path, adverse="NOT_ADVERSE", cap=500)
    assert seen and all(TEXT[:500] in s and TEXT[:501] not in s for s in seen), [len(s) for s in seen]


@pytest.mark.asyncio
@pytest.mark.parametrize("verdict", ["NOT_ADVERSE", "DISTINGUISHABLE", "ADVERSE"])
async def test_every_cut_candidate_is_counted_in_the_roll_up(tmp_path, verdict):
    """F2: the roll-up counts a cut candidate whatever its verdict, including one that fails closed."""
    findings, _ = await _run(tmp_path, adverse=verdict, cap=500)
    rollups = [f for f in findings if f.summary == "1 opinion(s) adjudicated on truncated text"]
    assert len(rollups) == 1, [f.summary for f in findings]


@pytest.mark.asyncio
async def test_text_exactly_as_long_as_the_window_is_not_cut(tmp_path):
    """F11: the boundary. Text of length equal to the window is read whole, so it can clear."""
    findings, seen = await _run(tmp_path, adverse="NOT_ADVERSE", cap=len(TEXT))
    assert seen and all(TEXT in s for s in seen), [len(s) for s in seen]
    assert not _uncleared(findings), findings
    assert not any("Only the first" in (f.basis or "") for f in findings), findings
    assert not any("truncated text" in (f.summary or "") for f in findings), findings
