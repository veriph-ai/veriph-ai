"""Two quotation defects from a Word run on a test brief (2026-12-07).

1. A soft hyphen at a line end. Slip opinions print "conclu" + U+00AD + newline + "sory".
   The normalizers dropped the soft hyphen and turned the newline into a space, so
   "conclusory" read "conclu sory" and a correctly copied quotation from Ashcroft v. Iqbal
   was not confirmed.
2. A quotation tried against every citation of its sentence. When two sentences were read
   as one, a quotation the brief cites to Twombly was tried against Iqbal, matched in a
   dissent there, and read "confirmed in 556 U.S. 662". Each quotation is now bound to one
   citation, and tried only against it.

All texts are made up or are short passages of public opinions; nothing reaches the network.
"""
from __future__ import annotations

import asyncio

from beacon import extract
from beacon.checks import quote_integrity as qi
from beacon.checks.quote_integrity import QuoteIntegrityCheck
from beacon.extract import bind_quotations
from beacon.schema import Determination
from beacon.textutil import normalise_for_comparison
from test_about_citation_every_site import _claim, _ctx

# --- 1. soft hyphen at a line end -------------------------------------------------------------

#: The Iqbal majority at 556 U.S. 678, laid out as CourtListener's slip text prints it: soft
#: hyphens (U+00AD) at line ends, then a newline.
IQBAL_SLIP = (
    "   Two working principles underlie our decision in\n"
    "Twombly. First, the tenet that a court must accept as true\n"
    "all of the allegations contained in a complaint is inappli­\n"
    "cable to legal conclusions. Threadbare recitals of the\n"
    "elements of a cause of action, supported by mere conclu­\n"
    "sory statements, do not suffice. Id., at 555 (Although for\n"
    "the purposes of a motion to dismiss we must take all of the\n"
)
IQBAL_QUOTE = ("Threadbare recitals of the elements of a cause of action, supported by mere conclusory "
               "statements, do not suffice.")


def test_a_soft_hyphen_at_a_line_end_joins_the_word():
    assert normalise_for_comparison("conclu­\nsory") == "conclusory"
    assert normalise_for_comparison("conclu­ \r\n  sory") == "conclusory"
    # Control: a real hyphen at a line end already joined, and still does.
    assert normalise_for_comparison("conclu-\nsory") == "conclusory"


def test_a_soft_hyphen_not_at_a_line_end_is_dropped_and_a_space_stays():
    assert normalise_for_comparison("conclu­sory") == "conclusory"
    assert normalise_for_comparison("conclu­ sory") == "conclu sory"


def test_the_iqbal_quotation_is_found_in_the_slip_layout():
    tier, _, _ = qi._best_match(IQBAL_QUOTE, [(IQBAL_SLIP, "010combined")])
    assert tier in qi._VERIFIED_TIERS, tier
    # Without the join (the old behavior, rebuilt here) the same text misses: the test can fail.
    old = normalise_for_comparison(IQBAL_SLIP.replace("­\n", " \n"))
    assert normalise_for_comparison(IQBAL_QUOTE).rstrip(".") not in old


def test_the_two_normalizers_stay_byte_equal_on_soft_hyphens():
    for text in (IQBAL_SLIP, "a­\nb", "a­\r\nb", "a­ \n b", "a­b", "a­ b", "a-\nb"):
        mapped, offsets = qi._m_normalise(text, list(range(len(text))))
        assert mapped == normalise_for_comparison(text), repr(text)
        assert len(offsets) == len(mapped)
    assert qi._prepared_source_map(IQBAL_SLIP) is not None


# --- 2. each quotation bound to its own citation ----------------------------------------------

TWOMBLY, IQBAL = "550 U.S. 544", "556 U.S. 662"
TWOMBLY_QUOTE = "enough facts to state a claim to relief that is plausible on its face."

#: The Word run's shape: two sentences the splitter reads as one claim.
MERGED = (
    "Even at the pleading stage, a complaint must contain “enough facts to state a claim to "
    "relief that is plausible on its face.” Bell Atlantic Corp. v. Twombly, 550 U.S. 544, 570 "
    "(2007). “Threadbare recitals of the elements of a cause of action, supported by mere "
    "conclusory statements, do not suffice.” Ashcroft v. Iqbal, 556 U.S. 662, 678 (2009)."
)

#: Iqbal's text with the Twombly words only in a dissent, as in the real record.
IQBAL_TEXT = (
    ("The Court of Appeals considered the complaint at length. " * 30)
    + IQBAL_SLIP
    + ("The judgment is reversed. " * 20)
    + "JUSTICE SOUTER, with whom JUSTICE STEVENS joins, dissenting. Iqbal's complaint therefore "
    "contains “enough facts to state a claim to relief that is plausible on its face.” "
    + ("I respectfully dissent. " * 20)
)
#: Twombly's text without the quoted words, so the quotation can be confirmed only under Iqbal.
TWOMBLY_TEXT = ("The question is what a complaint must allege under Rule 8. " * 40)


def _merged_claim():
    an: dict = {}
    claims = [c for c in extract.extract_claims(MERGED, anchors=an) if c.quoted_texts]
    assert len(claims) == 1, [c.text for c in claims]  # the shape: one claim, two quotations
    return claims[0], an[claims[0].claim_id]


def test_the_merged_claim_binds_each_quotation_to_the_citation_after_it():
    claim, anchor = _merged_claim()
    assert [a.citation for a in claim.cited_authorities] == [TWOMBLY, IQBAL]
    assert claim.quote_citations == [TWOMBLY, IQBAL]
    assert anchor.quote_citations == [TWOMBLY, IQBAL]
    assert len(anchor.quotes) == 2


def test_a_quotation_in_a_parenthetical_binds_to_the_citation_before_it():
    s = ("See Alder v. Birch, 512 F.3d 101, 104 (9th Cir. 2008) (“the duty reaches every carrier "
         "in the state”); Cedar v. Dogwood, 513 F.3d 202, 205 (9th Cir. 2009).")
    c = next(c for c in extract.extract_claims(s) if c.quoted_texts)
    assert c.quote_citations == ["512 F.3d 101"]


def test_a_quotation_with_no_citation_after_it_binds_to_the_one_before():
    s = ("In Alder v. Birch, 512 F.3d 101, 104 (9th Cir. 2008), the court said that “the duty "
         "reaches every carrier in the state.”")
    c = next(c for c in extract.extract_claims(s) if c.quoted_texts)
    assert c.quote_citations == ["512 F.3d 101"]


def test_bind_quotations_rule_by_rule():
    s = "A 1 (x “q1”) “q2” B 2 “q3”"
    a, b = (s.index("A"), s.index("A") + 3), (s.index("B"), s.index("B") + 3)
    q1 = (s.index("“q1"), s.index("q1”") + 3)
    q2 = (s.index("“q2"), s.index("q2”") + 3)
    q3 = (s.index("“q3"), s.index("q3”") + 3)
    assert bind_quotations(s, [q1, q2, q3], [a, b]) == [0, 1, 1]
    assert bind_quotations(s, [q1], []) == [None]


def _check(claim, texts):
    return asyncio.run(QuoteIntegrityCheck().run([claim], _ctx(texts))).findings


def test_a_quotation_found_only_under_another_case_never_reads_confirmed():
    claim, _ = _merged_claim()
    fs = _check(claim, {TWOMBLY: TWOMBLY_TEXT, IQBAL: IQBAL_TEXT})
    rows = [(f.about_citation, f.determination, f.summary) for f in fs]
    # The Twombly quotation is tried under Twombly only, which lacks it: not confirmed.
    under_twombly = [f for f in fs if f.about_citation == TWOMBLY]
    assert under_twombly and all(f.determination is not Determination.VERIFIED for f in under_twombly), rows
    # Iqbal's one row is its own quotation, confirmed; the Twombly words in its dissent confirm nothing.
    under_iqbal = [f for f in fs if f.about_citation == IQBAL]
    assert [f.determination for f in under_iqbal] == [Determination.VERIFIED], rows
    assert all("plausible on its face" not in (f.summary or "") + (f.basis or "") for f in under_iqbal), rows


def test_without_the_binding_the_twombly_quotation_reads_confirmed_under_iqbal():
    # The failure this file fixes, rebuilt: with no binding the old pairing runs and the
    # Twombly quotation is confirmed in Iqbal's text. So the test above can fail.
    claim, _ = _merged_claim()
    unbound = claim.model_copy(update={"quote_citations": []})
    fs = _check(unbound, {TWOMBLY: TWOMBLY_TEXT, IQBAL: IQBAL_TEXT})
    assert len([f for f in fs if f.about_citation == IQBAL and f.determination is Determination.VERIFIED]) == 2, [
        (f.about_citation, f.determination) for f in fs]


def test_a_binding_naming_no_citation_of_the_claim_checks_against_every_citation():
    c = _claim("x", ["111 F.3d 1", "222 F.3d 2"], ["the statute reaches every common carrier in the state"])
    c = c.model_copy(update={"quote_citations": ["999 F.3d 9"]})
    fs = _check(c, {"111 F.3d 1": "a " * 900 + "the statute reaches every common carrier in the state",
                    "222 F.3d 2": "b " * 900})
    assert {f.about_citation for f in fs} == {"111 F.3d 1", "222 F.3d 2"}


def test_quote_citations_must_match_quoted_texts():
    import pytest
    from pydantic import ValidationError

    from beacon.schema import Authority, Claim
    with pytest.raises(ValidationError):
        Claim(claim_id="c1", text="x", cited_authorities=[Authority(citation="1 U.S. 1")],
              quoted_texts=["a quotation long enough to check"], quote_citations=["1 U.S. 1", None])
