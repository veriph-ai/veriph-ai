"""Tests for the tidy round of the local OpenAI-style verifier.

Every request goes to an `httpx.MockTransport`; no test opens a socket or a
name lookup and no test writes outside pytest's `tmp_path`.
"""

from __future__ import annotations

import copy
import pickle
import re

import httpx
import pytest

from beacon.verifier.local import LocalOpenAIVerifier, VerifierNoAnswer
from test_local_verifier import MODEL, _configure, _recorder, _run

#: Every kind the module raises an abstention with.
KINDS = (
    "timeout",
    "transport",
    "not_json",
    "redirect",
    "http_status",
    "model_mismatch",
    "no_choices",
    "length",
    "finish_reason",
    "empty",
    "many_answers",
    "no_answer",
)


def _reply(content="ANSWER: CREDITED", *, model=MODEL, include_model=True):
    body = {
        "choices": [
            {
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ]
    }
    if include_model:
        body["model"] = model
    return body


def _abstain_with(monkeypatch, body):
    _configure(monkeypatch)
    _, handler = _recorder(lambda: httpx.Response(200, json=body))
    verifier = LocalOpenAIVerifier(transport=httpx.MockTransport(handler))
    with pytest.raises(VerifierNoAnswer) as caught:
        _run(verifier)
    return verifier, caught.value


def _mismatch_messages(monkeypatch, configured):
    bodies = [
        _reply(include_model=False),
        _reply(model="other-model-v2"),
    ]
    messages = []
    for body in bodies:
        _configure(monkeypatch, model=configured)
        _, handler = _recorder(
            lambda body=body: httpx.Response(200, json=body)
        )
        verifier = LocalOpenAIVerifier(
            transport=httpx.MockTransport(handler)
        )
        with pytest.raises(VerifierNoAnswer) as caught:
            _run(verifier)
        assert caught.value.kind == "model_mismatch"
        messages.append(str(caught.value))
    return messages


def test_a_mismatch_describes_a_configured_name_by_the_rule(monkeypatch):
    configured = "bad model name"
    described = f"a str of {len(configured)} characters"
    for message in _mismatch_messages(monkeypatch, configured):
        assert configured not in message
        assert described in message
    for message in _mismatch_messages(monkeypatch, MODEL):
        assert MODEL in message


def test_many_answers_gives_no_count(monkeypatch):
    content = "REASONING: é\nANSWER: ONE\nANSWER: TWO"
    assert len(content) != len(content.encode("utf-8")), (
        "the content must reach the byte-versus-character case"
    )
    _, error = _abstain_with(monkeypatch, _reply(content))
    assert error.kind == "many_answers"
    message = str(error)
    assert "more than one answer line" in message
    assert re.findall(r"\d+", message) == [str(len(content))]


def test_no_answer_survives_pickle_and_copy():
    for kind in KINDS:
        original = VerifierNoAnswer(kind, "some detail")
        for clone in (
            pickle.loads(pickle.dumps(original)),
            copy.copy(original),
        ):
            assert isinstance(clone, VerifierNoAnswer)
            assert clone.kind == original.kind
            assert str(clone) == str(original)
            assert clone.args == original.args
            assert repr(clone) == repr(original)


def test_a_non_200_body_that_does_not_decode_is_not_json(monkeypatch):
    async def handler(request):
        return httpx.Response(
            500,
            headers={"Content-Encoding": "gzip"},
            stream=httpx.ByteStream(b"not gzip at all"),
        )

    _configure(monkeypatch)
    verifier = LocalOpenAIVerifier(
        transport=httpx.MockTransport(handler)
    )
    with pytest.raises(VerifierNoAnswer) as caught:
        _run(verifier)
    assert caught.value.kind == "not_json"
    assert verifier.calls == 1
