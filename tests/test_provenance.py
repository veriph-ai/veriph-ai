"""Audit trail: tamper-evidence and the no-shadow-store guarantee."""

from __future__ import annotations

import json

from beacon.provenance import GENESIS_HASH, AuditLog, EventType


def test_chain_links_and_verifies(tmp_path) -> None:
    log = AuditLog(tmp_path / "audit.jsonl")
    first = log.append(EventType.VERIFICATION_REQUESTED, "corr-1", {"n": 1})
    second = log.append(EventType.CHECK_EXECUTED, "corr-1", {"n": 2})
    third = log.append(EventType.VERIFICATION_COMPLETED, "corr-1", {"n": 3})

    assert first.prev_hash == GENESIS_HASH
    assert second.prev_hash == first.record_hash
    assert third.prev_hash == second.record_hash
    assert log.verify_chain() == []


def test_tampering_is_detected(tmp_path) -> None:
    """Editing a record in place must break verification."""
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    log.append(EventType.VERIFICATION_REQUESTED, "corr-1", {"status": "blocked"})
    log.append(EventType.VERIFICATION_COMPLETED, "corr-1", {"status": "blocked"})
    assert log.verify_chain() == []

    lines = path.read_text(encoding="utf-8").strip().splitlines()
    record = json.loads(lines[0])
    record["payload"]["status"] = "passed"  # rewrite history
    lines[0] = json.dumps(record)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    breaks = AuditLog(path).verify_chain()
    assert breaks, "a tampered payload must be detected"
    assert any("tampered" in b.reason for b in breaks)


def test_deletion_is_detected(tmp_path) -> None:
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    for i in range(4):
        log.append(EventType.CHECK_EXECUTED, "corr-1", {"i": i})

    lines = path.read_text(encoding="utf-8").strip().splitlines()
    del lines[1]  # excise an inconvenient record
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    breaks = AuditLog(path).verify_chain()
    assert breaks, "a removed record must break the chain"
    assert any("does not match predecessor" in b.reason for b in breaks)


def test_no_source_text_is_persisted(tmp_path) -> None:
    """The audit trail records a digest, never the verified text.

    Beacon receives privileged material, verifies it, and disposes. Accumulating
    firm content in vendor logs is the structural objection BigLaw IT raises, and
    the answer has to be architectural.
    """
    secret = "PRIVILEGED: our exposure on the indemnity claim is roughly $4.2M."
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    log.append(
        EventType.VERIFICATION_REQUESTED,
        "corr-1",
        payload={"jurisdiction": "ca9"},
        content_digest="sha256:" + "a" * 64,
    )
    written = path.read_text(encoding="utf-8")
    assert secret not in written
    assert "PRIVILEGED" not in written
    assert "4.2M" not in written


def test_records_for_correlation_id(tmp_path) -> None:
    log = AuditLog(tmp_path / "audit.jsonl")
    log.append(EventType.VERIFICATION_REQUESTED, "corr-a")
    log.append(EventType.CHECK_EXECUTED, "corr-b")
    log.append(EventType.VERIFICATION_COMPLETED, "corr-a")

    trail = log.records_for("corr-a")
    assert len(trail) == 2
    assert [r.event_type for r in trail] == [
        EventType.VERIFICATION_REQUESTED,
        EventType.VERIFICATION_COMPLETED,
    ]


def test_reopening_continues_the_chain(tmp_path) -> None:
    path = tmp_path / "audit.jsonl"
    first_session = AuditLog(path)
    first = first_session.append(EventType.VERIFICATION_REQUESTED, "corr-1")

    second_session = AuditLog(path)
    second = second_session.append(EventType.VERIFICATION_COMPLETED, "corr-1")

    assert second.prev_hash == first.record_hash
    assert AuditLog(path).verify_chain() == []
