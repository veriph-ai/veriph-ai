"""The D lookup endpoint: citation keys in, store facts out, no opinion text.

Unshipped paths only, and no verification record is written for a check that
used a remote lookup until the record line lands after launch. (This module's
own lookup log is written for each answered lookup.)

- One store, citation-only input enforced HERE, a snapshot id per response.
- No opinion body leaves. This module reads `opinion_text` and
  `opinion_texts` only to compute the Decided-line year and whether text exists,
  as the local path does, and reads `printed_caption_heads` only to cut each into
  its two caption sides, which it sends capped at 199 characters.
- A prune drops a keys row more than 7 days old by this host's clock, and
  a counts row more than 30 days old. Only `write` and `prune()` prune, not a
  timer, so older rows can stay; a prune that fails leaves them in place and
  may leave no trace. No per-key answer is logged. The counts file holds the
  time, the caller's identity, the number of keys and of distinct keys, how
  many were not found, and the snapshot id; the keys file holds the time, the
  identity and the keys.

🔑 The request carries canonical keys only (`local_store.canonical_key`), never a
case name. The local path passes the brief's own caption into `resolve`
(`asserted_name`), so a name on the wire would be brief text. The server
returns every decision that claims the key and the client compares names
itself, which is the comparison the local path makes, on the same candidates.

🔐 Authentication is not this module's job and does not change what it keeps:
this service records the caller's `key_id`, and the caller decides what that
is. `mcp_server.lookup_citations` supplies the shared
`loopback-unauthenticated` identity when the server was started without auth,
and the verified access token's subject when auth is configured (the
resource-server half of OAuth lives in `mcp_auth.py` and `mcp_server.py`).
The prune periods of the key log (7 days) and the counts (30 days) do not
depend on authentication, and, when authentication is configured, a caller
without a verified token is refused before this service is reached.

⚠️ Not built here: deployment beyond loopback, key issuance, alert
thresholds. "Built" does not mean D is available to anyone.
"""

from __future__ import annotations

import json
import re
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

from beacon.checks.citation_existence import _printed_sides
from beacon.groundtruth.courtlistener import (
    MAX_CLAIMANTS_FOR_DISAMBIGUATION,
    decided_from_texts,
)
from beacon.groundtruth.local_store import (
    LocalOpinionStore,
    snapshot_manifest,
)
from beacon.groundtruth.lookup_keys import MAX_KEY_CHARS, key_problem

MAX_KEYS = 500
#: The corpus's largest page carries 400 decisions (courtlistener.py, the cap
#: comment). Above this a key is answered `too_many_claimants`, which the client
#: reads as unreachable, never as not found.
MAX_CLAIMANTS = 500
KEY_LOG_DAYS = 7
COUNT_LOG_DAYS = 30
DEFAULT_DAILY_KEY_CAP = 20_000
#: The printed caption travels as its two SIDES only, each capped here, never
#: the opinion body.
CAPTION_SIDE_CHARS = 199


def _stderr_line(text: str) -> None:
    """Write `text` and a newline to `sys.stderr` when there is one. Never raises.

    When the write or the flush fails, or is interrupted (a KeyboardInterrupt
    included), that is dropped and the line may be lost.
    """
    try:
        stream = sys.stderr
        if stream is not None:
            stream.write(text + "\n")
            stream.flush()
    except BaseException:
        pass


class LookupRefused(Exception):
    """The whole request is refused. The reason names an index, never content."""


def validate_keys(keys: object) -> list[str]:
    """The request's keys, or LookupRefused for the whole request (fail closed).

    Each key must be in `lookup_keys`' grammar, the one the client checks before
    it sends, so an honest client never has a batch refused for one key.
    """
    if not isinstance(keys, list):
        raise LookupRefused("keys must be a list of strings")
    if len(keys) > MAX_KEYS:
        raise LookupRefused(f"{len(keys)} keys sent; at most {MAX_KEYS} per request")
    for i, key in enumerate(keys):
        problem = key_problem(key)
        if problem is not None:
            raise LookupRefused(f"key {i}: {problem}")
    return list(keys)


#: A printed caption is mostly layout: Brunotte's second side is 252 characters,
#: about 190 of them spaces. The caption rule reads a run of 8 or more as a
#: column gap (`_PC_GAP_RE`) and never counts past 8, so a longer run is cut to 8
#: before the cap. Without this the cap drops that side's rescue.
_LONG_RUN_RE = re.compile(r"[ \t]{9,}")


def _squeeze(side: str) -> str:
    return _LONG_RUN_RE.sub(" " * 8, side)[:CAPTION_SIDE_CHARS]


def _cluster_facts(store: LocalOpinionStore, cluster_id: int) -> dict[str, Any]:
    """What the local path reads about one cluster, computed here, with no text.

    Mirrors `CourtListenerSource._resolve_local` field by field: the same calls,
    the same exception handling, so a remote answer equals a local one.
    """
    try:
        year_evidence = store.year_evidence(cluster_id)
    except Exception:
        year_evidence = None
    text = store.opinion_text(cluster_id)
    sub_error: Exception | None = None
    try:
        subs = store.opinion_texts(cluster_id)
    except Exception as exc:
        subs = []
        sub_error = exc
    decided_year, decided_line = decided_from_texts(text, subs, sub_error)
    try:
        siblings = store.sibling_clusters(cluster_id)
    except Exception:
        siblings = []
    sides = []
    for head in store.printed_caption_heads(cluster_id):
        cut = _printed_sides(head)
        sides.append(None if cut is None else [_squeeze(cut[0]), _squeeze(cut[1])])
    return {
        "caption_sides": sides,
        "year_evidence": year_evidence,
        "decided_year": decided_year,
        "decided_line": decided_line,
        "sibling_clusters": [[cid, name] for cid, name in siblings],
        "opinion_type": store.opinion_type(cluster_id) if text else None,
        "has_text": bool(text),
    }


def answer_key(store: LocalOpinionStore, key: str) -> dict[str, Any]:
    """One key's answer. Never carries an opinion's body; the printed caption
    travels as its two sides, each cut to 199 characters."""
    hit = store.resolve(key)
    if hit is None:
        return {"status": "not_found", "neighbourhood_count": store.neighbourhood_count(key)}
    claimants = store.claimants(key)
    if len(claimants) > MAX_CLAIMANTS:
        return {"status": "too_many_claimants"}
    # The local path reads cluster facts for the map's hit, or for the one
    # claimant a caption can switch it to (1 < n <= the cap). Nothing else.
    ids = [hit.cluster_id]
    if 1 < len(claimants) <= MAX_CLAIMANTS_FOR_DISAMBIGUATION:
        ids += [c.cluster_id for c in claimants if c.cluster_id != hit.cluster_id]
    return {
        "status": "resolved",
        "hit": asdict(hit),
        "claimants": [asdict(c) for c in claimants],
        "clusters": {str(cid): _cluster_facts(store, cid) for cid in ids},
    }


class LookupLog:
    """Counts pruned by 30 days; keys, in their own file, by 7. No per-key answer.

    A line that is not a usable row — not UTF-8, not JSON, not an object, or
    with no parseable string `at`, or too deeply nested for `json.loads` to
    parse — is skipped when the file is read and dropped by the next prune of
    that file that succeeds. One bad line must never stop a later write, a
    quota check, or a later `lookup_citations` call.

    Each write (both appends and the prune after them) and each `prune()` holds
    an exclusive lock (`beacon.file_lock`) on `lookup.lock`, the class's lock file in the
    log's own directory, so two writers in this process (or another process on
    this host) cannot lose each other's rows in the prune. `write` takes the
    lock on the thread that calls it, which for this server is the event loop's:
    while another process holds the lock, every request on this server waits.
    Readers take no lock. ⚠️ Two things stay uncovered: a writer on ANOTHER HOST
    over a network file system, where `flock` may not reach; and the quota check
    itself — `keys_today` runs before and outside `write`. Two calls can both
    pass the check before either writes, so with two calls at once a caller can
    exceed the cap by at most the smaller request; with N processes sharing one
    lookup log, by up to (N−1) requests of at most `MAX_KEYS` (500) keys each.
    Inside one server process the check and the write run with no `await`
    between them, so that gap needs several processes.

    A prune that fails with an `Exception` after the rows were appended is not
    raised: `write` returns, so both rows stand, and it puts one line on stderr
    naming the exception's type when stderr can be written. The keys file is
    pruned first, so a keys prune that fails leaves the counts file unpruned
    too. While the prune keeps failing, rows older than their file's period stay
    in each file whose prune failed or did not run; each write says so on
    stderr when stderr can be written, and nothing says so when it cannot.
    """

    #: The lock file, in the log's own directory, covering both of this log's
    #: files: a write appends and prunes under it, and `prune()` takes it too.
    _LOCK_NAME = "lookup.lock"

    def __init__(self, directory: str | Path, *, clock: Callable[[], float] = time.time) -> None:
        from beacon.private_files import make_dirs

        self._dir = Path(directory)
        make_dirs(self._dir)
        self._clock = clock
        self.counts_path = self._dir / "lookup-counts.jsonl"
        self.keys_path = self._dir / "lookup-keys.jsonl"

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), tz=UTC)

    @contextmanager
    def _lock(self) -> Iterator[None]:
        """Hold an exclusive lock on this log for one write or prune.

        `exclusive` opens the lock file anew each time, so a second call in
        this process blocks exactly as another process would. A caller that
        already holds it must NOT call `prune()`, which would take it again and
        block forever: `write` calls `_prune_locked` instead.
        """
        from beacon.file_lock import exclusive
        from beacon.private_files import make_dirs

        make_dirs(self._dir)
        with exclusive(self._dir / self._LOCK_NAME):
            yield

    def write(self, *, key_id: str, keys: list[str], not_found: int, snapshot_id: object) -> None:
        """Append both rows and prune, holding the log's lock throughout.

        The quota check is NOT part of this lock: it reads `keys_today` before
        `write` is reached, so two calls can both pass it before either writes.

        A failed append is raised. If the counts append fails, no keys row is
        written. If the counts append succeeds and the keys append fails, the
        counts row stays in its file and the caller's quota is charged for those
        keys, with no keys row; `handle` then raises, so the caller gets no
        answer. A failure part-way through an append can leave part of a line,
        which readers skip and the next prune that succeeds drops; an error
        raised after the whole line landed leaves a usable row, although
        `write` raised. A prune that fails with an `Exception` after both
        appends succeed is NOT raised: the write returns, and one line naming
        only the exception's type goes to stderr when stderr can be written. A
        stderr that cannot be written does not make this raise.
        """
        at = self._now().isoformat()
        with self._lock():
            self._append_line(self.counts_path, json.dumps({
                "at": at, "key_id": key_id, "keys": len(keys),
                "distinct": len(set(keys)), "not_found": not_found,
                "snapshot_id": snapshot_id,
            }) + "\n")
            self._append_line(self.keys_path, json.dumps(
                {"at": at, "key_id": key_id, "keys": keys}
            ) + "\n")
            try:
                self._prune_locked()
            except Exception as exc:
                # Both rows are in their files; only the prune failed. Name
                # the exception's TYPE, never its text.
                _stderr_line(
                    "lookup log prune failed after the rows were written: "
                    f"{type(exc).__name__}"
                )

    def keys_today(self, key_id: str) -> int:
        today = self._now().date().isoformat()
        total = 0
        for row in self._rows(self.counts_path):
            if row.get("key_id") == key_id and str(row.get("at", "")).startswith(today):
                try:
                    total += int(row.get("keys", 0))
                except (TypeError, ValueError):
                    # A count that is not a number is not usable; it does not
                    # stop the quota check. The next prune drops the line only
                    # if its `at` is bad, so this guard matters too.
                    continue
        return total

    def prune(self) -> None:
        with self._lock():
            self._prune_locked()

    def _prune_locked(self) -> None:
        """The prune body. The caller holds the lock."""
        now = self._now()
        self._keep(self.keys_path, now - timedelta(days=KEY_LOG_DAYS))
        self._keep(self.counts_path, now - timedelta(days=COUNT_LOG_DAYS))

    @staticmethod
    def _parse_row(line: str) -> tuple[dict[str, Any], datetime] | None:
        """The row and its valid `at`, or None when the line is not usable.

        A line too deeply nested for `json.loads` to parse is not a usable row.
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
            # A hand-written `at` with no zone is read as UTC; rows this class
            # writes always carry one. Without this the comparison with the
            # cutoff raises and one bad line stops the prune.
            parsed = parsed.replace(tzinfo=UTC)
        return row, parsed

    @staticmethod
    def _read_lines(path: Path) -> list[str | None]:
        """Every line in `path`, with None for a line that is not valid UTF-8.

        Read as bytes and decoded line by line: one undecodable byte must not
        stop the read, the prune, or the write that follows it.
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

    @staticmethod
    def _append_line(path: Path, line: str) -> None:
        """Append `line`, first ending a torn last line when the file can be read.

        A crash during an append can leave a line with no terminating newline;
        appending onto it would glue the new row to the torn one. A newline is
        written first when the file can be read, is not empty, and does not end
        with one; when the file cannot be read, none is written and the two can
        join.
        """
        import os

        prefix = ""
        try:
            with path.open("rb") as f:
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    prefix = "\n"
        except (FileNotFoundError, OSError):
            prefix = ""
        from beacon.private_files import open_private

        with open_private(path, "a", encoding="utf-8") as f:
            f.write(prefix + line)

    @staticmethod
    def _rewrite(path: Path, rows: list[dict[str, Any]]) -> None:
        """Replace `path` with `rows`, atomically: temp file, then rename.

        A crash while the temporary file is being written leaves the log as it
        was; writing the log in place could leave it truncated. A failure here
        re-raises, after trying to remove the temporary file; if that removal
        fails (the name is a directory, for example), the temporary file or
        directory stays.
        """
        import os

        tmp = path.with_name(path.name + ".tmp")
        try:
            from beacon.file_lock import replace_with_retry
            from beacon.private_files import keep_mode, open_private

            with open_private(tmp, "w", encoding="utf-8") as f:
                f.write("".join(json.dumps(row) + "\n" for row in rows))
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

    @classmethod
    def _rows(cls, path: Path) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for line in cls._read_lines(path):
            parsed = cls._parse_row(line) if line is not None else None
            if parsed is not None:
                out.append(parsed[0])
        return out

    def _keep(self, path: Path, cutoff: datetime) -> None:
        if not path.exists():
            return
        kept: list[dict[str, Any]] = []
        changed = False
        for line in self._read_lines(path):
            parsed = self._parse_row(line) if line is not None else None
            if parsed is None or parsed[1] < cutoff:
                changed = True
                continue
            kept.append(parsed[0])
        if changed:
            self._rewrite(path, kept)


class LookupService:
    """The handler. One read-only store, one log."""

    def __init__(
        self,
        store: LocalOpinionStore,
        *,
        log: LookupLog,
        daily_key_cap: int = DEFAULT_DAILY_KEY_CAP,
    ) -> None:
        self._store = store
        self._log = log
        self._cap = daily_key_cap

    def snapshot(self) -> dict[str, Any]:
        path = getattr(self._store, "_path", None)
        try:
            manifest = snapshot_manifest(path) if path is not None else {}
        except OSError:
            manifest = {}
        return {
            "snapshot_id": manifest.get("snapshot_id"),
            "snapshot_stale": manifest.get("stale", True),
        }

    def handle(self, keys: object, *, key_id: str) -> dict[str, Any]:
        """Answer a request, or return `{"refused": reason}` for the whole of it.

        A failure in the store or the log is raised.
        """
        try:
            valid = validate_keys(keys)
            if self._log.keys_today(key_id) + len(valid) > self._cap:
                raise LookupRefused(f"daily quota of {self._cap} keys reached for this key")
        except LookupRefused as exc:
            return {"refused": str(exc)}
        answers = [answer_key(self._store, k) for k in valid]
        snap = self.snapshot()
        self._log.write(
            key_id=key_id,
            keys=valid,
            not_found=sum(1 for a in answers if a["status"] == "not_found"),
            snapshot_id=snap["snapshot_id"],
        )
        return {**snap, "answers": answers}


__all__ = [
    "LookupLog",
    "LookupRefused",
    "LookupService",
    "MAX_KEYS",
    "MAX_KEY_CHARS",
    "answer_key",
    "validate_keys",
]
