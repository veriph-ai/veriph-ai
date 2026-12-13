"""The independent verifier.

Independence from the generation system.

Beacon is harness-agnostic — it does not know, and must not need to know, which
model produced the output under review. So the independence guarantee cannot be
stated as "different from the generator." It is stated as a property of Beacon's
own inference path, which is what Beacon can actually attest to:

  a. SEPARATELY PROVISIONED. Beacon's verifier runs on credentials and a budget
     Beacon controls, never on the caller's.

  b. NEVER PROXIED. Beacon does not obtain model inference through the calling
     client. Concretely: the MCP `sampling` primitive is excluded from the
     verification path. Sampling routes the request back through the caller —
     so a Claude-hosted agent calling Beacon would have Beacon's "independent"
     check answered by the same Claude conversation that produced the text. That
     is the same-class self-check the entire layer exists to prevent, reintroduced
     at the protocol level.

  c. REASONING-CLASS FOR REPRESENTATIONAL WORK. Whether a brief misstates a case's
     holding is not an embedding-similarity question. It requires reading the
     opinion and reasoning about what it decided. Fixed-form checks (does this
     quote match this source) are delegated to a small, cheap model; only
     representational judgment escalates.

(b) is enforced by test, not convention — see tests/test_sampling_exclusion.py,
which fails if anything under beacon.verifier or beacon.checks acquires a
sampling dependency.
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from enum import StrEnum
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from beacon import netpolicy


class ModelTier(StrEnum):
    """Which class of model a check needs.

    Cost-boundedness is a product property, not just a pricing story: a
    verification gate that costs more than the generation it checks will not be
    deployed. Most checks are FIXED_FORM.
    """

    FIXED_FORM = "fixed_form"
    """Structured comparison of a claim against a retrieved source. Small model."""

    REASONING = "reasoning"
    """Legal judgment: holdings, adverse authority, standing. Reasoning model."""


class VerifierIdentity(BaseModel):
    """Attestation of what performed a verification.

    Recorded in the audit trail so the independence property is auditable after
    the fact rather than merely asserted in marketing.
    """

    model_config = ConfigDict(frozen=True)

    provider: str
    model: str
    tier: ModelTier
    separately_provisioned: bool = Field(
        default=True,
        description="Ran on veriph.ai-controlled credentials, not the caller's",
    )
    proxied_through_caller: bool = Field(
        default=False,
        description="Must remain False. True would void the independence property.",
    )

    def attest(self) -> str:
        """One-line attestation suitable for an audit record."""
        route = "proxied-through-caller" if self.proxied_through_caller else "direct"
        provisioning = (
            "veriph-ai-provisioned" if self.separately_provisioned else "caller-provisioned"
        )
        return f"{self.provider}/{self.model} [{self.tier}] {provisioning} {route}"


class SpendCeilingExceeded(RuntimeError):
    """Raised when a run would spend past its pre-registered ceiling.

    "We'll watch it" is not a control. An unbounded first run against a
    newly-wired tier is the one configuration where a bug is most expensive,
    so the ceiling is declared before the run and enforced by refusal.
    """


class IndependenceViolation(RuntimeError):
    """Raised when a verification would be answered by a non-independent path.

    This is deliberately fatal. A verdict produced by a compromised path is worse
    than no verdict: it carries the authority of a check that did not happen.
    """


# Moved from verifier/local.py on 2026-11-27 so the adverse check can import it
# without importing the local client (F-esc); local.py re-exports it.
class VerifierNoAnswer(RuntimeError):
    """One way of not getting a clear answer, with its kind.

    Raised outside any `except` block on purpose: an exception raised inside
    one keeps `__context__`, and an `httpx` error there carries the request
    whose body holds the document text and whose headers hold the key.
    """

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self._message = message

    def __reduce__(self) -> tuple[type, tuple[str, str]]:
        return (type(self), (self.kind, self._message))


def no_answer_kind(exc: BaseException) -> str | None:
    """The kind of a verifier no-answer, or None for anything else (F-esc).

    Here, not in the adverse check, so that only this module imports `anthropic`
    (tests/test_network_imports.py keeps that list).

    A local `VerifierNoAnswer` carries its kind. The cloud SDK's per-call errors
    (status, connection, timeout) map to a kind here rather than in the cloud
    verifier, because evals retry on their types (evals/path3_score.py 508). The
    caller records the kind only and does not re-raise, so the SDK error, which
    carries the request and its key header, goes no further. Run-level stops
    (SpendCeilingExceeded, IndependenceViolation, the network-off refusal) and
    any other exception return None and still reach the gate.
    """
    if isinstance(exc, VerifierNoAnswer):
        return exc.kind
    try:
        import anthropic
    except ImportError:
        return None
    if isinstance(exc, anthropic.APIStatusError):
        return "http_status"
    if isinstance(exc, anthropic.APIConnectionError):  # APITimeoutError is one
        return "transport"
    if isinstance(exc, anthropic.APIError):
        return "api_error"
    return None


class Adjudication(BaseModel):
    """The verifier's structured answer to one question."""

    answer: str
    reasoning: str = Field(description="Auditable basis — goes into Finding.basis")
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class Verifier(ABC):
    """Interface every verification backend implements."""

    @property
    @abstractmethod
    def identity(self) -> VerifierIdentity: ...

    @abstractmethod
    async def adjudicate(
        self,
        *,
        question: str,
        source_material: str,
        claim: str,
        max_tokens: int = 1024,
    ) -> Adjudication:
        """Answer one verification question against retrieved source material.

        Implementations must not reach the model through the calling client.
        """

    def credential_missing(self) -> str | None:
        """The name of a credential this verifier needs and does not have, or None.

        A POSITIVE check, read before a check runs. The gate uses it to say
        "NOT CHECKED: no key" instead of letting a reasoning check fail and
        reading the failure. It must never be
        inferred from an exception: a failure with a key present is a failure.
        The default is None — a verifier with no credential cannot be missing one.
        """
        return None

    def assert_independent(self) -> None:
        """Guard invoked before any verification runs."""
        ident = self.identity
        if ident.proxied_through_caller:
            raise IndependenceViolation(
                "verification would be proxied through the calling client "
                "(MCP sampling or equivalent); this voids verifier independence"
            )
        if not ident.separately_provisioned:
            raise IndependenceViolation(
                "verifier is not separately provisioned; it must run on "
                "veriph.ai-controlled credentials"
            )


class StubVerifier(Verifier):
    """Deterministic verifier for tests and offline development.

    Returns a canned Adjudication per question substring, so check logic can be
    exercised without network access or spend.
    """

    def __init__(
        self,
        responses: dict[str, Adjudication] | None = None,
        default: Adjudication | None = None,
        tier: ModelTier = ModelTier.REASONING,
    ) -> None:
        self._responses = responses or {}
        self._default = default or Adjudication(
            answer="unknown", reasoning="stub verifier: no canned response configured"
        )
        self._tier = tier
        self.calls: list[dict[str, str]] = []

    @property
    def identity(self) -> VerifierIdentity:
        return VerifierIdentity(provider="stub", model="stub-v0", tier=self._tier)

    async def adjudicate(
        self,
        *,
        question: str,
        source_material: str,
        claim: str,
        max_tokens: int = 1024,
    ) -> Adjudication:
        self.assert_independent()
        # source_material is recorded because one of this layer's stated
        # properties is a claim about what evidence reached the verifier.
        # Without it a test can assert only that a check ran, not that it
        # adjudicated against a retrieved source — which is how
        # adverse_authority shipped for months adjudicating from a caption
        # alone.
        self.calls.append(
            {"question": question, "claim": claim, "source_material": source_material}
        )
        for key, response in self._responses.items():
            if key.lower() in question.lower() or key.lower() in claim.lower():
                return response
        return self._default


class AnthropicVerifier(Verifier):
    """Anthropic-backed verifier on Beacon-provisioned credentials.

    The API key is read from Beacon's own environment and is never accepted from
    a caller — a caller-supplied key would make the verification path the
    caller's, defeating (a).
    """

    DEFAULT_MODELS: ClassVar[dict[ModelTier, str]] = {
        ModelTier.FIXED_FORM: "claude-haiku-4-5-20251001",
        ModelTier.REASONING: "claude-opus-4-8",
    }

    # USD per million tokens, (input, output). The cost of a run is recorded
    # alongside its numbers: an accuracy figure whose price is unstated is
    # not a result anyone can act on. An unpriced model records tokens and reports
    # cost as None — never as zero, which would read as free.
    PRICING: ClassVar[dict[str, tuple[float, float]]] = {
        "claude-opus-5": (5.00, 25.00),
        "claude-opus-4-8": (5.00, 25.00),
        "claude-sonnet-5": (3.00, 15.00),
        "claude-haiku-4-5-20251001": (1.00, 5.00),
    }

    def __init__(
        self,
        tier: ModelTier = ModelTier.REASONING,
        model: str | None = None,
        api_key_env: str = "BEACON_VERIFIER_API_KEY",
        max_spend_usd: float | None = None,
    ) -> None:
        self._tier = tier
        self._max_spend_usd = max_spend_usd
        self._model = model or self.DEFAULT_MODELS[tier]
        self._api_key_env = api_key_env
        self._client = None
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.answered_models: dict[str, int] = {}

    @property
    def identity(self) -> VerifierIdentity:
        return VerifierIdentity(
            provider="anthropic",
            model=self._model,
            tier=self._tier,
            separately_provisioned=True,
            proxied_through_caller=False,
        )

    def credential_missing(self) -> str | None:
        # Reads the environment only. It builds no client and calls nothing.
        # With the network off, a missing credential reported as BEACON_NETWORK is
        # what keeps the gate from calling a reasoning check at all.
        if not netpolicy.network_enabled():
            return "BEACON_NETWORK"
        return None if os.environ.get(self._api_key_env) else self._api_key_env

    def _get_client(self):
        # Backstop: nothing reaches this without `credential_missing()` having
        # reported the off setting and the gate having skipped the check, but a
        # direct caller of `adjudicate` must be refused rather than sent.
        if not netpolicy.network_enabled():
            raise RuntimeError(netpolicy.MODEL_NETWORK_OFF)
        if self._client is None:
            from anthropic import AsyncAnthropic

            api_key = os.environ.get(self._api_key_env)
            if not api_key:
                raise IndependenceViolation(
                    f"{self._api_key_env} is unset. veriph.ai's verifier requires "
                    "separately provisioned credentials; it will not borrow the "
                    "caller's inference path."
                )
            self._client = AsyncAnthropic(api_key=api_key)
        return self._client

    async def adjudicate(
        self,
        *,
        question: str,
        source_material: str,
        claim: str,
        max_tokens: int = 1024,
    ) -> Adjudication:
        self.assert_independent()
        self.assert_within_budget()
        client = self._get_client()

        system = (
            "You are an independent legal verifier. You did not write the text "
            "under review and have no stake in it passing. Determine only what "
            "the provided source material actually supports. If the source does "
            "not settle the question, say so — do not infer, and do not resolve "
            "ambiguity in the drafter's favour. State your reasoning so a "
            "reviewing attorney can audit it without seeing this prompt."
        )
        user = (
            f"QUESTION\n{question}\n\n"
            f"CLAIM UNDER REVIEW\n{claim}\n\n"
            f"RETRIEVED SOURCE MATERIAL\n{source_material}\n\n"
            # 🔴 REASONING BEFORE ANSWER, from 2026-08-26. It was the other
            # way round, which committed the verdict before the analysis that
            # would inform it.
            #
            # Measured, not theorized: on a 44-item adverse-authority eval both
            # recall misses were items where the model reached the CORRECT
            # answer in its reasoning and could not act on it, because the
            # answer line was already emitted. One wrote "Correction: The answer
            # is ADVERSE"; the other, "Therefore the correct label should be
            # ADVERSE". Both were recorded NOT_ADVERSE. The corrections landed
            # in a field nothing parses.
            #
            # ⚠️ `_parse` keys on the labels wherever they appear, so it is
            # order-agnostic and this change does not touch it.
            "Respond with two sections, exactly:\n"
            "REASONING: <the auditable basis for your answer>\n"
            "ANSWER: <a single line>"
        )

        response = await client.messages.create(
            model=self._model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        self.calls += 1
        if isinstance(getattr(response, "model", None), str) and response.model:
            from beacon.verifier.choose import note_answer  # choose imports this module

            note_answer(self, response.model)
        usage = getattr(response, "usage", None)
        if usage is not None:
            self.input_tokens += getattr(usage, "input_tokens", 0) or 0
            self.output_tokens += getattr(usage, "output_tokens", 0) or 0

        text = "".join(
            block.text for block in response.content if getattr(block, "type", "") == "text"
        )
        return self._parse(text)

    def assert_within_budget(self) -> None:
        """Refuse the next call once the ceiling is reached. Checked BEFORE the
        call, because a ceiling enforced afterwards has already been exceeded."""
        if self._max_spend_usd is None:
            return
        spent = self.cost_usd
        if spent is None:
            raise SpendCeilingExceeded(
                f"a spend ceiling of ${self._max_spend_usd:.2f} was set but "
                f"{self._model} carries no price, so spend cannot be measured. "
                "Add it to PRICING or run without a ceiling deliberately."
            )
        if spent >= self._max_spend_usd:
            raise SpendCeilingExceeded(
                f"spend ceiling reached: ${spent:.2f} of ${self._max_spend_usd:.2f} "
                f"after {self.calls} adjudications. Raise the ceiling deliberately "
                "or reduce the run; the partial results are not a scored run."
            )

    @property
    def cost_usd(self) -> float | None:
        """Spend so far, or None when the model carries no price in PRICING."""
        price = self.PRICING.get(self._model)
        if price is None:
            return None
        return (self.input_tokens * price[0] + self.output_tokens * price[1]) / 1_000_000

    def usage_report(self) -> dict:
        return {
            "model": self._model,
            "tier": str(self._tier),
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": self.cost_usd,
            "priced": self._model in self.PRICING,
            "max_spend_usd": self._max_spend_usd,
        }

    @staticmethod
    def _parse(text: str) -> Adjudication:
        answer, reasoning = "", ""
        current = None
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.upper().startswith("ANSWER:"):
                current = "answer"
                answer = stripped[len("ANSWER:") :].strip()
            elif stripped.upper().startswith("REASONING:"):
                current = "reasoning"
                reasoning = stripped[len("REASONING:") :].strip()
            elif current == "reasoning" and stripped:
                reasoning += " " + stripped
            elif current == "answer" and stripped:
                answer += " " + stripped
        return Adjudication(
            answer=answer or text.strip()[:200],
            reasoning=reasoning or "model returned no structured reasoning section",
        )
