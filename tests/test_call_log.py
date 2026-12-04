"""The call log itself: one complete record per write, 30-day prune, bad lines.

These are unit tests on `beacon.call_log.CallLog`, with no server and no tool.
The server's use of it is in `test_mcp_call_records.py`.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from beacon.call_log import COUNT_LOG_DAYS, CallLog
from beacon.lookup_service import COUNT_LOG_DAYS as LOOKUP_COUNT_DAYS

#: A fixed clock, so a row's age is a number in the test rather than a wait.
NOW = datetime(2026, 11, 10, 12, 0, 0, tzinfo=UTC)


def _log(tmp_path, *, now: datetime = NOW) -> CallLog:
    return CallLog(tmp_path / "calls", clock=lambda: now.timestamp())


def _record(log: CallLog, *, at: datetime | None = None, **overrides) -> None:
    fields = {
        "at": at or NOW,
        "key_id": "https://auth.example#alice",
        "tool": "verify_citations",
        "scopes": ["beacon.lookup"],
        "outcome": "ok",
        "duration_ms": 7,
        "counts": {},
    }
    fields.update(overrides)
    log.write(**fields)


def _lines(log: CallLog) -> list[str]:
    return log.path.read_text(encoding="utf-8").splitlines()


def test_the_record_has_exactly_the_seven_fields_and_their_types(tmp_path):
    log = _log(tmp_path)
    _record(log, scopes=["b", "a"], counts={"keys": 2, "not_found": 1})
    [record] = [json.loads(line) for line in _lines(log)]
    assert set(record) == {
        "at", "key_id", "tool", "scopes", "outcome", "duration_ms", "counts",
    }
    assert record["at"] == NOW.isoformat()
    assert record["key_id"] == "https://auth.example#alice"
    assert record["tool"] == "verify_citations"
    assert record["scopes"] == ["a", "b"], "scopes are sorted"
    assert record["outcome"] == "ok"
    assert isinstance(record["duration_ms"], int) and record["duration_ms"] >= 0
    assert record["counts"] == {"keys": 2, "not_found": 1}
    assert all(isinstance(v, int) for v in record["counts"].values())
    # The timestamp parses and is UTC, so a prune can compare it.
    parsed = datetime.fromisoformat(record["at"])
    assert parsed.tzinfo is not None and parsed.utcoffset() == timedelta(0)


def test_each_write_appends_one_complete_line(tmp_path):
    log = _log(tmp_path)
    for i in range(3):
        _record(log, tool=f"tool_{i}")
    lines = _lines(log)
    assert len(lines) == 3
    for line in lines:
        json.loads(line)  # every line is complete and parses
    assert [json.loads(line)["tool"] for line in lines] == [
        "tool_0", "tool_1", "tool_2",
    ]


def test_write_stamps_the_clock_when_no_start_is_given(tmp_path):
    """The class is usable on its own: no `at` means the clock's now."""
    log = _log(tmp_path)
    log.write(key_id="k", tool="t", scopes=[], outcome="ok",
              duration_ms=0, counts={})
    assert log.rows()[0]["at"] == NOW.isoformat()


def test_an_iso_string_start_is_accepted_as_given(tmp_path):
    log = _log(tmp_path)
    log.write(at="2026-11-10T12:00:00+00:00", key_id="k", tool="t",
              scopes=[], outcome="ok", duration_ms=0, counts={})
    assert log.rows()[0]["at"] == "2026-11-10T12:00:00+00:00"


def test_the_record_is_written_with_one_write_call(tmp_path, monkeypatch):
    """A record is never half a line: the whole line goes in one write."""
    import beacon.call_log as call_log_module

    log = _log(tmp_path)
    writes: list[str] = []
    # The append opens its file with `open_private` (MCP tidy 4b, R7), so the spy
    # wraps that and not `Path.open`.
    real_open = call_log_module.open_private

    class _Spy:
        def __init__(self, handle):
            self._handle = handle

        def write(self, data):
            writes.append(data)
            return self._handle.write(data)

        def __getattr__(self, name):
            return getattr(self._handle, name)

        def __enter__(self):
            self._handle.__enter__()
            return self

        def __exit__(self, *exc):
            return self._handle.__exit__(*exc)

    def spy_open(path, mode="a", *args, **kwargs):
        handle = real_open(path, mode, *args, **kwargs)
        return _Spy(handle) if "a" in mode else handle

    monkeypatch.setattr(call_log_module, "open_private", spy_open)
    _record(log)
    assert len(writes) == 1, writes
    assert writes[0].count("\n") == 1 and writes[0].endswith("\n")
    json.loads(writes[0])


def test_the_count_of_days_is_the_lookup_logs_count_not_a_new_number():
    assert COUNT_LOG_DAYS == LOOKUP_COUNT_DAYS == 30


def test_a_write_prunes_rows_older_than_the_retention(tmp_path):
    log = _log(tmp_path)
    old = NOW - timedelta(days=COUNT_LOG_DAYS, seconds=1)
    fresh = NOW - timedelta(days=COUNT_LOG_DAYS) + timedelta(seconds=1)
    _record(log, at=old, tool="old")
    _record(log, at=fresh, tool="fresh")
    assert [r["tool"] for r in log.rows()] == ["fresh"]
    _record(log, tool="new")
    assert [r["tool"] for r in log.rows()] == ["fresh", "new"]


@pytest.mark.parametrize("bad", [
    "not json at all",
    "[1, 2, 3]",                       # JSON, not an object
    '{"tool": "no-at"}',                # no `at`
    '{"at": 12345}',                    # `at` is not a string
    '{"at": "yesterday"}',              # `at` is not ISO 8601
    '{"at": "2020-01-01T00:00:00"}',    # naive ISO; parseable, read as UTC
    "",
])
def test_one_bad_line_never_stops_later_writes_or_prunes(tmp_path, bad):
    """The requirement: keep the good rows, drop or keep the bad one, but
    never stop recording because of it."""
    log = _log(tmp_path)
    _record(log, at=NOW - timedelta(days=COUNT_LOG_DAYS + 5), tool="expired")
    with log.path.open("a", encoding="utf-8") as f:
        f.write(bad + "\n")
    _record(log, tool="after")
    lines = _lines(log)
    assert json.loads(lines[-1])["tool"] == "after"
    assert log.rows()[-1]["tool"] == "after"
    # A second write and prune still work after the file has been cleaned.
    _record(log, tool="again")
    assert [r["tool"] for r in log.rows()] == ["after", "again"]


def test_a_bad_line_leaves_the_good_rows_and_is_dropped_by_the_prune(tmp_path):
    log = _log(tmp_path)
    _record(log, tool="good")
    with log.path.open("a", encoding="utf-8") as f:
        f.write("{broken\n")
    _record(log, tool="second")
    text = log.path.read_text(encoding="utf-8")
    assert "{broken" not in text, "the prune dropped the bad line"
    assert [r["tool"] for r in log.rows()] == ["good", "second"]


def test_the_file_is_named_calls_jsonl_in_the_named_directory(tmp_path):
    log = _log(tmp_path)
    assert log.path == tmp_path / "calls" / "calls.jsonl"
    _record(log)
    assert log.path.exists()


def test_an_expired_row_is_dropped_even_when_a_bad_line_sits_beside_it(tmp_path):
    """The bad line must not shield an expired row from the prune."""
    log = _log(tmp_path)
    _record(log, at=NOW - timedelta(days=COUNT_LOG_DAYS + 1), tool="expired")
    with log.path.open("a", encoding="utf-8") as f:
        f.write("garbage\n")
    log.prune()
    assert _lines(log) == []
