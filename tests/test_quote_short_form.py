"""A quotation credited to a short-form citation (Word run, 2026-12-08).

The brief cites Anderson in full in one paragraph, then later credits Twombly's words to it
by short form: "…plausible on its face," Anderson, 477 U.S. at 248; see also Bell Atlantic
Corp. v. Twombly, 550 U.S. 544 (2007). A short form was not extracted, so the quotation was
bound to the next full citation, Twombly, where the words are, and read "confirmed". Now a
short form is bound like a citation and resolved, by volume and reporter, to the full
citation it refers to earlier in the document; the quotation is tried against that case
only. A short form that refers to nothing leaves its quotation NOT CHECKED.

The case names are the brief's; the opinion texts here are made up. Nothing reaches the
network.
"""
from __future__ import annotations

import asyncio

from beacon import annotate as AN
from beacon import extract
from beacon.checks.quote_integrity import QuoteIntegrityCheck
from beacon.checks.base import CheckRegistry
from beacon.gate import SubmissionGate
from beacon.provenance import AuditLog
from beacon.schema import CheckClass, Determination, VerificationRequest
from beacon.verifier.base import StubVerifier
from test_about_citation_every_site import _ctx, _ResolvingSource

ANDERSON, CELOTEX, TWOMBLY = "477 U.S. 242", "477 U.S. 317", "550 U.S. 544"
QUOTE = "enough facts to state a claim to relief that is plausible on its face"

#: The brief's two paragraphs, as the Word run read them.
FULL = (
    "Summary judgment is mandated against a party who fails to make a showing. Celotex Corp. v. "
    "Catrett, 477 U.S. 317, 322 (1986). In 1986 Anderson v. Liberty Lobby, Inc., 477 U.S. 242, "
    "248 (1986), set the test for a genuine dispute, and Plaintiff's affidavit does not meet it."
)
SHORT = (
    "Plaintiff's theory needs “enough facts to state a claim to relief that is plausible on "
    "its face,” Anderson, 477 U.S. at 248; see also Bell Atlantic Corp. v. Twombly, 550 U.S. "
    "544 (2007), and at summary judgment it needs more."
)
BRIEF = FULL + "\n\n" + SHORT

ANDERSON_TEXT = "There is no issue for trial unless there is sufficient evidence. " * 40
ANDERSON_WITH_QUOTE = ANDERSON_TEXT + QUOTE + ". " + ANDERSON_TEXT
TWOMBLY_TEXT = ("The question is what a complaint must allege. " * 40) + QUOTE + ". " + ("Reversed. " * 20)
CELOTEX_TEXT = "Rule 56 mandates the entry of summary judgment. " * 40


def _quoting(text):
    an: dict = {}
    claims = [c for c in extract.extract_claims(text, anchors=an) if c.quoted_texts]
    assert len(claims) == 1, [c.text for c in claims]
    return claims[0], an[claims[0].claim_id]


def _check(claim, texts):
    return asyncio.run(QuoteIntegrityCheck().run([claim], _ctx(texts))).findings


def _rows(fs):
    return [(f.about_citation, f.determination, f.summary) for f in fs]


# --- 1. the brief's case ----------------------------------------------------------------------


def test_the_short_form_binds_the_quotation_to_the_case_it_refers_to():
    claim, anchor = _quoting(BRIEF)
    assert [a.citation for a in claim.cited_authorities] == [TWOMBLY]
    assert claim.quote_short_forms == ["477 U.S. at 248"]
    assert claim.quote_citations == [ANDERSON]
    assert [a.citation for a in claim.short_form_authorities] == [ANDERSON]
    assert claim.short_form_authorities[0].case_name.endswith("Liberty Lobby, Inc.")
    assert anchor.quote_citations == [ANDERSON]


def test_the_brief_quotation_is_not_confirmed_under_twombly():
    claim, _ = _quoting(BRIEF)
    fs = _check(claim, {ANDERSON: ANDERSON_TEXT, TWOMBLY: TWOMBLY_TEXT})
    assert not [f for f in fs if f.determination is Determination.VERIFIED], _rows(fs)
    assert not [f for f in fs if f.about_citation == TWOMBLY], _rows(fs)
    assert [(f.about_citation, f.determination) for f in fs] == [(ANDERSON, Determination.UNVERIFIED)], _rows(fs)


def test_without_the_short_form_the_quotation_reads_confirmed_under_twombly():
    # The Word run's result, rebuilt: the binding the code made before this fix. So the test
    # above can fail.
    claim, _ = _quoting(BRIEF)
    old = claim.model_copy(update={"quote_citations": [TWOMBLY], "quote_short_forms": [],
                                   "short_form_authorities": []})
    fs = _check(old, {ANDERSON: ANDERSON_TEXT, TWOMBLY: TWOMBLY_TEXT})
    assert [(f.about_citation, f.determination) for f in fs] == [(TWOMBLY, Determination.VERIFIED)], _rows(fs)


# --- 2. a short form that resolves ------------------------------------------------------------


def test_a_quotation_its_short_form_case_holds_is_confirmed_there():
    claim, _ = _quoting(BRIEF)
    fs = _check(claim, {ANDERSON: ANDERSON_WITH_QUOTE, TWOMBLY: TWOMBLY_TEXT})
    assert [(f.about_citation, f.determination) for f in fs] == [(ANDERSON, Determination.VERIFIED)], _rows(fs)


def test_the_short_form_resolves_to_the_nearest_first_page_at_or_before_its_pin():
    celotex = extract.Authority(citation=CELOTEX, case_name="Celotex Corp. v. Catrett")
    anderson = extract.Authority(citation=ANDERSON, case_name="Anderson v. Liberty Lobby, Inc.")
    earlier = [celotex, anderson]
    assert extract.resolve_short_form("477", "us", 248, earlier) is anderson
    assert extract.resolve_short_form("477", "us", 322, earlier) is celotex
    assert extract.resolve_short_form("477", "us", 200, earlier) is None
    assert extract.resolve_short_form("478", "us", 248, earlier) is None
    assert extract.resolve_short_form("477", "fsupp", 248, earlier) is None


# --- 3. a short form that resolves to nothing -------------------------------------------------


def test_a_short_form_with_no_full_citation_before_it_is_not_checked():
    claim, _ = _quoting(SHORT)  # no Anderson in full anywhere before it
    assert claim.quote_short_forms == ["477 U.S. at 248"]
    assert claim.quote_citations == [None]
    assert claim.short_form_authorities == []
    fs = _check(claim, {TWOMBLY: TWOMBLY_TEXT})
    assert [(f.about_citation, f.determination, f.summary, f.reached) for f in fs] == [
        (None, Determination.UNVERIFIED, "Quotation not checked: cited by short form (477 U.S. at 248)", False)
    ], _rows(fs)


def test_a_full_citation_after_the_short_form_is_not_what_it_refers_to():
    claim, _ = _quoting(SHORT + "\n\n" + FULL)
    assert claim.quote_citations == [None] and claim.quote_short_forms == ["477 U.S. at 248"]


# --- 4. full citations as before --------------------------------------------------------------


def test_a_sentence_with_no_short_form_binds_as_before():
    s = ("Plaintiff's theory needs “enough facts to state a claim to relief that is plausible on "
         "its face.” Bell Atlantic Corp. v. Twombly, 550 U.S. 544, 570 (2007).")
    claim, _ = _quoting(s)
    assert claim.quote_citations == [TWOMBLY]
    assert claim.quote_short_forms == [] and claim.short_form_authorities == []
    fs = _check(claim, {TWOMBLY: TWOMBLY_TEXT})
    assert [(f.about_citation, f.determination) for f in fs] == [(TWOMBLY, Determination.VERIFIED)], _rows(fs)


def test_a_short_form_inside_a_full_citation_is_not_a_second_place():
    # A pin cite in a full citation ("477 U.S. 242, 248") holds no "at", so it is no short form.
    claim, _ = _quoting("The rule asks whether “the evidence is such that a reasonable jury could "
                        "return a verdict for the nonmoving party,” Anderson v. Liberty Lobby, Inc., "
                        "477 U.S. 242, 248 (1986), and here it is not.")
    assert claim.quote_citations == [ANDERSON] and claim.quote_short_forms == []


def test_quote_short_forms_must_match_quoted_texts():
    import pytest
    from pydantic import ValidationError

    from beacon.schema import Authority, Claim
    with pytest.raises(ValidationError):
        Claim(claim_id="c1", text="x", cited_authorities=[Authority(citation="1 U.S. 1")],
              quoted_texts=["a quotation long enough to check"], quote_short_forms=[None, None])


# --- 5. Word placement ------------------------------------------------------------------------


def test_word_places_the_anderson_result_on_the_quotation_and_none_on_twombly(tmp_path):
    registry = CheckRegistry()
    registry.register(QuoteIntegrityCheck())
    gate = SubmissionGate(
        registry=registry,
        ground_truth=_ResolvingSource({ANDERSON: ANDERSON_TEXT, TWOMBLY: TWOMBLY_TEXT, CELOTEX: CELOTEX_TEXT}),
        verifier=StubVerifier(), audit=AuditLog(tmp_path / "audit.jsonl"), not_checked=frozenset(),
    )
    verdict = asyncio.run(gate.verify(VerificationRequest(
        output_text=BRIEF, claims=[], checks=[CheckClass.QUOTE_INTEGRITY])))
    p = AN.plan(verdict, BRIEF, first_paragraph=(0, len(FULL)), comment_on=AN.parse_comment_on("all"),
                colour=False, label_lines=[])
    quote = next(e for e in p.entries if e.kind == "quotation" and QUOTE[:20] in e.words)
    assert [f.about_citation for f in quote.findings] == [ANDERSON], [
        (f.about_citation, f.summary) for f in quote.findings]
    assert quote.findings[0].determination is Determination.UNVERIFIED
    twombly = [e for e in p.entries if e.kind == "citation" and e.words == TWOMBLY]
    assert twombly and all(f.check is not CheckClass.QUOTE_INTEGRITY for e in twombly for f in e.findings)
