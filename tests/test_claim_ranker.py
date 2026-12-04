"""The ranker orders; it never answers, and it never drops a claim."""

from __future__ import annotations

import asyncio

import pytest

from beacon.verifier.claim_ranker import MEASURED_THRESHOLD, ClaimRanker
from beacon.verifier.triage import Band
from beacon.verifier.typesafe import ModelDrifted, StateTooLarge, TypeSafeVerifier

OPTS = {"MISREPRESENTS": "a", "SUPPORTED": "b"}


class _Claim:
    def __init__(self, cid, text, auths):
        self.claim_id, self.text, self.cited_authorities = cid, text, auths


class _Auth:
    def __init__(self, citation):
        self.citation = citation


def _v(behaviour):
    class V(TypeSafeVerifier):
        async def batch_noul(self, *, state, questions):
            return behaviour(state, questions)

    return V(OPTS)


def _run(coro):
    return asyncio.run(coro)


def test_every_claim_returns_even_with_no_source():
    """FAIL CLOSED: an unretrievable source yields an unscored claim, not a cleared one."""
    claims = [_Claim("c1", "x", [_Auth("1 U.S. 1")]), _Claim("c2", "y", [])]
    q = _run(ClaimRanker(_v(lambda s, qs: {"answers": {}})).rank(claims, {}))
    assert {it.key for it in q} == {"c1", "c2"}
    assert all(it.band is Band.INDETERMINATE for it in q)


def test_oversized_source_is_indeterminate_not_dropped():
    def boom(state, questions):
        raise StateTooLarge("too big")

    q = _run(
        ClaimRanker(_v(boom)).rank([_Claim("c1", "x", [_Auth("1 U.S. 1")])], {"1 U.S. 1": "body"})
    )
    assert len(q) == 1
    assert q.in_review_order()[0].band is Band.INDETERMINATE


def test_model_drift_stops_the_run_rather_than_degrading_it():
    """ModelDrifted subclasses RuntimeError, so a bare `except Exception` catches
    it. This pins the explicit re-raise: a silent substitution must not look like
    a slow network."""

    def drift(state, questions):
        raise ModelDrifted("substituted")

    with pytest.raises(ModelDrifted):
        _run(
            ClaimRanker(_v(drift)).rank(
                [_Claim("c1", "x", [_Auth("1 U.S. 1")])], {"1 U.S. 1": "body"}
            )
        )


def test_ordinary_failure_is_indeterminate():
    def flaky(state, questions):
        raise TimeoutError("network")

    q = _run(
        ClaimRanker(_v(flaky)).rank([_Claim("c1", "x", [_Auth("1 U.S. 1")])], {"1 U.S. 1": "body"})
    )
    assert q.in_review_order()[0].band is Band.INDETERMINATE


def test_a_claim_takes_its_most_suspicious_authority():
    """One bad cite among several must not be averaged away by its neighbours."""
    scores = {"good": 0.02, "bad": 0.99}

    # batch_noul returns PARSED results, not the raw API body.
    def by_state(state, questions):
        return {"rank": {"p": scores[state]}}

    claim = _Claim("c1", "x", [_Auth("A"), _Auth("B")])
    q = _run(ClaimRanker(_v(by_state)).rank([claim], {"A": "good", "B": "bad"}))
    it = q.in_review_order()[0]
    assert it.score == pytest.approx(0.99)
    assert it.band is Band.ELEVATED


def test_ordering_puts_suspicious_claims_first():
    vals = {"hot": 0.999, "warm": 0.50, "cold": 0.01}

    def by_state(state, questions):
        return {"rank": {"p": vals[state]}}

    claims = [_Claim(k, "x", [_Auth(k)]) for k in ("cold", "hot", "warm")]
    q = _run(ClaimRanker(_v(by_state)).rank(claims, {k: k for k in vals}))
    assert [it.key for it in q.in_review_order()][0] == "hot"
    assert q.assert_all_reviewed([it.key for it in q]) is None


def test_ranker_is_not_a_check_and_produces_no_findings():
    """The tier boundary in structural form: this returns queue positions, and a
    Check returns determinations that go in front of a court."""
    from beacon.checks.base import Check

    assert not issubclass(ClaimRanker, Check)
    public = {n for n in dir(ClaimRanker) if not n.startswith("_")}
    assert public == {"rank"}


def test_default_threshold_is_the_measured_one():
    """Held in code beside the evidence so it cannot drift from the report."""
    assert MEASURED_THRESHOLD == 0.945
    r = ClaimRanker(_v(lambda s, q: {"answers": {}}))
    assert r._threshold == MEASURED_THRESHOLD
