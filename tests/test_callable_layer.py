"""The callable layer — verify / get_record / list_grounding_sources, with the
four legacy names as aliases (callable-layer spec, approved 2026-09-05).
"""
from __future__ import annotations

import asyncio

import pytest

import beacon.mcp_server as m
from beacon.schema import CheckClass


def _capture(monkeypatch):
    calls = []
    async def fake_run(text, jurisdiction, court, checks=None, grounding_source=m.DEFAULT_SOURCE):
        calls.append({"text": text, "checks": checks, "source": grounding_source})
        return {"ok": True}
    monkeypatch.setattr(m, "_run", fake_run)
    return calls


def _tool(name):
    """The plain coroutine behind a registered tool, whatever the decorator wrapped."""
    obj = getattr(m, name)
    return getattr(obj, "fn", getattr(obj, "__wrapped__", obj))


def test_verify_filing_is_verify_with_all_claims(monkeypatch):
    calls = _capture(monkeypatch)
    asyncio.run(_tool("verify_filing")("t", None, None))
    assert calls[-1]["checks"] is None and calls[-1]["source"] == "courtlistener"


def test_verify_citations_is_verify_with_existence_and_holding(monkeypatch):
    calls = _capture(monkeypatch)
    asyncio.run(_tool("verify_citations")("t", None))
    assert calls[-1]["checks"] == [CheckClass.CITATION_EXISTENCE, CheckClass.HOLDING_MISREPRESENTATION]


def test_verify_adverse_authority_is_verify_with_adverse_only(monkeypatch):
    calls = _capture(monkeypatch)
    asyncio.run(_tool("verify_adverse_authority")("t", "ca9"))
    assert calls[-1]["checks"] == [CheckClass.ADVERSE_AUTHORITY_OMISSION]


def test_verify_passes_its_declared_source_and_claims_through(monkeypatch):
    calls = _capture(monkeypatch)
    asyncio.run(_tool("verify")("t", "courtlistener", [CheckClass.CITATION_DATE], None, None))
    assert calls[-1] == {"text": "t", "checks": [CheckClass.CITATION_DATE], "source": "courtlistener"}


def test_an_unknown_grounding_source_is_refused_with_the_declared_list():
    out = asyncio.run(m._run("t", None, None, checks=None, grounding_source="m365:tenant"))
    assert out["refused"] is True and out["grounding_sources"] == ["courtlistener"] and "m365:tenant" in out["reason"]


def test_get_verification_audit_is_an_alias_of_get_record(monkeypatch):
    seen = []
    async def fake_record(record_id):
        seen.append(record_id); return {"found": False}
    monkeypatch.setattr(m, "_record_impl", fake_record)
    asyncio.run(_tool("get_verification_audit")("evt-1")); asyncio.run(_tool("get_record")("evt-2"))
    assert seen == ["evt-1", "evt-2"]


def test_list_grounding_sources_reports_the_four_properties_and_claim_classes(monkeypatch):
    class _Reg:
        def resolve(self, checks):
            class C:  # two fake checks
                def __init__(self, cc): self.check_class = cc
            return [C(CheckClass.CITATION_EXISTENCE), C(CheckClass.CITATION_DATE)]
    class _GT:
        name = "courtlistener"
        def corpus_version(self): return {"source": "courtlistener", "snapshot": "f4318162"}
    class _Gate:
        _registry = _Reg(); _ground_truth = _GT()
    monkeypatch.setitem(m._SOURCES, "courtlistener", lambda: _Gate())
    (src,) = asyncio.run(_tool("list_grounding_sources")())
    assert src["name"] == "courtlistener" and src["snapshot"]["snapshot"] == "f4318162"
    assert src["claim_classes"] == ["citation_date", "citation_existence"]
    for prop in ("resolves_identifiers", "returns_text", "returns_dates", "declares_coverage_gaps"):
        assert prop in src, prop
    assert len([k for k in src if k not in ("name", "snapshot", "claim_classes")]) == 4, "the four properties and no fifth"


def test_the_coverage_statement_carries_the_retirement_notice():
    from beacon.coverage import COVERAGE
    claim = next(c for c in COVERAGE if c.subject.startswith("Legacy MCP tool names"))
    for name in ("verify_filing", "verify_citations", "verify_adverse_authority", "get_verification_audit"):
        assert name in claim.statement
    assert "one release from 2026-09-05" in claim.statement
