"""Phase 2: the portable record's constituents travel on EVERY MCP response.

The full record needs a filing name, caption and forum the caller never
supplies, so what travels is what can: the coverage statement in full, and the
provenance block for this verdict — chain tip, length, whether it verifies,
and provenance.py's own notice of what the chain is not.
"""
from __future__ import annotations

import json

from beacon.mcp_server import CHAIN_NOTICE, _render
from beacon.provenance import AuditLog, EventType
from beacon.schema import CheckClass, Determination, Finding, GateStatus, Severity, VerificationVerdict


def _audit_with_two_events(tmp_path):
    audit = AuditLog(str(tmp_path / "audit.jsonl"))
    # `append` returns the RECORD, not its id — a test double elsewhere returns a
    # string, and the first version of this helper carried that assumption.
    first = audit.append(EventType.CHECK_EXECUTED, correlation_id="corr-1", content_digest="d1", payload={"check": "a"})
    last = audit.append(EventType.CHECK_EXECUTED, correlation_id="corr-1", content_digest="d1", payload={"check": "b"})
    return audit, first.event_id, last.event_id


def _verdict(event_id: str) -> VerificationVerdict:
    return VerificationVerdict(
        status=GateStatus.WARNING,
        findings=[Finding(check=CheckClass.CITATION_DATE, claim_id="c1", determination=Determination.FLAGGED,
                          severity=Severity.WARNING, summary="s", basis="b", about_citation="1 F.3d 1")],
        conflict_log=[], audit_event_id=event_id,
    )


def test_the_coverage_statement_travels_in_full_on_every_response(tmp_path):
    audit, _, last = _audit_with_two_events(tmp_path)
    out = _render(_verdict(last), audit)
    from beacon.coverage import COVERAGE, render_statement
    assert out["coverage_statement"] == render_statement(), "the statement travels WHOLE, never a filtered view"
    assert out["coverage_statement"].startswith("## What veriph.ai did NOT check"), "limitations first, as coverage.py insists"
    for claim in COVERAGE:   # every row — 18 today, every one PARTIAL or NOT_CHECKED; none is CHECKED
        assert claim.subject in out["coverage_statement"], claim.subject


def test_the_provenance_block_carries_this_verdicts_tip_length_and_notice(tmp_path):
    audit, first, last = _audit_with_two_events(tmp_path)
    out = _render(_verdict(last), audit)
    p = out["provenance"]
    assert p["available"] is True and p["correlation_id"] == "corr-1"
    assert p["chain_length"] == 2
    records = audit.records_for("corr-1")
    assert p["chain_tip"] == records[-1].record_hash
    assert p["chain_intact"] is True and p["chain_breaks"] == []
    assert p["notice"] == CHAIN_NOTICE and "does NOT defend against the log's own writer" in p["notice"]


def test_a_tampered_chain_is_reported_as_not_intact_on_the_response(tmp_path):
    """⭐ POSITIVE CONTROL: the block must be able to say the chain is broken,
    or 'intact' carries no information."""
    audit, _, last = _audit_with_two_events(tmp_path)
    path = tmp_path / "audit.jsonl"
    lines = path.read_text().splitlines()
    doctored = json.loads(lines[0]); doctored["payload"] = {"check": "TAMPERED"}
    lines[0] = json.dumps(doctored)
    path.write_text("\n".join(lines) + "\n")
    out = _render(_verdict(last), AuditLog(str(path)))
    assert out["provenance"]["chain_intact"] is False
    assert out["provenance"]["chain_breaks"], "the break must be located, not merely flagged"


def test_an_unknown_event_id_says_so_rather_than_inventing_a_chain(tmp_path):
    audit, _, _ = _audit_with_two_events(tmp_path)
    out = _render(_verdict("no-such-event"), audit)
    assert out["provenance"]["available"] is False and "no-such-event" in out["provenance"]["reason"]


def test_without_an_audit_handle_the_block_says_unavailable_and_touches_nothing():
    out = _render(_verdict("x"), None)
    assert out["provenance"] == {"available": False, "reason": "no audit handle supplied to the renderer"}
    assert "coverage_statement" in out, "coverage does not depend on the audit"
