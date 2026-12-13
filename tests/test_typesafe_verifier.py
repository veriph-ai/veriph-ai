"""TypeSafeVerifier: the refusals, and the promise not to fabricate reasoning.

Every test here runs offline. None needs BEACON_TYPESAFE_API_KEY and none reaches
the network — the one test that exercises adjudicate() substitutes the transport,
because what is under test is how a response is turned into an Adjudication, not
whether TypeSafe is reachable.
"""

from __future__ import annotations

import asyncio

import pytest

from beacon.verifier.base import (
    Adjudication,
    IndependenceViolation,
    ModelTier,
    SpendCeilingExceeded,
)
from beacon.verifier.typesafe import (
    PINNED_MODEL,
    STATE_TOKEN_BUDGET,
    StateTooLarge,
    TypeSafeVerifier,
)

OPTIONS = {
    "SUPPORTED": "the source material supports the claim",
    "NOT_SUPPORTED": "the source material contradicts the claim",
    "INDETERMINATE": "the source material does not settle the question",
}


def _v(**kw) -> TypeSafeVerifier:
    return TypeSafeVerifier(OPTIONS, **kw)


# ----------------------------------------------------------------- refusals


def test_reasoning_tier_is_refused():
    """The tier split is Beacon's own, and this backend must not cross it.

    A cheap non-generative model silently answering a holding question is the
    exact failure ModelTier exists to prevent, and it would look like a working
    check.
    """
    with pytest.raises(ValueError, match="REASONING"):
        TypeSafeVerifier(OPTIONS, tier=ModelTier.REASONING)


def test_fixed_form_tier_is_accepted():
    assert _v().identity.tier is ModelTier.FIXED_FORM


def test_single_option_is_refused():
    """A one-option choice returns 1.0 whatever the state — a control that cannot fail."""
    with pytest.raises(ValueError, match="at least two options"):
        TypeSafeVerifier({"ONLY": "the only option"})


def test_over_cardinality_is_refused():
    with pytest.raises(ValueError, match="255"):
        TypeSafeVerifier({f"opt_{i}": str(i) for i in range(256)})


def test_missing_key_raises_independence_violation(monkeypatch):
    monkeypatch.delenv("BEACON_TYPESAFE_API_KEY", raising=False)
    with pytest.raises(IndependenceViolation, match="BEACON_TYPESAFE_API_KEY"):
        _v()._api_key()


def test_generic_typesafe_key_does_not_satisfy_provisioning(monkeypatch):
    """(a) SEPARATELY PROVISIONED — a key the caller happened to export is not ours.

    This is the whole reason the env var is namespaced. If TYPESAFE_API_KEY were
    accepted as a fallback, the verifier could silently run on the caller's
    credential and the independence attestation would be false.
    """
    monkeypatch.delenv("BEACON_TYPESAFE_API_KEY", raising=False)
    monkeypatch.setenv("TYPESAFE_API_KEY", "sk-caller-supplied")
    with pytest.raises(IndependenceViolation):
        _v()._api_key()


# -------------------------------------------------------------- state budget


def test_oversized_state_refuses_rather_than_truncating():
    """Refusal is the point.

    A truncated state yields a confident answer about a document nobody read, and
    it is byte-identical in shape to an answer about the whole document.
    """
    v = _v()
    huge = "x" * (STATE_TOKEN_BUDGET * 4)
    with pytest.raises(StateTooLarge, match="Refusing rather than truncating"):
        v._assert_state_fits(huge, "q")


def test_state_within_budget_passes():
    _v()._assert_state_fits("x" * 1000, "short question")


def test_token_estimate_is_pessimistic():
    """3 chars/token, so the guard trips early rather than late."""
    assert TypeSafeVerifier.estimate_tokens("abc") == 1
    assert TypeSafeVerifier.estimate_tokens("abcd") == 2


# ------------------------------------------------------------------ pricing


def test_free_output_is_zero_not_none():
    """The zero is a measurement; None means unpriced. They must stay distinct."""
    v = _v()
    v.input_tokens = 1_000_000
    v.output_tokens = 5_000_000
    assert v.cost_usd == pytest.approx(0.042)


def test_unknown_model_is_unpriced_not_free():
    v = _v(model="jev-unreleased")
    v.input_tokens = 1_000_000
    assert v.cost_usd is None
    assert v.usage_report()["priced"] is False


def test_ceiling_on_unpriced_model_refuses():
    v = _v(model="jev-unreleased", max_spend_usd=1.0)
    with pytest.raises(SpendCeilingExceeded, match="carries no price"):
        v.assert_within_budget()


def test_ceiling_checked_before_the_call_not_after():
    v = _v(max_spend_usd=0.000001)
    v.input_tokens = 1_000_000  # $0.042, well past the ceiling
    with pytest.raises(SpendCeilingExceeded):
        v.assert_within_budget()


# ------------------------------------------------------------ identity


def test_identity_attests_independence():
    ident = _v().identity
    assert ident.provider == "typesafe"
    assert ident.separately_provisioned is True
    assert ident.proxied_through_caller is False
    _v().assert_independent()  # must not raise


# --------------------------------------------------- adjudication semantics


class _FakeTransport:
    """Substitutes _post. Records the payload so the request shape is assertable."""

    def __init__(self, body: dict) -> None:
        self.body = body
        self.payload: dict | None = None

    async def __call__(self, payload: dict) -> dict:
        self.payload = payload
        return self.body


def _run(coro):
    return asyncio.run(coro)


def test_adjudicate_does_not_fabricate_reasoning(monkeypatch):
    """The central promise of this backend.

    Jev emits no prose. The Adjudication must say so and carry the distribution
    instead, so a reviewing attorney sees the instrument's actual output rather
    than a narrative composed after the fact.
    """
    fake = _FakeTransport(
        {
            # Must match the PINNED default: the drift guard refuses a silent
            # substitution, and this fixture predates the pin.
            "model": PINNED_MODEL,
            "answers": {
                "verdict": {
                    "type": "choice",
                    "choice": "NOT_SUPPORTED",
                    "probabilities": {
                        "SUPPORTED": 0.07,
                        "NOT_SUPPORTED": 0.88,
                        "INDETERMINATE": 0.05,
                    },
                    "confidence": 0.88,
                }
            },
            "usage": {"input_tokens": 312, "output_tokens": 0},
        }
    )
    v = _v()
    monkeypatch.setattr(v, "_post", fake)

    adj = _run(
        v.adjudicate(
            question="Does the source support the claim?",
            source_material="The court affirmed.",
            claim="The court reversed.",
        )
    )

    assert isinstance(adj, Adjudication)
    assert adj.answer == "NOT_SUPPORTED"
    assert adj.confidence == pytest.approx(0.88)
    assert "emits no natural-language reasoning" in adj.reasoning
    assert "NOT_SUPPORTED=0.8800" in adj.reasoning
    assert "fixed in advance by veriph.ai" in adj.reasoning
    assert v.input_tokens == 312
    assert v.calls == 1


def test_adjudicate_never_lets_the_model_invent_options(monkeypatch):
    """The candidate set is built in code and sent as criteria, every call."""
    fake = _FakeTransport(
        {
            "answers": {
                "verdict": {"choice": "SUPPORTED", "probabilities": {"SUPPORTED": 1.0}}
            },
            "usage": {},
        }
    )
    v = _v()
    monkeypatch.setattr(v, "_post", fake)
    _run(v.adjudicate(question="q", source_material="s", claim="c"))

    sent = fake.payload["questions"]["verdict"]
    assert sent["type"] == "choice"
    assert set(sent["criteria"]) == set(OPTIONS)


def test_missing_choice_refuses_to_synthesise_a_verdict(monkeypatch):
    """An absent answer must not become a passing one."""
    fake = _FakeTransport({"answers": {"verdict": {}}, "usage": {}})
    v = _v()
    monkeypatch.setattr(v, "_post", fake)
    with pytest.raises(ValueError, match="Refusing to synthesise"):
        _run(v.adjudicate(question="q", source_material="s", claim="c"))


def test_batch_noul_sends_one_state_and_many_questions(monkeypatch):
    """The economics: state counted once, questions in parallel."""
    fake = _FakeTransport(
        {
            "answers": {
                "c0": {"noul": 0.91, "confidence": 0.91},
                "c1": {"noul": 0.04, "confidence": 0.96},
            },
            "usage": {"input_tokens": 700, "output_tokens": 0},
        }
    )
    v = _v()
    monkeypatch.setattr(v, "_post", fake)

    out = _run(
        v.batch_noul(
            state="a brief excerpt",
            questions={
                "c0": ("Is citation A fabricated?", "fabricated", "real"),
                "c1": ("Is citation B fabricated?", "fabricated", "real"),
            },
        )
    )

    assert fake.payload["state"] == "a brief excerpt"
    assert len(fake.payload["questions"]) == 2
    assert all(q["type"] == "noul" for q in fake.payload["questions"].values())
    assert out["c0"]["p"] == pytest.approx(0.91)
    assert out["c1"]["p"] == pytest.approx(0.04)
    assert v.calls == 1  # ONE request for two questions


def test_batch_noul_missing_answer_is_none_not_zero(monkeypatch):
    """A missing probability coerced to 0.0 would read as a confident 'no'.

    For a suspicion screen that is the dangerous direction: it would silently
    clear a citation nobody scored.
    """
    fake = _FakeTransport({"answers": {"c0": {}}, "usage": {}})
    v = _v()
    monkeypatch.setattr(v, "_post", fake)
    out = _run(v.batch_noul(state="s", questions={"c0": ("q", "t", "f")}))
    assert out["c0"]["p"] is None


def test_batch_noul_rejects_empty_question_set():
    with pytest.raises(ValueError, match="no questions"):
        _run(_v().batch_noul(state="s", questions={}))
