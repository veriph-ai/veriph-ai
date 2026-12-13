"""Tests for the local OpenAI-style reasoning verifier.

Every request goes to an `httpx.MockTransport`; no test opens a socket or a
name lookup. A test configures the verifier through its four environment
variables and, where it needs them, through the constructor's `max_tokens`,
`timeout_s` and `max_calls`; most tests also pass `transport=` to the
constructor, and one test replaces `httpx.AsyncClient`. One test also sets
`OPENAI_API_KEY` and `ANTHROPIC_API_KEY` to show they are not read, and one
builds an `AnthropicVerifier` to compare its prompts.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from beacon.attribution_check import DeclaredSource
from beacon.attribution_reported import check_reported_attributions
from beacon.groundtruth.documents import SourceRef
from beacon.schema import Determination, SourceKind
from beacon.verifier import local as local_module
from beacon.verifier.base import (
    Adjudication,
    AnthropicVerifier,
    IndependenceViolation,
    ModelTier,
    SpendCeilingExceeded,
)
from beacon.verifier.local import (
    SYSTEM_PROMPT,
    LocalOpenAIVerifier,
    VerifierNoAnswer,
    _user_message,
)


@pytest.fixture(autouse=True)
def _beacon_network_on(monkeypatch):
    """This file compares against the gated AnthropicVerifier; keep START behaviour."""
    monkeypatch.setenv("BEACON_NETWORK", "on")


SRC_ROOT = Path(__file__).resolve().parents[1] / "src"

MODEL = "local-test-model"
BASE = "http://127.0.0.1:1234/v1"
FOX_LINE = (
    "Its tooling, Fox says, performs at the level of a strong senior associate."
)

URL_ENV = "BEACON_LOCAL_VERIFIER_URL"
MODEL_ENV = "BEACON_LOCAL_VERIFIER_MODEL"
ALLOW_ENV = "BEACON_LOCAL_VERIFIER_ALLOW_HOSTS"
KEY_ENV = "BEACON_LOCAL_VERIFIER_API_KEY"
ENV_NAMES = (URL_ENV, MODEL_ENV, ALLOW_ENV, KEY_ENV)

#: Canaries planted in a request's text and in the key, and at the start of
#: every `_CASES` reply body that carries one -- as the first key or element of
#: a JSON body, or at the start of the bytes for a body that is not JSON.
#: Several cases carry no canary in their reply body: `decode_gzip`,
#: `decode_deflate` and `nested_body` carry none by design, since their bodies
#: never parse; `read_timeout`, `connect_error` and `slow_handler` have no reply
#: body at all; `too_many_redirects` puts its canary in an exception message.
#: None may reach an abstention's text. The model canary holds spaces, so it
#: fails the module's own name pattern and must be described rather than
#: printed.
C = {
    "question": "CANARY_QUESTION_7a1",
    "claim": "CANARY_CLAIM_7a2",
    "source": "CANARY_SOURCE_7a3",
    "key": "CANARY_KEY_7a4",
    "body": "CANARY_BODY_7a5",
    "content": "CANARY_CONTENT_7a6",
    "model": "CANARY MODEL 7a7",
}


def _configure(monkeypatch, *, url=BASE, model=MODEL, allow=None, key=None):
    """Delete all four variables, then set the ones a test asks for."""
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    for name, value in (
        (URL_ENV, url),
        (MODEL_ENV, model),
        (ALLOW_ENV, allow),
        (KEY_ENV, key),
    ):
        if value is not None:
            monkeypatch.setenv(name, value)


def _good_response(content="ANSWER: CREDITED", **extra):
    body = {
        "model": MODEL,
        "choices": [
            {
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
    }
    body.update(extra)
    return httpx.Response(200, json=body)


def _recorder(reply):
    """A MockTransport handler that records each request and answers with reply."""
    calls = []

    async def handler(request):
        payload = json.loads(request.content) if request.content else None
        calls.append(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": dict(request.headers),
                "json": payload,
            }
        )
        return reply() if callable(reply) else reply

    return calls, handler


def _run(verifier, question="the question", claim="the claim",
         source_material="the source"):
    return asyncio.run(
        verifier.adjudicate(
            question=question, source_material=source_material, claim=claim
        )
    )


# ---------------------------------------------------------------------------
# Configuration: off unless configured
# ---------------------------------------------------------------------------


def test_an_unset_url_is_named_and_nothing_is_sent(monkeypatch):
    _configure(monkeypatch, url=None, model=None)
    calls, handler = _recorder(_good_response)
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))

    assert verifier.credential_missing() == URL_ENV
    with pytest.raises(IndependenceViolation, match=URL_ENV):
        _run(verifier)
    assert calls == []


def test_an_unset_model_is_named(monkeypatch):
    _configure(monkeypatch, model=None)
    verifier = LocalOpenAIVerifier()
    assert verifier.credential_missing() == MODEL_ENV


def test_a_configured_verifier_misses_nothing(monkeypatch):
    _configure(monkeypatch)
    verifier = LocalOpenAIVerifier()
    assert verifier.credential_missing() is None


# ---------------------------------------------------------------------------
# The address rule
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:1234/v1",
        "http://127.0.0.2:1234/v1",
        "http://[::1]:1234/v1",
    ],
)
def test_loopback_addresses_need_no_list(monkeypatch, url):
    _configure(monkeypatch, url=url)
    verifier = LocalOpenAIVerifier()
    assert verifier.credential_missing() is None


@pytest.mark.parametrize(
    ("url", "allow"),
    [
        ("http://localhost:1234/v1", "localhost"),
        ("http://model-box.example:8000/v1", "model-box.example"),
        ("https://api.openai.com/v1", None),
    ],
)
def test_a_name_is_refused_even_when_listed(monkeypatch, url, allow):
    _configure(monkeypatch, url=url, allow=allow)
    with pytest.raises(ValueError) as caught:
        LocalOpenAIVerifier()
    assert str(caught.value).startswith("address rule 3: ")
    if "openai.com" in url:
        assert "hosted API" in str(caught.value)


@pytest.mark.parametrize(
    "address",
    ["10.1.2.3", "172.16.0.1", "192.168.1.5", "100.64.0.1"],
)
def test_a_private_address_needs_the_list(monkeypatch, address):
    url = f"http://{address}:8000/v1"
    _configure(monkeypatch, url=url, allow=None)
    with pytest.raises(ValueError) as caught:
        LocalOpenAIVerifier()
    assert str(caught.value).startswith("address rule 4: ")
    _configure(monkeypatch, url=url, allow=" 10.255.255.254 ")
    with pytest.raises(ValueError) as caught:
        LocalOpenAIVerifier()
    assert str(caught.value).startswith("address rule 4: ")
    _configure(monkeypatch, url=url, allow=f"  {address}  ")
    LocalOpenAIVerifier()


@pytest.mark.parametrize(
    ("url", "allow", "rule"),
    [
        ("http://8.8.8.8/v1", "8.8.8.8", 4),
        ("http://[2001:4860:4860::8888]/v1", "2001:4860:4860::8888", 4),
        ("http://172.32.0.1/v1", "172.32.0.1", 4),
        ("http://[::ffff:10.0.0.5]/v1", "::ffff:10.0.0.5, 10.0.0.5", 3),
    ],
)
def test_a_public_address_is_refused_even_when_listed(
    monkeypatch, url, allow, rule
):
    _configure(monkeypatch, url=url, allow=allow)
    with pytest.raises(ValueError) as caught:
        LocalOpenAIVerifier()
    assert str(caught.value).startswith(f"address rule {rule}: ")


@pytest.mark.parametrize(
    ("url", "rule"),
    [
        ("http://u:p@127.0.0.1/v1", 2),
        ("http://@127.0.0.1/v1", 2),
        ("http://127.0.0.1/v1?x=1", 2),
        ("http://127.0.0.1/v1#f", 2),
        ("ftp://127.0.0.1/v1", 1),
        ("http://127.0.0.1:99999/v1", 3),
        ("http://127.0.0.1:0/v1", 3),
        ("http://[127.0.0.1]/v1", 3),
    ],
)
def test_a_url_with_credentials_a_query_or_another_scheme_is_refused(
    monkeypatch, url, rule
):
    _configure(monkeypatch, url=url)
    with pytest.raises(ValueError) as caught:
        LocalOpenAIVerifier()
    assert str(caught.value).startswith(f"address rule {rule}: ")


# ---------------------------------------------------------------------------
# The request
# ---------------------------------------------------------------------------


def test_the_request(monkeypatch):
    for base in (BASE, BASE + "/"):
        _configure(monkeypatch, url=base)
        calls, handler = _recorder(_good_response)
        verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))
        result = _run(verifier, "the question", "the claim", "the source")

        assert result.answer == "CREDITED"
        assert len(calls) == 1
        call = calls[0]
        assert call["method"] == "POST"
        assert call["url"] == BASE + "/chat/completions"
        payload = call["json"]
        assert set(payload) == {
            "model",
            "messages",
            "max_tokens",
            "temperature",
            "stream",
        }
        assert payload["model"] == MODEL
        # Changed 2026-11-27 (F-len): the 1,024 default is raised to the local floor.
        assert payload["max_tokens"] == local_module.LOCAL_MIN_REPLY_TOKENS == 4096
        assert payload["temperature"] == 0.0
        assert payload["stream"] is False
        assert payload["messages"] == [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": _user_message(
                    question="the question",
                    claim="the claim",
                    source_material="the source",
                ),
            },
        ]
        assert "authorization" not in call["headers"]

    _configure(monkeypatch, url=BASE)
    calls, handler = _recorder(_good_response)
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))
    result = asyncio.run(
        verifier.adjudicate(
            question="the question",
            claim="the claim",
            source_material="the source",
            max_tokens=777,
        )
    )
    assert result.answer == "CREDITED"
    assert len(calls) == 1
    # Changed 2026-11-27 (F-len): a caller's limit below the floor is raised to it.
    assert calls[0]["json"]["max_tokens"] == 4096


@pytest.mark.parametrize("asked", [256, 1536])
def test_the_adverse_checks_budgets_are_raised_to_the_floor(monkeypatch, asked):
    """F-len, 2026-11-27: on a local model server, 8 of 64 tuning items stopped at the
    adverse check's 256-token query call. The adverse check asks 256 and 1,536."""
    _configure(monkeypatch)
    calls, handler = _recorder(_good_response)
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))
    asyncio.run(verifier.adjudicate(question="q", claim="c", source_material="s", max_tokens=asked))
    assert calls[0]["json"]["max_tokens"] == 4096


def test_a_budget_above_the_floor_is_sent_unchanged(monkeypatch):
    _configure(monkeypatch)
    calls, handler = _recorder(_good_response)
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))
    asyncio.run(verifier.adjudicate(question="q", claim="c", source_material="s", max_tokens=6000))
    assert calls[0]["json"]["max_tokens"] == 6000


def test_the_constructor_cap_replaces_the_argument(monkeypatch):
    _configure(monkeypatch)
    calls, handler = _recorder(_good_response)
    verifier = LocalOpenAIVerifier(
        max_tokens=8192, transport=httpx.MockTransport(handler)
    )
    _run(verifier)
    assert calls[0]["json"]["max_tokens"] == 8192


def test_the_prompts_are_the_anthropic_prompts():
    captured = {}

    class Messages:
        async def create(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(usage=None, content=[])

    class Client:
        messages = Messages()

    verifier = AnthropicVerifier()
    verifier._client = Client()
    asyncio.run(
        verifier.adjudicate(
            question="Q?", source_material="SRC", claim="CLAIM"
        )
    )
    assert captured["system"] == SYSTEM_PROMPT
    assert captured["messages"] == [
        {
            "role": "user",
            "content": _user_message(
                question="Q?", claim="CLAIM", source_material="SRC"
            ),
        }
    ]


def test_the_key_comes_only_from_its_own_variable(monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-anthropic")
    calls, handler = _recorder(_good_response)
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))
    _run(verifier)
    assert "authorization" not in calls[0]["headers"]

    monkeypatch.setenv(KEY_ENV, "key-ours")
    calls, handler = _recorder(_good_response)
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))
    _run(verifier)
    assert calls[0]["headers"]["authorization"] == "Bearer key-ours"


def test_the_client_reads_nothing_from_the_environment(monkeypatch):
    _configure(monkeypatch)
    recorded = {}

    class RecordingClient(httpx.AsyncClient):
        def __init__(self, *args, **kwargs):
            recorded.update(kwargs)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", RecordingClient)
    verifier = LocalOpenAIVerifier(
        transport=httpx.MockTransport(_recorder(_good_response)[1])
    )
    _run(verifier)
    assert recorded["trust_env"] is False
    assert recorded["follow_redirects"] is False


# ---------------------------------------------------------------------------
# Every failure is an abstention
# ---------------------------------------------------------------------------


def _failure_cases():
    """Return (case_id, kind or None, handler, constructor kwargs) tuples."""
    canary = C["body"]
    content_canary = C["content"]

    def answer_line(text="ANSWER: CREDITED"):
        return content_canary + "\n" + text

    def message_body(
        content=content_canary + "\nANSWER: CREDITED",
        *,
        finish="stop",
        include_finish=True,
        model=MODEL,
        include_model=True,
        usage=None,
    ):
        choice = {
            "message": {"role": "assistant", "content": content},
        }
        if include_finish:
            choice["finish_reason"] = finish
        body = {"canary": canary, "choices": [choice]}
        if include_model:
            body["model"] = model
        if usage is not None:
            body["usage"] = usage
        return body

    def respond(body, status=200, headers=None):
        async def handler(request):
            return httpx.Response(status, json=body, headers=headers)

        return handler

    def raw_respond(content):
        async def handler(request):
            return httpx.Response(200, content=content)

        return handler

    def decode_respond(encoding, payload):
        async def handler(request):
            return httpx.Response(
                200,
                headers={"Content-Encoding": encoding},
                stream=httpx.ByteStream(payload),
            )

        return handler

    async def too_many_redirects(request):
        raise httpx.TooManyRedirects(
            "redirected " + canary, request=request
        )

    async def nested_body(request):
        payload = b"[" * 1_000_000 + b"]" * 1_000_000
        return httpx.Response(200, content=payload)

    async def read_timeout(request):
        raise httpx.ReadTimeout("too slow", request=request)

    async def connect_error(request):
        raise httpx.ConnectError("refused", request=request)

    async def slow(request):
        await asyncio.sleep(5)
        return _good_response()

    cases = [
        ("read_timeout", "timeout", read_timeout, {}),
        ("connect_error", "transport", connect_error, {}),
        ("slow_handler", "timeout", slow, {"timeout_s": 0.2}),
        (
            "redirect",
            "redirect",
            respond(
                message_body(),
                status=302,
                headers={"Location": "/elsewhere"},
            ),
            {},
        ),
    ]
    for status in (400, 404, 500, 503):
        cases.append(
            (
                f"status_{status}",
                "http_status",
                respond(message_body(), status=status),
                {},
            )
        )
    cases += [
        (
            "not_json_text",
            "not_json",
            raw_respond(canary.encode() + b" not json"),
            {},
        ),
        ("not_json_list", "not_json", respond([canary]), {}),
        (
            "not_json_utf8",
            "not_json",
            raw_respond(canary.encode() + b" \xff\xfe"),
            {},
        ),
        (
            "decode_gzip",
            "not_json",
            decode_respond("gzip", b"not gzip at all"),
            {},
        ),
        (
            "decode_deflate",
            "not_json",
            decode_respond("deflate", b"hello world"),
            {},
        ),
        ("too_many_redirects", "transport", too_many_redirects, {}),
        ("nested_body", "not_json", nested_body, {}),
        (
            "no_model",
            "model_mismatch",
            respond(message_body(include_model=False)),
            {},
        ),
        (
            "other_model",
            "model_mismatch",
            respond(message_body(model=C["model"])),
            {},
        ),
        (
            "no_choices_key",
            "no_choices",
            respond({"canary": canary, "model": MODEL}),
            {},
        ),
        (
            "choices_empty",
            "no_choices",
            respond({"canary": canary, "model": MODEL, "choices": []}),
            {},
        ),
        (
            "choices_not_list",
            "no_choices",
            respond({"canary": canary, "model": MODEL, "choices": "no"}),
            {},
        ),
        (
            "choice_not_object",
            "no_choices",
            respond({"canary": canary, "model": MODEL, "choices": ["no"]}),
            {},
        ),
        (
            "choice_without_message",
            "no_choices",
            respond(
                {
                    "canary": canary,
                    "model": MODEL,
                    "choices": [{"finish_reason": "stop"}],
                }
            ),
            {},
        ),
        (
            "message_not_object",
            "no_choices",
            respond(
                {
                    "canary": canary,
                    "model": MODEL,
                    "choices": [
                        {"message": [], "finish_reason": "stop"}
                    ],
                }
            ),
            {},
        ),
        (
            "length",
            "length",
            respond(message_body(answer_line(), finish="length")),
            {},
        ),
        (
            "content_filter",
            "finish_reason",
            respond(message_body(answer_line(), finish="content_filter")),
            {},
        ),
        (
            "no_finish_reason",
            "finish_reason",
            respond(message_body(answer_line(), include_finish=False)),
            {},
        ),
        ("content_none", "empty", respond(message_body(None)), {}),
        ("content_empty", "empty", respond(message_body("")), {}),
        ("content_blank", "empty", respond(message_body("  \n ")), {}),
        (
            "no_answer_line",
            "no_answer",
            respond(message_body(content_canary + "\njust prose")),
            {},
        ),
        (
            "answer_line_empty",
            "no_answer",
            respond(message_body(answer_line("ANSWER:   "))),
            {},
        ),
        (
            "many_answers",
            "many_answers",
            respond(message_body(answer_line("ANSWER: ONE\nANSWER: TWO"))),
            {},
        ),
        (
            "many_answers_second_empty",
            "many_answers",
            respond(message_body(answer_line("ANSWER: ONE\nANSWER:"))),
            {},
        ),
        (
            "usage_string",
            None,
            respond(
                message_body(answer_line(), usage="not an object")
            ),
            {},
        ),
    ]
    return cases


_CASES = _failure_cases()
_CASE_IDS = [case[0] for case in _CASES]
_ABSTENTIONS = [case for case in _CASES if case[1] is not None]


@pytest.mark.parametrize("case", _CASES, ids=_CASE_IDS)
def test_every_failure_is_an_abstention(monkeypatch, case):
    _, kind, handler, kwargs = case
    _configure(monkeypatch, key=C["key"])
    verifier = LocalOpenAIVerifier(
        transport=httpx.MockTransport(handler), **kwargs
    )
    if kind is None:
        result = _run(verifier)
        assert result.answer == "CREDITED"
        assert verifier.input_tokens == 0
        assert verifier.output_tokens == 0
        return
    with pytest.raises(VerifierNoAnswer) as caught:
        _run(verifier)
    assert caught.value.kind == kind
    assert str(caught.value)


@pytest.mark.parametrize(
    "case", _ABSTENTIONS, ids=[case[0] for case in _ABSTENTIONS]
)
def test_no_failure_carries_document_text(monkeypatch, case):
    _, kind, handler, kwargs = case
    _configure(monkeypatch, key=C["key"])
    verifier = LocalOpenAIVerifier(
        transport=httpx.MockTransport(handler), **kwargs
    )
    with pytest.raises(VerifierNoAnswer) as caught:
        _run(
            verifier,
            "Q " + C["question"],
            "C " + C["claim"],
            "S " + C["source"],
        )
    error = caught.value
    text = str(error) + "\n" + repr(error)
    for canary in C.values():
        assert canary not in text
    assert error.__cause__ is None
    assert error.__context__ is None


def _mismatch_response():
    return httpx.Response(
        200,
        json={
            "model": "other-model-v2",
            "choices": [
                {
                    "message": {"content": "ANSWER: CREDITED"},
                    "finish_reason": "stop",
                }
            ],
        },
    )


def test_a_mismatch_names_both_models(monkeypatch):
    _configure(monkeypatch)
    _, handler = _recorder(_mismatch_response)
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))
    with pytest.raises(VerifierNoAnswer) as caught:
        _run(verifier)
    message = str(caught.value)
    assert caught.value.kind == "model_mismatch"
    assert MODEL in message
    assert "other-model-v2" in message


# ---------------------------------------------------------------------------
# A clear answer is passed through
# ---------------------------------------------------------------------------


def test_a_clear_answer_is_passed_through(monkeypatch):
    _configure(monkeypatch)
    content = "REASONING: line one\nline two\nANSWER: CREDITED"
    _, handler = _recorder(lambda: _good_response(content))
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))
    result = _run(verifier)
    assert result.answer == "CREDITED"
    assert result.reasoning == "line one line two"

    _, handler = _recorder(lambda: _good_response("ANSWER: credited, mostly"))
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))
    result = _run(verifier)
    assert result.answer == "credited, mostly"
    assert result.reasoning == "model returned no structured reasoning section"

    body = {
        "model": MODEL,
        "choices": [
            {
                "message": {
                    "content": "ANSWER: CREDITED",
                    "reasoning_content": "ANSWER: NOT_CREDITED",
                },
                "finish_reason": "stop",
            }
        ],
    }
    _, handler = _recorder(lambda: httpx.Response(200, json=body))
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))
    result = _run(verifier)
    assert result.answer == "CREDITED"


# ---------------------------------------------------------------------------
# One at a time, and the ceiling
# ---------------------------------------------------------------------------


def _gated_handler(state):
    """A handler whose first reply waits for a second request, and a peak count."""
    second = asyncio.Event()

    async def handler(request):
        state["arrivals"] += 1
        number = state["arrivals"]
        state["in_flight"] += 1
        state["peak"] = max(state["peak"], state["in_flight"])
        try:
            if number == 1:
                try:
                    await asyncio.wait_for(second.wait(), 0.5)
                except asyncio.TimeoutError:
                    pass
            else:
                second.set()
        finally:
            state["in_flight"] -= 1
        return _good_response()

    return handler


def test_one_request_at_a_time(monkeypatch):
    _configure(monkeypatch)
    state = {"arrivals": 0, "in_flight": 0, "peak": 0}
    handler = _gated_handler(state)
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))

    async def together():
        return await asyncio.gather(
            verifier.adjudicate(question="q", source_material="s", claim="c"),
            verifier.adjudicate(question="q", source_material="s", claim="c"),
        )

    first, second = asyncio.run(together())
    assert state["peak"] == 1
    assert first.answer == "CREDITED"
    assert second.answer == "CREDITED"


def test_max_calls_refuses_before_sending(monkeypatch):
    _configure(monkeypatch)
    calls, handler = _recorder(_good_response)
    verifier = LocalOpenAIVerifier(
        max_calls=1, transport=httpx.MockTransport(handler)
    )

    async def sequential():
        first = await verifier.adjudicate(
            question="q", source_material="s", claim="c"
        )
        with pytest.raises(SpendCeilingExceeded):
            await verifier.adjudicate(
                question="q", source_material="s", claim="c"
            )
        return first

    asyncio.run(sequential())
    assert len(calls) == 1

    _configure(monkeypatch)
    state = {"arrivals": 0, "in_flight": 0, "peak": 0}
    handler = _gated_handler(state)
    verifier = LocalOpenAIVerifier(
        max_calls=1, transport=httpx.MockTransport(handler)
    )

    async def together():
        return await asyncio.gather(
            verifier.adjudicate(question="q", source_material="s", claim="c"),
            verifier.adjudicate(question="q", source_material="s", claim="c"),
            return_exceptions=True,
        )

    results = asyncio.run(together())
    assert len([r for r in results if isinstance(r, SpendCeilingExceeded)]) == 1
    assert len([r for r in results if isinstance(r, Adjudication)]) == 1
    assert state["arrivals"] == 1


# ---------------------------------------------------------------------------
# Cost, usage and identity
# ---------------------------------------------------------------------------


def test_usage_is_counted(monkeypatch):
    _configure(monkeypatch)
    _, handler = _recorder(
        lambda: _good_response(
            usage={"prompt_tokens": 10, "completion_tokens": 5}
        )
    )
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))

    async def twice():
        for _ in range(2):
            await verifier.adjudicate(
                question="q", source_material="s", claim="c"
            )

    asyncio.run(twice())
    assert verifier.calls == 2
    assert verifier.input_tokens == 20
    assert verifier.output_tokens == 10
    assert verifier.cost_usd is None
    report = verifier.usage_report()
    assert set(report) == {
        "model",
        "tier",
        "calls",
        "input_tokens",
        "output_tokens",
        "cost_usd",
        "max_calls",
    }
    assert report["model"] == MODEL
    assert report["tier"] == "reasoning"
    assert report["calls"] == 2
    assert report["cost_usd"] is None
    assert report["max_calls"] is None
    assert report["input_tokens"] == 20
    assert report["output_tokens"] == 10


def test_identity_attests_local_reasoning(monkeypatch):
    _configure(monkeypatch)
    verifier = LocalOpenAIVerifier()
    identity = verifier.identity
    assert identity.tier is ModelTier.REASONING
    assert identity.attest() == (
        f"local/{MODEL} [reasoning] veriph-ai-provisioned direct"
    )


# ---------------------------------------------------------------------------
# The tier 2 check
# ---------------------------------------------------------------------------


def _attribution_source():
    return DeclaredSource(
        SourceRef(
            raw="article",
            kind="url",
            target="article",
            source_kind=SourceKind.ARTICLE,
        ),
        "Fox said the rollout was quick.",
    )


def test_the_tier_2_check_reports_an_abstention_as_unverified(monkeypatch):
    _configure(monkeypatch)
    _, handler = _recorder(lambda: _good_response(""))
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))
    result = asyncio.run(
        check_reported_attributions(
            FOX_LINE, [_attribution_source()], verifier
        )
    )
    assert len(result.findings) == 1
    finding = result.findings[0]
    assert finding.determination is Determination.UNVERIFIED
    assert finding.reached is False
    assert "VerifierNoAnswer" in finding.basis
    assert finding.attribution is not None
    assert finding.attribution.outcome is None


def test_a_clear_answer_reaches_the_tier_2_check(monkeypatch):
    _configure(monkeypatch)
    _, handler = _recorder(
        lambda: _good_response(
            "REASONING: the window credits Fox\nANSWER: CREDITED"
        )
    )
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))
    result = asyncio.run(
        check_reported_attributions(
            FOX_LINE, [_attribution_source()], verifier
        )
    )
    assert len(result.findings) == 1
    finding = result.findings[0]
    assert finding.determination is Determination.VERIFIED
    assert finding.summary.startswith("not flagged")
    assert finding.model_notes == "the window credits Fox"
    assert finding.attribution is not None
    assert finding.attribution.outcome is None


# ---------------------------------------------------------------------------
# The seam and the docstring
# ---------------------------------------------------------------------------


#: The one file allowed to name this module, and the one line it may hold.
#: The bias-invariance reviewer reuses the address rule and the key check by
#: importing these two helpers; every other mention, there or anywhere, still
#: fails.  The key is the path relative to `SRC_ROOT`, and the value is the
#: import line exactly, newline included.
MODULE_MENTION_EXEMPT = {
    "beacon/bias_reviewer.py": (
        "from beacon.verifier.local import _check_url, _sendable_key\n"
    ),
}


def test_the_module_is_registered_nowhere():
    own = SRC_ROOT / "beacon" / "verifier" / "local.py"
    forbidden = ("verifier.local", "from .local", "LocalOpenAIVerifier")
    for path in sorted(SRC_ROOT.rglob("*.py")):
        if path.resolve() == own.resolve():
            continue
        # choose.py is the one place that builds the verifier, so it is the one
        # other module allowed to name it.
        if path.resolve() == (SRC_ROOT / "beacon" / "verifier" / "choose.py").resolve():
            continue
        # openai_cloud.py subclasses the local client for the hosted API (fixed
        # host, its own key); it is built only by choose.py too, and its own
        # tests are in tests/test_openai_verifier.py.
        if path.resolve() == (SRC_ROOT / "beacon" / "verifier" / "openai_cloud.py").resolve():
            continue
        text = path.read_text(encoding="utf-8")
        relative = path.relative_to(SRC_ROOT).as_posix()
        exempt = MODULE_MENTION_EXEMPT.get(relative)
        if exempt is not None:
            assert text.count(exempt) == 1, f"{path} must hold the import once"
            text = text.replace(exempt, "", 1)
        for needle in forbidden:
            assert needle not in text, f"{path} mentions {needle}"


def test_the_docstring_sentences():
    collapsed = " ".join((local_module.__doc__ or "").split())
    sentences = [
        "Only `beacon.verifier.choose.default_verifier` constructs this "
        "verifier, when BEACON_LOCAL_VERIFIER_URL and BEACON_LOCAL_VERIFIER_MODEL "
        "are both set.",
        "A local model checking a model's output is a same-engine check; the "
        "claim is independence from the generation path, never independence.",
        "Beacon sees only the first hop: a loopback or private address may be "
        "a proxy that forwards elsewhere.",
        "This class has been tested with the tier 2 reported-speech check, and its "
        "reply budget with the adverse check's calls (2026-11-27, see "
        "LOCAL_MIN_REPLY_TOKENS); holding.py and every other check are out of scope "
        "and untested with it.",
    ]
    for sentence in sentences:
        assert sentence in collapsed
