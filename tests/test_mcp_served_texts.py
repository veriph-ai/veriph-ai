"""The served descriptions of `verify` and `lookup_citations` say what a call returns."""

from __future__ import annotations

import asyncio

import pytest

import beacon.mcp_server as m
from beacon.provenance import AuditLog

RECORD = (
    "The response is the portable record's constituents on every call that is "
    "not refused and does not fail with an error: "
)
REFUSED = (
    "A refused call returns only refused and reason, or those two and "
    "grounding_sources, the list of declared names; it is not a pass. "
)
IDENTITY = (
    "Each such identity has its own counts; from one issuer, a sub and a "
    "client_id with the same value are one identity. "
)
NULL = (
    "the caller's identity (null when authentication is configured and the "
    "call has no verified token), the verified token's scopes, "
)


def _description(name):
    tools = asyncio.run(m._mcp.list_tools())
    return next(tool.description for tool in tools if tool.name == name)


def test_verify_says_when_the_record_parts_come():
    text = _description("verify")
    assert text.count(RECORD) == 1
    assert text.count(REFUSED) == 1
    assert "constituents on every call:" not in text


def test_lookup_says_what_one_identity_is():
    text = _description("lookup_citations")
    assert text.count(IDENTITY) == 1
    assert text.count(NULL) == 1
    assert "so each caller has its own counts" not in text


@pytest.mark.parametrize("auth, null", [(object(), True), (None, False)])
def test_the_identity_is_null_only_with_authentication_and_no_token(
    monkeypatch, auth, null
):
    monkeypatch.setattr(m, "_AUTH", auth)
    monkeypatch.setattr(m, "get_access_token", lambda: None)
    caller = m._caller_identity()
    assert (caller.key_id is None) is null
    assert caller.verified is False


@pytest.mark.parametrize(
    "arguments, keys",
    [
        ({"grounding_source": "made-up"}, {"refused", "reason", "grounding_sources"}),
        ({"sources": "made-up"}, {"refused", "reason"}),
    ],
)
def test_a_refused_verify_returns_what_the_text_says(tmp_path, monkeypatch, arguments, keys):
    log = AuditLog(tmp_path / "log.jsonl")
    monkeypatch.setattr(m, "_audit", log)
    answer = asyncio.run(m.verify("made up", **arguments))
    assert set(answer) == keys
    assert answer["refused"] is True
