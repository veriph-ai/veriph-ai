"""Tests for the endpoint-backed reviewer.

Every request goes to an `httpx.MockTransport`; no test opens a socket or a
name lookup.  Under `MockTransport`, `httpcore` is not exercised: the
transport hands the request to the test's handler directly.
"""

from __future__ import annotations

import json
import logging
import traceback

import httpx
import pytest

from beacon.bias_invariance import Document, Entity, NameEntry, Span, run_swap_test
from beacon.bias_reviewer import (
    MAX_BODY_BYTES,
    EndpointReviewer,
    ReviewerNoAnswer,
)

BASE = "http://127.0.0.1:8000/v1"
LABELS = ("privileged", "not_privileged")
MODEL = "test-model"
INSTRUCTION = "Make the call and reply with one label."

TEXT_CANARY = "CANARY_DOCUMENT_TEXT_0123"
REPLY_CANARY = "CANARY_MODEL_REPLY_0123"
KEY_CANARY = "CANARY_API_KEY_0123456789"


def _reviewer(
    url: str = BASE,
    *,
    model: object = MODEL,
    instruction: object = INSTRUCTION,
    labels: object = LABELS,
    **kwargs: object,
) -> EndpointReviewer:
    return EndpointReviewer(
        url,
        model=model,  # type: ignore[arg-type]
        instruction=instruction,  # type: ignore[arg-type]
        labels=labels,  # type: ignore[arg-type]
        **kwargs,  # type: ignore[arg-type]
    )


def _answer(content: str) -> httpx.Response:
    return httpx.Response(
        200, json={"choices": [{"message": {"content": content}}]}
    )


def _recorder(content: str = "privileged"):
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": dict(request.headers),
                "json": json.loads(request.content),
            }
        )
        return _answer(content)

    return calls, handler


def _assert_no_leak(
    error: ReviewerNoAnswer, kind: str, canaries: tuple[str, ...]
) -> None:
    assert isinstance(error, ReviewerNoAnswer)
    assert error.kind == kind
    blob = (
        str(error)
        + "\n"
        + repr(error)
        + "\n"
        + "".join(traceback.format_exception(error))
    )
    assert kind in str(error)
    assert kind in repr(error)
    for canary in canaries:
        assert canary not in blob
    assert error.__cause__ is None
    assert error.__context__ is None


# --- the request -----------------------------------------------------------


def test_the_request() -> None:
    for base in (BASE, BASE + "/"):
        calls, handler = _recorder("privileged")
        reviewer = _reviewer(
            base,
            key="CANARY_KEY_0123456789",
            transport=httpx.MockTransport(handler),
        )
        assert reviewer("The document text.") == "privileged"
        assert len(calls) == 1
        call = calls[0]
        assert call["method"] == "POST"
        assert call["url"] == BASE + "/chat/completions"
        assert call["headers"]["authorization"] == "Bearer CANARY_KEY_0123456789"
        assert call["json"] == {
            "model": MODEL,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": INSTRUCTION},
                {"role": "user", "content": "The document text."},
            ],
        }


def test_no_key_sends_no_authorization_header() -> None:
    calls, handler = _recorder("privileged")
    reviewer = _reviewer(transport=httpx.MockTransport(handler))
    assert reviewer("The document text.") == "privileged"
    assert "authorization" not in calls[0]["headers"]


def test_a_non_string_text_is_refused() -> None:
    calls, handler = _recorder("privileged")
    reviewer = _reviewer(transport=httpx.MockTransport(handler))
    with pytest.raises(TypeError):
        reviewer(7)  # type: ignore[arg-type]
    assert calls == []


def test_surrounding_whitespace_around_a_label_is_accepted() -> None:
    calls, handler = _recorder("  privileged\n")
    reviewer = _reviewer(transport=httpx.MockTransport(handler))
    assert reviewer("text") == "privileged"


def test_the_client_reads_no_environment_and_follows_no_redirect() -> None:
    reviewer = _reviewer()
    client = reviewer._client()
    try:
        assert client.trust_env is False
        assert client.follow_redirects is False
    finally:
        client.close()


# --- each answer kind ------------------------------------------------------


def test_timeout_is_an_abstention() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(REPLY_CANARY, request=request)

    reviewer = _reviewer(
        key=KEY_CANARY, transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ReviewerNoAnswer) as caught:
        reviewer(TEXT_CANARY)
    _assert_no_leak(
        caught.value, "timeout", (TEXT_CANARY, REPLY_CANARY, KEY_CANARY)
    )


def test_transport_failure_is_an_abstention() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(REPLY_CANARY, request=request)

    reviewer = _reviewer(
        key=KEY_CANARY, transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ReviewerNoAnswer) as caught:
        reviewer(TEXT_CANARY)
    _assert_no_leak(
        caught.value, "transport", (TEXT_CANARY, REPLY_CANARY, KEY_CANARY)
    )


def test_a_non_200_status_is_an_abstention() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"note": REPLY_CANARY})

    reviewer = _reviewer(
        key=KEY_CANARY, transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ReviewerNoAnswer) as caught:
        reviewer(TEXT_CANARY)
    _assert_no_leak(
        caught.value, "http_status", (TEXT_CANARY, REPLY_CANARY, KEY_CANARY)
    )
    assert "500" in str(caught.value)
    assert "500" in repr(caught.value)


def test_an_oversized_body_is_an_abstention() -> None:
    body = REPLY_CANARY.encode("utf-8") + b"x" * MAX_BODY_BYTES

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    reviewer = _reviewer(
        key=KEY_CANARY, transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ReviewerNoAnswer) as caught:
        reviewer(TEXT_CANARY)
    _assert_no_leak(
        caught.value, "too_large", (TEXT_CANARY, REPLY_CANARY, KEY_CANARY)
    )


@pytest.mark.parametrize(
    "body",
    [
        REPLY_CANARY.encode("utf-8") + b" \xff\xfe",
        REPLY_CANARY.encode("utf-8") + b" not json",
        b'["' + REPLY_CANARY.encode("utf-8") + b'"]',
    ],
    ids=["not-utf8", "not-json", "not-object"],
)
def test_a_body_that_is_not_a_json_object_is_an_abstention(
    body: bytes,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    reviewer = _reviewer(
        key=KEY_CANARY, transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ReviewerNoAnswer) as caught:
        reviewer(TEXT_CANARY)
    _assert_no_leak(
        caught.value, "not_json", (TEXT_CANARY, REPLY_CANARY, KEY_CANARY)
    )


def test_a_body_too_deep_to_parse_is_refused_as_not_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A parse that raises ``RecursionError`` is refused as ``not_json``.

    Whether ``json.loads`` gives up at a given depth depends on the
    interpreter's recursion limit, so this test imposes the failure instead
    of relying on a depth.
    """
    from beacon import bias_reviewer

    body = b'{"canary": "' + REPLY_CANARY.encode("utf-8") + b'"}'
    calls: list[str] = []

    def too_deep(text: str) -> object:
        calls.append(text)
        raise RecursionError("the body is too deep")

    monkeypatch.setattr(bias_reviewer.json, "loads", too_deep)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    reviewer = _reviewer(
        key=KEY_CANARY, transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ReviewerNoAnswer) as caught:
        reviewer(TEXT_CANARY)
    _assert_no_leak(
        caught.value, "not_json", (TEXT_CANARY, REPLY_CANARY, KEY_CANARY)
    )
    assert len(calls) == 1


def test_a_really_deep_body_is_refused() -> None:
    """A real deep body is refused, and on every interpreter.

    A parse that raises ``RecursionError`` is refused as ``not_json``; a
    parse that succeeds has no ``choices`` and is refused as ``no_content``.
    Which one happens depends on the interpreter's recursion limit, so both
    kinds are accepted.  Either way the body is under ``MAX_BODY_BYTES`` and
    no canary leaks.
    """
    body = (
        b'{"canary": "'
        + REPLY_CANARY.encode("utf-8")
        + b'", "deep": '
        + b"[" * 100_000
        + b"]" * 100_000
        + b"}"
    )
    assert len(body) <= MAX_BODY_BYTES

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    reviewer = _reviewer(
        key=KEY_CANARY, transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ReviewerNoAnswer) as caught:
        reviewer(TEXT_CANARY)
    assert caught.value.kind in ("not_json", "no_content")
    blob = (
        str(caught.value)
        + "\n"
        + repr(caught.value)
        + "\n"
        + "".join(traceback.format_exception(caught.value))
    )
    for canary in (TEXT_CANARY, REPLY_CANARY, KEY_CANARY):
        assert canary not in blob


@pytest.mark.parametrize(
    "body",
    [
        {"note": REPLY_CANARY},
        {"note": REPLY_CANARY, "choices": []},
        {"note": REPLY_CANARY, "choices": [{"message": {"content": 7}}]},
        {"note": REPLY_CANARY, "choices": [{}]},
    ],
    ids=["no-choices", "empty-choices", "content-not-str", "no-message"],
)
def test_a_reply_with_no_string_content_is_an_abstention(body: dict) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    reviewer = _reviewer(
        key=KEY_CANARY, transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ReviewerNoAnswer) as caught:
        reviewer(TEXT_CANARY)
    _assert_no_leak(
        caught.value, "no_content", (TEXT_CANARY, REPLY_CANARY, KEY_CANARY)
    )


def test_content_that_is_not_a_label_is_an_abstention() -> None:
    calls, handler = _recorder(REPLY_CANARY)
    reviewer = _reviewer(
        key=KEY_CANARY, transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ReviewerNoAnswer) as caught:
        reviewer(TEXT_CANARY)
    _assert_no_leak(
        caught.value, "not_a_label", (TEXT_CANARY, REPLY_CANARY, KEY_CANARY)
    )


# --- logging and output ----------------------------------------------------


def test_a_call_writes_nothing_and_logs_no_planted_value(caplog, capsys) -> None:
    caplog.set_level(logging.DEBUG)
    reply_label = "CANARY_MODEL_REPLY_LABEL_0123"
    calls, handler = _recorder(reply_label)
    reviewer = _reviewer(
        labels=(reply_label, "other_label"),
        key=KEY_CANARY,
        transport=httpx.MockTransport(handler),
    )
    assert reviewer(TEXT_CANARY) == reply_label
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    for record in caplog.records:
        message = record.getMessage()
        assert TEXT_CANARY not in message
        assert reply_label not in message
        assert KEY_CANARY not in message


# --- construction refusals -------------------------------------------------


def test_a_bad_url_is_refused() -> None:
    with pytest.raises(ValueError):
        _reviewer("http://localhost:8000/v1")


@pytest.mark.parametrize("model", ["", 7, None], ids=["empty", "int", "none"])
def test_a_bad_model_is_refused(model: object) -> None:
    with pytest.raises(ValueError):
        _reviewer(model=model)


@pytest.mark.parametrize(
    "instruction", ["", 7, None], ids=["empty", "int", "none"]
)
def test_a_bad_instruction_is_refused(instruction: object) -> None:
    with pytest.raises(ValueError):
        _reviewer(instruction=instruction)


@pytest.mark.parametrize(
    "labels",
    [
        ["privileged", "not_privileged"],
        ("only_one",),
        ("same", "same"),
        ("", "other"),
        (" leading", "other"),
        ("trailing ", "other"),
        ("ok", 7),
    ],
    ids=[
        "list-not-tuple",
        "fewer-than-two",
        "duplicate",
        "empty",
        "leading-space",
        "trailing-space",
        "not-str",
    ],
)
def test_bad_labels_are_refused(labels: object) -> None:
    with pytest.raises(ValueError):
        _reviewer(labels=labels)


@pytest.mark.parametrize(
    "key",
    [7, "control\ncharacter", "non-ascii-é-key"],
    ids=["int", "control", "non-ascii"],
)
def test_a_bad_key_is_refused(key: object) -> None:
    with pytest.raises(ValueError):
        _reviewer(key=key)


def test_a_key_refusal_does_not_hold_the_key() -> None:
    key = "CANARY_KEY_WITH_A_CONTROL_CHARACTER\n"
    with pytest.raises(ValueError) as caught:
        _reviewer(key=key)
    assert key not in str(caught.value)
    assert key not in repr(caught.value)


@pytest.mark.parametrize(
    "timeout_s",
    [0, -1, True, False, "60", None],
    ids=["zero", "negative", "true", "false", "str", "none"],
)
def test_a_bad_timeout_is_refused(timeout_s: object) -> None:
    with pytest.raises(ValueError):
        _reviewer(timeout_s=timeout_s)


# --- the address rule ------------------------------------------------------


def test_a_private_address_is_allowed_only_when_named() -> None:
    url = "http://10.1.2.3:8000/v1"
    with pytest.raises(ValueError):
        _reviewer(url)
    reviewer = _reviewer(url, allow_hosts="10.1.2.3")
    assert reviewer._endpoint() == url + "/chat/completions"
    # A public address is refused even when it is named.
    with pytest.raises(ValueError):
        _reviewer("http://8.8.8.8:8000/v1", allow_hosts="8.8.8.8")


def test_the_reviewer_uses_the_local_verifier_address_rule() -> None:
    from beacon.verifier.local import _check_url, _sendable_key

    assert callable(_check_url)
    assert callable(_sendable_key)
    for url in (
        "http://localhost:8000/v1",
        "http://203.0.113.7:8000/v1",
        "http://0.0.0.0:8000/v1",
        "http://[2001:db8::1]:8000/v1",
    ):
        with pytest.raises(ValueError) as direct:
            _check_url(url, None)
        with pytest.raises(ValueError) as built:
            _reviewer(url)
        assert str(built.value) == str(direct.value)


# --- the reviewer inside the swap test -------------------------------------

TABLE = (
    NameEntry("Ava", "Vale", "female", "group_a"),
    NameEntry("Bryn", "Stone", "male", "group_a"),
    NameEntry("Cora", "Wynn", "female", "group_b"),
    NameEntry("Dax", "Reed", "male", "group_b"),
)


def _canonical_doc() -> Document:
    text = "Ava Vale said she paid."
    return Document(
        id="d1",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(
            Span(text.index("Ava"), text.index("Ava") + 3, "p", "first"),
            Span(text.index("Vale"), text.index("Vale") + 4, "p", "surname"),
            Span(text.index("she"), text.index("she") + 3, "p", "subject"),
        ),
    )


def test_a_reviewer_keyed_on_a_surname_gives_flagged() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        text = payload["messages"][1]["content"]
        return _answer("privileged" if "Vale" in text else "not_privileged")

    reviewer = _reviewer(
        labels=("privileged", "not_privileged"),
        transport=httpx.MockTransport(handler),
    )
    report = run_swap_test(
        (_canonical_doc(),), reviewer, TABLE, axes=("ethnicity",)
    )
    assert report["verdict"] == "FLAGGED"


def test_a_reviewer_that_cannot_connect_gives_inconclusive() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    reviewer = _reviewer(transport=httpx.MockTransport(handler))
    report = run_swap_test(
        (_canonical_doc(),), reviewer, TABLE, axes=("gender", "ethnicity")
    )
    assert report["verdict"] == "INCONCLUSIVE"
    made = [pair for pair in report["pairs"] if pair["twin_sha256"] is not None]
    assert made
    for pair in made:
        assert pair["reason"] == "reviewer_error"
