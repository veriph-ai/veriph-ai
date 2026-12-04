"""The SDK's tool-error record, a real failed record write, and
the prune race in `CallLog` and `LookupLog`.

The first group drives the SDK's own handler through the served app
(`starlette.testclient`, no socket), so the record the filter rewrites is the
one the SDK really emits. Its positive control is a record from
`mcp.server.mcpserver.server` that names the tool and the exception's type and
has no `exc_info`: without that, a run where the SDK logged nothing at all
would pass the no-leak assertions.

The second group uses a real `CallLog` and pytest's captured `sys.stderr`. The third group uses
two threads and a `threading.Event`, so the first writer is paused inside the
prune's read rather than losing a timing race.

No test here opens a socket, and every file it writes is under `tmp_path`.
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

#: A distinctive argument value, at least 16 characters, that the tool puts
#: into its exception's text.
# Opening a folder for writing raises IsADirectoryError on macOS and Linux and
# PermissionError on Windows. The product names the class it got, so the
# expectation follows the platform.
DIR_OPEN_ERROR = PermissionError if os.name == "nt" else IsADirectoryError

VALUE = "fix-round2-value-9c4e1b7a"


@pytest.fixture(autouse=True)
def _restore_module_state(monkeypatch):
    """A built app writes module globals; the call log caches its path."""
    for name in ("_AUTH", "_TRANSPORT", "_lookup"):
        monkeypatch.setattr(m, name, getattr(m, name))
    # Force `_get_call_log` to rebuild from this test's `BEACON_CALL_LOG`.
    monkeypatch.setattr(m, "_call_log", None)
    monkeypatch.setattr(m, "_call_log_path", None)


def _eight_character_runs(value: str) -> set[str]:
    return {value[i:i + 8] for i in range(len(value) - 7)}


def _register(name: str, fn: Any) -> str:
    m._mcp.add_tool(fn, name=name, description="registered for one test only")
    return name


def _drop(name: str) -> None:
    m._mcp.remove_tool(name)


async def _echo(value: Annotated[str, "the caller's value"]) -> dict[str, Any]:
    return {"echoed": value}


def _raiser(exc_type: type[BaseException]):
    async def tool(value: Annotated[str, "the caller's value"]) -> dict[str, Any]:
        raise exc_type(f"the tool rejected {value} and said so")
    return tool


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


# --------------------------------------------------------------------------
# A tool error leaves neither the exception's text nor a traceback
# --------------------------------------------------------------------------


def _assert_the_sdk_record_is_safe(
    tool_name: str, exc_type_name: str, caplog, capfd
) -> None:
    captured = capfd.readouterr()
    blob = "\n".join([caplog.text, captured.out, captured.err])
    for run in _eight_character_runs(VALUE):
        assert run not in blob, f"{run!r} leaked into the log or a stream"
    for record in caplog.records:
        if record.exc_text:
            for run in _eight_character_runs(VALUE):
                assert run not in record.exc_text, f"{run!r} in a record's exc_text"
    matching = [
        record for record in caplog.records
        if record.name == "mcp.server.mcpserver.server"
        and tool_name in record.getMessage()
    ]
    assert matching, "the SDK logged nothing naming the tool: the test proves nothing"
    assert any(exc_type_name in record.getMessage() for record in matching), (
        "the record must name the exception's type: "
        f"{[record.getMessage() for record in matching]!r}"
    )
    for record in matching:
        assert record.exc_info is None, record.getMessage()
        assert record.exc_text is None, record.getMessage()
        assert record.stack_info is None, record.getMessage()


def test_a_runtime_error_leaves_no_text_and_no_traceback_in_the_log(
    caplog, capfd
):
    caplog.set_level(logging.DEBUG)
    name = _register("fix_round2_runtime", _raiser(RuntimeError))
    try:
        result = _call_through_the_served_app(name, {"value": VALUE})
    finally:
        _drop(name)
    assert result.get("isError") is True
    _assert_the_sdk_record_is_safe(name, "RuntimeError", caplog, capfd)


def test_a_tool_error_leaves_no_text_and_no_traceback_in_the_log(
    caplog, capfd
):
    caplog.set_level(logging.DEBUG)
    name = _register("fix_round2_toolerror", _raiser(ToolError))
    try:
        result = _call_through_the_served_app(name, {"value": VALUE})
    finally:
        _drop(name)
    assert result.get("isError") is True
    # An anticipated `ToolError` keeps its text in the answer the caller gets;
    # the log is the one place it is not repeated.
    assert VALUE in result["content"][0]["text"]
    _assert_the_sdk_record_is_safe(name, "ToolError", caplog, capfd)


# --------------------------------------------------------------------------
# A real failed record write puts exactly one line on stderr
# --------------------------------------------------------------------------


def _assert_one_stderr_line(captured, tool_name: str, exc_name: str) -> None:
    lines = captured.err.splitlines()
    assert len(lines) == 1, lines
    assert tool_name in lines[0]
    assert exc_name in lines[0]
    assert VALUE not in lines[0]
    for run in _eight_character_runs(VALUE):
        assert run not in lines[0]


def test_a_call_log_whose_directory_is_a_file_still_answers_and_writes_one_line(
    tmp_path, monkeypatch, capsys
):
    """Both the call's start and its record write fail; one line is reported."""
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setenv("BEACON_CALL_LOG", str(blocker))
    name = _register("fix_round2_echo_file", _echo)
    try:
        out = asyncio.run(m._mcp.call_tool(name, {"value": VALUE}))
    finally:
        _drop(name)
    assert out.is_error is False
    assert VALUE in out.model_dump_json(), "the tool's answer is returned"
    _assert_one_stderr_line(capsys.readouterr(), name, "FileExistsError")


def test_a_call_log_whose_file_is_a_directory_still_answers_and_writes_one_line(
    tmp_path, monkeypatch, capsys
):
    """The log builds; the append is what fails."""
    directory = tmp_path / "call-log"
    directory.mkdir()
    (directory / "calls.jsonl").mkdir()
    monkeypatch.setenv("BEACON_CALL_LOG", str(directory))
    name = _register("fix_round2_echo_dir", _echo)
    try:
        out = asyncio.run(m._mcp.call_tool(name, {"value": VALUE}))
    finally:
        _drop(name)
    assert out.is_error is False
    assert VALUE in out.model_dump_json(), "the tool's answer is returned"
    _assert_one_stderr_line(capsys.readouterr(), name, DIR_OPEN_ERROR.__name__)


# --------------------------------------------------------------------------
# The prune race, in both logs
# --------------------------------------------------------------------------


def _expired_call_row() -> str:
    at = (datetime.now(UTC) - timedelta(days=COUNT_LOG_DAYS + 1)).isoformat()
    return json.dumps({
        "at": at, "key_id": "expired", "tool": "expired",
        "scopes": [], "outcome": "ok", "duration_ms": 0, "counts": {},
    }) + "\n"


def _expired_counts_row() -> str:
    at = (datetime.now(UTC) - timedelta(days=COUNT_LOG_DAYS + 1)).isoformat()
    return json.dumps({
        "at": at, "key_id": "expired", "keys": 1, "distinct": 1,
        "not_found": 0, "snapshot_id": None,
    }) + "\n"


def test_two_overlapping_call_log_writes_keep_both_rows(tmp_path, monkeypatch):
    """Pause the first prune after its read, then let a second writer run.
    Without the lock the test fails when the second writer's rewrite of the
    file this test checks finishes inside the 2-second wait; if it has not
    finished, the test can pass or fail, depending on how far the second
    writer got.
    """
    log = CallLog(tmp_path / "calls")
    log.path.write_text(_expired_call_row(), encoding="utf-8")

    first_read = threading.Event()
    release = threading.Event()
    second_rewrote = threading.Event()
    state = {"paused": False}
    state_lock = threading.Lock()
    errors: list[BaseException] = []

    real_read = call_log_module._read_lines
    real_rewrite = call_log_module._rewrite

    def slow_read(path):
        rows = real_read(path)
        with state_lock:
            pause = not state["paused"] and Path(path).name == "calls.jsonl"
            if pause:
                state["paused"] = True
        if pause:
            first_read.set()
            assert release.wait(20), "the first writer was never released"
        return rows

    second_thread: list[threading.Thread] = []

    def signalling_rewrite(path, lines):
        real_rewrite(path, lines)
        if second_thread and threading.current_thread() is second_thread[0]:
            second_rewrote.set()

    monkeypatch.setattr(call_log_module, "_read_lines", slow_read)
    monkeypatch.setattr(call_log_module, "_rewrite", signalling_rewrite)

    def writer(tool: str):
        try:
            log.write(
                at=datetime.now(UTC), key_id=None, tool=tool, scopes=(),
                outcome="ok", duration_ms=0, counts={},
            )
        except BaseException as exc:  # a thread's exception is not the runner's
            errors.append(exc)

    first = threading.Thread(target=writer, args=("writer-one",), daemon=True)
    first.start()
    assert first_read.wait(20), "the first writer never reached the prune"

    second = threading.Thread(target=writer, args=("writer-two",), daemon=True)
    second_thread.append(second)
    second.start()
    # In the locked case the second writer cannot reach its rewrite; bound the
    # wait so that case cannot hang. The result is not asserted.
    second_rewrote.wait(2.0)
    release.set()
    first.join(20)
    second.join(20)

    assert not errors, errors
    assert not first.is_alive() and not second.is_alive(), "a writer deadlocked"
    tools = [row.get("tool") for row in log.rows()]
    assert "writer-one" in tools
    assert "writer-two" in tools, "the first writer's rename dropped the second row"


def test_two_overlapping_lookup_counts_writes_keep_both_rows(tmp_path, monkeypatch):
    """The same race on `LookupLog`'s counts file, which the quota sums.
    Without the lock the test fails when the second writer's rewrite of the
    file this test checks finishes inside the 2-second wait; if it has not
    finished, the test can pass or fail, depending on how far the second
    writer got.
    """
    log = LookupLog(tmp_path / "lookup")
    log.counts_path.write_text(_expired_counts_row(), encoding="utf-8")

    first_read = threading.Event()
    release = threading.Event()
    second_rewrote = threading.Event()
    state = {"paused": False}
    state_lock = threading.Lock()
    errors: list[BaseException] = []

    real_read = LookupLog._read_lines
    real_rewrite = LookupLog._rewrite

    def slow_read(path):
        rows = real_read(path)
        with state_lock:
            pause = (
                not state["paused"]
                and Path(path).name == "lookup-counts.jsonl"
            )
            if pause:
                state["paused"] = True
        if pause:
            first_read.set()
            assert release.wait(20), "the first writer was never released"
        return rows

    second_thread: list[threading.Thread] = []

    def signalling_rewrite(path, rows):
        real_rewrite(path, rows)
        if (
            second_thread
            and threading.current_thread() is second_thread[0]
            and Path(path).name == "lookup-counts.jsonl"
        ):
            second_rewrote.set()

    monkeypatch.setattr(LookupLog, "_read_lines", staticmethod(slow_read))
    monkeypatch.setattr(LookupLog, "_rewrite", staticmethod(signalling_rewrite))

    def writer(key_id: str):
        try:
            log.write(key_id=key_id, keys=["347 us 483"], not_found=0,
                      snapshot_id=None)
        except BaseException as exc:
            errors.append(exc)

    first = threading.Thread(target=writer, args=("writer-one",), daemon=True)
    first.start()
    assert first_read.wait(20), "the first writer never reached the prune"

    second = threading.Thread(target=writer, args=("writer-two",), daemon=True)
    second_thread.append(second)
    second.start()
    second_rewrote.wait(2.0)
    release.set()
    first.join(20)
    second.join(20)

    assert not errors, errors
    assert not first.is_alive() and not second.is_alive(), "a writer deadlocked"
    key_ids = [row.get("key_id") for row in log._rows(log.counts_path)]
    assert "writer-one" in key_ids
    assert "writer-two" in key_ids, "the first writer's rename dropped the second row"
