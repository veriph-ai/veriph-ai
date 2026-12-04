"""A claim whose quotation was checked can hold a SECOND quotation that was not.

When a citing sentence has no extracted quotation but does hold quotation marks, the
quote check already says so (UNVERIFIED, "quotation present but not extracted"). When
the sentence has one quotation that WAS extracted and a second whose marks did not pair
— most often a multi-sentence quotation that sentence splitting cut in two — nothing
said so: the checked quotation's verdict stood for the whole claim. Measured on 53
briefs: 23 of 879 citing claims.
"""

from __future__ import annotations

import asyncio

from beacon.checks.base import CheckContext
from beacon.checks.quote_integrity import QuoteIntegrityCheck
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Claim, Determination, MatterContext
from beacon.textutil import unpaired_quote_marks

QUOTE = "the defendants could not tell which claims applied to them"


class _Identity:
    def attest(self) -> str:
        return "none/none [test] test direct"


class _Verifier:
    identity = _Identity()

    def assert_independent(self) -> None:
        return None


class _Audit:
    def append(self, *a, **k) -> str:
        return "no-audit"


class _Nothing:
    name = "test"

    def corpus_version(self):
        return {"snapshot": "test"}

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return Resolution(found=False, unavailable_reason="test")

    async def search(self, q, *, jurisdiction=None, limit=10):
        return []


def _further(text: str, quoted: list[str]) -> list:
    ctx = CheckContext(
        ground_truth=_Nothing(), verifier=_Verifier(), audit=_Audit(),
        correlation_id="t", context=MatterContext(jurisdiction="ca9"), content_digest="t",
    )
    claim = Claim(claim_id="c1", text=text, quoted_texts=quoted,
                  cited_authorities=[Authority(citation="630 F.3d 952")])
    findings = asyncio.run(QuoteIntegrityCheck().run([claim], ctx)).findings
    return [f for f in findings if "further quotation" in f.summary]


def test_a_cut_second_quotation_is_reported_unchecked() -> None:
    # The closing half of a quotation cut at a sentence boundary: a lone closing mark.
    text = (f"They possess only that power authorized by statute.” The court said "
            f"“{QUOTE}.” Destfino, 630 F.3d 952.")
    assert unpaired_quote_marks(text) == 1
    further = _further(text, [f"{QUOTE}."])
    assert len(further) == 1
    assert further[0].determination is Determination.UNVERIFIED


def test_a_claim_whose_every_quotation_paired_gets_no_further_report() -> None:
    text = f"The court said “{QUOTE}.” Destfino, 630 F.3d 952."
    assert unpaired_quote_marks(text) == 0
    assert _further(text, [f"{QUOTE}."]) == []


def test_a_claim_with_nothing_extracted_keeps_its_one_existing_report() -> None:
    # No checkable quotation. The existing UNVERIFIED fires; no second one.
    text = "which is not to be expanded by judicial decree.” Kokkonen, 630 F.3d 952."
    assert _further(text, []) == []


def test_an_untyped_straight_mark_counts_as_unpaired() -> None:
    assert unpaired_quote_marks('a"b and "alpha beta" here') == 1
