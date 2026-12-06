"""The one place that chooses which model verifier a run uses.

The choice, in order: a local model when both of its settings are set; else the
cloud model only when ``BEACON_CLOUD_MODEL`` asks for one (``anthropic`` or
``openai``); else no model. A key alone never builds a cloud verifier.

Every other module that wants a verifier calls `default_verifier()` here rather
than constructing one, so there is one place to read to know what a run uses.
"""

from __future__ import annotations

import contextvars
import os
from urllib.parse import urlsplit

from beacon import netpolicy
from beacon.verifier.base import (
    Adjudication,
    AnthropicVerifier,
    ModelTier,
    Verifier,
    VerifierIdentity,
)
from beacon.verifier.local import LocalOpenAIVerifier
from beacon.verifier.openai_cloud import OPENAI_HOST, OpenAICloudVerifier

_URL_ENV = "BEACON_LOCAL_VERIFIER_URL"
_MODEL_ENV = "BEACON_LOCAL_VERIFIER_MODEL"
_API_KEY_ENV = "BEACON_VERIFIER_API_KEY"

_OTHER_VERIFIER_STATEMENT = (
    "model: a verifier passed in by the caller, not chosen here; this tool "
    "cannot say where it sends"
)


class NoModelVerifier(Verifier):
    """A verifier that stands for "no model configured" and sends nothing.

    The gate never calls `adjudicate`: it reads `credential_missing()` before a
    reasoning check runs, and that names the setting whose absence is the
    reason. This class exists so the choice has one answer for every no-model
    case rather than a bare None that hides which variable was missing.
    """

    @property
    def identity(self) -> VerifierIdentity:
        return VerifierIdentity(
            provider="none", model="none", tier=ModelTier.REASONING
        )

    async def adjudicate(
        self,
        *,
        question: str,
        source_material: str,
        claim: str,
        max_tokens: int = 1024,
    ) -> Adjudication:
        raise RuntimeError("no model is configured; nothing was sent")

    def credential_missing(self) -> str | None:
        """The setting whose absence is why no model runs, read on every call."""
        url = os.environ.get(_URL_ENV)
        model = os.environ.get(_MODEL_ENV)
        if url and not model:
            return netpolicy.NO_LOCAL_MODEL_NAME
        if model and not url:
            return netpolicy.NO_LOCAL_MODEL_URL
        return netpolicy.NO_MODEL


def default_verifier() -> Verifier:
    """The verifier this run uses, chosen from the environment.

    An invalid ``BEACON_CLOUD_MODEL`` raises first, whatever else is set. A
    local model that is half-configured gives `NoModelVerifier`, never a reason
    to fall back to the cloud. A ``ValueError`` from `LocalOpenAIVerifier` (its
    address rule, or an invalid ``BEACON_OWN_NETWORKS``) propagates.
    """
    cloud = netpolicy.cloud_model()
    url = os.environ.get(_URL_ENV)
    model = os.environ.get(_MODEL_ENV)
    if url and model:
        return LocalOpenAIVerifier()
    if url or model:
        # Half-configured is a mistake to name, never a reason to use the cloud.
        return NoModelVerifier()
    if cloud == "anthropic":
        return AnthropicVerifier(tier=ModelTier.REASONING)
    if cloud == "openai":
        return OpenAICloudVerifier()
    return NoModelVerifier()


def answered_counts(verifier) -> dict[str, int]:
    """A copy of the model ids `verifier` has answered with, and their counts.

    Any verifier that does not keep `answered_models` — a stand-in, a duck-typed
    one, None — gives an empty dict.
    """
    counts = getattr(verifier, "answered_models", None)
    if isinstance(counts, dict):
        return dict(counts)
    return {}


def answered_since(verifier, before: dict[str, int]) -> list[str]:
    """The model ids that answered since `before`, sorted.

    Runs sharing one verifier at the same time can each see the other's ids: the
    count is per verifier, not per run. A caller that needs one call's own ids
    opens a call with `open_call` and reads them with `call_models`.
    """
    now = answered_counts(verifier)
    return sorted(model for model, count in now.items() if count > before.get(model, 0))


#: The model ids noted inside the call in progress, or None outside a call. A
#: context variable, so two calls running at the same time on one event loop each
#: hold their own set; tasks a call starts copy the context and share its set.
_CALL_MODELS: contextvars.ContextVar[set[str] | None] = contextvars.ContextVar(
    "beacon_call_models", default=None
)


def note_answer(verifier, model: str) -> None:
    """Count one answer by `model` on `verifier`, and note it for the open call."""
    verifier.answered_models[model] = verifier.answered_models.get(model, 0) + 1
    seen = _CALL_MODELS.get()
    if seen is not None:
        seen.add(model)


def open_call() -> tuple[set[str], contextvars.Token]:
    """Open a call: its own empty set of model ids, and the token that closes it.

    Calls do not merge when nested. A call opened inside an open call gets its own
    set, and ids noted during the inner call go to the inner set only, not to the
    outer one. No current path opens a call inside another.
    """
    seen: set[str] = set()
    return seen, _CALL_MODELS.set(seen)


def close_call(token: contextvars.Token) -> None:
    """Close the call `token` opened; the context holds what it held before."""
    _CALL_MODELS.reset(token)


def call_models(seen: set[str]) -> list[str]:
    """The model ids noted inside one call, sorted, each once."""
    return sorted(seen)


def _host_of(url: str | None) -> str | None:
    if not url:
        return None
    return urlsplit(url).hostname


def _identity_parts(verifier) -> tuple[str | None, str | None]:
    """The identity's provider and model, or None for a verifier without one."""
    try:
        identity = verifier.identity
    except Exception:
        return None, None
    return getattr(identity, "provider", None), getattr(identity, "model", None)


#: What reported-speech checking also sends, the owner's approved clause word for
#: word (2026-11-27). Added to a statement that sends only while the switch is on.
REPORTED_SPEECH_CLAUSE = (
    "; with reported-speech checking on, each reported-speech sentence and the "
    "passages chosen from its declared sources also go to that address"
)


def model_statement(verifier, *, reported_speech: bool | None = None) -> dict[str, str | None]:
    """Which model was chosen and what it sends, as one line and its parts.

    It reads the settings when called and sends nothing. A verifier it did not
    choose (a hand-built one, or None) gives the "any other" statement rather
    than failing. `reported_speech` None reads the gate's switch,
    `REPORTED_SPEECH_THIS_RELEASE`; with it on, a statement that sends gains
    `REPORTED_SPEECH_CLAUSE`.
    """
    if reported_speech is None:
        # Imported here: the gate imports this module.
        from beacon.gate import REPORTED_SPEECH_THIS_RELEASE

        reported_speech = REPORTED_SPEECH_THIS_RELEASE
    clause = REPORTED_SPEECH_CLAUSE if reported_speech else ""
    # Before the local branch: the OpenAI verifier is a subclass of the local one.
    if isinstance(verifier, OpenAICloudVerifier):
        provider, model = _identity_parts(verifier)
        missing = verifier.credential_missing()
        if missing == netpolicy.NETWORK_ENV:
            statement = (
                "model: OpenAI was chosen by BEACON_CLOUD_MODEL=openai, but "
                "BEACON_NETWORK is off; nothing is sent and the model checks are "
                "NOT RUN"
            )
            sends_to = None
        elif missing is not None:
            statement = (
                f"model: OpenAI was chosen by BEACON_CLOUD_MODEL=openai, but "
                f"{missing} is unset; nothing is sent and the model checks are "
                "NOT RUN"
            )
            sends_to = None
        else:
            statement = (
                f"model: OpenAI ({OPENAI_HOST}), model {model}, chosen by "
                "BEACON_CLOUD_MODEL=openai; sent: the brief's position sentences, "
                "and the text of candidate opinions; the text is not cloaked"
                + clause
            )
            sends_to = OPENAI_HOST
        return {
            "verifier": provider,
            "model": model,
            "sends_to": sends_to,
            "statement": statement,
        }

    if isinstance(verifier, LocalOpenAIVerifier):
        url = os.environ.get(_URL_ENV)
        host = _host_of(url)
        missing = verifier.credential_missing()
        if missing == netpolicy.NETWORK_ENV:
            statement = (
                "model: the local model at BEACON_LOCAL_VERIFIER_URL is not on "
                "this machine, a private range or a range BEACON_OWN_NETWORKS "
                "lists, and BEACON_NETWORK is off; nothing is sent and the model "
                "checks are NOT RUN"
            )
            sends_to = None
        else:
            statement = (
                "model: the local model at BEACON_LOCAL_VERIFIER_URL; the "
                "brief's position sentences and the text of candidate opinions "
                "go to that address, and this tool sees only that first hop"
                + clause
            )
            sends_to = host
            cloud = netpolicy.cloud_model()
            if cloud is not None:
                statement += (
                    f"; BEACON_CLOUD_MODEL={cloud} is set but not used, because "
                    "the local model is configured"
                )
        provider, model = _identity_parts(verifier)
        return {
            "verifier": provider,
            "model": model,
            "sends_to": sends_to,
            "statement": statement,
        }

    if isinstance(verifier, AnthropicVerifier):
        identity = getattr(verifier, "identity", None)
        key_env = getattr(verifier, "_api_key_env", _API_KEY_ENV)
        if not netpolicy.network_enabled():
            statement = (
                "model: Anthropic was chosen by BEACON_CLOUD_MODEL=anthropic, "
                "but BEACON_NETWORK is off; nothing is sent and the model checks "
                "are NOT RUN"
            )
            sends_to = None
        elif not os.environ.get(key_env):
            statement = (
                "model: Anthropic was chosen by BEACON_CLOUD_MODEL=anthropic, "
                f"but {_API_KEY_ENV} is unset; nothing is sent and the model "
                "checks are NOT RUN"
            )
            sends_to = None
        else:
            statement = (
                "model: Anthropic (api.anthropic.com), chosen by "
                "BEACON_CLOUD_MODEL=anthropic; sent: the brief's position "
                "sentences, and the text of candidate opinions; the text is not "
                "cloaked"
                + clause
            )
            sends_to = "api.anthropic.com"
        return {
            "verifier": getattr(identity, "provider", None),
            "model": getattr(identity, "model", None),
            "sends_to": sends_to,
            "statement": statement,
        }

    if isinstance(verifier, NoModelVerifier):
        provider, model = _identity_parts(verifier)
        return {
            "verifier": provider,
            "model": model,
            "sends_to": None,
            "statement": (
                "model: none configured; the model checks are NOT RUN (set "
                "BEACON_LOCAL_VERIFIER_URL and BEACON_LOCAL_VERIFIER_MODEL, or "
                "BEACON_CLOUD_MODEL=anthropic or openai)"
            ),
        }

    provider, model = _identity_parts(verifier)
    return {
        "verifier": provider,
        "model": model,
        "sends_to": None,
        "statement": _OTHER_VERIFIER_STATEMENT,
    }
