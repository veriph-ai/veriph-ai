"""Adversity is judged on the court's reasoning,
never on a stub, and a separate writing is labeled as one.

The check read `Resolution.full_text` alone, checked only that it was non-empty,
and labeled it "OPINION TEXT". On the local store `full_text` is ONE sub-opinion:
it can be a 516-character procedural stub while the opinion sits in
`sub_opinions` (the amended Thai v. Ashcroft), or it can be a dissent -- and a
dissent that holds against the position reads as adverse. The holding check
already solves all three; this check now uses the same selection
(`best_reasoning_text`), the same sufficiency gate (`holding_claim_support`,
failing closed as for absent text) and the same label (`opinion_provenance`).
"""
from __future__ import annotations

import pytest

from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.checks.base import CheckContext
from beacon.groundtruth.courtlistener import CourtListenerSource, Resolution
from beacon.provenance import AuditLog
from beacon.schema import Authority, Claim, MatterContext
from beacon.verifier.base import Adjudication, StubVerifier

STUB = "Petition for rehearing denied. " * 16          # ~500 chars, a disposition
OPINION = (
    "MAJORITY-MARKER. We hold that the statute does not reach this conduct, "
    "because the text is limited to knowing violations and we conclude the "
    "legislature meant what it said. "
) * 16                                                 # substantive, reasons
DISSENT = (
    "DISSENT-MARKER. I would hold that the statute reaches this conduct, because "
    "the purpose of the provision is plainly broader than the majority allows. "
) * 16

CLAIM = Claim(claim_id="c1", text="The statute reaches every violation, knowing or not.")
CANDIDATE = Authority(citation="389 F.3d 967", case_name="Thai v. Ashcroft",
                      retrieved_from="courtlistener")


def _ctx(tmp_path, resolution: Resolution):
    class Source(CourtListenerSource):
        async def resolve(self, citation, *, need_text=False, **kwargs):
            return resolution

    class Verifier(StubVerifier):
        async def adjudicate(self, *, question, source_material, claim, max_tokens=1024):
            self.calls.append({"question": question, "source_material": source_material,
                               "claim": claim})
            if "BIND the stated forum" in question:
                return Adjudication(answer="BINDING", reasoning="s")
            return Adjudication(answer="NOT_ADVERSE", reasoning="s")

    return CheckContext(
        ground_truth=Source(),
        verifier=Verifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"),
        correlation_id="r",
        context=MatterContext(jurisdiction="ca9"),
        content_digest="sha256:0",
    )


def _res(**kw) -> Resolution:
    return Resolution(found=True, authority=CANDIDATE, **kw)


@pytest.mark.asyncio
async def test_a_stub_full_text_gives_way_to_the_substantive_sub_opinion(tmp_path):
    ctx = _ctx(tmp_path, _res(
        full_text=STUB,
        sub_opinions=[(STUB, "020lead"), (OPINION, "010combined"), (DISSENT, "040dissent")],
    ))
    verdict, _ = await AdverseAuthorityOmissionCheck()._classify(CLAIM, CANDIDATE, ctx)

    sent = [c["source_material"] for c in ctx.verifier.calls]
    assert sent and all("MAJORITY-MARKER" in s for s in sent), sent[:1]
    assert not any("Petition for rehearing denied" in s for s in sent)
    assert verdict == "NOT_ADVERSE"


@pytest.mark.asyncio
async def test_a_stub_with_nothing_better_is_not_adjudicated(tmp_path):
    ctx = _ctx(tmp_path, _res(full_text=STUB, opinion_type="020lead"))
    verdict, why = await AdverseAuthorityOmissionCheck()._classify(CLAIM, CANDIDATE, ctx)

    assert verdict is None
    assert "has not been cleared" in why
    assert ctx.verifier.calls == [], "a stub must not be sent for a verdict"


@pytest.mark.asyncio
async def test_a_dissent_is_labelled_as_a_separate_writing(tmp_path):
    ctx = _ctx(tmp_path, _res(full_text=DISSENT, opinion_type="040dissent"))
    await AdverseAuthorityOmissionCheck()._classify(CLAIM, CANDIDATE, ctx)

    sent = [c["source_material"] for c in ctx.verifier.calls]
    assert sent and all("SEPARATE WRITING (040dissent)" in s for s in sent), sent[:1]


@pytest.mark.asyncio
async def test_the_opinion_of_the_court_is_still_adjudicated(tmp_path):
    """Negative control: a substantive opinion of the court goes through,
    labeled as what it is."""
    ctx = _ctx(tmp_path, _res(full_text=OPINION, opinion_type="010combined"))
    verdict, _ = await AdverseAuthorityOmissionCheck()._classify(CLAIM, CANDIDATE, ctx)

    sent = [c["source_material"] for c in ctx.verifier.calls]
    assert verdict == "NOT_ADVERSE"
    assert sent and all("opinion of the court (010combined)" in s for s in sent), sent[:1]
