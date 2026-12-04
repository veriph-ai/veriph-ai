"""Both logs survive a damaged file: a torn line, bad bytes, a bad row, a
failed rewrite.

These are unit tests on `beacon.call_log.CallLog` and
`beacon.lookup_service.LookupLog`, on real files, with no server and no tool.
Every item the two reviews found in the file handling is tested on each log.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from beacon.call_log import COUNT_LOG_DAYS, CallLog
from beacon.lookup_service import KEY_LOG_DAYS, LookupLog

#: A fixed clock, so a row's age is a number in the test rather than a wait.
NOW = datetime(2026, 11, 10, 12, 0, 0, tzinfo=UTC)


def _call_log(tmp_path) -> CallLog:
    return CallLog(tmp_path / "calls", clock=lambda: NOW.timestamp())


def _lookup_log(tmp_path) -> LookupLog:
    return LookupLog(tmp_path / "lookup", clock=lambda: NOW.timestamp())


def _write_call(log: CallLog, *, tool: str = "after", at: datetime = NOW) -> None:
    log.write(
        at=at, key_id="k", tool=tool, scopes=[], outcome="ok",
        duration_ms=1, counts={},
    )


def _write_lookup(log: LookupLog, *, key: str = "347 us 483") -> None:
    log.write(key_id="k", keys=[key], not_found=0, snapshot_id="s")


def _append(path: Path, text: str) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(text)


def _append_bytes(path: Path, data: bytes) -> None:
    with path.open("ab") as f:
        f.write(data)


# --------------------------------------------------------------------------
# A torn last line: the next append must not join its record to it
# --------------------------------------------------------------------------


def test_a_call_log_append_does_not_join_a_torn_last_line(tmp_path):
    log = _call_log(tmp_path)
    # A complete row that a crash left with no terminating newline.
    log.path.write_text(
        json.dumps({"at": NOW.isoformat(), "tool": "planted"}), encoding="utf-8"
    )
    _write_call(log, tool="after")
    assert [r["tool"] for r in log.rows()] == ["planted", "after"]
    # Both are complete lines on disk, and the log is still writable.
    lines = log.path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["tool"] for line in lines] == ["planted", "after"]


def test_a_lookup_log_append_does_not_join_a_torn_last_line(tmp_path):
    log = _lookup_log(tmp_path)
    for path in (log.counts_path, log.keys_path):
        path.write_text(
            json.dumps({"at": NOW.isoformat(), "key_id": "planted"}), encoding="utf-8"
        )
    _write_lookup(log, key="347 us 483")
    counts = log._rows(log.counts_path)
    keys = log._rows(log.keys_path)
    assert [row["key_id"] for row in counts] == ["planted", "k"]
    assert [row["key_id"] for row in keys] == ["planted", "k"]
    assert log.keys_today("k") == 1
    assert log._rows(log.keys_path)[-1]["keys"] == ["347 us 483"]


# --------------------------------------------------------------------------
# A line that is not UTF-8: skipped, never stops a read, prune or write
# --------------------------------------------------------------------------


def test_a_call_log_write_survives_a_line_that_is_not_utf8(tmp_path):
    log = _call_log(tmp_path)
    _append_bytes(log.path, b"\xff\xfe not utf-8\n")
    _write_call(log, tool="after")
    assert [r["tool"] for r in log.rows()] == ["after"]
    assert b"\xff" not in log.path.read_bytes(), "the prune dropped the bad line"
    # A second write and prune still work after the damage is gone.
    _write_call(log, tool="again")
    assert [r["tool"] for r in log.rows()] == ["after", "again"]


def test_a_lookup_log_write_and_quota_check_survive_a_line_that_is_not_utf8(tmp_path):
    log = _lookup_log(tmp_path)
    for path in (log.counts_path, log.keys_path):
        _append_bytes(path, b"\xff\xfe not utf-8\n")
    _write_lookup(log, key="347 us 483")
    assert log.keys_today("k") == 1
    assert "347 us 483" in log.keys_path.read_text(encoding="utf-8")
    for path in (log.counts_path, log.keys_path):
        assert b"\xff" not in path.read_bytes(), "the prune dropped the bad line"


# --------------------------------------------------------------------------
# Any other bad row in LookupLog: skip and prune it
# --------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [
    "not json at all",
    "[1, 2, 3]",                                # JSON, not an object
    '{"key_id": "no-at", "keys": 5}',           # no `at`
    '{"at": 12345, "keys": 1}',                 # `at` is not a string
    '{"at": "yesterday", "keys": 1}',           # `at` is not ISO 8601
    "",
])
def test_a_bad_lookup_log_row_never_stops_a_quota_check_or_a_write(
    tmp_path, bad
):
    log = _lookup_log(tmp_path)
    _write_lookup(log, key="before")
    _append(log.counts_path, bad + "\n")
    _append(log.keys_path, bad + "\n")
    # The quota check (the counts file) and the write both still work.
    assert log.keys_today("k") == 1
    _write_lookup(log, key="after")
    assert log.keys_today("k") == 2
    text = log.counts_path.read_text(encoding="utf-8")
    if bad:
        assert bad not in text, "the prune dropped the bad line"
    assert "before" not in text  # it is a key in the keys file, not counts
    assert [row["keys"] for row in log._rows(log.keys_path)] == [
        ["before"], ["after"],
    ]
    # A later prune still works on both files.
    log.prune()
    assert log.keys_today("k") == 2


# --------------------------------------------------------------------------
# The rewrite: temp file then rename; a failed temp write leaves the log alone
# --------------------------------------------------------------------------


def _fail_writes_to_temp(monkeypatch) -> None:
    """Make opening a `*.tmp` file for writing raise, as a full disk would.

    Every way in: `Path.open`; `os.open`, which the logs' temporary files go
    through since they are created with mode 0600 (MCP tidy 4b, R7); and the
    built-in `open`, which `open_private` uses on Windows, where it sets no mode.
    """
    import builtins
    import os

    import beacon.private_files as private_files

    real_open = Path.open
    real_os_open = os.open

    def failing_open(self, mode="r", *args, **kwargs):
        if self.name.endswith(".tmp") and "w" in mode:
            raise OSError("no space for the temporary file")
        return real_open(self, mode, *args, **kwargs)

    def failing_os_open(path, flags, *args, **kwargs):
        if str(path).endswith(".tmp") and flags & (os.O_WRONLY | os.O_RDWR):
            raise OSError("no space for the temporary file")
        return real_os_open(path, flags, *args, **kwargs)

    def failing_builtin_open(file, mode="r", *args, **kwargs):
        if str(file).endswith(".tmp") and any(c in mode for c in "wax+"):
            raise OSError("no space for the temporary file")
        return builtins.open(file, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", failing_open)
    monkeypatch.setattr(os, "open", failing_os_open)
    # A module global named `open` shadows the built-in for that module only.
    monkeypatch.setattr(private_files, "open", failing_builtin_open, raising=False)


def test_a_failed_call_log_rewrite_leaves_the_file_as_it_was(tmp_path, monkeypatch):
    log = _call_log(tmp_path)
    _write_call(log, tool="keep")
    expired = (NOW - timedelta(days=COUNT_LOG_DAYS + 1)).isoformat()
    _append(log.path, json.dumps({"at": expired, "tool": "expired"}) + "\n")
    before = log.path.read_bytes()

    _fail_writes_to_temp(monkeypatch)
    with pytest.raises(OSError):
        log.prune()

    assert log.path.read_bytes() == before, "the log is exactly as it was"
    assert not (log.path.parent / (log.path.name + ".tmp")).exists()


def test_a_failed_lookup_log_rewrite_leaves_the_files_as_they_were(tmp_path, monkeypatch):
    log = _lookup_log(tmp_path)
    _write_lookup(log, key="347 us 483")
    expired = (NOW - timedelta(days=max(KEY_LOG_DAYS, COUNT_LOG_DAYS) + 1)).isoformat()
    _append(log.keys_path, json.dumps({"at": expired, "key_id": "k", "keys": []}) + "\n")
    _append(log.counts_path, json.dumps({"at": expired, "key_id": "k", "keys": 1}) + "\n")
    before_keys = log.keys_path.read_bytes()
    before_counts = log.counts_path.read_bytes()

    _fail_writes_to_temp(monkeypatch)
    with pytest.raises(OSError):
        log.prune()

    assert log.keys_path.read_bytes() == before_keys
    assert log.counts_path.read_bytes() == before_counts
    assert not (log.keys_path.parent / (log.keys_path.name + ".tmp")).exists()
    assert not (log.counts_path.parent / (log.counts_path.name + ".tmp")).exists()
