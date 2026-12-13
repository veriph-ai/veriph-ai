"""The citation-date check's lookups reach the audit log.

The date check makes its own lookup (with the opinion text and the brief's case name, which
are part of the cache key), separate from the existence check's. It wrote no audit row for
it, so a record could not show where a year row's answer came from. On a real run the
existence lookup timed out while the date lookup, minutes later, answered "not found", and
only the first left a row.

Each lookup the date check makes now writes one ground-truth row, found or not, with the
source's reason. A citation the check decides without a lookup (no year, or a year the
citation cannot have) writes none. The case names are made up.
"""
from __future__ import annotations

import asyncio
import inspect
from pathlib import Path

from beacon import mcp_server as m
from beacon.checks import citation_date
from beacon.checks.base import CheckContext
from beacon.checks.citation_date import CitationDateCheck
from beacon.groundtruth.courtlistener import Resolution
from beacon.provenance import AuditLog, EventType
from beacon.schema import Authority, Claim, MatterContext
from test_citation_date_check import CITE, _resolution, _Source, _Verifier


def _rows(tmp_path: Path, resolution: Resolution, authorities: list[Authority]):
    audit = AuditLog(tmp_path / "audit.jsonl")
    source = _Source(resolution)
    ctx = CheckContext(ground_truth=source, verifier=_Verifier(), audit=audit, correlation_id="t",
                       context=MatterContext(jurisdiction="ca2"), content_digest="t")
    claim = Claim(claim_id="c1", text="x", cited_authorities=authorities)
    asyncio.run(CitationDateCheck().run([claim], ctx))
    rows = [r for r in audit if r.event_type in (EventType.GROUND_TRUTH_RETRIEVED, EventType.GROUND_TRUTH_UNAVAILABLE)]
    return rows, source


def _cited(year=2020, name="Velasco Lopez v. Decker"):
    return Authority(citation=CITE, case_name=name, year=year)


def test_a_found_lookup_writes_one_retrieved_row(tmp_path):
    rows, source = _rows(tmp_path, _resolution(D=2020, F=2020, K=None), [_cited()])
    assert source.calls == [(CITE, True)]
    assert len(rows) == 1
    assert rows[0].event_type is EventType.GROUND_TRUTH_RETRIEVED
    assert rows[0].payload == {"citation": CITE, "source": "test", "found": True}


def test_a_not_found_lookup_writes_its_reason(tmp_path):
    rows, _ = _rows(tmp_path, _resolution(D=None, F=None, K=None, found=False), [_cited()])
    assert len(rows) == 1
    assert rows[0].event_type is EventType.GROUND_TRUTH_UNAVAILABLE
    assert rows[0].payload["found"] is False
    assert rows[0].payload["reason"] == "not found in an incomplete corpus"


def test_one_row_per_lookup(tmp_path):
    rows, source = _rows(tmp_path, _resolution(D=2020, F=2020, K=None), [_cited(), _cited(name="Other v. Party")])
    assert len(source.calls) == 2
    assert len(rows) == 2


def test_no_lookup_means_no_row(tmp_path):
    # The twin of the tests above: a citation with no year is decided without a lookup.
    rows, source = _rows(tmp_path, _resolution(D=2020, F=2020, K=None), [_cited(year=None)])
    assert source.calls == []
    assert rows == []


def test_the_record_text_names_the_date_check_as_a_writer():
    # The record's contents are stated in full to a lawyer deciding whether to share it, so
    # every writer of a ground-truth row is named there.
    assert "ctx.record_ground_truth(" in inspect.getsource(citation_date)
    assert "citation-date check for the citations whose year it looks up" in m._RECORD_CONTENTS
