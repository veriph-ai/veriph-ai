"""The attribution check over MCP, on sources the calling agent supplies.

The server never reads a source and never fetches one: `verify_filing` and
`verify` take an optional `sources` argument, the agent that read the source
hands in its text, and the gate runs the same attribution step the CLI reaches
from a file's frontmatter. A malformed call is refused before the gate runs,
with one `request.refused` audit event and no piece of the caller's input in
any output.

Test 1 pins the answers of a call with no sources to the answers the code gave
at START. They were captured from a fixed input on the `wired` stub before the
first code change of this job. The stub ignores the
request, so the test also reads the request it receives.
"""

from __future__ import annotations

import asyncio
import builtins
import dataclasses
import hashlib
import io
import json
import logging
import os
import socket
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from starlette.testclient import TestClient

import beacon.mcp_server as m
import conftest
from beacon.checks.base import CheckRegistry
from beacon.gate import SubmissionGate, default_registry
from beacon.provenance import AuditLog, EventType
from beacon.schema import (
    AttributionOutcome,
    Authority,
    CheckClass,
    GateStatus,
    VerificationVerdict,
)
from beacon.verifier.base import StubVerifier
from mcp.server.transport_security import DEFAULT_MAX_REQUEST_BODY_SIZE


@pytest.fixture(autouse=True)
def _attribution_check_on(monkeypatch):
    # Tier 1 is off by default in release 1 (tests/test_scope2.py). These tests
    # drive it through the gate, the CLI or MCP, so they switch it on.
    monkeypatch.setenv("BEACON_ATTRIBUTION_CHECK", "on")

DOC = '"You can show your work," Jane Smith said.'
SOURCE_CREDITS_JANE = '"You can show your work," Jane Smith said.'
SOURCE_CREDITS_KLAPPER = '"You can show your work," Klapper said.'
ARTICLE = "minutes.md (kind: article)"


# --------------------------------------------------------------------------
# The `wired` stub, and the answers captured from the code at START.
# --------------------------------------------------------------------------


class _StubGate:
    """The stub tests/test_mcp_frozen_contract.py uses: it ignores the request."""

    _ground_truth = SimpleNamespace(
        corpus_version=lambda: {"snapshot": "s", "source": "src"}
    )
    _registry = SimpleNamespace(
        resolve=lambda requested: [
            SimpleNamespace(check_class=CheckClass.CITATION_EXISTENCE)
        ]
    )

    def __init__(self) -> None:
        self.requests = []

    async def verify(self, request):
        self.requests.append(request)
        return VerificationVerdict(
            status=GateStatus.WARNING,
            findings=[],
            conflict_log=[],
            checks_not_run=[],
            audit_event_id="e1",
        )


@pytest.fixture
def wired(monkeypatch, tmp_path):
    gate = _StubGate()
    audit = AuditLog(tmp_path / "audit.jsonl")
    monkeypatch.setattr(m, "_gate", gate)
    monkeypatch.setattr(m, "_audit", audit)
    return SimpleNamespace(gate=gate, audit=audit)


#: The answer `verify("The text.")` and `verify_filing("The text.")` gave at
#: START on the `wired` stub, with `coverage_statement` removed (item 3.4
#: changes that field; the test asserts it equals the coverage module's own
#: statement instead). Captured before this job's first code change.
_START_ANSWER = {
    "audit_event_id": "e1",
    "checks_not_run": [],
    "conflict_log": [],
    "findings": [],
    "for_review": 0,
    "grounding": {
        "mode": "unknown",
        "statement": "store: not recorded for this gate",
        "store": "unknown",
    },
    "grounding_source": "courtlistener",
    "model": {
        "answered_by": [],
        "model": None,
        "sends_to": None,
        "statement": (
            "model: a verifier passed in by the caller, not chosen here; this "
            "tool cannot say where it sends"
        ),
        "verifier": None,
    },
    "not_run_notice": None,
    "provenance": {
        "available": False,
        "reason": "no audit record with event id 'e1'",
    },
    "quote_notes_not_placed": 0,
    "status": "warning",
    "status_reason": (
        "Nothing blocks this filing, but some results are not a pass. 0 blocking, "
        "0 warning, 0 UNREACHED, 0 NOT IN CORPUS, 0 compared and not confirmed."
    ),
    "summary": "nothing in the supplied text was verified",
}


def test_absent_and_null_sources_leave_the_answer_as_it_was(wired):
    """Omitted and None are the code at START: same answer, same request."""
    import beacon.coverage as coverage

    for tool in (m.verify, m.verify_filing):
        calls = (
            lambda: tool("The text."),
            lambda: tool("The text.", sources=None),
        )
        for call in calls:
            out = asyncio.run(call())
            assert out.pop("coverage_statement") == coverage.render_statement()
            assert json.dumps(out, sort_keys=True) == json.dumps(
                _START_ANSWER, sort_keys=True
            ), (tool.__name__, out)
    assert len(wired.gate.requests) == 4
    assert all(request.declared_sources is None for request in wired.gate.requests)


# --------------------------------------------------------------------------
# A real gate. Only the verifier and the ground truth are stand-ins.
# --------------------------------------------------------------------------


class _GroundTruth:
    """Records nothing and reads nothing; the gate needs only its name and version."""

    name = "stub-ground-truth"

    def corpus_version(self):
        return {"snapshot": "s", "source": "src"}


@pytest.fixture
def real_gate(monkeypatch, tmp_path):
    audit = AuditLog(tmp_path / "audit.jsonl")
    gate = SubmissionGate(
        registry=CheckRegistry(),
        ground_truth=_GroundTruth(),
        verifier=StubVerifier(),
        audit=audit,
    )
    monkeypatch.setattr(m, "_gate", gate)
    monkeypatch.setattr(m, "_audit", audit)
    return SimpleNamespace(gate=gate, audit=audit)


@pytest.fixture(autouse=True)
def _restore_module_state(monkeypatch):
    monkeypatch.setattr(m, "_AUTH", m._AUTH)
    monkeypatch.setattr(m, "_TRANSPORT", m._TRANSPORT)


def _findings(out: dict) -> list[dict]:
    return out["findings"]


def _summary_finding(out: dict) -> dict:
    matches = [
        finding
        for finding in _findings(out)
        if str(finding.get("summary", "")).startswith("attribution: ")
    ]
    assert len(matches) == 1, [
        finding.get("summary") for finding in _findings(out)
    ]
    return matches[0]


def _attribution_findings(out: dict) -> list[dict]:
    return [
        finding
        for finding in _findings(out)
        if finding.get("check") == str(CheckClass.ATTRIBUTION_INTEGRITY)
    ]


# --------------------------------------------------------------------------
# 2. A speaker mismatch
# --------------------------------------------------------------------------


def test_a_speaker_mismatch_is_a_warning_finding_on_both_tools(real_gate):
    for tool in (m.verify, m.verify_filing):
        out = asyncio.run(
            tool(
                DOC,
                sources=[{"ref": ARTICLE, "text": SOURCE_CREDITS_KLAPPER}],
            )
        )
        mismatches = [
            finding
            for finding in _attribution_findings(out)
            if finding.get("attribution", {}).get("outcome")
            == str(AttributionOutcome.SPEAKER_MISMATCH)
        ]
        assert len(mismatches) == 1, _findings(out)
        finding = mismatches[0]
        assert finding["determination"] == "flagged"
        assert finding["severity"] == "warning"
        assert finding["attribution"]["speaker"] == "Jane Smith"
        assert out["status"] != "blocked"


# --------------------------------------------------------------------------
# 3. A correct attribution
# --------------------------------------------------------------------------


def test_a_correct_attribution_reads_the_summary_counts_on_both_tools(real_gate):
    for tool in (m.verify, m.verify_filing):
        out = asyncio.run(
            tool(DOC, sources=[{"ref": ARTICLE, "text": SOURCE_CREDITS_JANE}])
        )
        assert _summary_finding(out)["summary"] == (
            "attribution: 1 declared source(s), 0 could not be read, "
            "1 quotation finding(s)"
        )


# --------------------------------------------------------------------------
# 4. Unread sources
# --------------------------------------------------------------------------


def test_an_unread_source_is_counted_and_flags_nothing(real_gate):
    out = asyncio.run(
        m.verify(DOC, sources=[{"ref": ARTICLE, "text": None}])
    )
    assert _summary_finding(out)["summary"] == (
        "attribution: 1 declared source(s), 1 could not be read, "
        "1 quotation finding(s)"
    )
    assert not any(
        finding["determination"] == "flagged" for finding in _attribution_findings(out)
    )


def test_an_empty_source_list_counts_the_documents_quotations(real_gate):
    out = asyncio.run(m.verify(DOC, sources=[]))
    assert _summary_finding(out)["summary"] == (
        "attribution: 0 declared source(s), 0 could not be read, "
        "1 quotation finding(s)"
    )


# --------------------------------------------------------------------------
# 5. No file is read
# --------------------------------------------------------------------------


def _record_file_reads(monkeypatch, target: Path) -> list[str]:
    """Every wrapper call whose path is `target`, recorded; the call still runs."""
    attempts: list[str] = []
    real_open = builtins.open
    real_os_open = os.open
    real_fileio = io.FileIO

    def is_target(path) -> bool:
        try:
            return Path(os.fspath(path)).resolve() == target.resolve()
        except (TypeError, ValueError):
            return False

    def open_wrapper(file, *args, **kwargs):
        if is_target(file):
            attempts.append(f"open({file!r})")
        return real_open(file, *args, **kwargs)

    def os_open_wrapper(path, *args, **kwargs):
        if is_target(path):
            attempts.append(f"os.open({path!r})")
        return real_os_open(path, *args, **kwargs)

    class FileIOWrapper(real_fileio):
        def __init__(self, file, *args, **kwargs):
            if is_target(file):
                attempts.append(f"io.FileIO({file!r})")
            super().__init__(file, *args, **kwargs)

    real_path_open = Path.open
    real_read_text = Path.read_text
    real_read_bytes = Path.read_bytes

    def path_open(self, *args, **kwargs):
        if is_target(self):
            attempts.append(f"Path.open({self})")
        return real_path_open(self, *args, **kwargs)

    def read_text(self, *args, **kwargs):
        if is_target(self):
            attempts.append(f"Path.read_text({self})")
        return real_read_text(self, *args, **kwargs)

    def read_bytes(self, *args, **kwargs):
        if is_target(self):
            attempts.append(f"Path.read_bytes({self})")
        return real_read_bytes(self, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", open_wrapper)
    monkeypatch.setattr(os, "open", os_open_wrapper)
    monkeypatch.setattr(io, "FileIO", FileIOWrapper)
    monkeypatch.setattr(Path, "open", path_open)
    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    return attempts


def test_no_file_is_read(real_gate, monkeypatch, tmp_path):
    home = tmp_path / "home"
    target = home / "sub" / "minutes.md"
    target.parent.mkdir(parents=True)
    target.write_text(
        '"You can show your work," Klapper said.', encoding="utf-8"
    )
    monkeypatch.setenv("HOME", str(home))
    attempts = _record_file_reads(monkeypatch, target)
    out = asyncio.run(
        m.verify(
            DOC,
            sources=[
                {"ref": str(target), "text": None},
                {"ref": f"file://{target}", "text": None},
                {"ref": "~/sub/minutes.md", "text": None},
            ],
        )
    )
    assert attempts == [], f"the call read {target}: {attempts}"
    assert _summary_finding(out)["summary"] == (
        "attribution: 3 declared source(s), 3 could not be read, "
        "1 quotation finding(s)"
    )
    for finding in _findings(out):
        assert "Klapper" not in json.dumps(finding)


# --------------------------------------------------------------------------
# 6. Nothing is fetched
# --------------------------------------------------------------------------


def test_nothing_is_fetched(real_gate, monkeypatch):
    attempts: list[object] = []

    class RecordingClient:
        def __init__(self, *args, **kwargs):
            attempts.append("httpx.Client")
            raise RuntimeError("a fetch was attempted")

    class RecordingAsyncClient:
        def __init__(self, *args, **kwargs):
            attempts.append("httpx.AsyncClient")
            raise RuntimeError("a fetch was attempted")

    real_connect = socket.socket.connect

    def connect(self, address):
        attempts.append(("socket.connect", address))
        raise RuntimeError("a fetch was attempted")

    real_create_connection = socket.create_connection

    def create_connection(address, *args, **kwargs):
        attempts.append(("socket.create_connection", address))
        raise RuntimeError("a fetch was attempted")

    monkeypatch.setattr(httpx, "Client", RecordingClient)
    monkeypatch.setattr(httpx, "AsyncClient", RecordingAsyncClient)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "create_connection", create_connection)
    # asyncio's event loop makes a socketpair; on Windows that is a loopback connect.
    conftest.allow_socketpair(monkeypatch)

    out = asyncio.run(
        m.verify(
            DOC,
            sources=[{"ref": "https://example.test/minutes.md", "text": None}],
        )
    )
    assert attempts == [], f"the call fetched: {attempts}"
    assert _summary_finding(out)["summary"] == (
        "attribution: 1 declared source(s), 1 could not be read, "
        "1 quotation finding(s)"
    )


# --------------------------------------------------------------------------
# 7. Each refusal
# --------------------------------------------------------------------------


class _RaisingGate:
    async def verify(self, request):  # pragma: no cover - the assertion is the test
        raise AssertionError("the gate was called for a refused call")


def _log_path() -> Path:
    return Path(os.environ["BEACON_CALL_LOG"]) / "calls.jsonl"


def _call_records() -> list[dict]:
    path = _log_path()
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _audit_events(audit: AuditLog) -> list:
    return list(audit)


def _refusal_cases() -> dict[str, tuple[object, str, str]]:
    """code -> (sources value, reason, the constant whose digits it carries)."""
    return {
        "sources_not_a_list": (
            "not a list",
            "sources must be a list of {ref, text} objects",
            "",
        ),
        "too_many_sources": (
            [{"ref": f"r{i}", "text": None} for i in range(m.MAX_DECLARED_SOURCES + 1)],
            f"more than {m.MAX_DECLARED_SOURCES} declared sources",
            str(m.MAX_DECLARED_SOURCES),
        ),
        "malformed_source": (
            [{"ref": "r", "text": None, "extra": 1}],
            "a declared source is malformed",
            "",
        ),
        "ref_too_long": (
            [{"ref": "r" * (m.MAX_SOURCE_REF_CHARS + 1), "text": None}],
            "a declared source's ref is longer than "
            f"{m.MAX_SOURCE_REF_CHARS} characters",
            str(m.MAX_SOURCE_REF_CHARS),
        ),
        "empty_ref": (
            [{"ref": "   ", "text": None}],
            "a declared source has an empty ref",
            "",
        ),
        "text_too_long": (
            [{"ref": "r", "text": "x" * (m.MAX_SOURCE_TEXT_CHARS + 1)}],
            "a declared source's text is longer than "
            f"{m.MAX_SOURCE_TEXT_CHARS} characters",
            str(m.MAX_SOURCE_TEXT_CHARS),
        ),
        "not_utf8": (
            [{"ref": "r", "text": "\ud800"}],
            "a declared source is not valid UTF-8 text",
            "",
        ),
        "sources_too_long": (
            [
                {"ref": f"r{i}", "text": "x" * m.MAX_SOURCE_TEXT_CHARS}
                for i in range(m.MAX_SOURCES_TOTAL_CHARS // m.MAX_SOURCE_TEXT_CHARS)
            ]
            + [{"ref": "last", "text": "x"}],
            "the declared sources' text is longer than "
            f"{m.MAX_SOURCES_TOTAL_CHARS} characters in all",
            str(m.MAX_SOURCES_TOTAL_CHARS),
        ),
    }


@pytest.mark.parametrize("code", sorted(_refusal_cases()))
def test_each_refusal_is_exact_and_on_the_record(code, real_gate, monkeypatch):
    sources, reason, digits = _refusal_cases()[code]
    if digits:
        assert digits in reason
    monkeypatch.setattr(m, "_gate", _RaisingGate())
    before_audit = len(_audit_events(real_gate.audit))
    before_records = len(_call_records())

    result = asyncio.run(
        m._mcp.call_tool("verify", {"work_product": DOC, "sources": sources})
    )

    assert result.structured_content == {"refused": True, "reason": reason}
    events = _audit_events(real_gate.audit)
    assert len(events) == before_audit + 1, "exactly one event for a refused call"
    event = events[-1]
    assert event.event_type is EventType.REQUEST_REFUSED
    assert event.payload == {"tool": "verify", "refusal": code}
    new_records = _call_records()[before_records:]
    assert len(new_records) == 1
    assert new_records[0]["outcome"] == "refused"
    assert new_records[0]["counts"] == {}


@pytest.mark.parametrize(
    ("code", "at_limit", "over_limit"),
    [
        (
            "too_many_sources",
            [{"ref": f"r{i}", "text": None} for i in range(m.MAX_DECLARED_SOURCES)],
            [
                {"ref": f"r{i}", "text": None}
                for i in range(m.MAX_DECLARED_SOURCES + 1)
            ],
        ),
        (
            "ref_too_long",
            [{"ref": "r" * m.MAX_SOURCE_REF_CHARS, "text": None}],
            [{"ref": "r" * (m.MAX_SOURCE_REF_CHARS + 1), "text": None}],
        ),
        (
            "text_too_long",
            [{"ref": "r", "text": "x" * m.MAX_SOURCE_TEXT_CHARS}],
            [{"ref": "r", "text": "x" * (m.MAX_SOURCE_TEXT_CHARS + 1)}],
        ),
        (
            "sources_too_long",
            [
                {"ref": f"r{i}", "text": "x" * m.MAX_SOURCE_TEXT_CHARS}
                for i in range(m.MAX_SOURCES_TOTAL_CHARS // m.MAX_SOURCE_TEXT_CHARS)
            ],
            [
                {"ref": f"r{i}", "text": "x" * m.MAX_SOURCE_TEXT_CHARS}
                for i in range(m.MAX_SOURCES_TOTAL_CHARS // m.MAX_SOURCE_TEXT_CHARS)
            ]
            + [{"ref": "last", "text": "x"}],
        ),
    ],
)
def test_each_limit_is_accepted_at_the_limit_and_refused_one_over(
    code, at_limit, over_limit, real_gate
):
    accepted = asyncio.run(m.verify(DOC, sources=at_limit))
    assert "refused" not in accepted, (code, accepted)
    refused = asyncio.run(m.verify(DOC, sources=over_limit))
    assert refused.get("refused") is True, (code, refused)
    assert refused["reason"] == _refusal_cases()[code][1]


def test_the_refusal_order_is_the_tables(real_gate, monkeypatch):
    monkeypatch.setattr(m, "_gate", _RaisingGate())
    # 4a before 4b: malformed, though the ref is also too long.
    malformed_and_long = [{"ref": "r" * (m.MAX_SOURCE_REF_CHARS + 1), "extra": 1}]
    assert asyncio.run(m.verify(DOC, sources=malformed_and_long))["reason"] == (
        "a declared source is malformed"
    )
    # The count before any entry: a 51-entry list whose first entry is malformed.
    too_many_first_malformed = [{"nope": 1}] + [
        {"ref": f"r{i}", "text": None} for i in range(m.MAX_DECLARED_SOURCES)
    ]
    assert asyncio.run(
        m.verify(DOC, sources=too_many_first_malformed)
    )["reason"] == f"more than {m.MAX_DECLARED_SOURCES} declared sources"
    monkeypatch.setattr(m, "_gate", real_gate.gate)
    # 4a before 4e: an entry whose ref is not a string.
    assert asyncio.run(m.verify(DOC, sources=[{"ref": 1, "text": "\ud800"}]))[
        "reason"
    ] == "a declared source is malformed"
    # not_utf8 for a ref holding a lone surrogate.
    assert asyncio.run(m.verify(DOC, sources=[{"ref": "\ud800", "text": None}]))[
        "reason"
    ] == "a declared source is not valid UTF-8 text"


# --------------------------------------------------------------------------
# 8. No input in any output, through the full server path
# --------------------------------------------------------------------------

MCP_HEADERS = {"Accept": "application/json, text/event-stream"}
BASE_URL = "http://127.0.0.1:8000"


def _sse_json(response):
    for line in response.text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[len("data:"):].strip())
    raise AssertionError(f"no SSE data in {response.text!r}")


def _rpc_json(response):
    """A JSON-RPC body, as SSE (a successful call) or plain JSON (an error)."""
    try:
        return response.json()
    except ValueError:
        return _sse_json(response)


def _initialize(client: TestClient):
    return client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        },
        headers=MCP_HEADERS,
    )


def _tool_call(client: TestClient, session_id: str, arguments: dict, request_id: int):
    headers = {**MCP_HEADERS, "mcp-session-id": session_id}
    return client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": "verify", "arguments": arguments},
        },
        headers=headers,
    )


def _raw_tool_call(
    client: TestClient, session_id: str, arguments: dict, request_id: int
):
    headers = {**MCP_HEADERS, "mcp-session-id": session_id}
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": "verify", "arguments": arguments},
        }
    ).encode("utf-8")
    return client.post(
        "/mcp",
        content=body,
        headers={**headers, "content-type": "application/json"},
    )


def _tool_call_cases(marker: str) -> dict[str, dict]:
    return {
        "entry_is_a_string": {"sources": [marker]},
        "text_is_an_int": {"sources": [{"ref": f"minutes {marker}", "text": 3}]},
        "text_is_an_object": {
            "sources": [{"ref": "minutes.md", "text": {"note": marker}}]
        },
        "extra_key": {
            "sources": [{"ref": "minutes.md", "text": None, "extra": marker}]
        },
        "text_is_a_list": {
            "sources": [{"ref": "minutes.md", "text": [marker]}]
        },
        "ref_too_long": {
            "sources": [{"ref": marker + "r" * m.MAX_SOURCE_REF_CHARS, "text": None}]
        },
        "not_a_list": {"sources": {"note": marker}},
    }


def test_no_input_reaches_an_output_through_the_http_path(
    real_gate, monkeypatch, caplog
):
    marker = "MARKER-http-9f3c2"
    second_marker = "MARKER-accepted-4a7e1"
    bodies: list[str] = []
    caplog.set_level(logging.DEBUG)

    with TestClient(m.http_app(None), base_url=BASE_URL) as client:
        init = _initialize(client)
        assert init.status_code == 200, init.text
        session_id = init.headers["mcp-session-id"]
        client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers={**MCP_HEADERS, "mcp-session-id": session_id},
        )

        for index, (case, arguments) in enumerate(
            sorted(_tool_call_cases(marker).items())
        ):
            before_audit = len(_audit_events(real_gate.audit))
            before_records = len(_call_records())
            response = _tool_call(
                client, session_id, {"work_product": DOC, **arguments}, index + 2
            )
            assert response.status_code == 200, (case, response.text)
            bodies.append(response.text)
            payload = _sse_json(response)["result"]["structuredContent"]
            assert payload["refused"] is True, (case, payload)
            assert len(_audit_events(real_gate.audit)) == before_audit + 1, case
            event = _audit_events(real_gate.audit)[-1]
            assert event.event_type is EventType.REQUEST_REFUSED, case
            new_records = _call_records()[before_records:]
            assert len(new_records) == 1 and new_records[0]["outcome"] == "refused", case

        # One accepted call through the same path: its ref IS in the audit file.
        accepted = _tool_call(
            client,
            session_id,
            {
                "work_product": DOC,
                "sources": [
                    {
                        "ref": f"minutes-{second_marker}.md (kind: article)",
                        "text": SOURCE_CREDITS_JANE,
                    }
                ],
            },
            20,
        )
        assert accepted.status_code == 200, accepted.text
        bodies.append(accepted.text)
        audit_after_accept = real_gate.audit.path.read_bytes()
        assert second_marker.encode("utf-8") in audit_after_accept

        # Over the transport's body limit: refused before any tool runs.
        before_audit = len(_audit_events(real_gate.audit))
        before_records = len(_call_records())
        too_big = _tool_call(
            client,
            session_id,
            {
                "work_product": DOC,
                "sources": [
                    {
                        "ref": "minutes.md",
                        "text": marker + "x" * DEFAULT_MAX_REQUEST_BODY_SIZE,
                    }
                ],
            },
            30,
        )
        assert too_big.status_code == 413, too_big.text
        bodies.append(too_big.text)
        assert len(_audit_events(real_gate.audit)) == before_audit
        assert len(_call_records()) == before_records

        # A lone surrogate escape: refused by the JSON parser before any tool.
        before_audit = len(_audit_events(real_gate.audit))
        before_records = len(_call_records())
        surrogate = _raw_tool_call(
            client,
            session_id,
            {
                "work_product": DOC,
                "sources": [
                    {"ref": f"minutes {marker}", "text": "\ud800"}
                ],
            },
            40,
        )
        assert surrogate.status_code == 400, surrogate.text
        bodies.append(surrogate.text)
        assert _rpc_json(surrogate)["error"]["code"] == -32700
        assert len(_audit_events(real_gate.audit)) == before_audit
        assert len(_call_records()) == before_records

    audit_bytes = real_gate.audit.path.read_bytes()
    record_bytes = _log_path().read_bytes()
    blob = "\n".join(
        [
            caplog.text,
            audit_bytes.decode("utf-8", "replace"),
            record_bytes.decode("utf-8", "replace"),
        ]
    )
    assert caplog.records, "the test must capture some log records"
    assert bodies and len(bodies) == 10, len(bodies)
    assert marker not in blob, marker
    for body in bodies:
        assert marker not in body, body


# --------------------------------------------------------------------------
# 9. Text is not recorded
# --------------------------------------------------------------------------


def test_declared_text_is_not_recorded(real_gate):
    first = "source-marker-one-3b7d9 " + "filler " * 5
    second = "source-marker-two-c1e4a " + "filler " * 5
    result = asyncio.run(
        m._mcp.call_tool(
            "verify",
            {
                "work_product": DOC,
                "sources": [
                    {"ref": ARTICLE, "text": first},
                    {"ref": "minutes.md (kind: article)", "text": second},
                ],
            },
        )
    )
    out = result.structured_content
    assert out["status"] != "blocked"

    audit_bytes = real_gate.audit.path.read_bytes()
    record_bytes = _log_path().read_bytes()
    # Positive controls: both files exist and reached this call.
    assert ARTICLE.encode("utf-8") in audit_bytes
    assert b'"tool":"verify"' in record_bytes or b'"tool": "verify"' in record_bytes
    assert first.encode("utf-8") not in audit_bytes
    assert second.encode("utf-8") not in audit_bytes
    assert b"source-marker-one-3b7d9" not in audit_bytes
    assert b"source-marker-two-c1e4a" not in audit_bytes
    assert b"source-marker-one-3b7d9" not in record_bytes
    assert b"source-marker-two-c1e4a" not in record_bytes
    for text in (first, second):
        assert hashlib.sha256(text.encode("utf-8")).hexdigest().encode() in audit_bytes


# --------------------------------------------------------------------------
# 10. No model and no API receive declared text
# --------------------------------------------------------------------------


def _collect_values(value, out: list) -> None:
    """Every str/bytes inside `value`, walking the shapes a stand-in may see."""
    if isinstance(value, (str, bytes)):
        out.append(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            _collect_values(key, out)
            _collect_values(item, out)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            _collect_values(item, out)
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        for field in dataclasses.fields(value):
            _collect_values(getattr(value, field.name), out)
    else:
        dump = getattr(value, "model_dump", None)
        if callable(dump):
            _collect_values(dump(), out)


class _RecordingVerifier(StubVerifier):
    def __init__(self) -> None:
        super().__init__(responses={})
        self.recorded: list[list] = []

    async def adjudicate(self, *, question, source_material, claim, max_tokens=1024):
        values: list = []
        _collect_values(
            {"question": question, "source_material": source_material,
             "claim": claim, "max_tokens": max_tokens},
            values,
        )
        self.recorded.append(values)
        raise RuntimeError("a model was called")


class _RecordingGroundTruth:
    name = "recording-ground-truth"
    supports_search = True

    def __init__(self) -> None:
        self.recorded: list[list] = []

    def corpus_version(self):
        return {"snapshot": "s", "source": "src"}

    def search_provenance(self):
        return None

    async def resolve(self, citation, **kwargs):
        values: list = []
        _collect_values({"citation": citation, "kwargs": kwargs}, values)
        self.recorded.append(values)
        raise RuntimeError("the source was read")

    async def search(self, query, **kwargs):
        values: list = []
        _collect_values({"query": query, "kwargs": kwargs}, values)
        self.recorded.append(values)
        raise RuntimeError("the source was read")


def test_no_model_and_no_api_receive_declared_text(monkeypatch, tmp_path):
    marker = "declared-text-marker-8e2b6"
    network_attempts: list = []
    verifier = _RecordingVerifier()
    ground_truth = _RecordingGroundTruth()
    audit = AuditLog(tmp_path / "audit.jsonl")
    gate = SubmissionGate(
        registry=default_registry(),
        ground_truth=ground_truth,
        verifier=verifier,
        audit=audit,
    )
    monkeypatch.setattr(m, "_gate", gate)
    monkeypatch.setattr(m, "_audit", audit)

    real_send = httpx.Client.send
    real_async_send = httpx.AsyncClient.send

    def send(self, request, **kwargs):
        network_attempts.append(
            (request.method, str(request.url), dict(request.headers),
             request.content)
        )
        raise RuntimeError("an API was called")

    async def async_send(self, request, **kwargs):
        network_attempts.append(
            (request.method, str(request.url), dict(request.headers),
             request.content)
        )
        raise RuntimeError("an API was called")

    real_connect = socket.socket.connect
    real_sendall = socket.socket.sendall

    def connect(self, address):
        network_attempts.append(("connect", address))
        raise RuntimeError("the network was called")

    def sendall(self, data, *args, **kwargs):
        network_attempts.append(("sendall", data))
        raise RuntimeError("the network was called")

    monkeypatch.setattr(httpx.Client, "send", send)
    monkeypatch.setattr(httpx.AsyncClient, "send", async_send)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "sendall", sendall)
    # asyncio's event loop makes a socketpair; on Windows that is a loopback connect.
    conftest.allow_socketpair(monkeypatch)

    work_product = (
        '"You can show your work," Jane Smith said. '
        "See Jones v. Buchanan, 325 F.3d 520."
    )
    out = asyncio.run(
        m.verify(
            work_product,
            jurisdiction="ca4",
            sources=[
                {
                    "ref": ARTICLE,
                    "text": f"{marker} " + "filler " * 5,
                }
            ],
        )
    )
    assert verifier.recorded or ground_truth.recorded, "no stand-in was reached"
    collected = [
        value
        for call in verifier.recorded + ground_truth.recorded
        for value in call
    ]
    collected += [
        item
        for attempt in network_attempts
        for item in (
            attempt if isinstance(attempt, tuple) else (attempt,)
        )
        for item in _flatten(item)
    ]
    assert not any(marker in value for value in collected if isinstance(value, str))
    assert not any(marker.encode() in value for value in collected if isinstance(value, bytes))
    assert _summary_finding(out)["summary"].startswith("attribution: 1 declared")

    # Positive control: the same walk finds the marker inside a nested model.
    nested = {"outer": [("inner", Authority(
        citation="1 U.S. 1", case_name=marker, retrieved_from="x"
    ))]}
    found: list = []
    _collect_values(nested, found)
    assert any(marker in value for value in found if isinstance(value, str))


def _flatten(value):
    if isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _flatten(item)
        return
    yield value


# --------------------------------------------------------------------------
# 11. The record
# --------------------------------------------------------------------------


def test_the_record_holds_the_refs_and_digests_but_no_text(real_gate):
    text = "record-text-marker-5d1c8 " + "filler " * 5
    out = asyncio.run(
        m.verify(DOC, sources=[{"ref": ARTICLE, "text": text}])
    )
    record = asyncio.run(m.get_record(out["audit_event_id"]))
    assert record["found"] is True
    request_events = [
        event for event in record["events"]
        if "declared_sources" in event["payload"]
    ]
    assert len(request_events) == 1
    assert request_events[0]["payload"]["declared_sources"] == [
        {
            "ref": ARTICLE,
            "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }
    ]
    assert text not in json.dumps(record)


# --------------------------------------------------------------------------
# 12. A ref without a kind
# --------------------------------------------------------------------------


def test_a_ref_without_a_kind_is_accepted_and_unverified(real_gate):
    out = asyncio.run(
        m.verify(
            DOC,
            sources=[{"ref": "minutes.md", "text": SOURCE_CREDITS_KLAPPER}],
        )
    )
    assert "refused" not in out
    determinations = [
        finding["determination"] for finding in _attribution_findings(out)
    ]
    assert "unverified" in determinations
    assert "flagged" not in determinations
    assert "verified" not in determinations
    assert _summary_finding(out)["summary"] == (
        "attribution: 1 declared source(s), 0 could not be read, "
        "1 quotation finding(s)"
    )


# --------------------------------------------------------------------------
# 13. The description states the transport limit and the kind form
# --------------------------------------------------------------------------


def _sentences(text: str) -> list[str]:
    import re

    return [s.strip() for s in re.split(r"(?<=\.)\s+", text) if s.strip()]


def test_the_sources_description_states_the_transport_limit_and_kind_form():
    assert m.HTTP_REQUEST_BODY_LIMIT == DEFAULT_MAX_REQUEST_BODY_SIZE
    tools = {tool.name: tool for tool in asyncio.run(m._mcp.list_tools())}
    for name in ("verify", "verify_filing"):
        description = tools[name].input_schema["properties"]["sources"][
            "description"
        ]
        transport = [
            sentence for sentence in _sentences(description)
            if "refused by the transport before any tool runs" in sentence
        ]
        assert len(transport) == 1, description
        assert f"{m.HTTP_REQUEST_BODY_LIMIT} bytes" in transport[0]
        assert "nothing is recorded" in transport[0]
        assert "apply to what reaches the tool" in transport[0]
        kind = [
            sentence for sentence in _sentences(description)
            if "minutes.md (kind: article)" in sentence
        ]
        assert len(kind) == 1, description
        assert "names its kind" in kind[0]
        assert "without a kind is accepted" in kind[0]
        assert "reported unverified" in kind[0]
