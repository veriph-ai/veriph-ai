"""Tests pinning the audit chain's integrity guarantee at its TRUE strength.

`provenance.py` now states its guarantee honestly (2026-07-24 downgrade,
audit Finding 4): the chain is tamper-APPARENT, not tamper-EVIDENT. It detects
accidental corruption and edits made without re-running Beacon's own hashing.
It does NOT defend against the log's own writer or any party holding the source
tree and write access: such a party can rewrite and re-seal the chain, truncate
its tail, or fabricate a trail outright. Hardening (external anchor or
asymmetric signing where the verifier holds only the public key) is scoped as
future work and deliberately not claimed.

The first tests assert the guarantee that IS provided. The remaining tests pin
the documented non-guarantees, so that (a) the docs cannot silently drift back
into overclaiming while the behavior stays weak, and (b) when hardening lands,
these tests fail loudly and get inverted to assert detection.
"""

from __future__ import annotations

import json

from beacon.provenance import GENESIS_HASH, AuditLog, AuditRecord, EventType


def _rechain(path) -> None:
    """Re-forge a fully valid chain over whatever records are on disk.

    Uses the module's OWN `AuditRecord.compute_hash` — the same primitive
    `append()` uses — to show the forgery needs nothing the attacker doesn't
    already have from the source tree.
    """
    records = [
        AuditRecord.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    prev = GENESIS_HASH
    reforged = []
    for rec in records:
        linked = rec.model_copy(update={"prev_hash": prev})
        sealed = linked.model_copy(update={"record_hash": linked.compute_hash()})
        reforged.append(sealed)
        prev = sealed.record_hash
    path.write_text(
        "\n".join(r.model_dump_json() for r in reforged) + "\n", encoding="utf-8"
    )


# --- The guarantee that IS provided ----------------------------------------

def test_edit_without_rehashing_is_detected(tmp_path) -> None:
    """The provided guarantee: a content edit that does not re-run Beacon's
    hashing breaks the chain, and verify_chain says where."""
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    log.append(EventType.VERIFICATION_REQUESTED, "corr-1", {"status": "blocked"})
    log.append(EventType.VERIFICATION_COMPLETED, "corr-1", {"status": "blocked"})

    lines = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    lines[1]["payload"]["status"] = "passed"  # flip the verdict, no re-seal
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")

    breaks = AuditLog(path).verify_chain()
    assert breaks, "an unsealed edit must be reported"
    assert any("tampered" in b.reason for b in breaks)


def test_mid_chain_deletion_without_rehashing_is_detected(tmp_path) -> None:
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    log.append(EventType.VERIFICATION_REQUESTED, "corr-1")
    log.append(EventType.GATE_BYPASSED, "corr-1", {"operator": "alice", "reason": "o"})
    log.append(EventType.VERIFICATION_COMPLETED, "corr-1")

    lines = [x for x in path.read_text().splitlines() if x.strip()]
    path.write_text("\n".join([lines[0], lines[2]]) + "\n", encoding="utf-8")

    assert AuditLog(path).verify_chain(), "a mid-chain deletion must be reported"


# --- Documented NON-guarantees (see provenance.py docstring) ---------------
# These pin the stated limitation. If one of these starts failing, the chain
# got stronger: invert it to assert detection and update the docs upward.

def test_documented_limit_rewriting_history_with_the_code_verifies_clean(tmp_path) -> None:
    """A writer (or code-holder) can flip a verdict and re-seal the chain."""
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    log.append(EventType.VERIFICATION_REQUESTED, "corr-1", {"status": "blocked"})
    log.append(EventType.GATE_BYPASSED, "corr-1", {"operator": "alice", "reason": "override"})
    log.append(EventType.VERIFICATION_COMPLETED, "corr-1", {"status": "blocked"})
    assert AuditLog(path).verify_chain() == []

    lines = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    lines[0]["payload"]["status"] = "passed"
    lines[2]["payload"]["status"] = "passed"
    lines[1]["payload"] = {}
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")

    _rechain(path)

    # Documented: the unkeyed chain cannot distinguish this from history.
    assert AuditLog(path).verify_chain() == []


def test_documented_limit_trailing_truncation_verifies_clean(tmp_path) -> None:
    """Nothing commits to chain length or tip; dropping the tail is invisible."""
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    log.append(EventType.VERIFICATION_REQUESTED, "corr-1")
    log.append(EventType.VERIFICATION_FAILED, "corr-1", {"reason": "fabricated citation"})

    lines = [x for x in path.read_text().splitlines() if x.strip()]
    path.write_text(lines[0] + "\n", encoding="utf-8")

    assert AuditLog(path).verify_chain() == []
    assert len(list(AuditLog(path))) == 1


def test_documented_limit_fabricated_trail_verifies_clean(tmp_path) -> None:
    """The genesis is anchored to nothing; an invented log is indistinguishable."""
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    log.append(EventType.VERIFICATION_REQUESTED, "corr-x", {"brief": "never happened"})
    log.append(EventType.VERIFICATION_COMPLETED, "corr-x", {"status": "passed"})
    assert AuditLog(path).verify_chain() == []


def test_documented_limit_payload_can_carry_text(tmp_path) -> None:
    """'No shadow store' is caller discipline, not a structural guarantee."""
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    secret = "PRIVILEGED: our exposure on the indemnity claim is roughly $4.2M."
    log.append(EventType.VERIFICATION_REQUESTED, "corr-1", {"privileged_text": secret})
    assert secret in path.read_text(encoding="utf-8")
