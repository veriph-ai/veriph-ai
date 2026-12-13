"""A quotation whose sentence cites only a short form ("…,” Anderson, 477 U.S. at 248, and …).

Short forms were looked for only in a sentence that also held a full citation. A sentence
citing only the short form bound its quotation to nothing: the sentence was dropped, so the
quotation had no row at all, or it was kept and the quotation read "attributes it to no
source". Now the short form binds and resolves as in a sentence with a full citation.

The case names are public; the opinion texts are made up. Nothing reaches the network.
"""
from __future__ import annotations

import asyncio

from beacon import extract
from beacon.checks.base import CheckRegistry
from beacon.checks.quote_integrity import QuoteIntegrityCheck
from beacon.gate import SubmissionGate
from beacon.provenance import AuditLog
from beacon.schema import CheckClass, Determination, VerificationRequest
from beacon.verifier.base import StubVerifier
from test_about_citation_every_site import _ctx, _ResolvingSource
from test_quote_short_form import ANDERSON, ANDERSON_TEXT, ANDERSON_WITH_QUOTE, FULL, QUOTE

#: The quotation's sentence cites Anderson by short form and nothing else.
ALONE = (
    "Plaintiff's theory needs “enough facts to state a claim to relief that is plausible on "
    "its face,” Anderson, 477 U.S. at 248, and at summary judgment it needs more."
)
BRIEF = FULL + "\n\n" + ALONE


def _quoting(text):
    claims = [c for c in extract.extract_claims(text) if c.quoted_texts]
    assert len(claims) == 1, [c.text for c in extract.extract_claims(text)]
    return claims[0]


def _check(claim, texts):
    return asyncio.run(QuoteIntegrityCheck().run([claim], _ctx(texts))).findings


def _rows(fs):
    return [(f.about_citation, f.determination, f.summary) for f in fs]


def test_the_short_form_alone_binds_the_quotation_to_its_case():
    claim = _quoting(BRIEF)
    assert claim.cited_authorities == []
    assert claim.quote_short_forms == ["477 U.S. at 248"]
    assert claim.quote_citations == [ANDERSON]
    assert [a.citation for a in claim.short_form_authorities] == [ANDERSON]


def test_a_quotation_its_case_lacks_is_not_confirmed():
    fs = _check(_quoting(BRIEF), {ANDERSON: ANDERSON_TEXT})
    assert [(f.about_citation, f.determination) for f in fs] == [
        (ANDERSON, Determination.UNVERIFIED)], _rows(fs)


def test_a_quotation_its_case_holds_is_confirmed():
    fs = _check(_quoting(BRIEF), {ANDERSON: ANDERSON_WITH_QUOTE})
    assert [(f.about_citation, f.determination) for f in fs] == [
        (ANDERSON, Determination.VERIFIED)], _rows(fs)


def test_a_short_form_alone_with_nothing_before_it_says_it_was_not_checked():
    claim = _quoting(ALONE)
    assert claim.quote_citations == [None] and claim.quote_short_forms == ["477 U.S. at 248"]
    fs = _check(claim, {})
    assert [(f.determination, f.summary) for f in fs] == [
        (Determination.UNVERIFIED, "Quotation not checked: cited by short form (477 U.S. at 248)")
    ], _rows(fs)
    assert all("no source" not in (f.basis or "") for f in fs)


def test_a_quotation_with_no_citation_at_all_is_still_not_applicable():
    s = ("The legal standard requires “enough facts to state a claim to relief that is "
         "plausible on its face” and nothing more than that at this stage of the case.")
    claims = [c for c in extract.extract_claims(s) if c.quoted_texts]
    fs = asyncio.run(QuoteIntegrityCheck().run(claims, _ctx({}))).findings
    assert claims and [f.determination for f in fs] == [Determination.NOT_APPLICABLE], _rows(fs)


def test_through_the_gate_the_quotation_has_a_row_under_its_case(tmp_path):
    registry = CheckRegistry()
    registry.register(QuoteIntegrityCheck())
    gate = SubmissionGate(
        registry=registry, ground_truth=_ResolvingSource({ANDERSON: ANDERSON_TEXT}),
        verifier=StubVerifier(), audit=AuditLog(tmp_path / "audit.jsonl"), not_checked=frozenset(),
    )
    verdict = asyncio.run(gate.verify(VerificationRequest(
        output_text=BRIEF, claims=[], checks=[CheckClass.QUOTE_INTEGRITY])))
    rows = [(f.about_citation, f.determination) for f in verdict.findings
            if f.check is CheckClass.QUOTE_INTEGRITY]
    assert (ANDERSON, Determination.UNVERIFIED) in rows, rows
    assert QUOTE in BRIEF
