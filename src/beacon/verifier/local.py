"""A reasoning-tier verifier for a model on this machine or a private network.

Only `beacon.verifier.choose.default_verifier` constructs this verifier, when
BEACON_LOCAL_VERIFIER_URL and BEACON_LOCAL_VERIFIER_MODEL are both set. It speaks the OpenAI-style
``/chat/completions`` route to a model served on the local host or on a private
address, and it reads its configuration from four ``BEACON_LOCAL_VERIFIER_*``
environment variables and from no others.

A local model checking a model's output is a same-engine check; the claim is
independence from the generation path, never independence.

Beacon sees only the first hop: a loopback or private address may be a proxy
that forwards elsewhere.

This class has been tested with the tier 2 reported-speech check, and its reply
budget with the adverse check's calls (2026-11-27, see LOCAL_MIN_REPLY_TOKENS);
holding.py and every other check are out of scope and untested with it.

The address rule. A host is allowed only by its literal address, and the rule
is checked with ``httpx.URL`` and with the URL string before any request is
made. Loopback (``127.0.0.0/8`` and ``::1``) needs no list. The addresses in
``10.0.0.0/8``, ``172.16.0.0/12``, ``192.168.0.0/16`` and ``100.64.0.0/10``
must each be named in ``BEACON_LOCAL_VERIFIER_ALLOW_HOSTS``. Every port from 1
to 65535 is allowed. The ``100.64.0.0/10`` entry is deliberate: it is the
shared address range that Tailscale uses for its tailnet, and it is listed so
that a serve reached over the tailnet can be named. A name, ``localhost``
included, is refused whether or not it is on the list. A URL with any ``?`` or
``#`` in it is refused, even when its query and fragment are empty. Over an
``http`` URL the key, when one is set, travels in clear text on that network.

The key must be all ASCII and hold no control character. A key that is not, or
that holds one, is refused when the verifier is built, before anything is
sent.

The client reads nothing from the environment: ``trust_env=False`` turns off
the proxy variables and ``SSL_CERT_FILE`` and ``SSL_CERT_DIR`` in httpx
0.28.1. It follows no redirect, and it keeps TLS certificate checking on.

Every failure to obtain one clear answer is an abstention, raised as
``VerifierNoAnswer`` with a kind. Any ``httpx`` error while the request is sent
or its body is read abstains: a timeout is kind ``timeout``, a body that does
not decode under its ``Content-Encoding`` is kind ``not_json``, and any other
transport or ``httpx`` error is kind ``transport``. A body that is not text, is
not JSON, is nested too deeply to parse, or is not a JSON object is kind
``not_json``. The total deadline is kind ``timeout``, and it has a message
apart from an ``httpx`` timeout's. The kind is carried in the message and in
the ``repr``; between them they hold no more than the kind, an HTTP status
where there is one, a model name the rule allows or a description of one by its
type or character count, a content, body or name length, and, for a timeout,
the exception class name or ``timeout_s`` -- never any document text, request
body, response body or key.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re

import httpx

from beacon import netpolicy
from beacon.verifier.base import (
    Adjudication,
    IndependenceViolation,
    ModelTier,
    SpendCeilingExceeded,
    Verifier,
    VerifierIdentity,
)

_URL_ENV = "BEACON_LOCAL_VERIFIER_URL"
_MODEL_ENV = "BEACON_LOCAL_VERIFIER_MODEL"
_ALLOW_ENV = "BEACON_LOCAL_VERIFIER_ALLOW_HOSTS"
_KEY_ENV = "BEACON_LOCAL_VERIFIER_API_KEY"

#: The exact networks the rule names. `ipaddress`'s own `is_private` and
#: `is_global` cover different sets, so they are not used.
_LOOPBACK_V4 = ipaddress.ip_network("127.0.0.0/8")
_LOOPBACK_V6 = ipaddress.ip_address("::1")
_PRIVATE_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
)

#: A refused name that ends in one of these is a hosted API. The list changes
#: only the message; the refusal itself comes from the literal-address rule.
_HOSTED_SUFFIXES = (
    "openai.com",
    "anthropic.com",
    "openrouter.ai",
    "together.xyz",
    "groq.com",
    "googleapis.com",
)

#: What a model name may hold and still be printed back in a message, whether
#: it was configured or sent back by the server.
_MODEL_NAME = re.compile(r"[A-Za-z0-9._:/@-]{1,128}")

_NO_REASONING = "model returned no structured reasoning section"

SYSTEM_PROMPT = (
    "You are an independent legal verifier. You did not write the text "
    "under review and have no stake in it passing. Determine only what "
    "the provided source material actually supports. If the source does "
    "not settle the question, say so — do not infer, and do not resolve "
    "ambiguity in the drafter's favour. State your reasoning so a "
    "reviewing attorney can audit it without seeing this prompt."
)


def _user_message(*, question: str, claim: str, source_material: str) -> str:
    """The user text `AnthropicVerifier.adjudicate` builds, character for character."""
    return (
        f"QUESTION\n{question}\n\n"
        f"CLAIM UNDER REVIEW\n{claim}\n\n"
        f"RETRIEVED SOURCE MATERIAL\n{source_material}\n\n"
        "Respond with two sections, exactly:\n"
        "REASONING: <the auditable basis for your answer>\n"
        "ANSWER: <a single line>"
    )


# VerifierNoAnswer moved to verifier/base.py on 2026-11-27 (F-esc); it is
# imported here so `from beacon.verifier.local import VerifierNoAnswer` still works.
from beacon.verifier.base import VerifierNoAnswer  # noqa: E402,F401

#: 🔴 THE LOCAL REPLY BUDGET'S FLOOR (F-len, 2026-11-27). Measured: on a local
#: model server, 8 of 64 tuning items stopped at the adverse check's 256-token query
#: call on 3 of 3 runs (finish_reason "length"), so the check got no answer.
#: A caller's smaller limit is raised to this; a constructor `max_tokens`
#: still wins. The cloud verifier's budgets are unchanged.
LOCAL_MIN_REPLY_TOKENS = 4096


def _authority(url: str) -> str:
    """The text after `://` up to the first `/`, `?` or `#`."""
    marker = url.find("://")
    if marker < 0:
        return ""
    rest = url[marker + 3 :]
    for stop in ("/", "?", "#"):
        cut = rest.find(stop)
        if cut >= 0:
            rest = rest[:cut]
    return rest


def _name_refusal(host: str) -> str:
    message = (
        "address rule 3: the host must be a literal IP address; "
        f"{host!r} is a name"
    )
    lowered = host.lower()
    if any(lowered.endswith(suffix) for suffix in _HOSTED_SUFFIXES):
        message += " (a hosted API, not a model served on this network)"
    return message


def _allowed_addresses(
    allow_hosts: str | None,
) -> set[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    allowed: set[ipaddress.IPv4Address | ipaddress.IPv6Address] = set()
    if not allow_hosts:
        return allowed
    for entry in allow_hosts.split(","):
        try:
            allowed.add(ipaddress.ip_address(entry.strip()))
        except ValueError:
            continue
    return allowed


def _check_url(url: str, allow_hosts: str | None) -> None:
    """Refuse a URL that is not a literal loopback or listed private address."""
    try:
        parsed = httpx.URL(url)
    except Exception:
        raise ValueError(
            "address rule 3: the host must be a literal IP address; "
            "the URL could not be parsed"
        ) from None
    if parsed.scheme not in ("http", "https"):
        raise ValueError("address rule 1: the scheme must be http or https")
    if (
        "@" in _authority(url)
        or parsed.query
        or parsed.fragment
        or "?" in url
        or "#" in url
    ):
        raise ValueError(
            "address rule 2: the URL must have no user name, no password, "
            "no query and no fragment"
        )
    host = parsed.host or ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise ValueError(_name_refusal(host)) from None
    if (
        isinstance(address, ipaddress.IPv6Address)
        and address.ipv4_mapped is not None
    ):
        raise ValueError(
            "address rule 3: an IPv4-mapped IPv6 address is refused"
        )
    port = parsed.port
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("address rule 3: the port must be 1 to 65535")
    if isinstance(address, ipaddress.IPv4Address) and address in _LOOPBACK_V4:
        return
    if address == _LOOPBACK_V6:
        return
    if address in _allowed_addresses(allow_hosts):
        for network in _PRIVATE_NETWORKS:
            if address in network:
                return
    raise ValueError(
        "address rule 4: the address is neither loopback nor a private "
        f"address named in {_ALLOW_ENV}"
    )


def _reported_model(value: object) -> str:
    """Describe a model name without printing an unsafe one, whether it was
    configured or sent back by the server."""
    if isinstance(value, str):
        if _MODEL_NAME.fullmatch(value):
            return f"the model {value!r}"
        return f"a str of {len(value)} characters"
    return f"a {type(value).__name__}"


def _sendable_key(key: str) -> bool:
    """Whether the key is all ASCII and every character's code is 32 to 126.

    That rules out every code below 32 and 127.
    """
    if not key.isascii():
        return False
    return all(32 <= ord(character) <= 126 for character in key)


def _reasoning_before(lines: list[str], answer_index: int) -> str:
    for index in range(answer_index):
        stripped = lines[index].strip()
        if not stripped.upper().startswith("REASONING:"):
            continue
        parts = [stripped[len("REASONING:") :].strip()]
        for later in lines[index + 1 : answer_index]:
            text = later.strip()
            if text:
                parts.append(text)
        return " ".join(part for part in parts if part)
    return _NO_REASONING


class LocalOpenAIVerifier(Verifier):
    """A reasoning-tier verifier for a model served on this machine or LAN.

    Off unless configured: without a URL and a model name it sends nothing.
    Built only by `beacon.verifier.choose.default_verifier`.
    """

    def __init__(
        self,
        *,
        max_tokens: int | None = None,
        temperature: float = 0.0,
        timeout_s: float = 120.0,
        max_calls: int | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        # Read once, here, and keep the values. No other variable is read:
        # not OPENAI_API_KEY, OPENAI_BASE_URL, ANTHROPIC_API_KEY or a proxy.
        self._url = os.environ.get(_URL_ENV) or None
        self._model = os.environ.get(_MODEL_ENV) or None
        self._allow_hosts = os.environ.get(_ALLOW_ENV) or None
        self._api_key = os.environ.get(_KEY_ENV) or None
        if self._url is not None:
            _check_url(self._url, self._allow_hosts)
        netpolicy.own_networks()
        if self._api_key is not None and not _sendable_key(self._api_key):
            raise ValueError(
                f"{_KEY_ENV} must be all ASCII and hold no control character"
            )

        self._cap_tokens = max_tokens
        self._temperature = temperature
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
            provider="local",
            model=self._model or "unconfigured",
            tier=ModelTier.REASONING,
            separately_provisioned=True,
            proxied_through_caller=False,
        )

    def credential_missing(self) -> str | None:
        """The first unset variable, read from the kept values; then ``BEACON_NETWORK`` when the network is off and the host is refused."""
        if self._url is None:
            return _URL_ENV
        if self._model is None:
            return _MODEL_ENV
        enabled = netpolicy.network_enabled()
        netpolicy.own_networks()
        if not enabled and not netpolicy.host_allowed_offline(
            httpx.URL(self._url).host or ""
        ):
            return netpolicy.NETWORK_ENV
        return None

    @property
    def cost_usd(self) -> float | None:
        """A local model has no price here, so this is never zero."""
        return None

    def usage_report(self) -> dict:
        return {
            "model": self._model or "unconfigured",
            "tier": "reasoning",
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": None,
            "max_calls": self._max_calls,
        }

    def _endpoint(self) -> str:
        base = self._url or ""
        return base.rstrip("/") + "/chat/completions"

    def _count_usage(self, usage: object) -> None:
        if not isinstance(usage, dict):
            return
        prompt = usage.get("prompt_tokens")
        if isinstance(prompt, int) and not isinstance(prompt, bool):
            self.input_tokens += prompt
        completion = usage.get("completion_tokens")
        if isinstance(completion, int) and not isinstance(completion, bool):
            self.output_tokens += completion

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
            raise RuntimeError(netpolicy.LOCAL_HOST_OFF)
        if missing is not None:
            raise IndependenceViolation(
                f"{missing} is unset. veriph.ai's local verifier requires its own "
                "endpoint; it will not borrow the caller's inference path."
            )
        async with self._lock:
            if self._max_calls is not None and self.calls >= self._max_calls:
                raise SpendCeilingExceeded(
                    f"the call ceiling was reached: {self.calls} of "
                    f"{self._max_calls} calls have been made"
                )
            return await self._exchange(
                question=question,
                source_material=source_material,
                claim=claim,
                max_tokens=max_tokens,
            )

    # ---- hooks a subclass may change (verifier/openai_cloud.py does); the
    # defaults here are this class's own behaviour.

    def _reply_limit(self, max_tokens: int) -> int:
        return (
            self._cap_tokens
            if self._cap_tokens is not None
            else max(max_tokens, LOCAL_MIN_REPLY_TOKENS)
        )

    def _request_body(self, *, limit: int, question: str, claim: str, source_material: str) -> dict:
        return {
            "model": self._model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": _user_message(
                        question=question,
                        claim=claim,
                        source_material=source_material,
                    ),
                },
            ],
            "max_tokens": limit,
            "temperature": self._temperature,
            "stream": False,
        }

    def _refuse_if_offline(self) -> None:
        enabled = netpolicy.network_enabled()
        netpolicy.own_networks()
        if not enabled and not netpolicy.host_allowed_offline(
            httpx.URL(self._url or "").host or ""
        ):
            raise RuntimeError(netpolicy.LOCAL_HOST_OFF)

    def _model_matches(self, reported: object) -> bool:
        return reported == self._model

    async def _exchange(
        self,
        *,
        question: str,
        source_material: str,
        claim: str,
        max_tokens: int,
    ) -> Adjudication:
        body = self._request_body(
            limit=self._reply_limit(max_tokens),
            question=question,
            claim=claim,
            source_material=source_material,
        )
        headers: dict[str, str] = {}
        if self._api_key is not None:
            headers["Authorization"] = f"Bearer {self._api_key}"
        url = self._endpoint()

        failure: tuple[str, str] | None = None
        response: httpx.Response | None = None

        self._refuse_if_offline()

        async with httpx.AsyncClient(
            transport=self._transport,
            trust_env=False,
            follow_redirects=False,
            timeout=self._timeout_s,
        ) as client:

            async def one_attempt() -> httpx.Response:
                try:
                    reply = await client.post(
                        url, json=body, headers=headers
                    )
                finally:
                    # Counted however the attempt ends, a timeout or a
                    # connection error included: max_calls is a ceiling on
                    # attempts, not on replies.
                    self.calls += 1
                await reply.aread()
                return reply

            try:
                response = await asyncio.wait_for(
                    one_attempt(), timeout=self._timeout_s
                )
            except httpx.TimeoutException as error:
                failure = (
                    "timeout",
                    f"the request timed out ({type(error).__name__})",
                )
            except httpx.DecodingError:
                failure = (
                    "not_json",
                    "the response body could not be decoded under its "
                    "Content-Encoding",
                )
            except httpx.TransportError:
                failure = ("transport", "the request failed in transport")
            except httpx.HTTPError:
                failure = ("transport", "the request failed in transport")
            except asyncio.TimeoutError:
                failure = (
                    "timeout",
                    "the request passed its total deadline "
                    f"(timeout_s={self._timeout_s})",
                )

        if failure is not None:
            raise VerifierNoAnswer(*failure)

        assert response is not None
        status = response.status_code
        raw = response.content

        text: str | None = None
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        parsed: object = None
        if text is not None:
            try:
                parsed = json.loads(text)
            except (ValueError, RecursionError):
                parsed = None

        # Usage is counted before the failure checks, so a refused reply still
        # counts its tokens. Counting never raises.
        if isinstance(parsed, dict):
            self._count_usage(parsed.get("usage"))

        if 300 <= status <= 399:
            raise VerifierNoAnswer(
                "redirect",
                f"the server answered HTTP {status}, a redirect",
            )
        if status != 200:
            raise VerifierNoAnswer(
                "http_status",
                f"the server answered HTTP {status}",
            )
        if not isinstance(parsed, dict):
            if text is None:
                detail = f"{len(raw)} bytes could not be decoded as text"
            else:
                detail = f"{len(text)} characters were not a JSON object"
            raise VerifierNoAnswer(
                "not_json", f"the response body: {detail}"
            )

        if "model" not in parsed:
            raise VerifierNoAnswer(
                "model_mismatch",
                "the server reported no model, not the configured model "
                f"{_reported_model(self._model)}",
            )
        if not self._model_matches(parsed["model"]):
            raise VerifierNoAnswer(
                "model_mismatch",
                f"the server reported {_reported_model(parsed['model'])}, "
                f"not the configured model {_reported_model(self._model)}",
            )
        from beacon.verifier.choose import note_answer  # choose imports this module

        note_answer(self, parsed["model"])

        choices = parsed.get("choices")
        if not isinstance(choices, list) or not choices:
            raise VerifierNoAnswer("no_choices", "the reply had no choices")
        first = choices[0]
        if not isinstance(first, dict):
            raise VerifierNoAnswer(
                "no_choices", "the first choice was not an object"
            )
        message = first.get("message")
        if not isinstance(message, dict):
            raise VerifierNoAnswer(
                "no_choices", "the first choice had no message object"
            )

        content = message.get("content")
        described = (
            f" ({len(content)} characters)"
            if isinstance(content, str)
            else ""
        )
        finish = first.get("finish_reason")
        if finish == "length":
            raise VerifierNoAnswer(
                "length",
                "the reply stopped at the max_tokens limit" + described,
            )
        if finish != "stop":
            raise VerifierNoAnswer(
                "finish_reason",
                "the reply finished for a reason other than stop" + described,
            )

        if not isinstance(content, str):
            raise VerifierNoAnswer(
                "empty", "the reply's content was not a string"
            )
        if not content.strip():
            raise VerifierNoAnswer(
                "empty",
                f"the reply's content was empty ({len(content)} characters)",
            )

        lines = content.splitlines()
        answer_lines = [
            number
            for number, line in enumerate(lines)
            if line.strip().upper().startswith("ANSWER:")
        ]
        if len(answer_lines) > 1:
            raise VerifierNoAnswer(
                "many_answers",
                "the content had more than one answer line "
                f"({len(content)} characters)",
            )
        if not answer_lines:
            raise VerifierNoAnswer(
                "no_answer",
                f"the content had no answer line ({len(content)} characters)",
            )

        answer_index = answer_lines[0]
        answer = lines[answer_index].strip()[len("ANSWER:") :].strip()
        if not answer:
            raise VerifierNoAnswer(
                "no_answer",
                "the answer line had nothing after ANSWER: "
                f"({len(content)} characters)",
            )

        return Adjudication(
            answer=answer,
            reasoning=_reasoning_before(lines, answer_index),
            confidence=None,
        )
