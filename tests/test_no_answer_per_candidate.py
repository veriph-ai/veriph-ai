"""A verifier no-answer costs one candidate or one position, never the whole check (F-esc).

Fixed in release 1 (2026-11-27, commit c014987). Found the same day: on a local
model, a `VerifierNoAnswer` from one call left `AdverseAuthorityOmissionCheck.run`,
and the gate replaced every finding of the check, real flags included, with one
"failed to complete". On a local model server, 8 of 64 tuning items stopped at the query
call that way, on 3 of 3 runs.

All deterministic: a scripted verifier, no model, no CourtListener.
"""
from __future__ import annotations

import httpx
import pytest

from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.checks.base import CheckContext
from beacon.groundtruth.courtlistener import CourtListenerSource, Resolution
from beacon.provenance import AuditLog
from beacon.schema import Authority, Claim, Determination, MatterContext
from beacon.verifier.base import Adjudication, StubVerifier, VerifierNoAnswer

BODY = (
    "We hold that the statute does not reach this conduct, because the text is "
    "limited to knowing violations and we conclude the legislature meant what it said. "
) * 16
GOOD, BAD = "300 F. Supp. 3d 1", "301 F. Supp. 3d 2"
TEXTS = {GOOD: "MARKER-GOOD " + BODY, BAD: "MARKER-BAD " + BODY}
POS_OK = "Hot pursuit of a misdemeanant always justifies warrantless entry."
POS_FAIL = "A warrantless entry to arrest for a traffic offence is always reasonable."
SECRET = "a message that must not reach any finding"


def _a(c):
    return Authority(citation=c, case_name="X v. Y", retrieved_from="stub")


def _ctx(tmp_path, *, judged, searched, fail_query_for=None):
    class Source(CourtListenerSource):
        @property
        def supports_search(self):
            return True

        async def search(self, q, *, jurisdiction=None, limit=10):
            searched.append(q)
            return [_a(GOOD), _a(BAD)]

        async def resolve(self, citation, *, need_text=False, **kwargs):
            return Resolution(found=True, authority=_a(citation), full_text=TEXTS[citation])

    class Verifier(StubVerifier):
        async def adjudicate(self, *, question, source_material, claim, max_tokens=1024):
            if "Compose a search query" in question:
                if fail_query_for and fail_query_for in claim:
                    raise VerifierNoAnswer("length", SECRET)
                return Adjudication(answer="query " + str(len(searched)), reasoning="s")
            if fail_query_for is None and "MARKER-BAD" in source_material:
                raise VerifierNoAnswer("length", SECRET)
            if "MARKER-GOOD" in source_material:
                judged.append(1)
            if "BIND the stated forum" in question:
                return Adjudication(answer="BINDING", reasoning="s")
            return Adjudication(answer="ADVERSE", reasoning="s")

    return CheckContext(
        ground_truth=Source(), verifier=Verifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"), correlation_id="r",
        context=MatterContext(jurisdiction="cand"), content_digest="sha256:0",
    )


def _text(f):
    return (f.basis or "") + " " + (f.summary or "")


@pytest.mark.asyncio
async def test_a_no_answer_on_one_candidate_leaves_the_other_judged(tmp_path):
    judged, searched = [], []
    result = await AdverseAuthorityOmissionCheck().run(
        [Claim(claim_id="c1", text=POS_OK)], _ctx(tmp_path, judged=judged, searched=searched))
    assert judged, "the good candidate was never judged"
    assert [f for f in result.findings if f.determination is Determination.FLAGGED and GOOD in _text(f)]
    (bad,) = [f for f in result.findings if f.determination is Determination.UNVERIFIED and BAD in _text(f)]
    assert "has not been cleared" in bad.basis, bad.basis
    assert "kind length" in bad.basis, bad.basis
    assert not any(SECRET in _text(f) for f in result.findings)


@pytest.mark.asyncio
async def test_a_no_answer_on_one_query_leaves_the_other_position_searched(tmp_path):
    judged, searched = [], []
    result = await AdverseAuthorityOmissionCheck().run(
        [Claim(claim_id="c1", text=POS_FAIL), Claim(claim_id="c2", text=POS_OK)],
        _ctx(tmp_path, judged=judged, searched=searched, fail_query_for="traffic offence"))
    assert searched, "the other position was never searched"
    assert judged, "the other position's candidates were never judged"
    not_searched = [f for f in result.findings
                    if f.summary == "Position not searched — no answer from the verifier"
                    and f.claim_id == "c1"]
    assert len(not_searched) == 1, [f.summary for f in result.findings]
    assert not_searched[0].determination is Determination.UNVERIFIED
    assert "kind length" in not_searched[0].basis, not_searched[0].basis
    assert [f for f in result.findings if f.determination is Determination.FLAGGED and f.claim_id == "c2"]
    assert not any(SECRET in _text(f) for f in result.findings)


@pytest.mark.asyncio
async def test_the_scope_sentence_names_a_no_answer_on_the_query_call(tmp_path):
    """F3: when the only unsearched position is a verifier no-answer, the VERIFIED
    scope sentence names that cause and its kind, not the two older causes."""
    judged, searched = [], []
    ctx = _ctx(tmp_path, judged=judged, searched=searched, fail_query_for="traffic offence")
    inner = ctx.verifier.adjudicate

    async def adjudicate(*, question, source_material, claim, max_tokens=1024):
        if "Compose a search query" in question or "BIND the stated forum" in question:
            return await inner(question=question, source_material=source_material,
                               claim=claim, max_tokens=max_tokens)
        return Adjudication(answer="NOT_ADVERSE", reasoning="s")

    ctx.verifier.adjudicate = adjudicate
    result = await AdverseAuthorityOmissionCheck().run(
        [Claim(claim_id="c1", text=POS_FAIL), Claim(claim_id="c2", text=POS_OK)], ctx)
    assert not [f for f in result.findings if f.determination is Determination.FLAGGED]
    scope = [f for f in result.findings if "NO SEARCH RAN" in (f.basis or "")]
    assert len(scope) == 1, [f.summary for f in result.findings]
    assert ("the verifier gave no answer when asked for the search query (kind length)"
            in scope[0].basis), scope[0].basis
    assert "could not be derived" not in scope[0].basis, scope[0].basis


POS_EMPTY = "A traffic stop may last as long as the officer wishes."


@pytest.mark.asyncio
async def test_the_scope_sentence_counts_each_cause_when_both_occur(tmp_path):
    """F3, mixed: one position stops on a length no-answer at the query call, one
    gets an empty query, one is searched and clears. Both causes are named, each
    with its own count."""
    judged, searched = [], []
    ctx = _ctx(tmp_path, judged=judged, searched=searched, fail_query_for="traffic offence")
    inner = ctx.verifier.adjudicate

    async def adjudicate(*, question, source_material, claim, max_tokens=1024):
        if "Compose a search query" in question and "officer wishes" in claim:
            return Adjudication(answer="", reasoning="s")
        if "Compose a search query" in question or "BIND the stated forum" in question:
            return await inner(question=question, source_material=source_material,
                               claim=claim, max_tokens=max_tokens)
        return Adjudication(answer="NOT_ADVERSE", reasoning="s")

    ctx.verifier.adjudicate = adjudicate
    result = await AdverseAuthorityOmissionCheck().run(
        [Claim(claim_id="c1", text=POS_FAIL), Claim(claim_id="c2", text=POS_OK),
         Claim(claim_id="c3", text=POS_EMPTY)], ctx)
    summaries = [f.summary for f in result.findings]
    assert summaries.count("Position not searched — no answer from the verifier") == 1, summaries
    assert summaries.count("Position not searched") == 1, summaries
    (scope,) = [f for f in result.findings if "NO SEARCH RAN" in (f.basis or "")]
    assert "NO SEARCH RAN on a further 2 position(s)" in scope.basis, scope.basis
    assert ("on 1, the verifier gave no answer when asked for the search query (kind length); "
            "on 1, the contrary-authority query could not be derived, or the ground-truth "
            "source was unavailable") in scope.basis, scope.basis


def test_the_other_cause_count_never_goes_below_zero():
    """F3: more no-answer kinds than unsearched positions must not print a negative count."""
    f = AdverseAuthorityOmissionCheck()._nothing_found_finding(
        [Claim(claim_id="c1", text=POS_OK)], [], "cand",
        not_searched=1, no_answer_kinds={"length": 2})
    assert "-1" not in f.basis and "on 0" not in f.basis, f.basis
    assert "the verifier gave no answer when asked for the search query (kind length)" in f.basis
    assert "could not be derived" not in f.basis, f.basis


def _sdk_error(kind):
    import anthropic

    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages",
                            headers={"x-api-key": "sk-must-not-travel"})
    if kind == "http_status":
        return anthropic.APIStatusError("overloaded", response=httpx.Response(529, request=request), body=None)
    return anthropic.APIConnectionError(request=request)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["http_status", "transport"])
async def test_a_cloud_sdk_error_on_one_candidate_costs_that_candidate_only(tmp_path, kind):
    judged, searched = [], []
    ctx = _ctx(tmp_path, judged=judged, searched=searched)
    inner = ctx.verifier.adjudicate

    async def adjudicate(*, question, source_material, claim, max_tokens=1024):
        if "MARKER-BAD" in source_material:
            raise _sdk_error(kind)
        return await inner(question=question, source_material=source_material, claim=claim, max_tokens=max_tokens)

    ctx.verifier.adjudicate = adjudicate
    result = await AdverseAuthorityOmissionCheck().run([Claim(claim_id="c1", text=POS_OK)], ctx)
    assert [f for f in result.findings if f.determination is Determination.FLAGGED and GOOD in _text(f)]
    (bad,) = [f for f in result.findings if f.determination is Determination.UNVERIFIED and BAD in _text(f)]
    assert f"kind {kind}" in bad.basis, bad.basis
    assert not any("sk-must-not-travel" in _text(f) for f in result.findings)


@pytest.mark.asyncio
async def test_a_spend_ceiling_still_stops_the_check(tmp_path):
    """Control: a run-level stop is not swallowed per candidate; the gate reports it."""
    from beacon.verifier.base import SpendCeilingExceeded

    judged, searched = [], []
    ctx = _ctx(tmp_path, judged=judged, searched=searched)

    async def adjudicate(*, question, source_material, claim, max_tokens=1024):
        raise SpendCeilingExceeded("spend ceiling reached")

    ctx.verifier.adjudicate = adjudicate
    with pytest.raises(SpendCeilingExceeded):
        await AdverseAuthorityOmissionCheck().run([Claim(claim_id="c1", text=POS_OK)], ctx)


def test_the_local_module_still_exports_the_class():
    from beacon.verifier import local

    assert local.VerifierNoAnswer is VerifierNoAnswer
