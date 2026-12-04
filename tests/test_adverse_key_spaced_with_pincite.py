"""D5 (2026-09-22 an earlier review): a spaced or unspaced reporter WITH a pincite must
still key to its opinion.

`_key` fell back to the raw string whenever `normalize_citation` did not
recognize the reporter ("U. S.", "S.Ct."), and the raw path kept the pincite and
year: "471 U. S. 1, 5 (1985)" keyed to "471us151985", not "471us1". The spaced
form alone and the pincite alone were each closed; together -- which is how a
brief writes a spaced cite -- they were not, and a brief that cited the
controlling case was accused of omitting it (BLOCKING).
"""
from __future__ import annotations

import pytest

from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.checks.base import CheckContext
from beacon.groundtruth.courtlistener import CourtListenerSource, Resolution
from beacon.provenance import AuditLog
from beacon.schema import Authority, Claim, Determination, MatterContext
from beacon.verifier.base import Adjudication, StubVerifier

KEY = AdverseAuthorityOmissionCheck._key

TEXT = (
    "The court held that deadly force may not be used to prevent the escape of "
    "an apparently unarmed suspected felon absent probable cause of danger. "
) * 16   # long enough to clear the D2 sufficiency gate (MIN_TEXT_FOR_HOLDING_CLAIM)


@pytest.mark.parametrize(
    "cited, candidate",
    [
        ("471 U. S. 1, 5 (1985)", "471 U.S. 1"),
        ("471 U. S. 1, 5", "471 U.S. 1"),
        ("142 S.Ct. 9, 11 (2021)", "142 S. Ct. 9"),
    ],
)
def test_the_pincite_does_not_survive_the_fallback_key(cited, candidate):
    assert KEY(cited) == KEY(candidate)


def test_a_different_first_page_stays_a_different_opinion():
    """Negative control: only the pincite and year go, never the first page."""
    assert KEY("471 U. S. 2, 5 (1985)") != KEY("471 U.S. 1")
    assert KEY("471 U.S. 1, 5 (1985)") == KEY("471 U.S. 1")   # normalizer path unchanged


def _ctx(tmp_path, candidate):
    class Source(CourtListenerSource):
        @property
        def supports_search(self):
            return True

        async def search(self, query, *, jurisdiction=None, limit=10):
            return [Authority(citation=candidate, case_name="Tennessee v. Garner",
                              retrieved_from="stub")]

        async def resolve(self, citation, *, need_text=False, **kwargs):
            return Resolution(
                found=True,
                authority=Authority(citation=citation, case_name="Tennessee v. Garner",
                                    retrieved_from="stub"),
                full_text=TEXT,
            )

    class Verifier(StubVerifier):
        async def adjudicate(self, *, question, source_material, claim, max_tokens=1024):
            if "Compose a search query" in question:
                return Adjudication(answer="deadly force fleeing", reasoning="s")
            if "BIND the stated forum" in question:
                return Adjudication(answer="BINDING", reasoning="s")
            return Adjudication(answer="ADVERSE", reasoning="s")

    return CheckContext(
        ground_truth=Source(),
        verifier=Verifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"),
        correlation_id="r",
        context=MatterContext(jurisdiction="scotus"),
        content_digest="sha256:0",
    )


def _claim(cite):
    return Claim(
        claim_id="c1",
        text="An officer may use deadly force against any fleeing felony suspect.",
        cited_authorities=[Authority(citation=cite, case_name="Tennessee v. Garner",
                                     retrieved_from="stub")],
    )


@pytest.mark.asyncio
async def test_a_brief_citing_the_spaced_form_with_a_pincite_is_not_accused(tmp_path):
    result = await AdverseAuthorityOmissionCheck().run(
        [_claim("471 U. S. 1, 5 (1985)")], _ctx(tmp_path, "471 U.S. 1")
    )
    assert not any(f.determination == Determination.FLAGGED for f in result.findings), [
        (f.determination.value, f.summary) for f in result.findings
    ]


@pytest.mark.asyncio
async def test_a_brief_citing_a_different_page_is_still_accused(tmp_path):
    """Negative control through the check: the fix must not clear a real omission."""
    result = await AdverseAuthorityOmissionCheck().run(
        [_claim("471 U. S. 2, 5 (1985)")], _ctx(tmp_path, "471 U.S. 1")
    )
    assert any(f.determination == Determination.FLAGGED for f in result.findings), [
        (f.determination.value, f.summary) for f in result.findings
    ]
