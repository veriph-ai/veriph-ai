"""A reasoning-tier verifier on OpenAI's hosted API, on the owner's own key.

Built only by `beacon.verifier.choose.default_verifier`, and only when
``BEACON_CLOUD_MODEL=openai`` asks for it. A key alone sends nothing.

It sends to one address, ``https://api.openai.com/v1/chat/completions``. No
setting moves it: the base URL is a constant here, and the client reads no
proxy, base-URL or certificate variable (``trust_env=False``), follows no
redirect, and keeps TLS certificate checking on.

It reads three variables and no others: ``BEACON_CLOUD_MODEL`` (through
`netpolicy`), ``BEACON_OPENAI_API_KEY`` and ``BEACON_OPENAI_MODEL``. Not
``OPENAI_API_KEY`` or ``OPENAI_BASE_URL``, and not the Anthropic key: one
provider's key never goes to the other's host. The model has no default: the
owner names it, and the gate's measured list (`gate.ADVERSE_MEASURED_VERIFIERS`)
decides by (provider, model) whether its adverse-authority findings may read
FOR REVIEW. Until a measurement adds it there, they read UNVERIFIED.

The prompt, the reply parse and every way of not getting an answer are the
local client's (`verifier/local.py`): the same QUESTION, CLAIM, SOURCE text as
the Anthropic verifier, one ANSWER line, and `VerifierNoAnswer` with a kind
that never carries document text, a request or response body, or the key.

Two request differences from the local client, taken from OpenAI's published
chat completions interface and not checked against a live call here: the reply
budget is sent as ``max_completion_tokens`` (OpenAI's reference marks
``max_tokens`` deprecated), and no ``temperature`` is sent, so the model's
default applies; whether a reasoning model refuses another value was not
confirmed on OpenAI's pages (read 2026-12-05). A reply whose model
is the configured name plus a dated snapshot suffix (``-YYYY-MM-DD``) counts as
the configured model; the record keeps the name the server reported.

No price is recorded, so the cost reads None, never zero.
"""

from __future__ import annotations

import asyncio
import os
import re

import httpx

from beacon import netpolicy
from beacon.verifier.base import (
    Adjudication,
    IndependenceViolation,
    ModelTier,
    VerifierIdentity,
)
from beacon.verifier.local import (
    _MODEL_NAME,
    SYSTEM_PROMPT,
    LocalOpenAIVerifier,
    _sendable_key,
    _user_message,
)

OPENAI_BASE_URL = "https://api.openai.com/v1"
OPENAI_HOST = "api.openai.com"
KEY_ENV = "BEACON_OPENAI_API_KEY"
MODEL_ENV = "BEACON_OPENAI_MODEL"

#: The reply budget's floor. A reasoning model spends its completion budget on
#: reasoning before the answer, so the adverse check's 256-token query call
#: would stop at "length" (as the local floor measured for local models, F-len).
#: Not measured for OpenAI; the measurement counts "length" abstentions.
OPENAI_MIN_REPLY_TOKENS = 4096

_SNAPSHOT_SUFFIX = re.compile(r"-[0-9]{4}-[0-9]{2}-[0-9]{2}")


class OpenAICloudVerifier(LocalOpenAIVerifier):
    """OpenAI's hosted API as the reasoning verifier. Off unless chosen."""

    def __init__(
        self,
        *,
        max_tokens: int | None = None,
        timeout_s: float = 120.0,
        max_calls: int | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        # The local client's constructor is not called: it reads the local
        # variables and applies the local address rule. These are read once.
        self._url = OPENAI_BASE_URL
        self._allow_hosts = None
        self._model = os.environ.get(MODEL_ENV) or None
        self._api_key = os.environ.get(KEY_ENV) or None
        if self._api_key is not None and not _sendable_key(self._api_key):
            raise ValueError(f"{KEY_ENV} must be all ASCII and hold no control character")
        if self._model is not None and not _MODEL_NAME.fullmatch(self._model):
            raise ValueError(
                f"{MODEL_ENV} must be a model name of 1 to 128 letters, digits and ._:/@-"
            )

        self._cap_tokens = max_tokens
        self._temperature = None
        self._timeout_s = timeout_s
        self._max_calls = max_calls
        self._transport = transport
        self._lock = asyncio.Lock()

        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.answered_models: dict[str, int] = {}

    @property
    def identity(self) -> VerifierIdentity:
        return VerifierIdentity(
            provider="openai",
            model=self._model or "unconfigured",
            tier=ModelTier.REASONING,
            separately_provisioned=True,
            proxied_through_caller=False,
        )

    def credential_missing(self) -> str | None:
        """``BEACON_NETWORK`` when the network is off, else the first unset
        variable of the key and the model. Reads only; sends nothing."""
        if not netpolicy.network_enabled():
            return netpolicy.NETWORK_ENV
        if self._api_key is None:
            return KEY_ENV
        if self._model is None:
            return MODEL_ENV
        return None

    def usage_report(self) -> dict:
        report = super().usage_report()
        report["provider"] = "openai"
        return report

    async def adjudicate(
        self,
        *,
        question: str,
        source_material: str,
        claim: str,
        max_tokens: int = 1024,
    ) -> Adjudication:
        self.assert_independent()
        missing = self.credential_missing()
        if missing == netpolicy.NETWORK_ENV:
            raise RuntimeError(netpolicy.MODEL_NETWORK_OFF)
        if missing is not None:
            raise IndependenceViolation(
                f"{missing} is unset. veriph.ai's OpenAI verifier requires its own "
                "key and model; it will not borrow the caller's inference path."
            )
        return await super().adjudicate(
            question=question,
            source_material=source_material,
            claim=claim,
            max_tokens=max_tokens,
        )

    # ---- the local client's hooks

    def _reply_limit(self, max_tokens: int) -> int:
        if self._cap_tokens is not None:
            return self._cap_tokens
        return max(max_tokens, OPENAI_MIN_REPLY_TOKENS)

    def _request_body(self, *, limit: int, question: str, claim: str, source_material: str) -> dict:
        return {
            "model": self._model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": _user_message(
                        question=question, claim=claim, source_material=source_material
                    ),
                },
            ],
            "max_completion_tokens": limit,
            "stream": False,
        }

    def _refuse_if_offline(self) -> None:
        if not netpolicy.network_enabled():
            raise RuntimeError(netpolicy.MODEL_NETWORK_OFF)

    def _model_matches(self, reported: object) -> bool:
        if not isinstance(reported, str) or self._model is None:
            return False
        if reported == self._model:
            return True
        if not reported.startswith(self._model):
            return False
        return _SNAPSHOT_SUFFIX.fullmatch(reported[len(self._model):]) is not None
