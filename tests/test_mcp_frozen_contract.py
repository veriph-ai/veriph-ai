"""The MCP surface frozen from the start commit.

A port that quietly changes a title, an input schema (a parameter's type,
default, required flag or description), the server instructions, or the fields
a tool returns changes the caller-facing contract without failing anything
else. These literals were taken from the code as it stood before this fix job;
they are compared exactly.

What is deliberately NOT frozen here is the tool DESCRIPTION text: it changed
in this job, and `test_mcp_descriptions_are_true.py` holds it to the code.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import beacon.mcp_server as m
from beacon.provenance import AuditLog, EventType
from beacon.schema import CheckClass, GateStatus, VerificationVerdict

# ---------------------------------------------------------------------------
# Frozen from the start commit. Do not regenerate to make a failure go away:
# a difference here is a change to what clients were promised.
# ---------------------------------------------------------------------------

FROZEN_TITLES = {
    "get_record": "Retrieve a verification record by id",
    "get_verification_audit": "Retrieve the audit trail for a verification",
    "list_grounding_sources": "List the grounding sources the layer can be pointed at",
    "lookup_citations": "Look up citation keys in veriph.ai's corpus (no opinion text)",
    "verify": "Verify a work product against a declared grounding source",
    "verify_adverse_authority": "Find controlling adverse authority the draft failed to cite",
    "verify_citations": "Verify that citations exist",
    "verify_filing": "Verify a filing before submission",
}

FROZEN_SCHEMAS = {
    "get_record": {
        "properties": {
            "record_id": {
                "description": "The audit_event_id a verification reported",
                "title": "Record Id",
                "type": "string",
            }
        },
        "required": ["record_id"],
        "title": "get_recordArguments",
        "type": "object",
    },
    "get_verification_audit": {
        "properties": {
            "audit_event_id": {
                "description": "The audit_event_id returned by a verification tool",
                "title": "Audit Event Id",
                "type": "string",
            }
        },
        "required": ["audit_event_id"],
        "title": "get_verification_auditArguments",
        "type": "object",
    },
    "list_grounding_sources": {
        "properties": {},
        "title": "list_grounding_sourcesArguments",
        "type": "object",
    },
    "lookup_citations": {
        "properties": {
            "keys": {
                "description": "Canonical citation keys",
                "items": {"type": "string"},
                "title": "Keys",
                "type": "array",
            }
        },
        "required": ["keys"],
        "title": "lookup_citationsArguments",
        "type": "object",
    },
    "verify": {
        "$defs": {
            "CheckClass": {
                "description": (
                    "Verification categories.\n"
                    "\n"
                    "The two signature classes — ADVERSE_AUTHORITY_OMISSION and\n"
                    "HOLDING_MISREPRESENTATION — are the differentiated wedge. "
                    "CITATION_EXISTENCE\n"
                    "is consumed from free public sources (CourtListener), never sold: it is a\n"
                    "thrown-in, not the value proposition."
                ),
                "enum": [
                    "adverse_authority_omission",
                    "holding_misrepresentation",
                    "conflicting_authority",
                    "quote_integrity",
                    "fabricated_reporter_series",
                    "standing_jurisdiction",
                    "citation_date",
                    "attribution_integrity",
                    "citation_existence",
                    "prompt_injection",
                    "subsequent_history",
                    "privilege_call",
                    "responsiveness",
                    "completeness",
                    "bias_invariance",
                ],
                "title": "CheckClass",
                "type": "string",
            }
        },
        "properties": {
            "work_product": {
                "description": "The text being checked — a brief, motion, memo, summary",
                "title": "Work Product",
                "type": "string",
            },
            "grounding_source": {
                "default": "courtlistener",
                "description": "A declared source name; see list_grounding_sources",
                "title": "Grounding Source",
                "type": "string",
            },
            "claims": {
                "anyOf": [
                    {"items": {"$ref": "#/$defs/CheckClass"}, "type": "array"},
                    {"type": "null"},
                ],
                "default": None,
                "description": "Claim classes to check; omitted = all the source supports",
                "title": "Claims",
            },
            "jurisdiction": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "default": None,
                "description": "Controlling jurisdiction as a CourtListener court id",
                "title": "Jurisdiction",
            },
            "court": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "default": None,
                "description": "Court identifier, when known",
                "title": "Court",
            },
            "sources": {
                "anyOf": [
                    {
                        "items": {
                            "additionalProperties": False,
                            "properties": {
                                "ref": {"type": "string"},
                                "text": {"type": ["string", "null"]},
                            },
                            "required": ["ref"],
                            "type": "object",
                        },
                        "type": "array",
                    },
                    {"type": "null"},
                ],
                "default": None,
                "description": (
                    "Each entry is one source the document declares: `ref` as the "
                    "document wrote it, and `text`, the source's plain text as the "
                    "caller read it, or null when the caller could not read it. "
                    "The server compares quotations against `text` only: it does "
                    "not read or fetch `ref`, and it does not check that `text` is "
                    "what `ref` names. Omitted or null means no attribution check; "
                    "an empty list means the document declares no sources. Limits: "
                    "at most 50 entries; a `ref` of at most 2048 characters; a "
                    "`text` of at most 5000000 characters; and at most 20000000 "
                    "characters of `text` in all. Over HTTP a request larger than "
                    "4194304 bytes is refused by the transport before any tool "
                    "runs, and nothing is recorded; the limits above apply to what "
                    "reaches the tool. The check decides only for a `ref` that "
                    "names its kind, in the manifest entry form `<name> (kind: "
                    "<kind>)`, such as `minutes.md (kind: article)`; a `ref` "
                    "without a kind is accepted, and its quotations are reported "
                    "unverified."
                ),
                "title": "Sources",
            },
        },
        "required": ["work_product"],
        "title": "verifyArguments",
        "type": "object",
    },
    "verify_adverse_authority": {
        "properties": {
            "text": {
                "description": "Draft whose legal positions should be tested",
                "title": "Text",
                "type": "string",
            },
            "jurisdiction": {
                "description": (
                    "Controlling jurisdiction as a CourtListener court id, e.g. 'scotus', "
                    "'ca9'. Required — binding authority is jurisdiction-relative."
                ),
                "title": "Jurisdiction",
                "type": "string",
            },
            "court": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "default": None,
                "description": "Forum court",
                "title": "Court",
            },
        },
        "required": ["text", "jurisdiction"],
        "title": "verify_adverse_authorityArguments",
        "type": "object",
    },
    "verify_citations": {
        "properties": {
            "text": {
                "description": "Passage containing citations to check",
                "title": "Text",
                "type": "string",
            },
            "jurisdiction": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "default": None,
                "description": "CourtListener court id",
                "title": "Jurisdiction",
            },
        },
        "required": ["text"],
        "title": "verify_citationsArguments",
        "type": "object",
    },
    "verify_filing": {
        "properties": {
            "text": {
                "description": "Full text of the draft under review",
                "title": "Text",
                "type": "string",
            },
            "jurisdiction": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "default": None,
                "description": (
                    "Controlling jurisdiction as a CourtListener court id, e.g. 'scotus', "
                    "'ca9', 'cand'. Required for adverse-authority analysis."
                ),
                "title": "Jurisdiction",
            },
            "court": {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "default": None,
                "description": "Forum court, e.g. 'N.D. Cal.'",
                "title": "Court",
            },
            "sources": {
                "anyOf": [
                    {
                        "items": {
                            "additionalProperties": False,
                            "properties": {
                                "ref": {"type": "string"},
                                "text": {"type": ["string", "null"]},
                            },
                            "required": ["ref"],
                            "type": "object",
                        },
                        "type": "array",
                    },
                    {"type": "null"},
                ],
                "default": None,
                "description": (
                    "Each entry is one source the document declares: `ref` as the "
                    "document wrote it, and `text`, the source's plain text as the "
                    "caller read it, or null when the caller could not read it. "
                    "The server compares quotations against `text` only: it does "
                    "not read or fetch `ref`, and it does not check that `text` is "
                    "what `ref` names. Omitted or null means no attribution check; "
                    "an empty list means the document declares no sources. Limits: "
                    "at most 50 entries; a `ref` of at most 2048 characters; a "
                    "`text` of at most 5000000 characters; and at most 20000000 "
                    "characters of `text` in all. Over HTTP a request larger than "
                    "4194304 bytes is refused by the transport before any tool "
                    "runs, and nothing is recorded; the limits above apply to what "
                    "reaches the tool. The check decides only for a `ref` that "
                    "names its kind, in the manifest entry form `<name> (kind: "
                    "<kind>)`, such as `minutes.md (kind: article)`; a `ref` "
                    "without a kind is accepted, and its quotations are reported "
                    "unverified."
                ),
                "title": "Sources",
            },
        },
        "required": ["text"],
        "title": "verify_filingArguments",
        "type": "object",
    },
}

FROZEN_INSTRUCTIONS = (
    "veriph.ai independently verifies AI-generated legal work product before it is filed.\n"
    "\n"
    "Call it as a gate: draft with whatever model you like, then verify before the\n"
    "output becomes a filing, a production, or a record. veriph.ai does not draft, does\n"
    "not research, and does not tell you what to argue.\n"
    "\n"
    "What it is good for: catching a citation that does not exist, and controlling\n"
    "adverse authority the brief failed to cite. This release does NOT check how a\n"
    "brief states a cited case's holding: that check does not run, asks no model, and\n"
    "is listed in checks_not_run.\n"
    "\n"
    "Read verdicts literally. `blocked` means something must be fixed before filing.\n"
    "`warning` frequently means veriph.ai could not verify something — an unverified\n"
    "claim is not a passed claim. `ready_for_review` means the run completed and found\n"
    "nothing wrong in what it checks, and some checks did not run. veriph.ai never\n"
    "asserts that a document is correct; it reports what it checked, against what,\n"
    "and what it found.\n"
)

#: The top-level fields each of these tools returns, from the start commit.
FROZEN_RETURN_FIELDS = {
    "verify_filing": {
        "audit_event_id",
        "checks_not_run",
        "conflict_log",
        "coverage_statement",
        "findings",
        "for_review",
        "grounding",
        "grounding_source",
        "model",
        "not_run_notice",
        "provenance",
        "quote_notes_not_placed",
        "status",
        "status_reason",
        "summary",
    },
    "get_record_found": {
        "found",
        "correlation_id",
        "content_digest",
        "chain_intact",
        "chain_breaks",
        "events",
    },
    "get_record_not_found": {"found", "detail"},
    "list_grounding_sources_item": {
        "name",
        "snapshot",
        "claim_classes",
        "resolves_identifiers",
        "returns_text",
        "returns_dates",
        "declares_coverage_gaps",
    },
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _tools() -> dict[str, object]:
    return {t.name: t for t in asyncio.run(m._mcp.list_tools())}


class _StubGate:
    _ground_truth = SimpleNamespace(
        corpus_version=lambda: {"snapshot": "s", "source": "src"}
    )
    _registry = SimpleNamespace(
        resolve=lambda requested: [SimpleNamespace(check_class=CheckClass.CITATION_EXISTENCE)]
    )

    async def verify(self, request):
        return VerificationVerdict(
            status=GateStatus.WARNING,
            findings=[],
            conflict_log=[],
            checks_not_run=[],
            audit_event_id="e1",
        )


@pytest.fixture
def wired(monkeypatch, tmp_path):
    """Point the module seams at stubs, restored by monkeypatch afterwards."""
    audit = AuditLog(tmp_path / "audit.jsonl")
    monkeypatch.setattr(m, "_gate", _StubGate())
    monkeypatch.setattr(m, "_audit", audit)
    return audit


# ---------------------------------------------------------------------------
# Titles, schemas, instructions
# ---------------------------------------------------------------------------

def test_every_tool_title_is_frozen():
    assert {name: tool.title for name, tool in _tools().items()} == FROZEN_TITLES


def test_every_tool_input_schema_is_frozen():
    schemas = {name: tool.input_schema for name, tool in _tools().items()}
    assert schemas == FROZEN_SCHEMAS


def test_the_sources_description_states_the_three_points_in_order():
    """What each entry is, that only `text` is compared, and what omitted,
    null and an empty list mean — in that order, in both tools.

    The description's limits and its kind-form sentence are held in
    tests/test_attribution_mcp.py.
    """
    for tool_name in ("verify", "verify_filing"):
        description = _tools()[tool_name].input_schema["properties"]["sources"][
            "description"
        ]
        points = (
            "Each entry is one source the document declares",
            "The server compares quotations against `text` only",
            "Omitted or null means no attribution check",
        )
        positions = [description.find(point) for point in points]
        assert all(position >= 0 for position in positions), (
            tool_name,
            description,
        )
        assert positions == sorted(positions), (tool_name, positions)


def test_the_instructions_are_frozen():
    assert m._mcp.instructions == FROZEN_INSTRUCTIONS


# ---------------------------------------------------------------------------
# The fields each tool returns
# ---------------------------------------------------------------------------

def test_verify_filing_returns_the_frozen_fields(wired):
    out = asyncio.run(m.verify_filing("text"))
    assert set(out) == FROZEN_RETURN_FIELDS["verify_filing"]


def test_get_record_returns_the_frozen_fields(wired):
    # not found
    out = asyncio.run(m.get_record("nope"))
    assert set(out) == FROZEN_RETURN_FIELDS["get_record_not_found"]
    # found
    record = wired.append(
        EventType.CHECK_EXECUTED,
        correlation_id="c1",
        content_digest="sha256:x",
        payload={"check": "citation_existence"},
    )
    out = asyncio.run(m.get_record(record.event_id))
    assert set(out) == FROZEN_RETURN_FIELDS["get_record_found"]


def test_list_grounding_sources_returns_the_frozen_fields(wired):
    [item] = asyncio.run(m.list_grounding_sources())
    assert set(item) == FROZEN_RETURN_FIELDS["list_grounding_sources_item"]
