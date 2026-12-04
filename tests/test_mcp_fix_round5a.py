"""A deeply nested line is not a usable row, in either log.

A line of 200,000 `[` followed by 200,000 `]` is valid JSON that `json.loads`
cannot parse: it raises `RecursionError`. Before the fix `_parse_row` caught
only `TypeError` and `ValueError`, so one such line at the end of a log file
made every read, prune and quota check raise, and the prune that would remove
it never ran; a write did not raise, but its prune failed and printed one line
naming the exception's type on stderr. These tests put the line at the end of a
real file, after the rows they need, and check that each of those operations
survives it and that a prune drops it.

The line is about 400 KB, so no assertion prints it: the helpers below return
booleans, the file's lines, and rows, each with the nested line skipped where it
would be parsed, and every assertion gives a short message instead.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from beacon.call_log import CallLog
from beacon.lookup_service import LookupLog

#: A fixed clock, so every write and read in a test falls on the same day.
NOW = datetime(2026, 11, 10, 12, 0, 0, tzinfo=UTC)

#: Valid JSON that is too deeply nested for `json.loads` to parse.
NESTED = "[" * 200_000 + "]" * 200_000


def _call_log(tmp_path) -> CallLog:
    return CallLog(tmp_path / "calls", clock=lambda: NOW.timestamp())


def _lookup_log(tmp_path) -> LookupLog:
    return LookupLog(tmp_path / "lookup", clock=lambda: NOW.timestamp())


def _append_nested(path: Path) -> None:
    """Append the nested line by hand, after the rows a test has written."""
    with path.open("a", encoding="utf-8") as f:
        f.write(NESTED + "\n")


def _last_line_is_nested(path: Path) -> bool:
    return path.read_text(encoding="utf-8").splitlines()[-1] == NESTED


def _contains_nested(path: Path) -> bool:
    return NESTED in path.read_text(encoding="utf-8")


def _lines_in_file(path: Path) -> list[str]:
    """The file's lines, with the nested line skipped by its exact text.

    `json.loads(NESTED)` raises `RecursionError`, so the nested line must never
    be passed to it; callers parse these lines, so it is removed here.
    """
    return [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line != NESTED
    ]


def _rows_in_file(path: Path) -> list[dict]:
    """The rows in the file, each parsed from one of its lines with `json.loads`."""
    return [json.loads(line) for line in _lines_in_file(path)]


def test_the_nested_line_is_too_deep_to_parse():
    with pytest.raises(RecursionError):
        json.loads(NESTED)


# --------------------------------------------------------------------------
# CallLog: read, prune, and the prune inside a write
# --------------------------------------------------------------------------


def test_call_log_rows_skips_a_nested_line(tmp_path):
    log = _call_log(tmp_path)
    tool = "call-log-nested-read"
    log.write(
        at=NOW, key_id="caller-nested-read", tool=tool, scopes=[], outcome="ok",
        duration_ms=1, counts={},
    )
    expected = _rows_in_file(log.path)
    assert len(expected) == 1, "the file holds the one row that was written"
    _append_nested(log.path)
    assert _last_line_is_nested(log.path) is True, "the nested line is last"
    assert log.rows() == expected, (
        "rows returns the written row, every field in order, and skips the nested line"
    )
    assert _last_line_is_nested(log.path) is True, "the read did not prune"


def test_call_log_prune_drops_a_nested_line(tmp_path):
    log = _call_log(tmp_path)
    tool = "call-log-nested-prune"
    log.write(
        at=NOW, key_id="caller-nested-prune", tool=tool, scopes=[], outcome="ok",
        duration_ms=1, counts={},
    )
    expected = _rows_in_file(log.path)
    expected_lines = _lines_in_file(log.path)
    assert len(expected) == 1, "the file holds the one row that was written"
    _append_nested(log.path)
    assert _last_line_is_nested(log.path) is True, "the nested line is last"
    log.prune()
    assert log.rows() == expected, (
        "rows returns the written row, every field in order, and skips the nested line"
    )
    assert _lines_in_file(log.path) == expected_lines, (
        "the file's lines other than the nested line are exactly the expected row's line"
    )
    assert _contains_nested(log.path) is False, "the prune dropped the nested line"


def test_call_log_write_survives_a_nested_line(tmp_path, capsys):
    log = _call_log(tmp_path)
    first = "call-log-nested-write-first"
    second = "call-log-nested-write-second"
    log.write(
        at=NOW, key_id="caller-nested-write", tool=first, scopes=[], outcome="ok",
        duration_ms=1, counts={},
    )
    first_rows = _rows_in_file(log.path)
    first_lines = _lines_in_file(log.path)
    assert len(first_rows) == 1, "the file holds the one row that was written first"
    _append_nested(log.path)
    assert _last_line_is_nested(log.path) is True, "the nested line is last"
    log.write(
        at=NOW, key_id="caller-nested-write", tool=second, scopes=[], outcome="ok",
        duration_ms=1, counts={},
    )
    captured = capsys.readouterr()
    assert captured.err == "", "no prune-failure line was written to stderr"
    after_rows = _rows_in_file(log.path)
    after_lines = _lines_in_file(log.path)
    assert len(after_rows) == 2, "the file holds the two written rows"
    expected = [first_rows[0], after_rows[1]]
    assert expected[1]["tool"] == second, "the second row is the second write"
    assert log.rows() == expected, (
        "rows returns the first row then the second, every field in order"
    )
    assert len(after_lines) == 2, (
        "the file holds exactly two lines other than the nested line"
    )
    assert after_lines[0] == first_lines[0], "the first row's line is unchanged"
    second_row = after_rows[1]
    assert second_row["key_id"] == "caller-nested-write", (
        "the second row's key_id is the one the second write was given"
    )
    assert second_row["tool"] == second, (
        "the second row's tool is the one the second write was given"
    )
    assert second_row["scopes"] == [], (
        "the second row's scopes are the second write's, sorted"
    )
    assert second_row["outcome"] == "ok", (
        "the second row's outcome is the one the second write was given"
    )
    assert second_row["duration_ms"] == 1, (
        "the second row's duration_ms is the one the second write was given"
    )
    assert second_row["counts"] == {}, (
        "the second row's counts are the ones the second write was given"
    )
    assert _contains_nested(log.path) is False, "the prune dropped the nested line"


# --------------------------------------------------------------------------
# LookupLog: the counts file, the keys file, and the prune inside a write
# --------------------------------------------------------------------------


def test_lookup_log_keys_today_skips_a_nested_counts_line(tmp_path):
    log = _lookup_log(tmp_path)
    key_id = "lookup-nested-counts-caller"
    log.write(
        key_id=key_id, keys=["347 us 483", "348 us 1"], not_found=0,
        snapshot_id="snap",
    )
    _append_nested(log.counts_path)
    assert _last_line_is_nested(log.counts_path) is True, "the nested line is last"
    assert log.keys_today(key_id) == 2, (
        "the quota check counts the row and skips the nested line"
    )
    assert _last_line_is_nested(log.counts_path) is True, "the read did not prune"
    log.prune()
    assert _contains_nested(log.counts_path) is False, "the prune dropped the nested line"


def test_lookup_log_prune_drops_a_nested_keys_line(tmp_path, capsys):
    log = _lookup_log(tmp_path)
    key_id = "lookup-nested-keys-caller"
    log.write(
        key_id=key_id, keys=["347 us 483"], not_found=0, snapshot_id="snap",
    )
    _append_nested(log.keys_path)
    assert _last_line_is_nested(log.keys_path) is True, "the nested line is last"
    log.prune()
    assert _contains_nested(log.keys_path) is False, "the prune dropped the nested line"
    log.write(
        key_id=key_id, keys=["349 us 7"], not_found=0, snapshot_id="snap",
    )
    captured = capsys.readouterr()
    assert captured.err == "", "no prune-failure line was written to stderr"


def test_lookup_log_write_survives_a_nested_counts_line(tmp_path, capsys):
    log = _lookup_log(tmp_path)
    key_id = "lookup-nested-write-caller"
    log.write(
        key_id=key_id, keys=["347 us 483", "348 us 1"], not_found=0,
        snapshot_id="snap",
    )
    _append_nested(log.counts_path)
    assert _last_line_is_nested(log.counts_path) is True, "the nested line is last"
    log.write(
        key_id=key_id, keys=["349 us 7", "350 us 9"], not_found=0,
        snapshot_id="snap",
    )
    captured = capsys.readouterr()
    assert captured.err == "", "no prune-failure line was written to stderr"
    assert log.keys_today(key_id) == 4, (
        "the quota check counts both writes and skips the nested line"
    )
    assert _contains_nested(log.counts_path) is False, "the prune dropped the nested line"


def test_lookup_log_write_survives_a_nested_keys_line(tmp_path, capsys):
    log = _lookup_log(tmp_path)
    key_id = "lookup-nested-keys-write-caller"
    first_keys = ["lookup-nested-first-key-0001"]
    second_keys = ["lookup-nested-second-key-0002", "lookup-nested-third-key-0003"]
    log.write(
        key_id=key_id, keys=first_keys, not_found=0, snapshot_id="snap",
    )
    first_lines = _lines_in_file(log.keys_path)
    assert len(first_lines) == 1, "the keys file holds the one row that was written first"
    first_row = json.loads(first_lines[0])
    _append_nested(log.keys_path)
    assert _last_line_is_nested(log.keys_path) is True, "the nested line is last"
    log.write(
        key_id=key_id, keys=second_keys, not_found=0, snapshot_id="snap",
    )
    captured = capsys.readouterr()
    assert captured.err == "", "no prune-failure line was written to stderr"
    assert _contains_nested(log.keys_path) is False, "the prune dropped the nested line"
    keys_lines = _lines_in_file(log.keys_path)
    assert len(keys_lines) == 2, "the keys file holds the two written rows"
    keys_rows = [json.loads(line) for line in keys_lines]
    assert keys_rows[0] == first_row, "the first keys row is unchanged"
    assert keys_rows[1]["key_id"] == key_id, "the second keys row names the caller"
    assert keys_rows[1]["keys"] == second_keys, (
        "the second keys row holds the keys the second write was given"
    )
