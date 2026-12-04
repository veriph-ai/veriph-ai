"""With the network off, a whole shipped run sends nothing and accuses nothing.

The file covers the citation and rate-limit cases and the source construction
count. The brief carries two full citations, a quotation and a sentence of
position; the jurisdiction is one the adverse check covers.

The positive control runs the same gate with `BEACON_NETWORK=on` and looks for
a blocked name lookup to each kind of gated host. The suite's blocker refuses
both, so the control sends nothing either.
"""

from __future__ import annotations

import asyncio
import os

import pytest

import conftest
from beacon import cli, mcp_server, netpolicy
from beacon.gate import not_checked_no_key_summary, not_run_network_off_summary
from beacon.groundtruth.courtlistener import CourtListenerSource
from beacon.provenance import AuditLog
from beacon.schema import (
    Authority,
    CheckClass,
    Claim,
    Determination,
    GateStatus,
    MatterContext,
    VerificationRequest,
)
from test_store_build import _valid_store

ADVERSE = CheckClass.ADVERSE_AUTHORITY_OMISSION
EXISTENCE = CheckClass.CITATION_EXISTENCE

BRIEF = (
    "The rule is settled. See Smith v. Jones, 123 F.3d 456, 460 (2d Cir. 1997). "
    'The court said "the rule is settled." Doe v. Roe, 234 F.3d 567, 570 '
    "(2d Cir. 2000), applied a strict test. The statute therefore requires a "
    "written waiver before enforcement."
)


def _claims():
    return [
        Claim(
            claim_id="c1",
            text="The rule is settled. See Smith v. Jones, 123 F.3d 456, 460 (2d Cir. 1997).",
            cited_authorities=[
                Authority(
                    citation="123 F.3d 456",
                    case_name="Smith v. Jones",
                    court="2d Cir.",
                    year=1997,
                )
            ],
            quoted_texts=["the rule is settled"],
        ),
        Claim(
            claim_id="c2",
            text="Doe v. Roe, 234 F.3d 567, 570 (2d Cir. 2000), applied a strict test.",
            cited_authorities=[
                Authority(
                    citation="234 F.3d 567",
                    case_name="Doe v. Roe",
                    court="2d Cir.",
                    year=2000,
                )
            ],
        ),
        Claim(
            claim_id="c3",
            text="The statute therefore requires a written waiver before enforcement.",
        ),
    ]


def _env(monkeypatch, tmp_path, network: str):
    monkeypatch.delenv("BEACON_LOCAL_STORE", raising=False)
    monkeypatch.delenv("BEACON_DATA_ROOT", raising=False)
    for name in [n for n in os.environ if n.startswith("BEACON_LOCAL_VERIFIER_")]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("COURTLISTENER_API_TOKEN", "dummy-token")
    monkeypatch.setenv("BEACON_VERIFIER_API_KEY", "dummy-key")
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv(netpolicy.NETWORK_ENV, network)


def _run(gate):
    return asyncio.run(
        gate.verify(
            VerificationRequest(
                output_text=BRIEF,
                claims=_claims(),
                context=MatterContext(jurisdiction="ca2"),
            )
        )
    )


# --- the offline run -----------------------------------------------------------


def test_offline_run_attempts_nothing_and_flags_nothing(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, "off")
    before = len(conftest.ATTEMPTS)
    gate, _ = mcp_server.build_gate(audit_path=str(tmp_path / "audit.jsonl"))

    verdict = _run(gate)

    assert len(conftest.ATTEMPTS) == before
    assert all(f.determination is not Determination.FLAGGED for f in verdict.findings)
    assert verdict.status is not GateStatus.BLOCKED
    assert cli.EXIT_CODES[verdict.status] != 0


def test_offline_run_citation_findings_name_the_network_setting(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, "off")
    gate, _ = mcp_server.build_gate(audit_path=str(tmp_path / "audit.jsonl"))

    verdict = _run(gate)

    rows = [f for f in verdict.findings if f.check is EXISTENCE]
    assert len(rows) >= 2, [f.summary for f in rows]
    for finding in rows:
        assert finding.determination is Determination.UNVERIFIED
        assert netpolicy.NETWORK_OFF in f"{finding.summary}\n{finding.basis}"


def test_offline_run_reports_the_reasoning_check_not_run_and_audits_it(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, "off")
    audit_path = tmp_path / "audit.jsonl"
    gate, _ = mcp_server.build_gate(audit_path=str(audit_path))

    verdict = _run(gate)

    rows = [f for f in verdict.findings if f.check is ADVERSE]
    assert rows, "the adverse check did not run or report"
    assert all(f.summary == not_run_network_off_summary(ADVERSE) for f in rows)
    payloads = [r.payload for r in AuditLog(audit_path)]
    assert any(
        p.get("check") == str(ADVERSE) and p.get("status") == "not_run_network_off"
        for p in payloads
    ), payloads


def test_offline_run_never_uses_the_no_key_summary(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, "off")
    gate, _ = mcp_server.build_gate(audit_path=str(tmp_path / "audit.jsonl"))

    verdict = _run(gate)

    assert not [
        f for f in verdict.findings if f.summary == not_checked_no_key_summary(f.check)
    ]


# --- a 429 stop through resolve -----------------------------------------------


def test_resolve_after_a_429_stop_reads_rate_limited_and_unreachable(monkeypatch):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "on")
    import httpx

    def handler(request):
        return httpx.Response(429, headers={"Retry-After": "0"})

    source = CourtListenerSource(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        min_interval=0.0,
        max_backoff=0.0,
    )
    asyncio.run(source.resolve("123 F.3d 456"))
    second = asyncio.run(source.resolve("234 F.3d 567"))

    assert second.found is False
    assert "CourtListener rate limit reached (HTTP 429) after 4 retries" in (
        second.unavailable_reason or ""
    )
    assert "unreachable" in (second.unavailable_reason or "")


# --- one source per shipped run -----------------------------------------------


def test_a_cli_check_constructs_exactly_one_source(monkeypatch, tmp_path, capsys):
    _env(monkeypatch, tmp_path, "off")
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    original = CourtListenerSource.__init__
    constructed = []

    def counting(self, *args, **kwargs):
        constructed.append(self)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(CourtListenerSource, "__init__", counting)
    brief = tmp_path / "brief.md"
    brief.write_text(BRIEF, encoding="utf-8")

    cli.main(["check", str(brief)])

    capsys.readouterr()
    assert len(constructed) == 1


def test_an_mcp_gate_constructs_exactly_one_source(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, "off")
    original = CourtListenerSource.__init__
    constructed = []

    def counting(self, *args, **kwargs):
        constructed.append(self)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(CourtListenerSource, "__init__", counting)

    mcp_server.build_gate(audit_path=str(tmp_path / "audit.jsonl"))

    assert len(constructed) == 1


# --- the positive control ------------------------------------------------------


def test_positive_control_both_kinds_of_client_try_to_send(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, "on")
    before = len(conftest.ATTEMPTS)
    gate, _ = mcp_server.build_gate(audit_path=str(tmp_path / "audit.jsonl"))
    try:
        _run(gate)
        attempts = conftest.ATTEMPTS[before:]
        assert any("www.courtlistener.com" in a for a in attempts), attempts
        assert any("api.anthropic.com" in a for a in attempts), attempts
    finally:
        del conftest.ATTEMPTS[before:]


# --- with a store, off ---------------------------------------------------------


def test_a_local_store_off_attempts_nothing(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path, "off")
    store_path = tmp_path / "store" / "beacon.sqlite"
    store_path.parent.mkdir()
    _valid_store(store_path)
    monkeypatch.setenv("BEACON_LOCAL_STORE", str(store_path))
    before = len(conftest.ATTEMPTS)
    gate, _ = mcp_server.build_gate(audit_path=str(tmp_path / "audit.jsonl"))

    verdict = _run(gate)

    assert len(conftest.ATTEMPTS) == before
    assert all(f.determination is not Determination.FLAGGED for f in verdict.findings)
