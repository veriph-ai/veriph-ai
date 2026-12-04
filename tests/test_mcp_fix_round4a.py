"""Fix round 4a: the race tests' docstrings, a stderr line that never reaches
stdout, and the filter rules that had no test.

Item A reads the two earlier test files as text: an import would run each
module's own setup, and the docstring/comment is the artefact under test.

Item C uses a real `CallLog`/`LookupLog` and pytest's captured streams. For
each failing write it first runs the same write with `sys.stderr` left as
pytest's capture, so a run where the failure never happened cannot pass.

Items E and F feed the SDK's logger directly with the shapes the filter
rewrites, as `tests/test_mcp_fix_round3.py` does.

No test here opens a socket, and every file it writes is under `tmp_path` or
is pointed at `tmp_path` through `BEACON_CALL_LOG`.
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
import os
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

import beacon.mcp_server as m
from beacon.call_log import COUNT_LOG_DAYS, CallLog
from beacon.lookup_service import LookupLog
from mcp.server.mcpserver.exceptions import ToolError

#: A distinctive value, at least 16 characters, with no dot and no whitespace.
# Opening a folder for writing raises IsADirectoryError on macOS and Linux and
# PermissionError on Windows. The product names the class it got, so the
# expectation follows the platform.
DIR_OPEN_ERROR = PermissionError if os.name == "nt" else IsADirectoryError

VALUE = "fix-round4a-value-7b3d"

SDK_LOGGER = "mcp.server.mcpserver.server"
SUPPRESSED = "unrecognised record from mcp.server.mcpserver.server suppressed"

CALL_PRUNE_LINE = "call log prune failed after the record was written: "
LOOKUP_PRUNE_LINE = "lookup log prune failed after the rows were written: "

HERE = Path(__file__).parent
ROUND2 = HERE / "test_mcp_fix_round2.py"
ROUND3 = HERE / "test_mcp_fix_round3.py"

CALL_FIRST_SENTENCE = (
    "Pause the first prune after its read, then let a second writer run."
)
LOOKUP_FIRST_SENTENCE = (
    "The same race on `LookupLog`'s counts file, which the quota sums."
)
STEP_1_SENTENCE = (
    "Without the lock the test fails when the second writer's rewrite of the "
    "file this test checks finishes inside the 2-second wait; if it has not "
    "finished, the test can pass or fail, depending on how far the second "
    "writer got."
)
STEP_3_SENTENCE = (
    "Without the lock the test fails when the writer finishes inside this "
    "wait; if it has not, the test can pass or fail, depending on how far the "
    "writer got."
)


# --------------------------------------------------------------------------
# Item A: the race-test docstrings and comment
# --------------------------------------------------------------------------


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _function_node(source: str, name: str) -> ast.AST:
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{name} is not defined at module level")


def _docstring(path: Path, name: str) -> str:
    node = _function_node(path.read_text(encoding="utf-8"), name)
    doc = ast.get_docstring(node)
    assert doc is not None, f"{name} has no docstring"
    return _collapse(doc)


def _round3_comment() -> str:
    name = "test_a_call_log_prune_against_an_overlapping_write_keeps_the_new_row"
    source = ROUND3.read_text(encoding="utf-8")
    node = _function_node(source, name)
    lines = source.splitlines()[node.lineno - 1:node.end_lineno]
    wait_index = next(
        index for index, line in enumerate(lines)
        if "writer_finished.wait(2.0)" in line
    )
    comment: list[str] = []
    index = wait_index - 1
    while index >= 0:
        stripped = lines[index].strip()
        if not stripped.startswith("#"):
            break
        comment.append(stripped[1:].lstrip())
        index -= 1
    comment.reverse()
    return _collapse(" ".join(comment))


def test_the_round2_call_log_race_docstring_states_what_the_test_detects():
    doc = _docstring(
        ROUND2, "test_two_overlapping_call_log_writes_keep_both_rows"
    )
    assert doc == f"{CALL_FIRST_SENTENCE} {STEP_1_SENTENCE}", doc
    assert "survives only if" not in doc, doc
    assert "only when" not in doc, doc


def test_the_round2_lookup_race_docstring_states_what_the_test_detects():
    doc = _docstring(
        ROUND2, "test_two_overlapping_lookup_counts_writes_keep_both_rows"
    )
    assert doc == f"{LOOKUP_FIRST_SENTENCE} {STEP_1_SENTENCE}", doc
    assert "survives only if" not in doc, doc
    assert "only when" not in doc, doc


def test_the_round3_prune_race_comment_states_what_the_test_detects():
    comment = _round3_comment()
    assert STEP_3_SENTENCE in comment, comment
    assert "Without the lock the writer finishes" not in comment, comment


# --------------------------------------------------------------------------
# Item C: a stderr line never goes to stdout
# --------------------------------------------------------------------------


class _RaisingStream:
    """A stderr whose `write` and `flush` both raise `OSError`."""

    def write(self, text: str) -> None:
        raise OSError("this stderr cannot be written")

    def flush(self) -> None:
        raise OSError("this stderr cannot be flushed")


def _eight_character_runs(value: str) -> set[str]:
    return {value[i:i + 8] for i in range(len(value) - 7)}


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


def _write_call(log: CallLog, tool: str) -> None:
    log.write(
        at=datetime.now(UTC), key_id=None, tool=tool, scopes=(),
        outcome="ok", duration_ms=0, counts={},
    )


def _write_lookup(log: LookupLog, key_id: str) -> None:
    log.write(key_id=key_id, keys=["347 us 483"], not_found=0,
              snapshot_id=None)


def _assert_call_prune_line(captured) -> None:
    lines = captured.err.splitlines()
    expected = CALL_PRUNE_LINE + DIR_OPEN_ERROR.__name__
    assert len(lines) == 1, (
        f"the failing write should report exactly one captured stderr line, "
        f"got {len(lines)}: {lines!r}"
    )
    assert lines[0] == expected, (
        f"the captured stderr line should be {expected!r}, got {lines[0]!r}"
    )


def _assert_lookup_prune_line(captured) -> None:
    lines = captured.err.splitlines()
    expected = LOOKUP_PRUNE_LINE + DIR_OPEN_ERROR.__name__
    assert len(lines) == 1, (
        f"the failing write should report exactly one captured stderr line, "
        f"got {len(lines)}: {lines!r}"
    )
    assert lines[0] == expected, (
        f"the captured stderr line should be {expected!r}, got {lines[0]!r}"
    )


def test_call_log_write_with_stderr_none_keeps_working(tmp_path, capsys, monkeypatch):
    directory = tmp_path / "calls-none"
    log = CallLog(directory)
    log.path.write_text(_expired_call_row(), encoding="utf-8")
    (directory / "calls.jsonl.tmp").mkdir()

    control_tool = "fix_round4a_call_control_2a7e"
    _write_call(log, control_tool)
    _assert_call_prune_line(capsys.readouterr())

    none_tool = "fix_round4a_call_none_9b2d"
    with monkeypatch.context() as mp:
        mp.setattr(sys, "stderr", None)
        _write_call(log, none_tool)
    captured = capsys.readouterr()
    assert captured.out == "", captured.out
    tools = [row.get("tool") for row in log.rows()]
    assert control_tool in tools, tools
    assert none_tool in tools, tools


def test_call_log_write_with_unwritable_stderr_keeps_working(
    tmp_path, capsys, monkeypatch
):
    directory = tmp_path / "calls-raising"
    log = CallLog(directory)
    log.path.write_text(_expired_call_row(), encoding="utf-8")
    (directory / "calls.jsonl.tmp").mkdir()

    control_tool = "fix_round4a_call_raise_control_4c8f"
    _write_call(log, control_tool)
    _assert_call_prune_line(capsys.readouterr())

    raising_tool = "fix_round4a_call_raise_1d6a"
    with monkeypatch.context() as mp:
        mp.setattr(sys, "stderr", _RaisingStream())
        _write_call(log, raising_tool)
    captured = capsys.readouterr()
    assert captured.out == "", captured.out
    tools = [row.get("tool") for row in log.rows()]
    assert control_tool in tools, tools
    assert raising_tool in tools, tools


def test_lookup_log_write_with_stderr_none_keeps_working(
    tmp_path, capsys, monkeypatch
):
    directory = tmp_path / "lookup-none"
    log = LookupLog(directory)
    log.counts_path.write_text(
        _expired_lookup_row(COUNT_LOG_DAYS + 1), encoding="utf-8"
    )
    (directory / "lookup-counts.jsonl.tmp").mkdir()

    control_key = "fix-round4a-lookup-control-3e5a"
    _write_lookup(log, control_key)
    _assert_lookup_prune_line(capsys.readouterr())

    none_key = "fix-round4a-lookup-none-8a1c"
    with monkeypatch.context() as mp:
        mp.setattr(sys, "stderr", None)
        _write_lookup(log, none_key)
    captured = capsys.readouterr()
    assert captured.out == "", captured.out
    counts = [row.get("key_id") for row in log._rows(log.counts_path)]
    keys = [row.get("key_id") for row in log._rows(log.keys_path)]
    assert control_key in counts, counts
    assert control_key in keys, keys
    assert none_key in counts, counts
    assert none_key in keys, keys


def test_lookup_log_write_with_unwritable_stderr_keeps_working(
    tmp_path, capsys, monkeypatch
):
    directory = tmp_path / "lookup-raising"
    log = LookupLog(directory)
    log.counts_path.write_text(
        _expired_lookup_row(COUNT_LOG_DAYS + 1), encoding="utf-8"
    )
    (directory / "lookup-counts.jsonl.tmp").mkdir()

    control_key = "fix-round4a-lookup-raise-control-6b9d"
    _write_lookup(log, control_key)
    _assert_lookup_prune_line(capsys.readouterr())

    raising_key = "fix-round4a-lookup-raise-7f2e"
    with monkeypatch.context() as mp:
        mp.setattr(sys, "stderr", _RaisingStream())
        _write_lookup(log, raising_key)
    captured = capsys.readouterr()
    assert captured.out == "", captured.out
    counts = [row.get("key_id") for row in log._rows(log.counts_path)]
    keys = [row.get("key_id") for row in log._rows(log.keys_path)]
    assert control_key in counts, counts
    assert control_key in keys, keys
    assert raising_key in counts, counts
    assert raising_key in keys, keys


async def _echo(value: Annotated[str, "the caller's value"]) -> dict[str, Any]:
    return {"echoed": value}


def test_a_failed_call_record_write_with_stderr_none_still_returns_the_answer(
    tmp_path, capsys, monkeypatch
):
    directory = tmp_path / "record-none"
    directory.mkdir()
    (directory / "calls.jsonl").mkdir()
    monkeypatch.setenv("BEACON_CALL_LOG", str(directory))
    monkeypatch.setattr(m, "_call_log", None)
    monkeypatch.setattr(m, "_call_log_path", None)

    name = "fix_round4a_record_none_5c1e"
    m._mcp.add_tool(_echo, name=name, description="registered for one test only")
    try:
        first = asyncio.run(m._mcp.call_tool(name, {"value": VALUE}))
        assert first.is_error is False
        captured = capsys.readouterr()
        lines = captured.err.splitlines()
        assert lines, "the failing record write reported nothing on stderr"
        assert lines[0].startswith(
            f"call record failed for tool {name!r}: "
        ), lines
        assert lines[0].endswith(DIR_OPEN_ERROR.__name__), lines

        with monkeypatch.context() as mp:
            mp.setattr(sys, "stderr", None)
            out = asyncio.run(m._mcp.call_tool(name, {"value": VALUE}))
        captured = capsys.readouterr()
        assert out.is_error is False
        assert VALUE in out.model_dump_json(), "the tool's answer is returned"
        assert captured.out == "", captured.out
    finally:
        m._mcp.remove_tool(name)


# --------------------------------------------------------------------------
# Item E: the filter's untested rules
# --------------------------------------------------------------------------


def _sdk_messages(caplog) -> list[str]:
    return [
        record.getMessage() for record in caplog.records
        if record.name == SDK_LOGGER
    ]


def _sdk_records(caplog) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name == SDK_LOGGER]


def test_an_unexpected_record_without_a_cause_names_the_records_own_type(caplog):
    caplog.set_level(logging.DEBUG)
    sdk = logging.getLogger(SDK_LOGGER)
    name = "lookup_citations"
    try:
        raise ValueError("the tool failed for fix-round4a-value-7b3d")
    except ValueError:
        sdk.error("Tool %r raised an unexpected exception", name, exc_info=True)
    messages = _sdk_messages(caplog)
    assert "Tool 'lookup_citations' raised an unexpected exception: ValueError" in messages, messages
    record = next(
        record for record in _sdk_records(caplog)
        if "unexpected exception" in record.getMessage()
    )
    assert record.levelno == logging.ERROR
    assert record.levelname == "ERROR"


def test_an_unexpected_record_without_exc_info_names_exception(caplog):
    caplog.set_level(logging.DEBUG)
    sdk = logging.getLogger(SDK_LOGGER)
    name = "lookup_citations"
    sdk.error("Tool %r raised an unexpected exception", name)
    messages = _sdk_messages(caplog)
    assert "Tool 'lookup_citations' raised an unexpected exception: Exception" in messages, messages
    record = next(
        record for record in _sdk_records(caplog)
        if "unexpected exception" in record.getMessage()
    )
    assert record.levelno == logging.ERROR
    assert record.levelname == "ERROR"


def test_a_suppressed_record_keeps_its_warning_level(caplog):
    caplog.set_level(logging.DEBUG)
    sdk = logging.getLogger(SDK_LOGGER)
    sdk.warning("a warning the filter does not recognise: %r", VALUE)
    record = next(
        record for record in _sdk_records(caplog)
        if record.getMessage() == SUPPRESSED
    )
    assert record.levelno == logging.WARNING
    assert record.levelname == "WARNING"


def test_a_suppressed_record_keeps_its_error_level(caplog):
    caplog.set_level(logging.DEBUG)
    sdk = logging.getLogger(SDK_LOGGER)
    sdk.error("an error the filter does not recognise: %r", VALUE)
    record = next(
        record for record in _sdk_records(caplog)
        if record.getMessage() == SUPPRESSED
    )
    assert record.levelno == logging.ERROR
    assert record.levelname == "ERROR"


def test_a_removed_tool_is_logged_as_unregistered(caplog):
    caplog.set_level(logging.DEBUG)
    registered = set(m._ToolErrorLogFilter._REGISTERED)
    name = "fix_round4a_removed_tool_6f1b"
    sdk = logging.getLogger(SDK_LOGGER)
    try:
        m._mcp.add_tool(_echo, name=name, description="registered for one test only")
        assert name in m._ToolErrorLogFilter._REGISTERED
        m._mcp.remove_tool(name)
        assert name not in m._ToolErrorLogFilter._REGISTERED
        sdk.info("Tool %r failed: %r", name, ToolError("the tool raised"))
        messages = _sdk_messages(caplog)
        assert "Tool '<unregistered>' failed: ToolError" in messages, messages
        record = next(
            record for record in _sdk_records(caplog)
            if record.getMessage() == "Tool '<unregistered>' failed: ToolError"
        )
        assert record.levelno == logging.INFO
        assert record.levelname == "INFO"
    finally:
        if name in {tool.name for tool in asyncio.run(m._mcp.list_tools())}:
            m._mcp.remove_tool(name)
        m._ToolErrorLogFilter._REGISTERED.clear()
        m._ToolErrorLogFilter._REGISTERED.update(registered)


# --------------------------------------------------------------------------
# Item F: field paths with a segment that is not an index
# --------------------------------------------------------------------------


def _assert_nothing_holds(caplog, capfd) -> None:
    captured = capfd.readouterr()
    pieces = [caplog.text, captured.out, captured.err]
    for record in caplog.records:
        if record.exc_text:
            pieces.append(record.exc_text)
    blob = "\n".join(pieces)
    for run in _eight_character_runs(VALUE):
        assert run not in blob, f"{run!r} leaked into the log or a stream"


def _log_rejected_field(field: str) -> None:
    sdk = logging.getLogger(SDK_LOGGER)
    sdk.info("Tool %r rejected arguments: %r", "lookup_citations", [field])


def _assert_field_is_suppressed(field: str, caplog, capfd) -> None:
    caplog.set_level(logging.DEBUG)
    _log_rejected_field(field)
    messages = _sdk_messages(caplog)
    assert SUPPRESSED in messages, messages
    _assert_nothing_holds(caplog, capfd)


def test_a_field_with_a_value_after_a_parameter_is_suppressed(caplog, capfd):
    _assert_field_is_suppressed(f"keys.{VALUE}", caplog, capfd)


def test_a_field_with_a_value_after_an_index_is_suppressed(caplog, capfd):
    _assert_field_is_suppressed(f"keys.0.{VALUE}", caplog, capfd)


def test_a_field_with_an_index_and_a_value_in_one_segment_is_suppressed(caplog, capfd):
    _assert_field_is_suppressed(f"keys.0{VALUE}", caplog, capfd)


def test_a_first_segment_that_is_not_a_parameter_name_is_suppressed(caplog, capfd):
    _assert_field_is_suppressed(f"{VALUE}.0", caplog, capfd)


def test_a_field_ending_in_a_dot_is_suppressed(caplog, capfd):
    _assert_field_is_suppressed("keys.", caplog, capfd)


def test_a_field_with_an_empty_segment_is_suppressed(caplog, capfd):
    _assert_field_is_suppressed("keys..0", caplog, capfd)


def test_a_field_with_a_negative_index_is_suppressed(caplog, capfd):
    _assert_field_is_suppressed("keys.-1", caplog, capfd)


def test_a_field_with_a_trailing_space_is_suppressed(caplog, capfd):
    _assert_field_is_suppressed("keys.0 ", caplog, capfd)


def test_a_field_starting_with_a_dot_is_suppressed(caplog, capfd):
    _assert_field_is_suppressed(".keys", caplog, capfd)


def test_a_field_with_a_trailing_newline_is_suppressed(caplog, capfd):
    _assert_field_is_suppressed("keys.0\n", caplog, capfd)


def test_the_positive_field_paths_are_unchanged(caplog):
    caplog.set_level(logging.DEBUG)
    for field in ("keys", "keys.0", "keys.0.12"):
        _log_rejected_field(field)
    messages = _sdk_messages(caplog)
    for field in ("keys", "keys.0", "keys.0.12"):
        expected = f"Tool 'lookup_citations' rejected arguments: {[field]!r}"
        assert expected in messages, messages
