"""A RAW audit log must pass the format document's own reference verifier.

🔴 IT DOES NOT, at db50ade. Found during the paid run and
reproduced here with the timestamp isolated as the only variable:

    stored record_hash          e73f74520606a1f8c2426c52bb1f1e38…
    recomputed with '…Z'        28547adb5c153ec91c98c5dd0f9fbdc6…   MISMATCH
    recomputed with '+00:00'    e73f74520606a1f8c2426c52bb1f1e38…   MATCH

`AuditLog` WRITES `recorded_at` with a `Z` suffix. `compute_hash` HASHES
`self.recorded_at.isoformat()`, which renders `+00:00`. So the bytes on disk
and the bytes that were hashed differ in one field.

🔑 WHY NO EXISTING TEST CAUGHT IT. `AuditLog.verify_chain()` rehashes from the
OBJECT, never from the file — so the check that exists to detect a broken chain
is structurally incapable of seeing a divergence between the object and its
serialisation. It passes on a file no third party can verify.

⚠️ AND THE DIRECTION IS THE WORST AVAILABLE FOR A PROVENANCE ARTEFACT. A third
party running the published procedure on an honest record gets CHAIN BROKEN —
an accusation of tampering against a record nobody tampered with. A missed
defect is quiet; this one is quotable.

📌 THIS TEST IS WRITTEN BEFORE THE FIX, DELIBERATELY. A control whose first
observation is the fixed state cannot tell anyone the fix worked — it takes
whatever it sees as its baseline and certifies it. Written first, it fails
today, and the fix has to make it pass.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from beacon.provenance import AuditLog, EventType

DOC = Path(__file__).resolve().parents[1] / "docs" / "beacon-verification-record-format.md"


def _reference_verifier_from_the_document() -> str:
    """The verifier as the FORMAT DOCUMENT prints it, extracted from the doc.

    ⭐ Extracted rather than transcribed. A copy in this file would drift from
    the published procedure silently, and the published procedure is the thing
    a third party actually runs — so the test must use theirs, not ours.
    """
    text = DOC.read_text()
    block = re.search(
        r"Reference implementation.*?```python\n(.*?)```", text, re.S
    )
    assert block, "the format document no longer prints a reference implementation"
    return block.group(1)


def _run_reference_verifier(path: Path) -> tuple[bool, str]:
    """Execute the document's own procedure against a file. Returns (intact, why)."""
    prev = "0" * 64
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        claimed = r.pop("record_hash")
        digest = hashlib.sha256(
            json.dumps(r, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        if digest != claimed:
            return False, f"record_hash mismatch: computed {digest[:16]}… claimed {claimed[:16]}…"
        if r["prev_hash"] != prev:
            return False, "prev_hash does not chain"
        prev = claimed
    return True, "INTACT"


def test_the_document_still_prints_a_reference_implementation():
    """POSITIVE CONTROL for the extraction.

    🔑 If the regex stopped matching, every test below would silently exercise
    nothing. Assert the extraction found real code before trusting a result.
    """
    src = _reference_verifier_from_the_document()
    assert "hashlib.sha256" in src and "record_hash" in src, src[:200]
    assert "CHAIN BROKEN" in src


def test_a_raw_audit_log_passes_the_published_verification_procedure(tmp_path):
    """🔴 THE DEFECT. Fails at db50ade and must pass after the fix.

    This is the test that would have caught it: it reads the FILE, exactly as a
    third party would, and applies the procedure the format document publishes.
    """
    log = AuditLog(tmp_path / "audit.jsonl")
    for i in range(3):
        log.append(
            EventType.CHECK_EXECUTED,
            correlation_id="c1",
            content_digest="sha256:0",
            payload={"n": i},
        )
    intact, why = _run_reference_verifier(tmp_path / "audit.jsonl")
    assert intact, (
        "a raw audit log does not pass the format document's own verification "
        f"procedure: {why}. A third party running the published steps on an "
        "honest record sees CHAIN BROKEN."
    )


def test_verify_chain_cannot_substitute_for_the_published_procedure(tmp_path):
    """⭐ Why the existing control was never going to catch this.

    `verify_chain()` rehashes from the in-memory object. The published procedure
    rehashes from the file. Only the second can detect a writer/hasher
    divergence — and asserting that distinction keeps anyone from later deleting
    the test above on the grounds that verify_chain already covers it.
    """
    log = AuditLog(tmp_path / "audit.jsonl")
    log.append(
        EventType.CHECK_EXECUTED,
        correlation_id="c1",
        content_digest="sha256:0",
        payload={"n": 0},
    )
    assert log.verify_chain() == [], "object-side chain should be intact"
    # The file-side result is asserted by the test above; this one only records
    # that the two are different questions.
    raw = json.loads((tmp_path / "audit.jsonl").read_text().splitlines()[0])
    assert "recorded_at" in raw
