"""A filter that fails closed, a prune told apart from a write, and the prune
race.

The first group feeds the SDK's logger directly with every shape an SDK record
can take, and calls the SDK's own handler through the served app
(`starlette.testclient`, no socket). Each test states a positive control: a
record from `mcp.server.mcpserver.server` that must be present with the text
the filter is expected to leave, so a run that logged nothing cannot pass.

The second group uses a real `CallLog`/`LookupLog` and pytest's captured
stderr. The third group pauses a `prune()` in its read and runs a `write`
while it is paused. Every thread is a daemon, so a deadlock fails the test
instead of hanging the run.

No test here opens a socket, and every file it writes is under `tmp_path` or
is pointed at `tmp_path` through `BEACON_CALL_LOG`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

import pytest
from starlette.testclient import TestClient

import beacon.call_log as call_log_module
import beacon.mcp_server as m
from beacon.call_log import COUNT_LOG_DAYS, CallLog
from beacon.lookup_service import LookupLog
from mcp.server.mcpserver.exceptions import ToolError
from test_mcp_auth_app import BASE_URL, MCP_HEADERS, initialize, sse_json

#: A distinctive argument value, at least 16 characters, that every leak test
#: searches for by 8-character runs.
# Opening a folder for writing raises IsADirectoryError on macOS and Linux and
# PermissionError on Windows. The product names the class it got, so the
# expectation follows the platform.
DIR_OPEN_ERROR = PermissionError if os.name == "nt" else IsADirectoryError

VALUE = "fix-round3-value-4d8a2c6e"

SDK_LOGGER = "mcp.server.mcpserver.server"
SUPPRESSED = "unrecognised record from mcp.server.mcpserver.server suppressed"


@pytest.fixture(autouse=True)
def _restore_module_state(monkeypatch, tmp_path):
    """A built app writes module globals; the call log caches its path."""
    for name in ("_AUTH", "_TRANSPORT", "_lookup"):
        monkeypatch.setattr(m, name, getattr(m, name))
    monkeypatch.setattr(m, "_call_log", None)
    monkeypatch.setattr(m, "_call_log_path", None)
    # The default call log is beside the working directory; tests write here.
    monkeypatch.setenv("BEACON_CALL_LOG", str(tmp_path / "call-log"))


def _eight_character_runs(value: str) -> set[str]:
    return {value[i:i + 8] for i in range(len(value) - 7)}


def _sdk_messages(caplog) -> list[str]:
    return [
        record.getMessage() for record in caplog.records
        if record.name == SDK_LOGGER
    ]


def _assert_nothing_holds(caplog, capfd) -> None:
    captured = capfd.readouterr()
    pieces = [caplog.text, captured.out, captured.err]
    for record in caplog.records:
        if record.exc_text:
            pieces.append(record.exc_text)
    blob = "\n".join(pieces)
    for run in _eight_character_runs(VALUE):
        assert run not in blob, f"{run!r} leaked into the log or a stream"


def _emit_control(logger: logging.Logger) -> None:
    """A known-good record from the SDK's logger; it must survive the filter."""
    logger.info("Tool %r failed: %r", "verify", "control")


def _assert_control_survived(caplog) -> None:
    messages = _sdk_messages(caplog)
    assert "Tool 'verify' failed: ToolError" in messages, messages


def _assert_suppressed(caplog) -> None:
    messages = _sdk_messages(caplog)
    assert SUPPRESSED in messages, messages


# --------------------------------------------------------------------------
# Directly through the SDK's logger: every unrecognised shape is
# replaced with the fixed sentence
# --------------------------------------------------------------------------


def test_an_unknown_template_is_suppressed(caplog, capfd):
    caplog.set_level(logging.DEBUG)
    sdk = logging.getLogger(SDK_LOGGER)
    sdk.info("a template the filter has never seen: %r", VALUE)
    _emit_control(sdk)
    _assert_suppressed(caplog)
    _assert_control_survived(caplog)
    _assert_nothing_holds(caplog, capfd)


def test_an_exception_object_as_msg_is_suppressed(caplog, capfd):
    caplog.set_level(logging.DEBUG)
    sdk = logging.getLogger(SDK_LOGGER)
    sdk.info(ValueError(f"the tool rejected {VALUE}"))
    _emit_control(sdk)
    _assert_suppressed(caplog)
    _assert_control_survived(caplog)
    _assert_nothing_holds(caplog, capfd)


def test_an_already_formatted_string_is_suppressed(caplog, capfd):
    caplog.set_level(logging.DEBUG)
    sdk = logging.getLogger(SDK_LOGGER)
    sdk.warning(f"the tool rejected {VALUE} and said so")
    _emit_control(sdk)
    _assert_suppressed(caplog)
    _assert_control_survived(caplog)
    _assert_nothing_holds(caplog, capfd)


def test_mapping_arguments_are_suppressed(caplog, capfd):
    caplog.set_level(logging.DEBUG)
    sdk = logging.getLogger(SDK_LOGGER)
    sdk.info("%(v)s", {"v": VALUE})
    _emit_control(sdk)
    _assert_suppressed(caplog)
    _assert_control_survived(caplog)
    _assert_nothing_holds(caplog, capfd)


def test_a_failed_template_with_three_arguments_is_suppressed(caplog, capfd):
    caplog.set_level(logging.DEBUG)
    sdk = logging.getLogger(SDK_LOGGER)
    sdk.info("Tool %r failed: %r", "verify", VALUE, "extra")
    _emit_control(sdk)
    _assert_suppressed(caplog)
    _assert_control_survived(caplog)
    _assert_nothing_holds(caplog, capfd)


def test_rejected_arguments_holding_a_value_are_suppressed(caplog, capfd):
    caplog.set_level(logging.DEBUG)
    sdk = logging.getLogger(SDK_LOGGER)
    sdk.info("Tool %r rejected arguments: %r", "lookup_citations", [VALUE])
    _emit_control(sdk)
    _assert_suppressed(caplog)
    _assert_control_survived(caplog)
    _assert_nothing_holds(caplog, capfd)


# --------------------------------------------------------------------------
# Through the served app: the SDK's own handler emits the record
# --------------------------------------------------------------------------


def _call_through_the_served_app(tool_name: str, arguments: dict[str, Any]):
    """Initialize a session on the no-auth app and call one tool through it."""
    with TestClient(m.http_app(None), base_url=BASE_URL) as client:
        init = initialize(client)
        assert init.status_code == 200, init.text
        headers = {**MCP_HEADERS, "mcp-session-id": init.headers["mcp-session-id"]}
        client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers=headers,
        )
        response = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments},
            },
            headers=headers,
        )
    assert response.status_code == 200, response.text
    return sse_json(response)["result"]


def test_an_unknown_tool_name_never_reaches_the_log(caplog, capfd):
    caplog.set_level(logging.DEBUG)
    unknown = "fix_round3_" + VALUE
    result = _call_through_the_served_app(unknown, {"value": VALUE})
    assert result.get("isError") is True
    messages = _sdk_messages(caplog)
    expected = "Tool '<unregistered>' failed: ToolError"
    assert expected in messages, messages
    _assert_nothing_holds(caplog, capfd)


def test_a_rejected_argument_value_never_reaches_the_log(caplog, capfd):
    caplog.set_level(logging.DEBUG)
    result = _call_through_the_served_app("lookup_citations", {"keys": VALUE})
    assert result.get("isError") is True
    messages = _sdk_messages(caplog)
    expected = "Tool 'lookup_citations' rejected arguments: ['keys']"
    assert expected in messages, messages
    _assert_nothing_holds(caplog, capfd)


def test_the_exception_type_comes_from_the_record_not_a_context_variable(
    caplog, capfd
):
    """Two calls to one tool: the second must not inherit the first's type."""
    caplog.set_level(logging.DEBUG)
    seen = {"calls": 0}

    async def flaky(value: Annotated[str, "the caller's value"]) -> dict[str, Any]:
        seen["calls"] += 1
        if seen["calls"] == 1:
            raise ValueError(f"the first call rejected {value}")
        raise ToolError(f"the second call rejected {value}")

    name = "fix_round3_flaky"
    m._mcp.add_tool(flaky, name=name, description="registered for one test only")
    try:
        first = _call_through_the_served_app(name, {"value": VALUE})
        second = _call_through_the_served_app(name, {"value": VALUE})
    finally:
        m._mcp.remove_tool(name)
    assert first.get("isError") is True
    assert second.get("isError") is True
    # The filter must not change the caller's answer: the deliberate
    # `ToolError` keeps its own text in the response.
    assert VALUE in second["content"][0]["text"]
    messages = _sdk_messages(caplog)
    unexpected = f"Tool {name!r} raised an unexpected exception: ValueError"
    failed = f"Tool {name!r} failed: ToolError"
    assert unexpected in messages, messages
    assert failed in messages, messages
    _assert_nothing_holds(caplog, capfd)


# --------------------------------------------------------------------------
# A prune that fails after the append succeeded is reported as a
# prune, once, naming only the exception's type
# --------------------------------------------------------------------------

#: The exact lines `write` may put on stderr for a failed prune.
CALL_PRUNE_LINE = "call log prune failed after the record was written: "
LOOKUP_PRUNE_LINE = "lookup log prune failed after the rows were written: "


def _expired_call_row() -> str:
    at = (datetime.now(UTC) - timedelta(days=COUNT_LOG_DAYS + 1)).isoformat()
    return json.dumps({
        "at": at, "key_id": "expired", "tool": "expired",
        "scopes": [], "outcome": "ok", "duration_ms": 0, "counts": {},
    }) + "\n"


def _expired_lookup_row(days_old: int) -> str:
    at = (datetime.now(UTC) - timedelta(days=days_old)).isoformat()
    return json.dumps({
        "at": at, "key_id": "expired", "keys": 1, "distinct": 1,
        "not_found": 0, "snapshot_id": None,
    }) + "\n"


def _break_the_prune(directory: Path, tmp_name: str) -> None:
    """Make the prune's temporary file name a directory, so its rewrite fails.

    A directory cannot be opened for writing, so the prune raises while the
    append has already succeeded. The name is the one `_rewrite` uses.
    """
    (directory / tmp_name).mkdir()


async def _echo(value: Annotated[str, "the caller's value"]) -> dict[str, Any]:
    return {"echoed": value}


def test_a_failed_call_log_prune_is_not_reported_as_a_failed_record(
    tmp_path, monkeypatch, capsys
):
    directory = tmp_path / "calls"
    log = CallLog(directory)
    log.path.write_text(_expired_call_row(), encoding="utf-8")
    _break_the_prune(directory, "calls.jsonl.tmp")
    # `_write_call_record` reads this at each write; point it at the log whose
    # prune is broken, not the fixture's default directory.
    monkeypatch.setenv("BEACON_CALL_LOG", str(directory))
    monkeypatch.setattr(m, "_call_log", None)
    monkeypatch.setattr(m, "_call_log_path", None)
    name = "fix_round3_echo"
    m._mcp.add_tool(_echo, name=name, description="registered for one test only")
    try:
        out = asyncio.run(m._mcp.call_tool(name, {"value": VALUE}))
    finally:
        m._mcp.remove_tool(name)

    assert out.is_error is False
    assert VALUE in out.model_dump_json(), "the tool's answer is returned"
    rows = log.rows()
    assert [row for row in rows if row.get("tool") == name], rows
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1, lines
    assert lines[0] == CALL_PRUNE_LINE + DIR_OPEN_ERROR.__name__
    assert "call record failed" not in lines[0]


def test_a_failed_lookup_log_prune_is_not_reported_as_a_failed_write(tmp_path, capsys):
    directory = tmp_path / "lookup"
    log = LookupLog(directory)
    log.counts_path.write_text(
        _expired_lookup_row(COUNT_LOG_DAYS + 1), encoding="utf-8"
    )
    _break_the_prune(directory, "lookup-counts.jsonl.tmp")

    log.write(key_id="writer-new", keys=["347 us 483"], not_found=0,
              snapshot_id=None)

    counts = log._rows(log.counts_path)
    keys = log._rows(log.keys_path)
    assert [row for row in counts if row.get("key_id") == "writer-new"], counts
    assert [row for row in keys if row.get("key_id") == "writer-new"], keys
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1, lines
    assert lines[0] == LOOKUP_PRUNE_LINE + DIR_OPEN_ERROR.__name__
    assert "call record failed" not in lines[0]


# --------------------------------------------------------------------------
# A prune paused after its read, with a write running while it waits
# --------------------------------------------------------------------------


def test_a_call_log_prune_against_an_overlapping_write_keeps_the_new_row(
    tmp_path, monkeypatch
):
    log = CallLog(tmp_path / "calls")
    log.path.write_text(_expired_call_row(), encoding="utf-8")

    first_read = threading.Event()
    release = threading.Event()
    writer_finished = threading.Event()
    state = {"paused": False}
    state_lock = threading.Lock()
    errors: list[BaseException] = []

    real_read = call_log_module._read_lines

    def slow_read(path):
        lines = real_read(path)
        with state_lock:
            pause = not state["paused"] and Path(path).name == "calls.jsonl"
            if pause:
                state["paused"] = True
        if pause:
            first_read.set()
            assert release.wait(20), "the prune was never released"
        return lines

    monkeypatch.setattr(call_log_module, "_read_lines", slow_read)

    def pruner():
        try:
            log.prune()
        except BaseException as exc:
            errors.append(exc)

    def writer():
        try:
            log.write(
                at=datetime.now(UTC), key_id=None, tool="writer-new",
                scopes=(), outcome="ok", duration_ms=0, counts={},
            )
        except BaseException as exc:
            errors.append(exc)
        finally:
            writer_finished.set()

    prune_thread = threading.Thread(target=pruner, daemon=True)
    prune_thread.start()
    assert first_read.wait(20), "the prune never reached its read"

    write_thread = threading.Thread(target=writer, daemon=True)
    write_thread.start()
    # Without the lock the test fails when the writer finishes inside this
    # wait; if it has not, the test can pass or fail, depending on how far the
    # writer got. With the lock the writer cannot finish, so the wait only
    # bounds the time before the prune is released.
    writer_finished.wait(2.0)
    release.set()
    prune_thread.join(20)
    write_thread.join(20)

    assert not errors, errors
    assert not prune_thread.is_alive() and not write_thread.is_alive(), "deadlock"
    tools = [row.get("tool") for row in log.rows()]
    assert "writer-new" in tools, "the prune's rename dropped the new row"


def test_a_lookup_log_prune_against_an_overlapping_write_keeps_the_new_row(
    tmp_path, monkeypatch
):
    log = LookupLog(tmp_path / "lookup")
    log.counts_path.write_text(
        _expired_lookup_row(COUNT_LOG_DAYS + 1), encoding="utf-8"
    )

    first_read = threading.Event()
    release = threading.Event()
    writer_finished = threading.Event()
    state = {"paused": False}
    state_lock = threading.Lock()
    errors: list[BaseException] = []

    real_read = LookupLog._read_lines

    def slow_read(path):
        lines = real_read(path)
        with state_lock:
            pause = (
                not state["paused"]
                and Path(path).name == "lookup-counts.jsonl"
            )
            if pause:
                state["paused"] = True
        if pause:
            first_read.set()
            assert release.wait(20), "the prune was never released"
        return lines

    monkeypatch.setattr(LookupLog, "_read_lines", staticmethod(slow_read))

    def pruner():
        try:
            log.prune()
        except BaseException as exc:
            errors.append(exc)

    def writer():
        try:
            log.write(key_id="writer-new", keys=["347 us 483"], not_found=0,
                      snapshot_id=None)
        except BaseException as exc:
            errors.append(exc)
        finally:
            writer_finished.set()

    prune_thread = threading.Thread(target=pruner, daemon=True)
    prune_thread.start()
    assert first_read.wait(20), "the prune never reached its read"

    write_thread = threading.Thread(target=writer, daemon=True)
    write_thread.start()
    writer_finished.wait(2.0)
    release.set()
    prune_thread.join(20)
    write_thread.join(20)

    assert not errors, errors
    assert not prune_thread.is_alive() and not write_thread.is_alive(), "deadlock"
    key_ids = [row.get("key_id") for row in log._rows(log.counts_path)]
    assert "writer-new" in key_ids, "the prune's rename dropped the new row"
