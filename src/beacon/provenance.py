"""Append-only, hash-chained audit trail.

This is Property 3 of the verification layer: provenance preserved through the
pipeline. It is also the compliance artifact — EU AI Act Annex III classifies AI
used in the administration of justice as high-risk, and "show your work" is the
binding requirement.

Two properties matter more than durability — stated at their true strength:

1. TAMPER-APPARENT, NOT TAMPER-EVIDENT. Each record carries the hash of its
   predecessor, so accidental corruption, reordering, mid-chain deletion, and
   edits made without re-running Beacon's own hashing are detected, and
   `verify_chain()` will say where, including for a line that cannot be read as
   a record. This does NOT defend against the log's own
   writer, nor against any party with the source tree and write access to the
   file: the chain is an unkeyed SHA-256 chain, so such a party can rewrite
   history and re-seal it, drop trailing records undetectably (nothing commits
   to chain length or tip), or fabricate an entire trail from scratch (the
   genesis is anchored to nothing). Real tamper-evidence against the writer
   requires an external anchor or asymmetric signing where the verifier holds
   only the public key — a plain local HMAC would not help, because the writer
   holds the key. That is scoped as future work and deliberately NOT claimed
   here. Do not present this chain to a court or opposing counsel as proof the
   log was not altered by its custodian.

2. NO SHADOW STORE — BY CALLER DISCIPLINE. The audit trail records the *digest*
   of the text that was verified, never the text. Beacon receives content,
   verifies it, and disposes. Nothing structurally prevents a caller from
   putting text in `payload`, so this is a convention the callers in this
   repository follow, not a guarantee the type system enforces. Note also that
   the digest is unkeyed: a party holding both the audit file and a candidate
   document can confirm byte-exact whether that document was the one processed.

Other known limitations, recorded rather than hidden: `verify_chain()` does not
check that `recorded_at` timestamps are monotonic.

The v0 backend is JSONL. The record format is the contract; the storage engine
is not. Postgres slots in behind `AuditLog` without touching callers.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from beacon.file_lock import exclusive
from beacon.private_files import make_dirs, open_private

GENESIS_HASH = "0" * 64


class EventType(StrEnum):
    VERIFICATION_REQUESTED = "verification.requested"
    REQUEST_REFUSED = "request.refused"
    VERIFICATION_COMPLETED = "verification.completed"
    VERIFICATION_FAILED = "verification.failed"
    CHECK_EXECUTED = "check.executed"
    GROUND_TRUTH_RETRIEVED = "ground_truth.retrieved"
    GROUND_TRUTH_UNAVAILABLE = "ground_truth.unavailable"
    # Bypassing the gate is itself an auditable act, recorded with the operator
    # identity and stated reason.
    GATE_BYPASSED = "gate.bypassed"


class AuditRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    event_type: EventType
    recorded_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC)
    )
    correlation_id: str = Field(
        description="Ties every record produced by one verification together"
    )
    content_digest: str | None = Field(
        default=None,
        description="Digest of the verified text. Never the text itself.",
    )
    payload: dict[str, Any] = Field(default_factory=dict)
    prev_hash: str = GENESIS_HASH
    record_hash: str = ""

    def canonical_material(self) -> dict[str, Any]:
        """The ONE canonical form of this record, excluding `record_hash`.

        🔴 THIS EXISTS BECAUSE THE HASHER AND THE WRITER DISAGREED. `compute_hash`
        rendered `recorded_at` with `isoformat()` (`+00:00`) while the file was
        written by `model_dump_json()`, which renders it with a `Z` suffix. The
        bytes on disk and the bytes that were hashed differed in one field, so a
        third party running the format document's published procedure on an
        honest record got CHAIN BROKEN — an accusation of tampering against a
        record nobody had touched.

        ⚠️ No existing test could see it. `verify_chain()` rehashes from the
        OBJECT, never from the file, so the control that exists to detect a
        broken chain is structurally incapable of detecting a divergence between
        an object and its serialization.

        🔑 ONE function, called at the hash site AND the write site. Two
        functions that happen to agree is the arrangement that just failed; the
        point is a single path that CANNOT disagree.
        """
        return {
            "event_id": self.event_id,
            "event_type": str(self.event_type),
            "recorded_at": self.recorded_at.isoformat(),
            "correlation_id": self.correlation_id,
            "content_digest": self.content_digest,
            "payload": self.payload,
            "prev_hash": self.prev_hash,
        }

    def canonical_json(self) -> str:
        """The record as it must appear on disk — hashed form plus its hash.

        Sorted keys and compact separators, matching the format document's
        normative procedure exactly, so the bytes written are the bytes a
        verifier re-hashes.
        """
        material = dict(self.canonical_material())
        material["record_hash"] = self.record_hash
        return json.dumps(material, sort_keys=True, separators=(",", ":"))

    def compute_hash(self) -> str:
        """Hash over the record's semantic content plus its predecessor.

        `record_hash` is excluded from its own input, and keys are sorted, so the
        digest is stable across serialization order.
        """
        encoded = json.dumps(
            self.canonical_material(), sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class ChainBreak(BaseModel):
    """A detected discontinuity in the audit chain.

    `index` counts the file's non-empty lines from 0. For a line that cannot be
    read as a record, `event_id` is empty.
    """

    index: int
    event_id: str
    reason: str


#: The reason `verify_chain` gives for a line that cannot be read as a record.
UNREADABLE_LINE = "line could not be read as a record"
#: The reason for the first readable record after such a line.
UNREADABLE_PREDECESSOR = "its predecessor could not be read, so its link is not checked"


class AuditLogUnreadable(ValueError):
    """The audit file's last line cannot be read as a record, so nothing can chain to it."""


def _read_record(line: str) -> AuditRecord | None:
    """The record on one non-empty line, or None when the line is not one."""
    try:
        return AuditRecord.model_validate_json(line)
    except (ValidationError, ValueError):
        return None


def _last_line(path: Path) -> str | None:
    """The file's last non-empty line, stripped, read back from the end; None if none."""
    with path.open("rb") as fh:
        pos = fh.seek(0, os.SEEK_END)
        tail = b""
        while pos > 0:
            step = min(65536, pos)
            pos -= step
            fh.seek(pos)
            tail = fh.read(step) + tail
            body = tail.rstrip()
            cut = body.rfind(b"\n")
            if body and cut >= 0:
                return body[cut + 1 :].decode("utf-8", "replace").strip()
        body = tail.rstrip()
        return body.decode("utf-8", "replace").strip() if body else None


class AuditLog:
    """Append-only hash-chained log.

    Thread-safe for concurrent appends within a process, and serialized across
    processes on the same host via a lock on `<log>.lock` (`beacon.file_lock`):
    each append takes the lock and re-reads the tip from disk, so two handles on
    one file extend a single chain instead of forking it. (Only as strong as
    that lock: advisory on POSIX, and a byte lock on the separate lock file on
    Windows. The storage backend owns real multi-writer serialization.)
    """

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self._path = Path(path)
        make_dirs(self._path.parent)
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path

    def _read_tip_hash(self) -> str:
        """The last record's hash, from the last non-empty line alone.

        Earlier lines are not read. A last line that cannot be read as a record
        raises `AuditLogUnreadable`, naming the file, so nothing is chained to it.
        """
        if not self._path.exists():
            return GENESIS_HASH
        last = _last_line(self._path)
        if last is None:
            return GENESIS_HASH
        record = _read_record(last)
        if record is None:
            raise AuditLogUnreadable(
                f"the last line of the audit log {self._path} could not be read as "
                "a record; nothing was written"
            )
        return record.record_hash

    def append(
        self,
        event_type: EventType,
        correlation_id: str,
        payload: dict[str, Any] | None = None,
        content_digest: str | None = None,
    ) -> AuditRecord:
        """Append one record, chaining it to the current on-disk tip."""
        # The lock is on a separate file, `<audit log>.lock`, never on the log
        # itself: on Windows a lock on the log would stop other handles from
        # reading it (beacon.file_lock).
        with self._lock, exclusive(self._lock_path()):
            with open_private(self._path, "a", encoding="utf-8", newline="\n") as fh:
                # The tip is re-read from disk under the lock, so a second
                # handle (or process) that appended since this one last
                # looked extends the chain instead of forking it.
                draft = AuditRecord(
                    event_type=event_type,
                    correlation_id=correlation_id,
                    content_digest=content_digest,
                    payload=payload or {},
                    prev_hash=self._read_tip_hash(),
                )
                record = draft.model_copy(
                    update={"record_hash": draft.compute_hash()}
                )
                # 🔑 canonical_json(), NOT model_dump_json(): the writer must
                # emit the bytes the hasher hashed. model_dump_json() renders
                # `recorded_at` with a Z suffix where the hash used +00:00.
                fh.write(record.canonical_json() + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            return record

    def _lock_path(self) -> Path:
        """The audit log's lock file: the log's own name with `.lock` added."""
        return self._path.with_name(self._path.name + ".lock")

    def _lines(self) -> Iterator[AuditRecord | None]:
        """Each non-empty line as a record, or None where it cannot be read as one."""
        if not self._path.exists():
            return
        with self._path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    yield _read_record(line)

    def __iter__(self) -> Iterator[AuditRecord]:
        """The records, in order. A line that cannot be read is skipped."""
        for record in self._lines():
            if record is not None:
                yield record

    def records_for(self, correlation_id: str) -> list[AuditRecord]:
        """Every record emitted by one verification, in order.

        This is what gets handed to a reviewer, an auditor, or opposing counsel
        asking how a determination was reached.
        """
        return [r for r in self if r.correlation_id == correlation_id]

    def verify_chain(self) -> list[ChainBreak]:
        """Re-derive every hash and confirm the links. Empty list means intact."""
        breaks: list[ChainBreak] = []
        expected_prev: str | None = GENESIS_HASH
        for index, record in enumerate(self._lines()):
            if record is None:
                breaks.append(ChainBreak(index=index, event_id="", reason=UNREADABLE_LINE))
                expected_prev = None
                continue
            if expected_prev is None:
                breaks.append(
                    ChainBreak(
                        index=index,
                        event_id=record.event_id,
                        reason=UNREADABLE_PREDECESSOR,
                    )
                )
            elif record.prev_hash != expected_prev:
                breaks.append(
                    ChainBreak(
                        index=index,
                        event_id=record.event_id,
                        reason=(
                            f"prev_hash {record.prev_hash[:12]}… does not match "
                            f"predecessor {expected_prev[:12]}…"
                        ),
                    )
                )
            recomputed = record.compute_hash()
            if recomputed != record.record_hash:
                breaks.append(
                    ChainBreak(
                        index=index,
                        event_id=record.event_id,
                        reason="record contents do not match record_hash — tampered",
                    )
                )
            expected_prev = record.record_hash
        return breaks
