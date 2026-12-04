"""Every finding from the holding and quote checks names the citation it is about.

A claim may cite two cases in one string cite. Before this job the holding and
quote checks built their findings with no `about_citation`, so a consumer could
not tell which case a finding concerned and, as the brief says, credited every
finding to the first citation. These tests run both checks against a claim that
cites two decisions and assert that each finding carries its OWN citation as the
document wrote it, and that the two are not mixed up.

The fixtures are offline: a stub ground truth resolves each citation to its own
opinion text, and a stub verifier answers the holding question.
"""

from __future__ import annotations

import asyncio

from beacon.checks.base import CheckContext
from beacon.checks.holding import HoldingMisrepresentationCheck
from beacon.checks.quote_integrity import QuoteIntegrityCheck
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Claim, Determination, MatterContext
from beacon.verifier.base import Adjudication

CITE_A = "111 F.3d 1"
CITE_B = "222 F.3d 2"

#: Each opinion is over the 2,000-character floor and reads as reasoning, so the
#: holding check adjudicates rather than reporting the source insufficient.
OPINION_A = (
    "Because the statute reaches every common carrier, we hold that the duty "
    "applies to all of them. "
) * 60
OPINION_B = (
    "The question presented is whether the contract permits recovery, and we "
    "conclude that it does. "
) * 60

#: Present in A's opinion only, so the quote check verifies it at A and misses at B.
QUOTE_A = "the duty applies to all of them"


class _Verifier:
    class identity:
        @staticmethod
        def model() -> str:
            return "stub"

    def assert_independent(self) -> None:
        return None

    async def adjudicate(self, **_):
        return Adjudication(answer="SUPPORTED", reasoning="the opinion says so")


class _Audit:
    def append(self, *a, **k) -> str:
        return "no-audit"


class _ResolvingSource:
    """Resolve each citation to its own opinion, so a mixed-up finding is visible."""

    name = "test"
    _TEXTS = {CITE_A: OPINION_A, CITE_B: OPINION_B}

    def corpus_version(self):
        return {"snapshot": "test"}

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return Resolution(
            found=True,
            authority=Authority(citation=citation, retrieved_from="test"),
            full_text=self._TEXTS[citation],
            opinion_type="010combined",
        )

    async def search(self, q, *, jurisdiction=None, limit=10):
        return []


def _ctx() -> CheckContext:
    return CheckContext(
        ground_truth=_ResolvingSource(),
        verifier=_Verifier(),
        audit=_Audit(),
        correlation_id="t",
        context=MatterContext(jurisdiction="ca2"),
        content_digest="t",
    )


def _claim(quoted: list[str] | None = None) -> Claim:
    return Claim(
        claim_id="c1",
        text="The statute applies to all carriers.",
        quoted_texts=quoted or [],
        cited_authorities=[Authority(citation=CITE_A), Authority(citation=CITE_B)],
    )


def _holdings():
    result = asyncio.run(HoldingMisrepresentationCheck().run([_claim()], _ctx()))
    return result.findings


def _quotes():
    result = asyncio.run(QuoteIntegrityCheck().run([_claim([QUOTE_A])], _ctx()))
    return result.findings


def _per_citation(findings, citation: str):
    return [f for f in findings if f.about_citation == citation]


def test_holding_findings_name_their_own_citation_on_a_string_cite():
    findings = _holdings()
    # One finding per cited case; both adjudications were reached.
    assert len(findings) == 2, [f.summary for f in findings]
    assert all(f.determination is Determination.VERIFIED for f in findings)

    a = _per_citation(findings, CITE_A)
    b = _per_citation(findings, CITE_B)
    assert len(a) == 1 and len(b) == 1, [
        (f.about_citation, f.summary) for f in findings
    ]
    # Not mixed up: each finding's prose names the citation it is about.
    assert CITE_A in a[0].summary and CITE_B not in a[0].summary
    assert CITE_B in b[0].summary and CITE_A not in b[0].summary


def test_quote_findings_name_their_own_citation_on_a_string_cite():
    findings = _quotes()
    # A verifies the quotation; B does not contain it and is reported unverified.
    assert len(findings) == 2, [f.summary for f in findings]

    a = _per_citation(findings, CITE_A)
    b = _per_citation(findings, CITE_B)
    assert len(a) == 1 and len(b) == 1, [
        (f.about_citation, f.summary) for f in findings
    ]
    assert a[0].determination is Determination.VERIFIED
    assert b[0].determination is Determination.UNVERIFIED
    assert CITE_A in a[0].summary and CITE_B not in a[0].summary
    assert CITE_B in b[0].summary and CITE_A not in b[0].summary
