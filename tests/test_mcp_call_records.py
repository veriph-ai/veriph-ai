"""One call record per tool call, from the server's single wrapper.

The properties held here:

  * every tool the server LISTS writes exactly one record per call, with the
    seven fields and no others (`test_every_tool_the_server_lists_...`);
  * a tool registered after the fact still records, because registration
    itself is the seam;
  * the identity is the shared helper `lookup_citations` now uses, and a
    verified token can never produce either reserved identity;
  * the outcome convention (`refused` / `error` / `ok`), a raising tool's
    record and exception, and a failing record write (and a failing stderr
    write) never replacing the tool's answer or exception;
  * a call the SDK refuses — bad arguments, or a tool that does not exist —
    writes no record, as the docstring and the description say;
  * nothing logs a token, an argument value or a result — the call log,
    logging at every level, stdout and stderr.

No test here opens a socket: the served-app checks use `starlette.testclient`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import typing
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

import beacon.mcp_server as m
from beacon.mcp_auth import RESERVED_KEY_ID, JwtTokenVerifier
from beacon.provenance import AuditLog, EventType
from beacon.schema import CheckClass, GateStatus, VerificationVerdict
from mcp.server.auth.middleware import auth_context
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver.exceptions import ToolError
from test_mcp_auth import ISSUER, RSA_SIGNER, make_config, token_for, write_jwks
from test_mcp_auth_app import (
    APP_RESOURCE,
    BASE_URL,
    MCP_HEADERS,
    _token_without_scope,
    app_config,
    app_token,
    auth_headers,
    call_lookup,
    initialize,
    sse_json,
)

RECORD_FIELDS = {"at", "key_id", "tool", "scopes", "outcome", "duration_ms", "counts"}


# --------------------------------------------------------------------------
# Reading the record the server wrote
# --------------------------------------------------------------------------


def _log_path() -> Path:
    # tests/conftest.py points this at this test's own temporary directory.
    return Path(os.environ["BEACON_CALL_LOG"]) / "calls.jsonl"


def _records() -> list[dict]:
    path = _log_path()
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class _RecordingLookup:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def handle(self, keys, *, key_id):
        self.calls.append(key_id)
        return {
            "key_id": key_id,
            # `served` echoes the keys, so a test can see that the RESULT holds
            # an argument value while the call log and the logs do not.
            "served": list(keys),
            "answers": [
                {"status": "not_found"} if i == 0 else {"status": "resolved"}
                for i, _ in enumerate(keys)
            ],
        }


class _StubGate:
    _ground_truth = SimpleNamespace(
        corpus_version=lambda: {"snapshot": "s", "source": "src"}
    )
    _registry = SimpleNamespace(
        resolve=lambda requested: [
            SimpleNamespace(check_class=CheckClass.CITATION_EXISTENCE)
        ]
    )

    async def verify(self, request):
        return VerificationVerdict(
            status=GateStatus.WARNING,
            findings=[],
            conflict_log=[],
            checks_not_run=[],
            audit_event_id="e1",
        )


@pytest.fixture(autouse=True)
def _isolate_module_state(monkeypatch):
    """Restore the module globals a built app or a test writes."""
    monkeypatch.setattr(m, "_AUTH", m._AUTH)
    monkeypatch.setattr(m, "_TRANSPORT", m._TRANSPORT)
    monkeypatch.setattr(m, "_lookup", m._lookup)


@pytest.fixture
def wired(monkeypatch, tmp_path):
    audit = AuditLog(tmp_path / "audit.jsonl")
    event = audit.append(
        EventType.CHECK_EXECUTED, correlation_id="c1", payload={"check": "a"}
    )
    service = _RecordingLookup()
    monkeypatch.setattr(m, "_gate", _StubGate())
    monkeypatch.setattr(m, "_audit", audit)
    monkeypatch.setattr(m, "_lookup", service)
    monkeypatch.setattr(m, "_TRANSPORT", "streamable-http")
    monkeypatch.setattr(m, "_AUTH", None)
    return SimpleNamespace(audit=audit, event=event, service=service)


def _arguments_for(tool, audit_event_id: str) -> dict:
    """Minimal arguments for a tool, read from the schema the server lists.

    The values are keyed by parameter name, not by tool: the test enumerates
    the server's tools and must break (rather than silently skip) if a new
    required parameter appears.
    """
    values = {
        "text": "The rule is settled. See Jones v. Buchanan, 325 F.3d 520.",
        "work_product": "The rule is settled. See Jones v. Buchanan, 325 F.3d 520.",
        "jurisdiction": "ca4",
        "court": "E.D. Va.",
        "keys": ["347 us 483", "172 f3d 867"],
        "audit_event_id": audit_event_id,
        "record_id": audit_event_id,
        "grounding_source": "courtlistener",
        "claims": None,
    }
    required = tool.input_schema.get("required", [])
    return {name: values[name] for name in required}


# --------------------------------------------------------------------------
# Every tool, from the server's own list
# --------------------------------------------------------------------------


def test_every_tool_the_server_lists_writes_exactly_one_record_per_call(wired):
    tools = asyncio.run(m._mcp.list_tools())
    assert {t.name for t in tools} == {
        "verify_filing", "verify_citations", "verify_adverse_authority",
        "get_verification_audit", "verify", "get_record",
        "list_grounding_sources", "lookup_citations",
    }, "the test enumerates the server's tools; an added tool must reach them"
    before = len(_records())
    for tool in tools:
        asyncio.run(
            m._mcp.call_tool(
                tool.name, _arguments_for(tool, wired.event.event_id)
            )
        )
        after = _records()
        assert len(after) == before + 1, f"{tool.name} wrote {len(after) - before}"
        record = after[before]
        before += 1
        assert set(record) == RECORD_FIELDS
        assert record["tool"] == tool.name
        assert record["outcome"] == "ok"
        assert isinstance(record["duration_ms"], int) and record["duration_ms"] >= 0
        # No token over streamable-http: the shared, reserved identity.
        assert record["key_id"] == RESERVED_KEY_ID
        assert record["scopes"] == []
        if tool.name == "lookup_citations":
            # `_RecordingLookup` answers two keys, one of them not found.
            assert record["counts"] == {"keys": 2, "not_found": 1}
        else:
            assert record["counts"] == {}
        assert datetime.fromisoformat(record["at"]).tzinfo is not None


def test_a_tool_registered_later_cannot_skip_the_wrapper(wired):
    """The seam is registration, not a decorator applied to today's tools."""

    @m._mcp.tool(name="late_test_tool", description="registered after import")
    async def late_tool() -> dict:
        return {"late": True}

    try:
        before = len(_records())
        asyncio.run(m._mcp.call_tool("late_test_tool", {}))
        [record] = _records()[before:]
        assert record["tool"] == "late_test_tool"
        assert record["outcome"] == "ok"
    finally:
        m._mcp.remove_tool("late_test_tool")


def test_only_the_lookup_tool_has_counts(wired):
    asyncio.run(m._mcp.call_tool("verify_citations", {"text": "See 325 F.3d 520."}))
    [record] = _records()
    assert record["counts"] == {}


def test_a_call_the_sdk_refuses_writes_no_record(wired):
    """Named as not kept in the docstring and the description: the SDK refuses
    these before the wrapper runs, so the sentence "every call that reaches a
    tool body writes one record" stays true."""
    before = len(_records())
    # Arguments that fail the tool's input schema.
    with pytest.raises(ToolError):
        asyncio.run(m._mcp.call_tool("verify_citations", {"text": 123}))
    # A tool the server does not have.
    with pytest.raises(ToolError):
        asyncio.run(m._mcp.call_tool("no_such_tool", {}))
    assert len(_records()) == before, "the SDK refused both before the wrapper ran"


# --------------------------------------------------------------------------
# The outcome
# --------------------------------------------------------------------------


def test_a_refused_lookup_is_recorded_as_refused_with_no_counts(monkeypatch, wired):
    monkeypatch.setattr(m, "_TRANSPORT", "stdio")
    asyncio.run(
        m._mcp.call_tool("lookup_citations", {"keys": ["347 us 483"]})
    )
    [record] = _records()
    assert record["outcome"] == "refused"
    assert record["counts"] == {}
    assert record["key_id"] == m.STDIO_KEY_ID
    assert wired.service.calls == [], "refused before the service was reached"


def test_a_refused_request_under_configured_auth_is_recorded_with_a_null_key(
    monkeypatch, wired
):
    """With auth configured and no token, the identity is null, not a reserved
    transport identity (which would say "authentication is off"), and the tool
    still refuses as it did before."""
    monkeypatch.setattr(m, "_TRANSPORT", "streamable-http")
    monkeypatch.setattr(m, "_AUTH", object())
    asyncio.run(
        m._mcp.call_tool("lookup_citations", {"keys": ["347 us 483"]})
    )
    [record] = _records()
    assert record["outcome"] == "refused" and record["counts"] == {}
    assert record["key_id"] is None, "not loopback-unauthenticated, which means auth is off"
    assert record["scopes"] == []
    assert wired.service.calls == [], "the service was never reached"
    # And the call itself is still refused for the same reason as before.
    tool = m._mcp._tool_manager.get_tool("lookup_citations")
    answer = asyncio.run(tool.fn(keys=["347 us 483"]))
    # The words are W3 (MCP tidy 4b).
    assert answer == {
        "refused": "authentication is configured and no verified caller identity is present"
    }
    assert wired.service.calls == [], "refused before the service was reached"


def test_the_existing_refusal_convention_is_what_refused_means(wired):
    asyncio.run(
        m._mcp.call_tool(
            "verify",
            {"work_product": "some text", "grounding_source": "not-a-source"},
        )
    )
    [record] = _records()
    assert record["outcome"] == "refused"
    assert record["counts"] == {}


def test_a_raising_tool_writes_an_error_record_and_raises_the_same_exception(wired):
    boom = RuntimeError("the argument text was rejected: secret-value")

    async def raising():
        raise boom

    m._mcp.add_tool(raising, name="raising_test_tool")
    try:
        tool = m._mcp._tool_manager.get_tool("raising_test_tool")
        with pytest.raises(RuntimeError) as excinfo:
            asyncio.run(tool.fn())
        assert excinfo.value is boom, "the tool's exception propagates unchanged"
        [record] = _records()
        assert record["tool"] == "raising_test_tool"
        assert record["outcome"] == "error" and record["counts"] == {}
    finally:
        m._mcp.remove_tool("raising_test_tool")


# --------------------------------------------------------------------------
# A record write that fails
# --------------------------------------------------------------------------


class _BrokenLog:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def write(self, **kwargs) -> None:
        raise RuntimeError("a message that might quote an argument value")


def test_a_failing_record_write_still_returns_the_answer(monkeypatch, wired, capsys):
    monkeypatch.setattr(m, "_get_call_log", lambda: _BrokenLog())
    out = asyncio.run(m._mcp.call_tool("list_grounding_sources", {}))
    assert out.is_error is False
    captured = capsys.readouterr()
    assert captured.out == "", "a call record never writes to stdout"
    assert len(captured.err.splitlines()) == 1
    assert "list_grounding_sources" in captured.err
    assert "RuntimeError" in captured.err
    # The exception's text can quote an argument, so it is not repeated.
    assert "might quote" not in captured.err


class _RaisingStderr:
    """A stderr whose write raises, as a closed stream's does."""

    def write(self, text: str) -> None:
        raise OSError("stderr is closed")

    def flush(self) -> None:
        raise OSError("stderr is closed")


def _a_call_log_that_cannot_write(tmp_path, monkeypatch) -> None:
    """A real `CallLog` that cannot be built or written: its path is a file.

    `BEACON_CALL_LOG` is re-read on each write, so pointing it at an existing
    file makes `CallLog`'s `mkdir` (and therefore every write) fail. This is
    not a replaced `_get_call_log`.
    """
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setenv("BEACON_CALL_LOG", str(blocker))


def test_a_failing_real_log_and_a_failing_stderr_still_return_the_answer(
    tmp_path, monkeypatch, wired
):
    _a_call_log_that_cannot_write(tmp_path, monkeypatch)
    monkeypatch.setattr(sys, "stderr", _RaisingStderr())
    out = asyncio.run(m._mcp.call_tool("list_grounding_sources", {}))
    assert out.is_error is False


def test_a_failing_real_log_and_a_failing_stderr_keep_the_tools_exception(
    tmp_path, monkeypatch, wired
):
    boom = ValueError("the tool's own failure")

    async def raising():
        raise boom

    m._mcp.add_tool(raising, name="raising_test_tool")
    _a_call_log_that_cannot_write(tmp_path, monkeypatch)
    monkeypatch.setattr(sys, "stderr", _RaisingStderr())
    try:
        tool = m._mcp._tool_manager.get_tool("raising_test_tool")
        with pytest.raises(ValueError) as excinfo:
            asyncio.run(tool.fn())
        assert excinfo.value is boom, "the stderr failure did not replace it"
    finally:
        m._mcp.remove_tool("raising_test_tool")


def test_a_failing_record_write_never_replaces_the_tools_exception(
    monkeypatch, wired, capsys
):
    boom = ValueError("the tool's own failure")

    async def raising():
        raise boom

    m._mcp.add_tool(raising, name="raising_test_tool")
    monkeypatch.setattr(m, "_get_call_log", lambda: _BrokenLog())
    try:
        tool = m._mcp._tool_manager.get_tool("raising_test_tool")
        with pytest.raises(ValueError) as excinfo:
            asyncio.run(tool.fn())
        assert excinfo.value is boom, "the caller gets the tool's exception"
        captured = capsys.readouterr()
        assert len(captured.err.splitlines()) == 1
        assert "raising_test_tool" in captured.err and "RuntimeError" in captured.err
    finally:
        m._mcp.remove_tool("raising_test_tool")


# --------------------------------------------------------------------------
# The identity
# --------------------------------------------------------------------------


def _with_token(token: AccessToken):
    auth_context.auth_context_var.set(AuthenticatedUser(token))
    return token


def test_a_verified_token_yields_its_subject_and_sorted_scopes(monkeypatch, wired):
    monkeypatch.setattr(m, "_AUTH", object())
    token = _with_token(AccessToken(
        token="the-token-bytes",
        client_id="alice",
        scopes=["z.scope", "a.scope"],
        subject=f"{ISSUER}#alice",
    ))
    try:
        asyncio.run(
            m._mcp.call_tool("lookup_citations", {"keys": ["347 us 483"]})
        )
    finally:
        auth_context.auth_context_var.set(None)
    [record] = _records()
    assert record["key_id"] == token.subject
    assert record["scopes"] == ["a.scope", "z.scope"]
    # And lookup_citations itself used the same identity rule.
    assert wired.service.calls == [token.subject]


def test_the_transport_decides_the_reserved_identity_when_there_is_no_token(
    monkeypatch, wired
):
    monkeypatch.setattr(m, "_AUTH", None)
    for transport, expected in (
        ("streamable-http", RESERVED_KEY_ID),
        ("stdio", m.STDIO_KEY_ID),
        (None, m.STDIO_KEY_ID),       # before `main` has run
        ("sse", m.STDIO_KEY_ID),      # any other transport counts as stdio
    ):
        monkeypatch.setattr(m, "_TRANSPORT", transport)
        before = len(_records())
        asyncio.run(m._mcp.call_tool("list_grounding_sources", {}))
        [record] = _records()[before:]
        assert record["key_id"] == expected, transport
        assert record["scopes"] == []


def test_a_token_cannot_produce_either_reserved_identity(tmp_path):
    """P2a's identity is `<iss>#<sub>`: it always carries a `#`.

    `RESERVED_KEY_ID` (`loopback-unauthenticated`) and the new
    `stdio-unauthenticated` contain no `#` and no issuer, so no verified token
    can ever yield either — even a token whose `sub` is literally one of those
    strings yields `iss#<that string>`. The verifier also refuses a key id
    that equals the loopback identity outright.
    """
    config = make_config(write_jwks(tmp_path / "jwks.json", RSA_SIGNER))
    verifier = JwtTokenVerifier(config)
    for reserved in (RESERVED_KEY_ID, m.STDIO_KEY_ID):
        assert "#" not in reserved
        token = asyncio.run(verifier.verify_token(
            token_for(RSA_SIGNER, **{"sub": reserved})
        ))
        assert token is not None
        assert token.subject == f"{ISSUER}#{reserved}"
        assert token.subject != reserved


def test_main_accepts_exactly_stdio_and_streamable_http():
    """A new transport must fail this test until someone decides its identity.

    `_caller_identity` labels everything that is not `streamable-http` as
    stdio, so a transport added to `main` without that decision would be
    labelled stdio silently. Here the accepted set is pinned instead.
    """
    hint = typing.get_type_hints(m.main)["transport"]
    assert set(typing.get_args(hint)) == {"stdio", "streamable-http"}


# --------------------------------------------------------------------------
# What is never logged
# --------------------------------------------------------------------------


def _eight_character_runs(value: str) -> set[str]:
    if len(value) < 8:
        return {value}
    return {value[i:i + 8] for i in range(len(value) - 7)}


def _assert_nothing_holds(blob: str, value: str, what: str) -> None:
    leaked = sorted(run for run in _eight_character_runs(value) if run in blob)
    assert not leaked, f"{what} leaked {leaked[:4]!r} into {blob[:200]!r}"


#: Distinctive argument values. Every value is at least 16 characters where
#: its schema allows a free string, and all are different, so a leak of one
#: cannot be mistaken for another.
_LEAK_TEXT = "alpha-text-argument-9f3c2"
_LEAK_WORK_PRODUCT = "bravo-work-product-77c1d"
_LEAK_JURISDICTION = "charlie-jurisdiction-4a5e"
_LEAK_KEYS = ["2024 wl 9182736450"]  # 18 characters, a legal Westlaw key


def _leak_arguments(tool, audit_event_id: str) -> dict:
    """Required arguments for a listed tool, with distinctive string values."""
    values = {
        "text": _LEAK_TEXT,
        "work_product": _LEAK_WORK_PRODUCT,
        "jurisdiction": _LEAK_JURISDICTION,
        "keys": _LEAK_KEYS,
        "audit_event_id": audit_event_id,
        "record_id": audit_event_id,
    }
    return {name: values[name] for name in tool.input_schema.get("required", [])}


def _argument_strings(arguments: dict):
    for name, value in arguments.items():
        if isinstance(value, str):
            yield name, value
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    yield name, item


def test_no_token_argument_or_result_reaches_the_logs_or_the_streams(
    tmp_path, monkeypatch, caplog, capsys, wired
):
    """Every tool the server lists, on the success and 401 and 403 paths.

    The success path calls each listed tool in process with arguments read from
    its schema. The token paths go through the HTTP app, as they do today. The
    call log, the full log output (tracebacks included, via `caplog.text`),
    stdout and stderr are searched for an 8-character run of every token and
    every argument value.
    """
    caplog.set_level(logging.DEBUG)
    tools = asyncio.run(m._mcp.list_tools())
    assert {t.name for t in tools} == {
        "verify_filing", "verify_citations", "verify_adverse_authority",
        "get_verification_audit", "verify", "get_record",
        "list_grounding_sources", "lookup_citations",
    }, "the test enumerates the server's tools; an added tool must reach them"
    searched: list[tuple[str, str]] = []
    for tool in tools:
        arguments = _leak_arguments(tool, wired.event.event_id)
        asyncio.run(m._mcp.call_tool(tool.name, arguments))
        searched.extend(_argument_strings(arguments))
    # The generated audit id is an argument (to two tools); both are searched.
    assert {name for name, _ in searched} >= {
        "text", "work_product", "jurisdiction", "keys", "audit_event_id",
        "record_id",
    }

    config = app_config(tmp_path)
    accepted = app_token()
    refused = app_token() + "tampered"
    unprivileged = _token_without_scope()
    # `call_lookup` sends this key; it is the HTTP path's argument value.
    http_argument = "347 us 483"
    searched.append(("keys", http_argument))

    with TestClient(m.http_app(config), base_url=BASE_URL) as client:
        call = call_lookup(client, accepted)
        assert call.status_code == 200
        # The 401 path: a refused token never reaches a tool.
        assert client.get("/mcp", headers=auth_headers(refused)).status_code == 401
        # The 403 path: a valid token without the required scope.
        assert initialize(client, unprivileged).status_code == 403

    captured = capsys.readouterr()
    blob = "\n".join([
        _log_path().read_text(encoding="utf-8"),
        caplog.text,
        captured.out,
        captured.err,
    ])
    assert caplog.records, "the test must see some log records to be meaningful"
    assert _records(), "the calls wrote their records"
    for token, label in (
        (accepted, "the accepted token"),
        (refused, "the refused token"),
        (unprivileged, "the scope-less token"),
    ):
        _assert_nothing_holds(blob, token, label)
        _assert_nothing_holds(blob, "Authorization", label + " header name")
    for name, value in searched:
        _assert_nothing_holds(blob, value, f"the {name} argument")
    # The result echoes the argument; the record still holds a count, not it.
    assert sse_json(call)["result"]["structuredContent"]["served"] == [http_argument]
    counts = [record["counts"] for record in _records() if record["tool"] == "lookup_citations"]
    assert {"keys": 1, "not_found": 1} in counts


def test_the_sse_debug_logger_is_turned_down():
    """The known path: sse_starlette logged every response chunk at DEBUG.

    The logger's OWN level is pinned, not just its effective level: with the
    fix removed, `level` is NOTSET and the effective level falls back to the
    root logger (above DEBUG), so an effective-level-only check passes either
    way. This one fails when the pinning is removed.
    """
    sse = logging.getLogger("sse_starlette.sse")
    assert sse.level == logging.INFO
    assert not sse.isEnabledFor(logging.DEBUG)


def test_the_sse_debug_logger_is_load_bearing(tmp_path, monkeypatch, caplog):
    """POSITIVE CONTROL: turn it back up and the echoed argument appears.

    Without this, the no-leak test above could pass because the SSE logger
    never emitted anything in this process at all.
    """
    caplog.set_level(logging.DEBUG, logger="sse_starlette.sse")
    service = _RecordingLookup()
    monkeypatch.setattr(m, "_lookup", service)
    config = app_config(tmp_path)
    with TestClient(m.http_app(config), base_url=BASE_URL) as client:
        assert call_lookup(client, app_token()).status_code == 200
    assert "347 us 483" in caplog.text


# --------------------------------------------------------------------------
# The description says what is kept, not kept, and not covered
# --------------------------------------------------------------------------


def test_the_lookup_description_states_the_call_record_and_its_limits():
    desc = {
        t.name: (t.description or "")
        for t in asyncio.run(m._mcp.list_tools())
    }["lookup_citations"]
    lowered = desc.lower()
    for phrase in (
        "call record", "scopes", "duration", "30 days",
        "never hold an argument value", "401", "403", "unrecorded",
        "names the tool and the exception's type", "input schema", "does not have",
    ):
        assert phrase in lowered, phrase
    assert "not covered" in lowered and "not kept" in lowered


def test_the_module_docstring_states_the_same_limits():
    doc = (m.__doc__ or "").lower()
    for phrase in (
        "call record", "scopes", "duration", "30 days",
        "401", "403", "unrecorded",
        "names the tool and the exception's type",
        "input schema", "does not have",
    ):
        assert phrase in doc, phrase


def test_the_lookup_description_changed_and_nothing_else_did():
    """Item 5's exception: only `lookup_citations`' description moves."""
    descriptions = {
        t.name: (t.description or "") for t in asyncio.run(m._mcp.list_tools())
    }
    assert "call record" in descriptions["lookup_citations"]
    for name, text in descriptions.items():
        if name != "lookup_citations":
            assert "call record" not in text, name
