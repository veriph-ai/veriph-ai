"""TypeSafe (Jev) verifier — a FIXED_FORM backend that cannot emit text.

Jev is a "System One" model: you supply unstructured state plus questions whose
answer sets are declared IN ADVANCE, and it returns typed values with
probabilities. It is non-autoregressive and has no decoder — it CANNOT produce
free text, and that constraint is the reason it is here rather than a limitation
to work around.

WHY THIS TIER AND NOT THE OTHER. `base.ModelTier` already declares the split this
class lives in: fixed-form checks ("does this quote match this source") go to a
small cheap model; only representational judgment escalates to REASONING. This
class REFUSES the REASONING tier outright (see `__init__`). Two independent
sources agree it is the wrong instrument there: Beacon's own tier docstring, and
TypeSafe's published failure modes, which state that multi-hop questions ("a
property of a property") cost accuracy — and whether a brief misstates a holding
is exactly that shape.

INDEPENDENCE. Property 1 of the verification layer is independence from the
generation system, and Beacon states it as a property of its own inference path
because it cannot know what produced the text under review. This backend
satisfies (a) separately provisioned — its own credential, never the caller's —
and (b) never proxied, trivially: it speaks HTTP to a third party and acquires no
sampling dependency, so `tests/test_sampling_exclusion.py` stays green.

⚠️ IT ALSO OFFERS SOMETHING THE ANTHROPIC BACKEND CANNOT, AND THE CLAIM MUST BE
STATED NARROWLY. An autoregressive verifier checking autoregressive output is a
same-ENGINE check even when it is a different vendor, and this estate's own rule
is that two instruments sharing an engine share their errors. Jev is a different
architecture, so its disagreement carries more information than one frontier
model disagreeing with another. But architectural independence is NOT training-
data independence — both almost certainly saw overlapping web text, and a shared-
corpus error survives the difference untouched. The honest claim is "independent
of mechanism", never "independent".

🛑 NOTHING IN THIS FILE IS WIRED TO A DECISION. It is registered nowhere and no
check constructs it. That is deliberate: Jev's accuracy on legal text is
unmeasured, the vendor's own accuracy column is scored against labels generated
by averaging two frontier LLMs (so it measures resemblance, not correctness), and
the one independent measurement available has Jev LOSING to a trained TF-IDF
baseline by 0.06 points on 18,514 emails. Shadow first — `evals/typesafe_shadow.py`
— then decide. A verifier that has not been measured must not be able to reach a
Finding by accident.

API contract: docs.typesafe.ai/api.md, read 2026-09-18.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any, ClassVar, Mapping

from beacon import netpolicy
from beacon.verifier.base import (
    Adjudication,
    IndependenceViolation,
    ModelTier,
    SpendCeilingExceeded,
    Verifier,
    VerifierIdentity,
)

ENDPOINT = "https://api.typesafe.ai/v1/systemone"

#: The DEFAULT is a pinned version, not `jev-latest`.
#:
#: `jev-latest` resolves server-side and today lands on `jev-1.13.0`. Wiring to the
#: alias means a vendor release silently changes every verdict this component has
#: ever produced, with no commit, no diff and no failing test — and the measured
#: characteristics that justify using it at all (F1 by document length, the
#: injection-suppression rate, the drift envelope) were all measured against one
#: specific version. A caller may still pass "jev-latest" deliberately; it just is
#: not what you get by forgetting to choose.
PINNED_MODEL = "jev-1.13.0"


class ModelDrifted(RuntimeError):
    """The server answered with a different model than the one pinned.

    Raised rather than logged. A silent substitution is the case where every
    downstream number keeps its shape and stops describing the thing that
    produced it.
    """

# 64k per request overall; 32k for state PLUS the longest question. We budget
# against the smaller number because it is the one that binds, and we REFUSE
# rather than truncate — a silently truncated state answers a question about a
# document nobody read, and reads identically to one about the whole document.
STATE_TOKEN_BUDGET = 32_000

# Deliberately pessimistic: ~3 chars/token rather than the usual ~4, so the guard
# trips early rather than late. An estimate that errs toward refusing costs a
# retry; one that errs toward proceeding costs a silent truncation.
_CHARS_PER_TOKEN = 3


class StateTooLarge(ValueError):
    """Raised when state would exceed the model's budget.

    Fatal on purpose, and never truncated silently. See STATE_TOKEN_BUDGET.
    """


class TypeSafeVerifier(Verifier):
    """Jev-backed verifier for fixed-form adjudication.

    The answer set is supplied at construction and is never derived from the
    question. That is not defensive coding — a model constrained to a fixed set
    of categories can still confidently pick the wrong one, and the only thing
    that bounds the damage is that the set was built by us rather than by it.
    """

    # USD per million tokens, (input, output).
    #
    # ⚠️ THE ZERO IS A REAL PRICE, NOT AN ABSENT ONE. `base.AnthropicVerifier`
    # records an unpriced model as cost None "never as zero, which would read as
    # free" — here output genuinely IS free (TypeSafe bills input only), so 0.0
    # is the measurement. `cost_usd` still returns None for an unknown model, so
    # the two cases stay distinguishable.
    PRICING: ClassVar[dict[str, tuple[float, float]]] = {
        "jev-latest": (0.042, 0.0),
        "jev-1.13.0": (0.042, 0.0),
    }

    # Retried with backoff per the vendor's stated strategy. 401 and 422 are NOT
    # here: a bad credential and a malformed request are not transient, and
    # retrying them burns the window while looking like patience.
    RETRY_STATUS: ClassVar[frozenset[int]] = frozenset({429, 529})

    def __init__(
        self,
        options: Mapping[str, str],
        *,
        tier: ModelTier = ModelTier.FIXED_FORM,
        model: str = PINNED_MODEL,
        api_key_env: str = "BEACON_TYPESAFE_API_KEY",
        max_spend_usd: float | None = None,
        timeout_s: float = 30.0,
        max_retries: int = 4,
    ) -> None:
        if tier is ModelTier.REASONING:
            raise ValueError(
                "TypeSafeVerifier refuses ModelTier.REASONING. Jev is non-generative "
                "and its vendor documents multi-hop degradation ('a question about a "
                "property of a property costs accuracy'); holdings, adverse authority "
                "and standing are exactly that shape. Use AnthropicVerifier for "
                "REASONING. This refusal is the point — a cheap model silently "
                "answering an expensive question is the failure this tier exists to "
                "prevent."
            )
        if len(options) < 2:
            raise ValueError(
                "at least two options are required; a one-option choice cannot "
                "discriminate and would return 1.0 regardless of the state"
            )
        if len(options) > 255:
            raise ValueError(
                f"{len(options)} options exceeds Jev's cardinality limit of 255. "
                "Above that the API falls back to a slower two-stage score-then-choose."
            )

        self._options = dict(options)
        self._tier = tier
        self._model = model
        self._api_key_env = api_key_env
        self._max_spend_usd = max_spend_usd
        self._timeout_s = timeout_s
        self._max_retries = max_retries
        self._client: Any = None

        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        #: What the SERVER said answered, as distinct from what we asked for.
        #: None until the first response — never defaulted to the requested model,
        #: because an unverified assumption must not be indistinguishable from a
        #: confirmed fact in the audit record.
        self.resolved_model: str | None = None

    @property
    def identity(self) -> VerifierIdentity:
        return VerifierIdentity(
            provider="typesafe",
            model=self._model,
            tier=self._tier,
            separately_provisioned=True,
            proxied_through_caller=False,
        )

    # ---------------------------------------------------------------- transport

    def _api_key(self) -> str:
        key = os.environ.get(self._api_key_env)
        if not key:
            raise IndependenceViolation(
                f"{self._api_key_env} is unset. veriph.ai's verifier requires separately "
                "provisioned credentials; it will not borrow the caller's inference "
                "path. Note this env var is deliberately NOT 'TYPESAFE_API_KEY': a "
                "generic name could be satisfied by a key the caller happened to "
                "export, which is the provisioning failure (a) exists to prevent."
            )
        return key

    def credential_missing(self) -> str | None:
        # Reads the environment only; it builds no client and does not look at
        # the key. With the network off, naming BEACON_NETWORK lets the gate say
        # why the check did not run instead of reporting a credential as absent.
        if not netpolicy.network_enabled():
            return "BEACON_NETWORK"
        return None

    def _get_client(self):
        # Checked on every call, before self._client: a client built while the
        # network was on must not keep sending after it is turned off. With the
        # network off nothing is built.
        if not netpolicy.network_enabled():
            raise RuntimeError(netpolicy.MODEL_NETWORK_OFF)
        if self._client is None:
            import httpx

            self._client = httpx.AsyncClient(timeout=self._timeout_s)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @staticmethod
    def estimate_tokens(text: str) -> int:
        return (len(text) + _CHARS_PER_TOKEN - 1) // _CHARS_PER_TOKEN

    def _assert_state_fits(self, state_text: str, longest_question: str) -> None:
        total = self.estimate_tokens(state_text) + self.estimate_tokens(longest_question)
        if total > STATE_TOKEN_BUDGET:
            raise StateTooLarge(
                f"state plus longest question is ~{total} tokens, over the {STATE_TOKEN_BUDGET} "
                f"budget ({len(state_text)} chars of state). Refusing rather than truncating: "
                "a truncated state produces a confident answer about a document that was never "
                "read, and it is indistinguishable from an answer about the whole document. "
                "Split the state or narrow the question."
            )

    async def _post(self, payload: dict) -> dict:
        import httpx

        client = self._get_client()
        headers = {
            "Authorization": f"Bearer {self._api_key()}",
            "Content-Type": "application/json",
        }
        delay = 1.0
        last_status: int | None = None
        for attempt in range(self._max_retries + 1):
            response = await client.post(ENDPOINT, json=payload, headers=headers)
            if response.status_code == 200:
                return response.json()
            last_status = response.status_code
            if response.status_code not in self.RETRY_STATUS or attempt == self._max_retries:
                # The body is included because 422 carries the validation detail and
                # a bare status turns a two-second fix into a guessing game.
                raise httpx.HTTPStatusError(
                    f"TypeSafe returned {response.status_code}: {response.text[:400]}",
                    request=response.request,
                    response=response,
                )
            await asyncio.sleep(delay)
            delay *= 2
        raise RuntimeError(f"unreachable; last status {last_status}")

    # ------------------------------------------------------------------ budget

    def assert_within_budget(self) -> None:
        """Refuse the next call once the ceiling is reached.

        Checked BEFORE the call, matching AnthropicVerifier: a ceiling enforced
        afterwards has already been exceeded.
        """
        if self._max_spend_usd is None:
            return
        spent = self.cost_usd
        if spent is None:
            raise SpendCeilingExceeded(
                f"a spend ceiling of ${self._max_spend_usd:.4f} was set but {self._model} "
                "carries no price, so spend cannot be measured. Add it to PRICING or run "
                "without a ceiling deliberately."
            )
        if spent >= self._max_spend_usd:
            raise SpendCeilingExceeded(
                f"spend ceiling reached: ${spent:.4f} of ${self._max_spend_usd:.4f} after "
                f"{self.calls} adjudications."
            )

    @property
    def cost_usd(self) -> float | None:
        price = self.PRICING.get(self._model)
        if price is None:
            return None
        return (self.input_tokens * price[0] + self.output_tokens * price[1]) / 1_000_000

    def usage_report(self) -> dict:
        return {
            "model": self._model,
            "resolved_model": self.resolved_model,
            "tier": str(self._tier),
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": self.cost_usd,
            "priced": self._model in self.PRICING,
            "max_spend_usd": self._max_spend_usd,
        }

    def _record_usage(self, body: dict) -> None:
        usage = body.get("usage") or {}
        self.calls += 1
        self.input_tokens += int(usage.get("input_tokens") or 0)
        self.output_tokens += int(usage.get("output_tokens") or 0)

        # The server reports which model actually answered. Record it, and refuse
        # a substitution when a concrete version was pinned. An alias like
        # `jev-latest` is an explicit request to be floated, so it is exempt —
        # but the resolved value is still recorded, because "what answered this"
        # is not reconstructable afterwards from anything else.
        resolved = body.get("model")
        if resolved:
            self.resolved_model = resolved
            if not self._model.endswith("-latest") and resolved != self._model:
                raise ModelDrifted(
                    f"pinned {self._model!r} but the API answered with {resolved!r}. "
                    "Every measured characteristic of this backend — F1 by document "
                    "length, injection-suppression rate, drift envelope — was measured "
                    "against the pinned version and does not transfer. Re-measure "
                    "before pinning to the new one."
                )

    # ------------------------------------------------------------- adjudication

    async def adjudicate(
        self,
        *,
        question: str,
        source_material: str,
        claim: str,
        max_tokens: int = 1024,
    ) -> Adjudication:
        """Answer one fixed-form question against retrieved source material.

        `max_tokens` is accepted for interface conformance and ignored: Jev emits
        no tokens to cap. It is not renamed or dropped because the ABC's signature
        is the contract every backend is called through.
        """
        self.assert_independent()
        self.assert_within_budget()

        state = (
            f"CLAIM UNDER REVIEW\n{claim}\n\n"
            f"RETRIEVED SOURCE MATERIAL\n{source_material}"
        )
        instructions = (
            f"{question}\n\n"
            "Decide only what the retrieved source material actually supports. "
            "If the source does not settle the question, choose the option that "
            "says so rather than resolving ambiguity in the drafter's favour."
        )
        self._assert_state_fits(state, instructions)

        payload = {
            "state": state,
            "model": self._model,
            "questions": {
                "verdict": {
                    "type": "choice",
                    "instructions": instructions,
                    "criteria": self._options,
                }
            },
        }
        body = await self._post(payload)
        self._record_usage(body)

        answer_obj = (body.get("answers") or {}).get("verdict") or {}
        chosen = answer_obj.get("choice")
        probabilities = answer_obj.get("probabilities") or {}
        confidence = answer_obj.get("confidence")

        if chosen is None:
            raise ValueError(
                f"TypeSafe returned no choice for 'verdict'; body keys were "
                f"{sorted(body.keys())}. Refusing to synthesise a verdict."
            )

        return Adjudication(
            answer=str(chosen),
            # 🔑 NOT FABRICATED. Jev emits no natural-language reasoning, so none is
            # invented here — the distribution IS the auditable basis, and it is a
            # better one than prose: it is a measurement rather than a narrative
            # composed after the answer was chosen. `Finding.basis` receives this
            # verbatim, so a reviewing attorney sees exactly what the instrument
            # produced and can see that no explanation was offered.
            reasoning=(
                f"{self._model} (non-generative) selected {chosen!r}"
                + (f" at confidence {confidence:.4f}" if isinstance(confidence, (int, float)) else "")
                + ". Distribution: "
                + ", ".join(f"{k}={v:.4f}" for k, v in sorted(probabilities.items()))
                + ". This model emits no natural-language reasoning; the distribution "
                "is the basis. Options were fixed in advance by veriph.ai and not "
                "proposed by the model."
            ),
            confidence=(
                float(confidence) if isinstance(confidence, (int, float)) else None
            ),
        )

    async def batch_noul(
        self,
        *,
        state: str,
        questions: Mapping[str, tuple[str, str, str]],
    ) -> dict[str, dict[str, float | None]]:
        """Ask many yes/no questions against ONE state, in a single request.

        `questions` maps an id to (instructions, meaning_of_true, meaning_of_false).

        THIS IS THE ACTUAL ECONOMIC PRIMITIVE and the reason this class exists.
        Every question in a request runs in parallel against the same state, and
        the request budget counts the state ONCE — so the marginal cost of the
        hundredth question about a document already loaded is close to nothing.
        Callers should ask every question they might need, including ones they
        expect to discard.

        Returns {id: {"p": float, "confidence": float | None}}.
        """
        self.assert_independent()
        self.assert_within_budget()
        if not questions:
            raise ValueError("no questions supplied")

        longest = max(q[0] for q in questions.values())
        self._assert_state_fits(state, longest)

        payload = {
            "state": state,
            "model": self._model,
            "questions": {
                qid: {
                    "type": "noul",
                    "instructions": instructions,
                    "criteria": {"true": t_means, "false": f_means},
                }
                for qid, (instructions, t_means, f_means) in questions.items()
            },
        }
        body = await self._post(payload)
        self._record_usage(body)

        answers = body.get("answers") or {}
        out: dict[str, dict[str, float | None]] = {}
        for qid in questions:
            a = answers.get(qid) or {}
            p = a.get("noul")
            if p is None:
                # Surfaced, never defaulted. A missing answer silently coerced to
                # 0.0 would read as a confident "no" — the wrong direction for a
                # screen whose whole job is to raise suspicion.
                out[qid] = {"p": None, "confidence": None}
                continue
            conf = a.get("confidence")
            out[qid] = {
                "p": float(p),
                "confidence": float(conf) if isinstance(conf, (int, float)) else None,
            }
        return out
