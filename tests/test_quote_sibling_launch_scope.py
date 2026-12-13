"""Finding 8 (decisions 2026-12-06): in the shipped launch scope a quotation that its own case
confirmed was also tried under the neighboring citation, and that miss read "not verified",
set the sentence UNVERIFIED and kept both quotations gray in Word.

The quote check now tags such a miss with condition 2's kind, as it tags a withheld
accusation, so 6a's rule (`annotate.ranks_for_status`) keeps it out of the status, and the Word
comment leaves it out. All texts are made up; nothing here reaches the network.
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

from beacon import annotate as AN
from beacon.checks.quote_integrity import (
    QUOTE_ACCUSATIONS_THIS_RELEASE,
    AbstentionKind,
    QuoteIntegrityCheck,
)
from beacon.schema import CheckClass, Determination
from test_about_citation_every_site import CITE_A, CITE_B, _claim, _ctx
from test_annotate import HEADED, _run
from test_docx_intake import P, R, docx
from test_store_build import isolated  # noqa: F401  (fixture)

TAG = f"[{AbstentionKind.SIBLING_VERIFIED_THIS_QUOTATION}]"
Q_A = "the statute reaches every common carrier and the duty applies to all of them"
Q_B = "the contract permits recovery for the delay and the buyer may recover it"
TEXT_A = ("The panel reviewed the record at length. " * 30) + f"We hold that {Q_A}. " + ("Affirmed. " * 30)
TEXT_B = ("The question is a narrow one on this record. " * 30) + f"We conclude that {Q_B}. " + ("Reversed. " * 30)


def _findings(claims, texts):
    assert QUOTE_ACCUSATIONS_THIS_RELEASE is False  # the shipped scope these tests are about
    # In its own thread: the Word plan is made inside the intake command's event loop.
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(asyncio.run, QuoteIntegrityCheck().run(claims, _ctx(texts))).result().findings


def _rows(findings):
    return sorted((f.about_citation, f.determination.value, TAG in (f.summary or "")) for f in findings)


def test_each_quotation_confirmed_in_its_own_case_tags_its_miss_under_the_neighbor():
    # A is tried first, so Q_B misses under A before it verifies under B: the order varies.
    fs = _findings([_claim("two quotations", [CITE_A, CITE_B], [Q_A, Q_B])], {CITE_A: TEXT_A, CITE_B: TEXT_B})
    assert _rows(fs) == sorted([
        (CITE_A, "verified", False), (CITE_A, "unverified", True),
        (CITE_B, "verified", False), (CITE_B, "unverified", True),
    ]), [(f.about_citation, f.determination, f.summary) for f in fs]
    for f in fs:
        if TAG in (f.summary or ""):
            assert f.summary.startswith(f"Quotation from {f.about_citation} not verified {TAG}: "), f.summary
            assert "verified against another citation in this passage" in f.basis
            assert not AN.ranks_for_status(f)


def test_a_miss_whose_quotation_verified_nowhere_is_not_tagged():
    absent = "the equitable doctrine of laches bars stale claims only where prejudice is shown"
    fs = _findings([_claim("two quotations", [CITE_A, CITE_B], [Q_A, absent])], {CITE_A: TEXT_A, CITE_B: TEXT_B})
    misses = [f for f in fs if f.determination is Determination.UNVERIFIED]
    untagged = [f for f in misses if TAG not in (f.summary or "")]
    assert len(misses) == 3 and len(untagged) == 2, [(f.about_citation, f.summary) for f in fs]
    assert all(absent[:40] in f.summary for f in untagged)
    assert all(AN.ranks_for_status(f) for f in untagged)


def test_a_quotation_verified_in_another_sentence_does_not_tag_a_miss_here():
    one = _claim("first", [CITE_A], [Q_A])
    two = _claim("second", [CITE_B], [Q_A]).model_copy(update={"claim_id": "c2"})
    fs = _findings([one, two], {CITE_A: TEXT_A, CITE_B: TEXT_B})
    miss = [f for f in fs if f.claim_id == "c2"]
    assert len(miss) == 1 and miss[0].determination is Determination.UNVERIFIED and TAG not in miss[0].summary


# --- end to end through the Word plan: the two-quote, two-citation sentence -------------------


def _plan_with_real_quote_check(monkeypatch, tmp_path, texts_for, data=HEADED, n_quotes=2):
    """Run `data` (HEADED by default), replacing its quote findings (lookups are off there) with
    the real, shipped quote check's findings on the sentence's own quotations, against
    `texts_for(cites, quotes)`."""
    got: list = []
    real = AN.plan

    def spy(verdict, text, **k):
        (cid, anchor), = [(c, a) for c, a in verdict.claim_anchors.claims.items()
                          if len(a.quotes) == n_quotes and len(a.citations) == 2]
        quotes = [text[s:e].strip("“”\"").rstrip(".") for s, e in anchor.quotes]
        cites = [c.citation for c in anchor.citations]
        # The sentence's own binding, as extraction made it, so the shipped pairing runs.
        fs = _findings([_claim(text, cites, quotes).model_copy(
                           update={"claim_id": cid, "quote_citations": list(anchor.quote_citations)})],
                       texts_for(cites, quotes))
        rest = [f for f in verdict.findings if f.check is not CheckClass.QUOTE_INTEGRITY]
        p = real(verdict.model_copy(update={"findings": rest + fs}), text, **k)
        got.extend((i.label, i.author, i.lines) for i in p.items)
        return p

    monkeypatch.setattr(AN, "plan", spy)
    _run(tmp_path, "--annotate", data=data)
    return got


def _case_text(quote):
    return ("The panel reviewed the record at length. " * 30) + f"So {quote}. " + ("Affirmed. " * 30)


def test_two_quotations_each_confirmed_in_its_own_case_read_verified_with_no_neighbor_miss(
        isolated, tmp_path, monkeypatch):  # noqa: F811
    got = _plan_with_real_quote_check(
        monkeypatch, tmp_path, lambda cites, quotes: {c: _case_text(q) for c, q in zip(cites, quotes, strict=True)})
    quoted = [(label, a, lines) for label, a, lines in got if ": quotation " in label]
    assert len(quoted) == 2 and {a for _, a, _ in quoted} == {AN.AUTHOR.format(status=AN.VERIFIED)}, got
    # Each quotation is bound to its own citation (decisions 2026-12-07), so neither is tried
    # under its neighbor, each item carries its own check, and no line anywhere reads a miss.
    assert all(lines for _, _, lines in quoted), quoted
    assert not [x for _, _, lines in got for x in lines if "not verified" in x], got


def test_a_quotation_its_own_case_lacks_reads_unverified_and_the_other_verified(
        isolated, tmp_path, monkeypatch):  # noqa: F811
    # The other direction: the second case does not hold the second quotation anywhere.
    got = _plan_with_real_quote_check(
        monkeypatch, tmp_path, lambda cites, quotes: {cites[0]: _case_text(quotes[0]), cites[1]: _case_text("nothing")})
    # Each quotation now takes its own case's result (decisions 2026-12-07): the first is
    # confirmed in the first case, and the second, which its own case lacks, stays unverified.
    quoted = {label: a for label, a, _ in got if ": quotation " in label}
    assert sorted(quoted.values()) == [AN.AUTHOR.format(status=AN.UNVERIFIED), AN.AUTHOR.format(status=AN.VERIFIED)], got
    assert quoted[next(k for k in quoted if k.endswith("quotation 2"))] == AN.AUTHOR.format(status=AN.UNVERIFIED), got


# --- finding 6's single-quote case, on the shipped path ----------------------------------------

ONE_QUOTE = docx(P(R("The court held that \u201cthe duty reaches every common carrier in the state.\u201d "
                     "Alder v. Birch, 512 F.3d 101 (9th Cir. 2008); see also Cedar v. Dogwood, "
                     "513 F.3d 202 (9th Cir. 2009).")))


def test_finding_6_one_quotation_confirmed_under_one_of_two_citations_reads_verified(
        isolated, tmp_path, monkeypatch):  # noqa: F811
    # The quotation is in the first case only; the second case is cited for something else.
    got = _plan_with_real_quote_check(
        monkeypatch, tmp_path, lambda cites, quotes: {cites[0]: _case_text(quotes[0]), cites[1]: _case_text("other")},
        data=ONE_QUOTE, n_quotes=1)
    quote = [(a, lines) for label, a, lines in got if label.endswith(": quotation")]
    assert len(quote) == 1 and quote[0][0] == AN.AUTHOR.format(status=AN.VERIFIED), got
    assert not [x for x in quote[0][1] if "not verified" in x], quote
