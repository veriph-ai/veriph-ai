"""The local search is GATED on its snapshot.

A stale index must never become a confident "nothing found", so a search over an index built from a
different store snapshot is refused -- as GroundTruthUnavailable, which the check reports as NOT
SEARCHED -- unless a passing E0 equivalence record names both ids. The hole these tests close: an
index with no snapshot id and an E0 record with no `fts_snapshot` compared None == None and passed.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest

from beacon.groundtruth.courtlistener import GroundTruthUnavailable
from beacon.groundtruth.local_search import LocalSearchSource


def build(tmp_path, *, index_id, store_id, record=None):
    fts = sqlite3.connect(tmp_path / "fts.sqlite")
    fts.execute("CREATE VIRTUAL TABLE ft USING fts5(body, cluster_id UNINDEXED, opinion_id UNINDEXED, "
                "tokenize='porter')")
    fts.execute("INSERT INTO ft(rowid, body, cluster_id, opinion_id) VALUES (1, 'alpha bravo', 7, 7)")
    fts.execute("CREATE TABLE provenance (key TEXT, value TEXT)")
    if index_id is not None:
        fts.execute("INSERT INTO provenance VALUES ('source_snapshot_id', ?)", (index_id,))
    fts.commit()
    sqlite3.connect(tmp_path / "store.sqlite").execute(
        "CREATE TABLE clusters (cluster_id INTEGER, case_name TEXT, year INTEGER)")
    sqlite3.connect(tmp_path / "side.sqlite").execute("CREATE TABLE cluster_cites (cluster_id INTEGER, cite TEXT)")
    (tmp_path / "snap.json").write_text(json.dumps({"snapshot_id": store_id}))
    rec = None
    if record is not None:
        rec = tmp_path / "e0.json"
        rec.write_text(json.dumps(record))
    return LocalSearchSource(fts_path=str(tmp_path / "fts.sqlite"), store_path=str(tmp_path / "store.sqlite"),
                             sidecar_path=str(tmp_path / "side.sqlite"), snapshot_sidecar=str(tmp_path / "snap.json"),
                             equivalence_record=str(rec) if rec else None)


def refused(src) -> bool:
    try:
        asyncio.run(src.search("alpha", limit=10))
    except GroundTruthUnavailable:
        return True
    return False


def test_a_snapshot_mismatch_with_no_record_is_refused(tmp_path):
    src = build(tmp_path, index_id="idx-a", store_id="store-b")
    assert src.gate_reason and refused(src)


def test_a_missing_index_snapshot_id_is_refused_even_by_a_record_that_omits_it(tmp_path):
    # the None == None hole: no index id, and an E0 record with no fts_snapshot
    src = build(tmp_path, index_id=None, store_id="store-b", record={"E0": "PASS", "store_snapshot": "store-b"})
    assert src.gate_reason and refused(src)


def test_a_passing_e0_record_naming_both_ids_is_accepted(tmp_path):
    src = build(tmp_path, index_id="idx-a", store_id="store-b",
                record={"E0": "PASS", "fts_snapshot": "idx-a", "store_snapshot": "store-b"})
    assert src.gate_reason is None and not refused(src)
    assert [a.source_uri for a in asyncio.run(src.search("alpha", limit=10))] == ["local-cluster:7"]


@pytest.mark.parametrize("record", [
    {"E0": "FAIL", "fts_snapshot": "idx-a", "store_snapshot": "store-b"},
    {"E0": "PASS", "fts_snapshot": "idx-other", "store_snapshot": "store-b"},
    {"E0": "PASS", "fts_snapshot": "idx-a", "store_snapshot": "store-other"},
])
def test_a_record_that_does_not_pass_or_name_both_is_refused(tmp_path, record):
    assert refused(build(tmp_path, index_id="idx-a", store_id="store-b", record=record))
