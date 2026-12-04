"""One record per tool call: who called what, when, with what outcome and how long.

This is the call log `mcp_server` writes for every tool it serves, in the
style of `LookupLog` (lookup_service.py), and it prunes by the same 30 days
(`COUNT_LOG_DAYS`, imported from there — this module adds no number of its
own). A prune drops a record whose `at` (the time the call started) is more
than 30 days before now by this host's clock. Only `write` and `prune()`
prune, not a timer, so older records can stay; a prune that fails leaves them
in place and may leave no trace.

What a record holds, and nothing else:

  at            the time the call started, ISO 8601 in UTC
  key_id        the caller's verified identity, a reserved transport identity,
                or null when authentication is configured and no verified
                token is present
  tool          the tool's registered name
  scopes        the verified token's scopes, sorted; [] when there is no token
  outcome       "ok", "refused" or "error"
  duration_ms   a non-negative integer
  counts        for lookup_citations, {"keys": n, "not_found": m} when the
                call is answered and {} when it is refused; {} otherwise

🔐 No argument value, no part of a result, and no credential is ever written.
The caller's identity is the verified token's subject (`<iss>#<sub>`, or
`<iss>#<client_id>` when the token has no `sub`), never
the token itself.

⚠️ Two calls at once ON ONE HOST, IN THIS PROCESS OR ANOTHER PROCESS, are
serialised. Each write — the append and the prune together — and each
`prune()` holds an exclusive lock (`beacon.file_lock`) on `calls.jsonl.lock` in this
directory, so a second writer on this host waits for the first instead of
pruning a file the first has already read. The prune's `os.replace` is atomic,
so a reader (`rows`) sees either the old file or the new one; readers take no
lock and may still see a row that the next prune drops as expired. The fixed
temporary name is safe because one writer at a time reaches it. The log is a
record, not a ledger, and the prune rewrites the whole file under the lock: its
cost grows with the number of rows.

What STAYS uncovered: a writer on ANOTHER HOST over a network file system,
where `flock` may not reach — two hosts can both hold "the" lock and one
prune's rename can still drop a row the other appended. And the sibling
`LookupLog` (lookup_service.py) serialises its writes the same way, but its
daily quota check (`keys_today`) runs OUTSIDE the lock. Two calls can both pass
the check before either writes, so with two calls at once a caller can exceed
the cap by at most the smaller request; with N processes sharing one lookup
log, by up to (N−1) requests of at most `MAX_KEYS` (500) keys each. Inside one
server process the check and the write run with no `await` between them, so
that gap needs several processes. This class has no quota, so the gap is the
lookup log's.
"""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

from beacon.file_lock import exclusive, replace_with_retry
from beacon.lookup_service import COUNT_LOG_DAYS, _stderr_line
from beacon.private_files import keep_mode, make_dirs, open_private

__all__ = ["CallLog", "COUNT_LOG_DAYS"]


def _parse_row(line: str) -> tuple[dict[str, Any], datetime] | None:
    """The row and its valid `at`, or None when the line is not a usable row.

    A line that is not JSON, is not an object, has no string `at`, has an
    `at` ISO 8601 cannot parse, or is too deeply nested for `json.loads` to
    parse is not a record: one planted bad line must never make every later
    prune or write raise.
    """
    try:
        row = json.loads(line)
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(row, dict):
        return None
    at = row.get("at")
    if not isinstance(at, str):
        return None
    try:
        parsed = datetime.fromisoformat(at)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        # A hand-written `at` with no zone is read as UTC; records this class
        # writes always carry one. Without this the comparison with the
        # aware cutoff raises and one bad line stops the prune.
        parsed = parsed.replace(tzinfo=UTC)
    return row, parsed


def _read_lines(path: Path) -> list[str | None]:
    """Every line in `path`, with None for a line that is not valid UTF-8.

    The file is read as bytes and each line is decoded on its own: one
    undecodable byte must not stop a read, a prune, or a write that follows it.
    A `None` is a line that is not a usable row.
    """
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return []
    out: list[str | None] = []
    for raw in data.splitlines():
        try:
            out.append(raw.decode("utf-8"))
        except UnicodeDecodeError:
            out.append(None)
    return out


def _append_line(path: Path, line: str) -> None:
    """Append `line`, first ending a torn last line when the file can be read.

    A crash during an append can leave a line with no terminating newline.
    Appending straight onto it would glue the new record to the torn one and
    the pair would be read as one bad line. A newline is written first when the
    file can be read, is not empty, and does not end with one; when the file
    cannot be read, none is written and the two can join. The record itself
    goes in one write.
    """
    prefix = ""
    try:
        with path.open("rb") as f:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                prefix = "\n"
    except (FileNotFoundError, OSError):
        # No file, an empty one, or one that cannot be read: no torn line is
        # assumed.
        prefix = ""
    with open_private(path, "a", encoding="utf-8") as f:
        f.write(prefix + line)


def _rewrite(path: Path, lines: Sequence[str]) -> None:
    """Replace `path` with `lines`, atomically.

    The kept rows go to a temporary file in the same directory and that file
    is renamed over the log. A crash while the temporary file is being written
    leaves the log exactly as it was; `write_text` on the log could leave it
    truncated. A failure here re-raises, after trying to remove the temporary
    file; if that removal fails (the name is a directory, for example), the
    temporary file or directory stays.
    """
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open_private(tmp, "w", encoding="utf-8") as f:
            f.write("".join(line + "\n" for line in lines))
            f.flush()
            os.fsync(f.fileno())
        keep_mode(tmp, path)
        replace_with_retry(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


#: The lock file, in the log's own directory. One lock covers the whole file:
#: a write appends and prunes under it, and a `prune()` call takes it too.
_LOCK_NAME = "calls.jsonl.lock"


class CallLog:
    """Call records in `calls.jsonl`, pruned by COUNT_LOG_DAYS (module docstring).

    Each write and each prune holds `calls.jsonl.lock` for the whole
    append-and-prune, so two writers in this process (or another process on
    this host) cannot lose each other's rows in the prune. `rows` takes no
    lock; `os.replace` makes a reader see the old file or the new one.
    `write` takes the lock on the thread that calls it, which for this server
    is the event loop's: while another process holds the lock, every request
    on this server waits.

    A prune that fails with an `Exception` after the record was appended is
    not raised: `write` returns, so the tool's answer and the written row both
    stand, and it puts one line on stderr naming the exception's type when
    stderr can be written. While the prune keeps failing, records older than
    the keep period stay in the file; each write says so on stderr when stderr
    can be written, and nothing says so when it cannot.
    """

    def __init__(self, directory: str | Path, *, clock: Callable[[], float] = time.time) -> None:
        self._dir = Path(directory)
        make_dirs(self._dir)
        self._clock = clock
        self.path = self._dir / "calls.jsonl"

    def now(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), tz=UTC)

    @contextmanager
    def _lock(self) -> Iterator[None]:
        """Hold an exclusive lock on this log for one write or prune.

        `exclusive` opens the lock file anew each time, so a second call in
        this process blocks exactly as another process would. A caller that
        already holds it must NOT call `prune()`, which would take it again and
        block forever: `write` calls `_prune_locked` instead.
        """
        make_dirs(self._dir)
        with exclusive(self._dir / _LOCK_NAME):
            yield

    def write(
        self,
        *,
        at: datetime | str | None = None,
        key_id: str | None,
        tool: str,
        scopes: Sequence[str],
        outcome: str,
        duration_ms: int,
        counts: Mapping[str, int],
    ) -> None:
        """Append one record, then prune, holding the log's lock throughout.

        `at` is the time the call started; when it is omitted the clock's now is
        used. The record is serialised first and appended in one `write` call.
        A reader takes no lock and can see part of a line while it is being
        written; it skips that line like any line that is not a row. A torn last
        line is terminated first when the file can be read; when it cannot, the
        new record can be joined to the torn line and lost. The prune is
        `_prune_locked`, not `prune`: the lock is already held, and taking it
        again in this thread would block forever.

        A failed append is raised. The record was then not written, or only
        part of it was: readers skip a partial line, and the next prune that
        succeeds drops it. An error raised after the whole line landed leaves a
        usable record, although `write` raised. A prune that fails with an
        `Exception` after a successful append is NOT raised: the write returns,
        and one line naming only the exception's type goes to stderr when stderr
        can be written. A stderr that cannot be written does not make this raise
        either.
        """
        if at is None:
            at_text = self.now().isoformat()
        elif isinstance(at, datetime):
            at_text = at.astimezone(UTC).isoformat()
        else:
            at_text = str(at)
        record = {
            "at": at_text,
            "key_id": key_id,
            "tool": tool,
            "scopes": sorted(str(scope) for scope in scopes),
            "outcome": outcome,
            "duration_ms": max(0, int(duration_ms)),
            "counts": {str(k): int(v) for k, v in counts.items()},
        }
        with self._lock():
            _append_line(self.path, json.dumps(record) + "\n")
            try:
                self._prune_locked()
            except Exception as exc:
                # The record is in the file; only the prune failed. Name the
                # exception's TYPE, never its text, which can quote a value.
                _stderr_line(
                    "call log prune failed after the record was written: "
                    f"{type(exc).__name__}"
                )

    def rows(self) -> list[dict[str, Any]]:
        """The usable rows currently in the file. Malformed lines are skipped."""
        out = []
        for line in _read_lines(self.path):
            parsed = _parse_row(line) if line is not None else None
            if parsed is not None:
                out.append(parsed[0])
        return out

    def prune(self) -> None:
        """Drop rows older than COUNT_LOG_DAYS, and any line that is not a row."""
        with self._lock():
            self._prune_locked()

    def _prune_locked(self) -> None:
        """The prune body. The caller holds the lock."""
        self._keep(self.path, self.now() - timedelta(days=COUNT_LOG_DAYS))

    def _keep(self, path: Path, cutoff: datetime) -> None:
        if not path.exists():
            return
        kept: list[str] = []
        changed = False
        for line in _read_lines(path):
            parsed = _parse_row(line) if line is not None else None
            if parsed is None or parsed[1] < cutoff:
                changed = True
                continue
            kept.append(line)
        if changed:
            _rewrite(path, kept)
