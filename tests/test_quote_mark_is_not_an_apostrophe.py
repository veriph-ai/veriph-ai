"""An apostrophe is not a quotation mark.

The quote check tells a citing claim with no extracted quotation apart from one with
nothing to check by asking whether its text holds a quotation mark. That test counted
the apostrophes ' and ’, so "Lujan v. Nat’l Wildlife Fed’n, 497 U.S. 871" was told
"the passage quotes 497 U.S. 871 but no quotation survived extraction … NOT checked":
an UNVERIFIED about a quotation that does not exist, and ANY UNVERIFIED makes the run
a WARNING. Measured on 53 briefs: 100 of 879 citing claims, in
40 briefs.

The rule: a double mark counts; a single mark counts only when it is NOT flanked by
letters on both sides and does NOT follow s/S with a non-letter after it (a plural
possessive).
"""

from __future__ import annotations

import asyncio

from beacon.checks.base import CheckContext
from beacon.checks.quote_integrity import QuoteIntegrityCheck
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Claim, Determination, MatterContext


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


def _determinations(text: str) -> list[Determination]:
    ctx = CheckContext(
        ground_truth=_Nothing(), verifier=_Verifier(), audit=_Audit(),
        correlation_id="t", context=MatterContext(jurisdiction="ca9"), content_digest="t",
    )
    claim = Claim(claim_id="c1", text=text,
                  cited_authorities=[Authority(citation="497 U.S. 871")])
    findings = asyncio.run(QuoteIntegrityCheck().run([claim], ctx)).findings
    return [f.determination for f in findings]


def test_an_apostrophe_inside_a_word_is_not_a_quotation() -> None:
    text = "See Lujan v. Nat’l Wildlife Fed’n, 497 U.S. 871, 888 (1990)."
    assert _determinations(text) == [Determination.NOT_APPLICABLE]


def test_a_straight_apostrophe_inside_a_word_is_not_a_quotation() -> None:
    text = "See Nix v. O'Malley, 497 U.S. 871, 888 (1990)."
    assert _determinations(text) == [Determination.NOT_APPLICABLE]


def test_a_double_mark_with_nothing_extracted_is_still_unverified() -> None:
    text = 'The court said "Dates may vary." Lujan, 497 U.S. 871, 888 (1990).'
    assert _determinations(text) == [Determination.UNVERIFIED]


def test_a_single_mark_with_a_space_beside_it_is_still_a_quotation_mark() -> None:
    text = "The court called it ‘settled law,’ Lujan, 497 U.S. 871, 888 (1990)."
    assert _determinations(text) == [Determination.UNVERIFIED]


def test_a_plural_possessive_is_not_a_quotation() -> None:
    """A single mark after s/S with a non-letter
    after it is a possessive. The cost, declared: a single-quoted quotation ending in
    "s" whose OPENING mark was lost is no longer reported. With its opening mark it
    still is (test below)."""
    text = "The attorneys’ fees award stands. Lujan, 497 U.S. 871, 888 (1990)."
    assert _determinations(text) == [Determination.NOT_APPLICABLE]
    straight = "The attorneys' fees award stands. Lujan, 497 U.S. 871, 888 (1990)."
    assert _determinations(straight) == [Determination.NOT_APPLICABLE]


def test_an_ocr_section_sign_is_still_counted() -> None:
    """Declared residual: OCR renders § as a single mark before a digit. It is not after
    s/S or between letters, so it still counts — an UNVERIFIED the rule cannot avoid."""
    text = "Under ’ 1983 the claim fails. Lujan, 497 U.S. 871, 888 (1990)."
    assert _determinations(text) == [Determination.UNVERIFIED]


def test_a_single_quoted_quotation_ending_in_s_with_its_opening_mark_is_still_reported() -> None:
    """The s-rule skips only the CLOSING mark; the intact opening mark still counts."""
    text = "It requires ‘reasonable efforts’ Lujan, 497 U.S. 871, 888 (1990)."
    assert _determinations(text) == [Determination.UNVERIFIED]
