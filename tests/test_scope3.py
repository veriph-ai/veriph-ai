"""Scope 3 of release 1: three quotation kinds that read verified now read unverified.

Rule A: an inner ellipsis that leaves out a negation. Rule B: a bracket that changes or adds
words. Rule C: a quotation found only in a dissent. Made-up texts only; no network.

`test_a_…`, `test_b_…` and `test_c_…` fail on R (ce00b25); `test_keep_…` pass on R and on
the fix. The file loads on R: the new tier is named only inside a test.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from beacon.checks import quote_integrity as Q
from beacon.checks.base import CheckContext
from beacon.checks.quote_integrity import MatchTier, QuoteIntegrityCheck, match_quote
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Claim, Determination, MatterContext

CITE = "912 F.2d 345"

#: The served words (approved by the owner as written, 2026-11-28).
A1 = f"Quotation from {CITE} not verified (an ellipsis leaves out a negation)"
A2_FIRST = ("Every fragment of the elided quotation appears in the source, in order, but wherever "
            "they are placed, the source text an ellipsis leaves out holds a negation ({word!r}).")
A2_REST = (" Leaving out a negation can reverse what the court said, so veriph.ai does not verify the "
           "quotation. This is NOT a finding that the quotation is inaccurate. Read the omitted text.")
B1 = f"Quotation from {CITE} not verified (a bracket changes or adds words)"
B2 = ("A bracketed change can alter what the court said, and veriph.ai does not judge meaning, so "
      "the quotation is not verified. This is NOT a finding that the quotation is inaccurate. "
      "Compare the bracketed words with the source.")
C1 = f"Quotation from {CITE} not verified (found only in a dissent)"
C2 = ("The wording was found only in a dissent, not in the opinion of the court. A dissent is "
      "not the holding, so veriph.ai does not verify the quotation as the court's. This is NOT a "
      "finding that the quotation is inaccurate. If the brief quotes the dissent and says so, "
      "the wording matched.")


def _over_negation():
    return MatchTier("elided_over_negation")


class _Source:
    name = "test"

    def __init__(self, r):
        self._r = r

    def corpus_version(self):
        return {"snapshot": "test"}

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return self._r

    async def search(self, q, *, jurisdiction=None, limit=10):
        return []


def _finding(subs, quote, *, accuse=False):
    """The one finding for `quote` cited to CITE, against the case texts `subs`."""
    r = Resolution(
        found=True, full_text=subs[0][0], opinion_type=subs[0][1], sub_opinions=list(subs),
        authority=Authority(citation=CITE, case_name="Alder v. Birch", retrieved_from="test"),
    )
    ctx = CheckContext(
        ground_truth=_Source(r),
        verifier=SimpleNamespace(identity=SimpleNamespace(attest=lambda: "none"),
                                 assert_independent=lambda: None),
        audit=SimpleNamespace(append=lambda *a, **k: "x"), correlation_id="t",
        context=MatterContext(jurisdiction="ca9"), content_digest="t",
    )
    claim = Claim(claim_id="c1", text=f'It said "{quote}".',
                  cited_authorities=[Authority(citation=CITE)], quoted_texts=[quote])
    (f,) = asyncio.run(QuoteIntegrityCheck(accuse=accuse).run([claim], ctx)).findings
    return f


def _lead(text):
    return [(text, "020lead")]


def _assert_a(f, word):
    assert f.determination is Determination.UNVERIFIED and f.reached and f.severity is None
    assert f.summary == A1
    assert f.basis.startswith(A2_FIRST.format(word=word) + A2_REST)


# --- Rule A: an inner ellipsis that leaves out a negation ------------------------------------

HEAD = "the board held that the permit was valid"
TAIL = "the inspector acted in good faith when the order issued"
QUOTE_A = "The board held that the permit was valid . . . the inspector acted in good faith when the order issued"


def _source_a(between):
    return f"The board held that the permit was valid. It {between} that {TAIL}. Affirmed."


@pytest.mark.parametrize("between,word", [("did not find", "not"), ("didn't find", "didn't"),
                                          ("never found", "never")])
def test_a_a_negation_in_the_gap_is_not_verified_by_match_quote(between, word):
    tier, explanation = match_quote(QUOTE_A, _source_a(between))
    assert tier is _over_negation()
    assert explanation == A2_FIRST.format(word=word)


@pytest.mark.parametrize("between,word", [("did not find", "not"), ("didn't find", "didn't"),
                                          ("never found", "never")])
def test_a_a_negation_in_the_gap_reads_unverified_in_the_finding(between, word):
    _assert_a(_finding(_lead(_source_a(between)), QUOTE_A), word)


#: Only rule U places it: the brief has "the application" where the text has "a application".
U_SOURCE = ("The commission reviewed a application for the license in full and at length. "
            "It did not decide whether the applicant met every standard of the building code.")
U_QUOTE = ("The commission reviewed the application for the license in full and at length "
           "... whether the applicant met every standard of the building code")


def test_a_a_quotation_only_rule_u_places_with_a_negation_in_its_gap():
    assert match_quote(U_QUOTE, U_SOURCE)[0] in Q._ABSENCE_TIERS
    tier, explanation, _ = Q._best_match(U_QUOTE, _lead(U_SOURCE))
    assert tier is _over_negation() and explanation == A2_FIRST.format(word="not")
    _assert_a(_finding(_lead(U_SOURCE), U_QUOTE), "not")


def test_a_with_accuse_on_it_reads_unverified_not_flagged():
    _assert_a(_finding(_lead(_source_a("did not find")), QUOTE_A, accuse=True), "not")


#: The first fragment twice: the leftmost placement leaves out "not", the second does not.
TWICE = ("The court held that the statute applies here. It did not hold more than that. "
         "The court held that the statute applies here and the remedy is a new trial for the defendant.")
TWICE_QUOTE = "The court held that the statute applies here . . . the remedy is a new trial for the defendant"


def test_keep_a_placement_with_no_negation_verifies_when_the_leftmost_has_one():
    assert match_quote(TWICE_QUOTE, TWICE)[0] is MatchTier.ELIDED
    f = _finding(_lead(TWICE), TWICE_QUOTE)
    assert f.determination is Determination.VERIFIED and f.summary == f"Quotation confirmed in {CITE} (elided)"


CLEAN = ("The agency issued the permit after a full hearing on the record. The applicant then "
         "built the bridge over the river as planned.")


@pytest.mark.parametrize("quote,tier", [
    ("The agency issued the permit after a full hearing . . . the bridge over the river as planned",
     MatchTier.ELIDED),
    ("The agency issued the permit after a full hearing on the record.", MatchTier.EXACT),
])
def test_keep_a_clean_ellipsis_and_an_exact_match_verify(quote, tier):
    assert match_quote(quote, CLEAN)[0] is tier
    f = _finding(_lead(CLEAN), quote)
    assert f.determination is Determination.VERIFIED and f.summary.endswith(f"({tier})")


def test_keep_a_gap_word_that_only_contains_not_is_no_negation():
    source = ("The agency issued the permit after a full hearing. It gave notice to another owner "
              "about the knot in the beam. The applicant then built the bridge as planned.")
    quote = "The agency issued the permit after a full hearing . . . The applicant then built the bridge as planned"
    assert match_quote(quote, source)[0] is MatchTier.ELIDED
    assert _finding(_lead(source), quote).determination is Determination.VERIFIED


# --- Rule B: a bracket that changes or adds words ---------------------------------------------

def _assert_b(f):
    assert f.determination is Determination.UNVERIFIED and f.reached and f.severity is None
    assert f.summary == B1
    assert f.basis.startswith("The words outside the brackets") and f.basis.endswith(". " + B2)


@pytest.mark.parametrize("source,quote", [
    ("The court held that the tenant was liable for the full rent owed under the lease agreement.",
     "the tenant was [not] liable for the full rent owed under the lease agreement"),
    ("After a long delay he signed the contract before the deadline set by the board of directors.",
     "[The defendant] signed the contract before the deadline set by the board of directors"),
])
def test_b_a_bracket_that_changes_or_adds_words_reads_unverified(source, quote):
    assert match_quote(quote, source)[0] is MatchTier.BRACKETED
    _assert_b(_finding(_lead(source), quote))


def test_b_with_accuse_on_it_reads_unverified_not_flagged():
    source = "The court held that the tenant was liable for the full rent owed under the lease agreement."
    _assert_b(_finding(_lead(source), "the tenant was [not] liable for the full rent owed under the lease agreement",
                       accuse=True))


@pytest.mark.parametrize("quote", [
    "[T]he court found the contract valid and enforceable against both parties",
    "the [court] found the contract valid and enforceable against both parties",
])
def test_keep_a_case_change_and_a_faithful_bracket_verify(quote):
    source = "We agree. the court found the contract valid and enforceable against both parties. Affirmed."
    f = _finding(_lead(source), quote)
    assert f.determination is Determination.VERIFIED


# --- Rule C: found only in a dissent ----------------------------------------------------------

QUOTE_C = "the county's duty to inspect the granite bridge arises every year"
HOLDS = f"We begin with the record. {QUOTE_C}. Affirmed."
OTHER = "The court considered the pleading at length. " * 40


def _assert_c(f):
    assert f.determination is Determination.UNVERIFIED and f.reached and f.severity is None
    assert f.summary == C1 and f.basis.startswith(C2)


@pytest.mark.parametrize("subs", [
    [(OTHER, "020lead"), (HOLDS, "040dissent")],
    [(HOLDS, "040dissent")],
    [(OTHER, "020lead"), (HOLDS, " 040Dissent ")],
], ids=["lead-lacks-it", "only-text-a-dissent", "spaced-capital-code"])
def test_c_found_only_in_a_dissent_reads_unverified(subs):
    _assert_c(_finding(subs, QUOTE_C))


def test_c_with_accuse_on_it_reads_unverified_not_flagged():
    _assert_c(_finding([(OTHER, "020lead"), (HOLDS, "040dissent")], QUOTE_C, accuse=True))


def test_c_a_lead_that_holds_it_only_bracketed_does_not_count():
    lead = "We begin with the record. the town's duty to inspect the granite bridge arises every year. Affirmed."
    quote = "the [county's] duty to inspect the granite bridge arises every year"
    dissent = f"We begin with the record. {quote.replace('[', '').replace(']', '')}. Affirmed."
    assert Q._best_match(quote, [(lead, "020lead")])[0] is MatchTier.BRACKETED
    _assert_c(_finding([(lead, "020lead"), (dissent, "040dissent")], quote))


@pytest.mark.parametrize("subs", [
    [(HOLDS, "020lead"), (HOLDS, "040dissent")],
    [(HOLDS, "040dissent"), (HOLDS, "030concurrence")],
    [(OTHER, "020lead"), (HOLDS, "030concurrence")],
    [(OTHER, "020lead"), (HOLDS, "035concurrenceinpart")],
    [(OTHER, "020lead"), (HOLDS, "010combined")],
    [(OTHER, "020lead"), (HOLDS, "999madeup")],
    [(OTHER, "020lead"), (HOLDS, "dissent")],
], ids=["lead-and-dissent", "dissent-first-and-concurrence", "concurrence-only",
        "concurrence-in-part", "combined", "unknown-type", "raw-dissent-word"])
def test_keep_a_quotation_a_non_dissent_text_verifies_stays_verified(subs):
    f = _finding(subs, QUOTE_C)
    assert f.determination is Determination.VERIFIED and f.summary == f"Quotation confirmed in {CITE} (exact)"
    assert "found only in a dissent" not in f.basis
