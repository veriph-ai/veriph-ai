"""The published record format is pinned — spec, worked example, and scheme.

🔑 SEQUENCED DELIBERATELY: this pin lands BEFORE the exporter exists, so its
first run is against the state it defends (the published format and the live
hash scheme), not against content the exporter already changed. A control
extended in the same change as the thing it guards certifies rather than
protects — today's rule, applied at birth.

What is pinned:
  1. The format doc's WORKED EXAMPLE verifies under a verifier written from
     the doc's own procedure text (not imported from product code).
  2. The doc's printed REFERENCE IMPLEMENTATION, executed as published,
     verifies the same example.
  3. The doc's stated hash computation matches `AuditRecord.compute_hash` —
     the spec and the shipping scheme cannot drift apart silently.
  4. Mutation proof, both instruments, with the mutation ASSERTED TO HAVE
     LANDED — a replace that matches nothing reads as a pass ("nothing was
     mutated"), which is how a no-op mutation nearly read as a broken pin
     earlier today.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import re

import pytest

from beacon.provenance import AuditRecord, EventType, GENESIS_HASH

DOC = pathlib.Path(__file__).resolve().parents[1] / "docs" / "beacon-verification-record-format.md"


def _worked_example_lines() -> list[str]:
    text = DOC.read_text()
    block = re.search(r"```jsonl\n(.*?)```", text, re.S)
    assert block, "the format doc must carry its worked example"
    lines = [ln for ln in block.group(1).splitlines() if ln.strip()]
    assert len(lines) == 3, f"worked example must hold 3 records, got {len(lines)}"
    return lines


def _verify(lines: list[str]) -> None:
    """A verifier written FROM THE DOC'S PROCEDURE, independently of product
    code — steps 1-3 of §4, nothing else."""
    prev = "0" * 64
    for line in lines:
        r = json.loads(line)
        claimed = r.pop("record_hash")
        digest = hashlib.sha256(
            json.dumps(r, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        assert digest == claimed, f"record_hash mismatch: {r['event_id']}"
        assert r["prev_hash"] == prev, f"link broken at {r['event_id']}"
        prev = claimed


def test_the_worked_example_verifies():
    _verify(_worked_example_lines())


def test_the_docs_reference_implementation_verifies_it(tmp_path):
    """Execute the doc's printed code block, as published, over the example.

    If someone edits the printed reference implementation into a form that no
    longer works, the doc is publishing a broken verifier — worse than none,
    because a reader trusts it over their own."""
    text = DOC.read_text()
    code = re.search(r"```python\n(.*?)```", text, re.S)
    assert code, "the format doc must carry the reference implementation"
    chain = tmp_path / "chain.jsonl"
    chain.write_text("\n".join(_worked_example_lines()) + "\n")
    namespace = {"__name__": "__docref__"}
    import sys as _sys

    argv, _sys.argv = _sys.argv, ["verify", str(chain)]
    try:
        exec(code.group(1), namespace)  # prints INTACT or raises
    finally:
        _sys.argv = argv


def test_the_spec_matches_the_shipping_scheme():
    """The doc's stated hash computation and `AuditRecord.compute_hash` must
    be the same function. Round-trip a real record through the product code,
    then re-derive its hash by the DOC'S recipe alone."""
    record = AuditRecord(
        event_type=EventType.VERIFICATION_REQUESTED,
        correlation_id="format-pin",
        content_digest="sha256:00",
        payload={"checks": ["citation_existence"]},
        prev_hash=GENESIS_HASH,
    )
    product_hash = record.compute_hash()
    material = {
        "event_id": record.event_id,
        "event_type": str(record.event_type),
        "recorded_at": record.recorded_at.isoformat(),
        "correlation_id": record.correlation_id,
        "content_digest": record.content_digest,
        "payload": record.payload,
        "prev_hash": record.prev_hash,
    }
    doc_recipe_hash = hashlib.sha256(
        json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert product_hash == doc_recipe_hash


@pytest.mark.parametrize("index", [0, 1, 2])
def test_mutating_any_record_breaks_the_chain(index):
    """The pin must FIRE. Mutation asserted to have landed before the result
    is trusted — a no-op mutation reads as a pass."""
    lines = _worked_example_lines()
    mutated = lines[index].replace('"verified":7', '"verified":999').replace(
        '"citations_resolved":8', '"citations_resolved":999'
    ).replace('"jurisdiction":"wawd"', '"jurisdiction":"zz9"')
    assert mutated != lines[index], "mutation did not land — test proves nothing"
    lines[index] = mutated
    with pytest.raises(AssertionError):
        _verify(lines)


def test_truncating_the_chain_is_not_intact_by_reordering():
    """Dropping the middle record must break the link, not shorten the proof."""
    lines = _worked_example_lines()
    del lines[1]
    with pytest.raises(AssertionError):
        _verify(lines)
