"""The tidy round: what `LookupLog.write` leaves when one append fails, and the
`mcp` version its texts name.

Item 5 uses a real `LookupLog` in `tmp_path` and makes an append fail by
putting a directory where one of its files belongs.

Item 6 reads the installed version from the metadata and `mcp_server.py`'s text
from the file. This module deliberately imports NOTHING from
`beacon.mcp_server`, for the reason `tests/test_mcp_dependency_pin.py` gives in
its docstring: a broken install would fail that import at collection, so the
version assertion could never run. `beacon.lookup_service` does not import the
server.

No test here opens a socket, and every file it writes is under `tmp_path`.
"""

from __future__ import annotations

import importlib.metadata
import os
import re
from pathlib import Path

import pytest

from beacon.lookup_service import LookupLog

#: A fixed POSIX time, so the write and `keys_today` read the same day even
#: across midnight UTC: 2025-06-15T15:06:40Z.
# Opening a folder for writing raises IsADirectoryError on macOS and Linux and
# PermissionError on Windows. The product names the class it got, so the
# expectation follows the platform.
DIR_OPEN_ERROR = PermissionError if os.name == "nt" else IsADirectoryError

FIXED_CLOCK_SECONDS = 1_750_000_000.0

MCP_SERVER = Path(__file__).resolve().parents[1] / "src" / "beacon" / "mcp_server.py"
VERSION_TEXT = re.compile(r"\bmcp (\d+\.\d+\.\d+)")


def _fixed_clock() -> float:
    return FIXED_CLOCK_SECONDS


def test_lookup_log_write_raises_and_writes_no_keys_row_when_the_counts_append_fails(
    tmp_path,
):
    log = LookupLog(tmp_path / "counts-fail", clock=_fixed_clock)
    key_id = "tidy-lookup-counts-fail-1a2b"
    keys = ["tidy-key-alpha-7c1d", "tidy-key-beta-9e2f", "tidy-key-gamma-3a4b"]
    log.counts_path.mkdir()

    with pytest.raises(DIR_OPEN_ERROR):
        log.write(key_id=key_id, keys=keys, not_found=0, snapshot_id=None)

    rows = log._rows(log.keys_path)
    assert [row for row in rows if row.get("key_id") == key_id] == [], rows


def test_lookup_log_write_raises_and_keeps_its_counts_row_when_the_keys_append_fails(
    tmp_path,
):
    log = LookupLog(tmp_path / "keys-fail", clock=_fixed_clock)
    key_id = "tidy-lookup-keys-fail-5c6d"
    keys = ["tidy-key-delta-8e9f", "tidy-key-epsilon-2a3b", "tidy-key-zeta-4c5d"]
    log.keys_path.mkdir()

    with pytest.raises(DIR_OPEN_ERROR):
        log.write(key_id=key_id, keys=keys, not_found=0, snapshot_id=None)

    rows = [
        row for row in log._rows(log.counts_path) if row.get("key_id") == key_id
    ]
    assert len(rows) == 1, rows
    assert rows[0].get("keys") == len(keys), rows
    assert log.keys_today(key_id) == len(keys)


def test_every_mcp_version_text_in_the_server_names_the_installed_version():
    installed = importlib.metadata.version("mcp")
    source = MCP_SERVER.read_text(encoding="utf-8")
    named = VERSION_TEXT.findall(source)
    distinct = sorted(set(named))

    assert len(named) >= 4, (
        f"mcp_server.py should hold at least four `mcp X.Y.Z` texts; it holds "
        f"{len(named)} ({distinct}); installed mcp is {installed}"
    )
    wrong = sorted({version for version in named if version != installed})
    assert not wrong, (
        f"mcp_server.py names version(s) {wrong} but the installed mcp is "
        f"{installed}; the texts name {distinct}"
    )
    assert installed == "2.3.0", (
        f"the installed mcp is {installed}, but mcp_server.py's texts were "
        f"checked against 2.3.0 only; the texts name {distinct}"
    )
