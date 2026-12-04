"""Tests for the first fix round of the local OpenAI-style verifier.

Every request goes to an `httpx.MockTransport`; no test opens a socket or a
name lookup and no test writes outside pytest's `tmp_path`.
"""

from __future__ import annotations

import asyncio
import json
import re
import types

import httpx
import pytest

from beacon.verifier import local as local
from beacon.verifier.local import LocalOpenAIVerifier, VerifierNoAnswer
from test_local_verifier import (
    BASE,
    C,
    KEY_ENV,
    MODEL,
    MODEL_ENV,
    URL_ENV,
    _CASES,
    _configure,
    _good_response,
    _recorder,
    _run,
)

NO_REASONING = "model returned no structured reasoning section"


def _case(case_id):
    for case in _CASES:
        if case[0] == case_id:
            return case
    raise AssertionError(f"no case {case_id!r}")


def _verifier(monkeypatch, handler, **kwargs):
    _configure(monkeypatch, key=C["key"])
    return LocalOpenAIVerifier(
        transport=httpx.MockTransport(handler), **kwargs
    )


def _abstain(monkeypatch, handler, **kwargs):
    verifier = _verifier(monkeypatch, handler, **kwargs)
    with pytest.raises(VerifierNoAnswer) as caught:
        asyncio.run(
            verifier.adjudicate(
                question="Q " + C["question"],
                claim="C " + C["claim"],
                source_material="S " + C["source"],
            )
        )
    return verifier, caught.value


def _reply_body(content, finish="stop", model=MODEL, usage=None):
    body = {
        "model": model,
        "choices": [
            {
                "message": {"content": content},
                "finish_reason": finish,
            }
        ],
    }
    if usage is not None:
        body["usage"] = usage
    return body


def _json_handler(body):
    async def handler(request):
        return httpx.Response(200, json=body)

    return handler


def test_a_body_that_does_not_decode_is_not_json(monkeypatch):
    for case_id in ("decode_gzip", "decode_deflate"):
        _, kind, handler, kwargs = _case(case_id)
        assert kind == "not_json"
        verifier, error = _abstain(monkeypatch, handler, **kwargs)
        assert error.kind == "not_json"
        text = str(error) + "\n" + repr(error)
        for canary in C.values():
            assert canary not in text, case_id
        assert error.__cause__ is None
        assert error.__context__ is None
        assert verifier.calls == 1


def test_any_other_httpx_error_is_transport(monkeypatch):
    _, kind, handler, kwargs = _case("too_many_redirects")
    assert kind == "transport"
    verifier, error = _abstain(monkeypatch, handler, **kwargs)
    assert error.kind == "transport"
    text = str(error) + "\n" + repr(error)
    for canary in C.values():
        assert canary not in text
    assert C["body"] not in text
    assert error.__cause__ is None
    assert error.__context__ is None
    assert verifier.calls == 1


def test_a_body_nested_too_deeply_is_not_json(monkeypatch):
    stub = types.SimpleNamespace(**vars(json))

    def raise_recursion(text):
        raise RecursionError("too deep")

    stub.loads = raise_recursion

    async def handler(request):
        return httpx.Response(200, json=_reply_body("ANSWER: CREDITED"))

    with monkeypatch.context() as scoped:
        scoped.setattr(local, "json", stub)
        verifier, error = _abstain(monkeypatch, handler)
    assert error.kind == "not_json"
    assert error.__cause__ is None
    assert error.__context__ is None
    assert verifier.calls == 1


def test_the_kind_is_in_the_message_and_the_repr(monkeypatch):
    by_id = {}
    for case in _CASES:
        case_id, kind, handler, kwargs = case
        if kind is None:
            continue
        _, error = _abstain(monkeypatch, handler, **kwargs)
        by_id[case_id] = error

    async def handler(request):
        return httpx.Response(200, json=_reply_body("ANSWER: CREDITED"))

    def raise_recursion(text):
        raise RecursionError("deep")

    stub = types.SimpleNamespace(**vars(json))
    stub.loads = raise_recursion
    with monkeypatch.context() as scoped:
        scoped.setattr(local, "json", stub)
        _, by_id["nested_stub"] = _abstain(monkeypatch, handler)

    for case_id, error in by_id.items():
        assert str(error).startswith(f"{error.kind}: "), case_id
        assert repr(error) == f"VerifierNoAnswer({str(error)!r})", case_id
        assert error.args == (str(error),), case_id

    # A content length is counted in characters with len(), never in bytes.
    content = "A" * 36 + "é"
    assert len(content) == 37
    assert len(content.encode("utf-8")) == 38
    for finish in ("length", "content_filter"):
        _, error = _abstain(
            monkeypatch, _json_handler(_reply_body(content, finish))
        )
        message = str(error)
        assert "37 characters" in message, finish
        assert re.search(r"(?<!\d)38(?!\d)", message) is None, finish

    text = "x" * 4321

    async def raw_handler(request):
        return httpx.Response(200, content=text.encode("ascii"))

    _, error = _abstain(monkeypatch, raw_handler)
    assert "4321 characters" in str(error)

    _, error = _abstain(
        monkeypatch, _json_handler(_reply_body(None, "length"))
    )
    assert error.kind == "length"
    assert not any(character.isdigit() for character in str(error))

    assert not any(character.isdigit() for character in str(by_id["decode_gzip"]))


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:1234/v1?",
        "http://127.0.0.1:1234/v1#",
        "http://127.0.0.1:1234/v1?#",
    ],
)
def test_an_empty_query_or_fragment_is_refused(monkeypatch, url):
    _configure(monkeypatch, url=url, allow=None)
    with pytest.raises(ValueError) as caught:
        LocalOpenAIVerifier()
    assert str(caught.value).startswith("address rule 2: ")


def test_every_attempt_is_counted(monkeypatch):
    async def connect_error(request):
        raise httpx.ConnectError("refused", request=request)

    async def read_timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    async def slow(request):
        await asyncio.sleep(5)
        return _good_response()

    cases = [
        (connect_error, {}),
        (read_timeout, {}),
        (slow, {"timeout_s": 0.2}),
    ]
    for handler, kwargs in cases:
        verifier = _verifier(monkeypatch, handler, **kwargs)
        with pytest.raises(VerifierNoAnswer):
            asyncio.run(
                verifier.adjudicate(
                    question="q", source_material="s", claim="c"
                )
            )
        assert verifier.calls == 1


def test_a_refused_reply_still_counts_its_tokens(monkeypatch):
    body = _reply_body(
        "ANSWER: CREDITED",
        model="other-model-v2",
        usage={"prompt_tokens": 7, "completion_tokens": 3},
    )
    verifier, error = _abstain(monkeypatch, _json_handler(body))
    assert error.kind == "model_mismatch"
    assert verifier.input_tokens == 7
    assert verifier.output_tokens == 3


@pytest.mark.parametrize(
    ("usage", "input_tokens", "output_tokens"),
    [
        ({"prompt_tokens": True, "completion_tokens": True}, 0, 0),
        ({"prompt_tokens": True, "completion_tokens": 3}, 0, 3),
        ({"prompt_tokens": 7, "completion_tokens": False}, 7, 0),
    ],
)
def test_a_bool_token_count_is_skipped(
    monkeypatch, usage, input_tokens, output_tokens
):
    body = _reply_body("ANSWER: CREDITED", usage=usage)
    verifier = _verifier(monkeypatch, _json_handler(body))
    result = _run(verifier)
    assert result.answer == "CREDITED"
    assert verifier.input_tokens == input_tokens
    assert verifier.output_tokens == output_tokens


def test_the_environment_is_read_once(monkeypatch):
    _configure(monkeypatch, url=BASE, model=MODEL, key=None)
    monkeypatch.delenv(KEY_ENV, raising=False)
    calls, handler = _recorder(_good_response)
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))

    monkeypatch.setenv(URL_ENV, "http://verifier.invalid:8000/v1")
    monkeypatch.setenv(MODEL_ENV, "another-model")
    monkeypatch.setenv(KEY_ENV, "later-key")
    result = _run(verifier)

    assert result.answer == "CREDITED"
    assert len(calls) == 1
    assert calls[0]["url"] == BASE + "/chat/completions"
    assert calls[0]["json"]["model"] == MODEL
    assert "authorization" not in calls[0]["headers"]


def test_an_allow_list_entry_that_is_not_an_address_is_ignored(monkeypatch):
    _configure(
        monkeypatch,
        url="http://10.1.2.3/v1",
        allow="verifier.invalid, 10.1.2.3",
    )
    LocalOpenAIVerifier()

    _configure(monkeypatch, url="http://10.1.2.3/v1", allow="verifier.invalid")
    with pytest.raises(ValueError) as caught:
        LocalOpenAIVerifier()
    assert str(caught.value).startswith("address rule 4: ")

    _configure(
        monkeypatch,
        url="http://verifier.invalid/v1",
        allow="verifier.invalid, 10.1.2.3",
    )
    with pytest.raises(ValueError) as caught:
        LocalOpenAIVerifier()
    assert str(caught.value).startswith("address rule 3: ")


def test_only_the_named_networks_count(monkeypatch):
    listed = [
        ("http://169.254.169.254/v1", "169.254.169.254"),
        ("http://[fc00::1]/v1", "fc00::1"),
        ("http://192.0.0.1/v1", "192.0.0.1"),
    ]
    for url, allow in listed:
        _configure(monkeypatch, url=url, allow=allow)
        with pytest.raises(ValueError) as caught:
            LocalOpenAIVerifier()
        assert str(caught.value).startswith("address rule 4: "), url

    _configure(monkeypatch, url="http://[::ffff:127.0.0.1]/v1", allow=None)
    with pytest.raises(ValueError) as caught:
        LocalOpenAIVerifier()
    assert str(caught.value).startswith("address rule 3: ")


@pytest.mark.parametrize(
    ("content", "answer", "reasoning"),
    [
        (
            "REASONING: first\nANSWER: CREDITED\nREASONING: after",
            "CREDITED",
            "first",
        ),
        ("ANSWER: x\nREASONING: after", "x", NO_REASONING),
        ("reasoning:   \n\n  two  \n\nanswer: CREDITED", "CREDITED", "two"),
        ("REASONING:\nANSWER: CREDITED", "CREDITED", ""),
        ("Answer: x", "x", NO_REASONING),
        (
            "REASONING: a\nREASONING: b\nANSWER: y",
            "y",
            "a REASONING: b",
        ),
    ],
)
def test_the_reasoning_rules(monkeypatch, content, answer, reasoning):
    _, handler = _recorder(lambda: _good_response(content))
    verifier = _verifier(monkeypatch, handler)
    result = _run(verifier)
    assert result.answer == answer
    assert result.reasoning == reasoning


@pytest.mark.parametrize(
    "separator",
    ["é", "\t", "\n", "\x7f"],
    ids=["non_ascii", "tab", "newline", "del"],
)
def test_a_key_that_cannot_be_sent_is_refused(monkeypatch, separator):
    first, second = "AAAAAAA1", "BBBBBBB2"
    key = first + separator + second

    calls, handler = _recorder(_good_response)
    _configure(monkeypatch, key=key)
    with pytest.raises(ValueError) as caught:
        LocalOpenAIVerifier(transport=httpx.MockTransport(handler))
    message = str(caught.value)
    assert KEY_ENV in message
    assert first not in message
    assert second not in message
    assert key not in message
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert calls == []

    _configure(monkeypatch, key=first + second)
    calls, handler = _recorder(_good_response)
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))
    _run(verifier)
    assert len(calls) == 1


def test_the_two_timeouts_have_their_own_messages(monkeypatch):
    async def read_timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    _, error = _abstain(monkeypatch, read_timeout)
    assert error.kind == "timeout"
    message = str(error)
    assert "ReadTimeout" in message
    assert "total deadline" not in message

    async def slow(request):
        await asyncio.sleep(5)
        return _good_response()

    _, error = _abstain(monkeypatch, slow, timeout_s=0.2)
    assert error.kind == "timeout"
    message = str(error)
    assert "total deadline" in message
    assert "0.2" in message
