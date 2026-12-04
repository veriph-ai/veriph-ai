"""Choose the audit log a verification record may write, and vet it.

`provenance.AuditLog` appends records to a JSONL chain. This module is the gate
in front of it: a run that writes a record must use a fresh, empty log, and may
only trust a log whose lines match the chain entry for entry and whose first
entry starts at the genesis hash.

Nothing here opens a log for reading or writing; status is read with `lstat`
only, so choosing and checking leave the filesystem untouched.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any, NoReturn

__all__ = ["RecordLogRefused", "choose_log", "check_log", "check_chain"]

_LEDGER_SUFFIX = ".audit.jsonl"
_GENESIS_HASH = "0" * 64


class RecordLogRefused(ValueError):
    """A log may not be used for this record.

    The message names the log and nothing else: no line content and no chain
    content ever reaches it, so refusing cannot leak the record's data.
    """


class _DuplicateKeyError(ValueError):
    """A JSON object carried the same key twice."""


def _escaped_name(log: object) -> str:
    """The log's path as a one-line literal with control characters escaped."""
    try:
        raw: str | bytes = os.fspath(log)  # type: ignore[arg-type]
    except TypeError:
        raw = str(log)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "backslashreplace")
    return repr(raw)


def _refuse(log: object) -> NoReturn:
    """Raise RecordLogRefused with no cause and no context.

    Call this only outside an ``except`` block: the interpreter attaches the
    handled exception to ``__context__`` when a raise happens while one is
    active, so every caller converts failures to a flag first and raises here
    afterwards.
    """
    exc = RecordLogRefused(f"record log refused: {_escaped_name(log)}")
    exc.__cause__ = None
    exc.__context__ = None
    raise exc


def choose_log(record: str | os.PathLike[str], env: str | None) -> Path:
    """Return the log path for a record.

    An explicit, non-empty environment override is returned exactly as given:
    no expansion, no stripping, no making it absolute. Otherwise the record
    path is made absolute and collapsed as text (``.``, ``..`` and doubled
    slashes), symlinks are left alone, and ``.audit.jsonl`` is appended to the
    file name.
    """
    if env is not None and env != "":
        return Path(env)
    absolute = os.path.abspath(os.fsdecode(os.fspath(record)))
    # POSIX textual normalization keeps a leading "//"; this module's contract
    # is that doubled slashes are collapsed, so collapse that one too.
    if absolute.startswith("//"):
        absolute = "/" + absolute.lstrip("/")
    return Path(absolute + _LEDGER_SUFFIX)


def _a_file_is_on_the_path(log: str | os.PathLike[str]) -> bool:
    """True when the nearest existing parent of a missing `log` is not a folder.

    POSIX reports a file on the path as NotADirectoryError, which `check_log` refuses.
    Windows reports FileNotFoundError, as for a plain missing file, so the path is
    walked up to the first part that exists (Windows run 2). `stat` follows links, so a
    linked folder counts as a folder; a part whose status cannot be read counts as not.
    """
    p = os.path.dirname(os.path.abspath(os.fspath(log)))
    while True:
        try:
            return not stat.S_ISDIR(os.stat(p).st_mode)
        except FileNotFoundError:
            up = os.path.dirname(p)
            if up == p:
                return False
            p = up
        except OSError:
            return True


def check_log(log: str | os.PathLike[str], default: bool) -> None:
    """Accept the log at `log`, or raise RecordLogRefused.

    Only the file status is consulted, via `lstat`: nothing is opened, created
    or modified. A missing path is accepted. With `default` true anything that
    exists is refused; otherwise only an empty regular file is accepted. A
    symlink (dangling included), directory, FIFO, non-empty file, or any path
    whose status cannot be read is refused.
    """
    try:
        status = os.lstat(os.fspath(log))
    except FileNotFoundError:
        if _a_file_is_on_the_path(log):
            _refuse(log)
        return None
    except Exception:
        ok = False
    else:
        if default:
            ok = False
        else:
            ok = stat.S_ISREG(status.st_mode) and status.st_size == 0
    if not ok:
        _refuse(log)
    return None


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise _DuplicateKeyError(key)
        obj[key] = value
    return obj


def _parse_entry(line: object) -> Any:
    if not isinstance(line, str):
        raise TypeError("chain entry is not a string")
    return json.loads(line, object_pairs_hook=_no_duplicate_keys)


def _same(left: Any, right: Any) -> bool:
    """Deep equality that keeps JSON's scalar types apart.

    ``1``, ``1.0`` and ``true`` parse to int, float and bool respectively;
    Python considers them equal, so the exact types are compared first. Object
    key order and JSON whitespace are already irrelevant after parsing.
    """
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        if left.keys() != right.keys():
            return False
        return all(_same(left[key], right[key]) for key in left)
    if isinstance(left, list):
        if len(left) != len(right):
            return False
        return all(_same(a, b) for a, b in zip(left, right))
    return bool(left == right)


def _is_genesis(obj: dict[str, Any]) -> bool:
    value = obj.get("prev_hash")
    return isinstance(value, str) and value == _GENESIS_HASH


def _chain_matches(log_lines: object, chain_lines: object) -> bool:
    count = len(log_lines)  # type: ignore[arg-type]
    if count == 0 or count != len(chain_lines):  # type: ignore[arg-type]
        return False
    logs = [_parse_entry(line) for line in log_lines]  # type: ignore[union-attr]
    chains = [_parse_entry(line) for line in chain_lines]  # type: ignore[union-attr]
    if not all(isinstance(obj, dict) for obj in logs + chains):
        return False
    if not all(_is_genesis(obj) for obj in (logs[0], chains[0])):
        return False
    return all(_same(a, b) for a, b in zip(logs, chains))


def check_chain(
    log: str | os.PathLike[str],
    log_lines: list[str],
    chain_lines: list[str],
) -> None:
    """Accept two chain renderings that agree, or raise RecordLogRefused.

    The lists must be non-empty, of equal length, and hold one JSON object per
    entry; the objects must match entry by entry (key order and spacing
    ignored, JSON scalar types kept distinct) and the first must name the
    genesis hash as ``prev_hash``. Every other input is refused rather than
    raising anything else, including a blank entry, a duplicated key, an entry
    that is not a string, and malformed JSON. No entry is ever printed.
    """
    try:
        ok = _chain_matches(log_lines, chain_lines)
    except Exception:
        ok = False
    if not ok:
        _refuse(log)
    return None
