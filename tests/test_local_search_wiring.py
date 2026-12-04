"""The adverse wiring.

Each test here fails on the code before it:
  condition 3  a court crowded out of the ranked list raises, so the check reports it NOT SEARCHED,
               never a confident "nothing found"
  condition 4  a missing file does not crash construction; every search raises it as unavailable
  condition 5  a court-scoped search needs a passing S0 record for THIS sidecar, store and index, and
               the search provenance states both coverage limits verbatim
  rank reuse   a second court reuses the ranking, with the output a fresh instance gives
  split source SplitSource resolves from the store source and searches from the local index
"""
from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest

from beacon.groundtruth.courtlistener import GroundTruthSource, GroundTruthUnavailable
from beacon.groundtruth.local_search import LocalSearchSource, SplitSource

# cluster -> court. Ranked by coverage then bm25, "big" clusters come first; "small" has one cluster, last.
CLUSTERS = {1: "big", 2: "big", 3: "big", 4: "small", 5: None}  # 5 has no court in the map
BODIES = {1: "alpha bravo", 2: "alpha bravo", 3: "alpha bravo", 4: "alpha", 5: "alpha"}


def files(tmp_path, *, side_prov=(("courts.source", "dockets.csv"), ("courts.rows", "4"))):
    fts = sqlite3.connect(tmp_path / "fts.sqlite")
    fts.execute("CREATE VIRTUAL TABLE ft USING fts5(body, cluster_id UNINDEXED, opinion_id UNINDEXED, "
                "tokenize='porter')")
    for cid, body in BODIES.items():
        fts.execute("INSERT INTO ft(rowid, body, cluster_id, opinion_id) VALUES (?, ?, ?, ?)", (cid, body, cid, cid))
    fts.execute("CREATE TABLE provenance (key TEXT, value TEXT)")
    fts.execute("INSERT INTO provenance VALUES ('source_snapshot_id', 'snap')")
    fts.commit()
    store = sqlite3.connect(tmp_path / "store.sqlite")
    store.execute("CREATE TABLE clusters (cluster_id INTEGER, case_name TEXT, year INTEGER)")
    store.commit()
    side = sqlite3.connect(tmp_path / "side.sqlite")
    side.execute("CREATE TABLE cluster_cites (cluster_id INTEGER, cite TEXT)")
    side.execute("CREATE TABLE cluster_docket (cluster_id INTEGER, docket_id INTEGER)")
    side.execute("CREATE TABLE docket_court (docket_id INTEGER, court_id TEXT)")
    side.execute("CREATE TABLE provenance (key TEXT, value TEXT)")
    for cid, court in CLUSTERS.items():
        if court:
            side.execute("INSERT INTO cluster_docket VALUES (?, ?)", (cid, 100 + cid))
            side.execute("INSERT INTO docket_court VALUES (?, ?)", (100 + cid, court))
    side.executemany("INSERT INTO provenance VALUES (?, ?)", side_prov)
    side.commit()
    (tmp_path / "snap.json").write_text(json.dumps({"snapshot_id": "snap"}))
    return dict(fts_path=str(tmp_path / "fts.sqlite"), store_path=str(tmp_path / "store.sqlite"),
                sidecar_path=str(tmp_path / "side.sqlite"), snapshot_sidecar=str(tmp_path / "snap.json"))


def s0(tmp_path, sidecar_id, **over):
    rec = {"S0": "PASS", "sidecar_id": sidecar_id, "store_snapshot": "snap", "fts_snapshot": "snap",
           "index_clusters": 5, "index_no_court": 1, "index_no_court_all_absent_from_store": True,
           "store_not_index": 3}
    rec.update(over)
    path = tmp_path / "s0.json"
    path.write_text(json.dumps(rec))
    return str(path)


def source(tmp_path, record="match", **kw):
    paths = files(tmp_path)
    if record == "match":
        sid = LocalSearchSource(**paths, court_map_record=None).sidecar_id
        record = s0(tmp_path, sid)
    return LocalSearchSource(**paths, court_map_record=record, **kw)


def ids(results):
    return [a.source_uri for a in results]


# condition 3 ---------------------------------------------------------------------------------------

def test_a_court_crowded_out_at_rank_depth_is_not_searched(tmp_path):
    src = source(tmp_path, rank_depth=3)  # clusters 1-3 fill the ranked list; "small" (4) is past it
    with pytest.raises(GroundTruthUnavailable, match="crowded out"):
        asyncio.run(src.search("alpha bravo", jurisdiction="small", limit=10))
    assert src.last_stats["depth_exhausted"] is True


def test_a_court_found_within_rank_depth_is_searched(tmp_path):
    # the same court, given room, is found: the raise above is the depth, not the court
    src = source(tmp_path, rank_depth=5000)
    assert ids(asyncio.run(src.search("alpha bravo", jurisdiction="small", limit=10))) == ["local-cluster:4"]


# condition 4 ---------------------------------------------------------------------------------------

def test_a_missing_index_file_is_unavailable_at_search_not_a_crash_at_construction(tmp_path):
    paths = files(tmp_path)
    paths["fts_path"] = str(tmp_path / "absent.sqlite")
    src = LocalSearchSource(**paths, court_map_record=None)
    assert src.init_error
    with pytest.raises(GroundTruthUnavailable, match="unavailable"):
        asyncio.run(src.search("alpha"))


# condition 5 ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("record", [
    None,
    "other-sidecar",
    "fail",
    "other-store",
    "other-index",
])
def test_a_court_scoped_search_needs_a_passing_s0_for_this_sidecar_and_store(tmp_path, record):
    paths = files(tmp_path)
    sid = LocalSearchSource(**paths, court_map_record=None).sidecar_id
    rec = {None: None,
           "other-sidecar": s0(tmp_path, "0" * 16),
           "fail": s0(tmp_path, sid, S0="FAIL"),
           "other-store": s0(tmp_path, sid, store_snapshot="older"),
           "other-index": s0(tmp_path, sid, fts_snapshot="older")}[record]
    src = LocalSearchSource(**paths, court_map_record=rec)
    with pytest.raises(GroundTruthUnavailable, match="cannot scope to a court"):
        asyncio.run(src.search("alpha", jurisdiction="big"))
    assert ids(asyncio.run(src.search("alpha", limit=10)))  # an unscoped search does not use the map


def test_a_rebuilt_sidecar_does_not_inherit_the_old_s0(tmp_path):
    paths = files(tmp_path)
    old = LocalSearchSource(**paths, court_map_record=None).sidecar_id
    side = sqlite3.connect(paths["sidecar_path"])
    side.execute("UPDATE provenance SET value = '5' WHERE key = 'courts.rows'")
    side.commit()
    src = LocalSearchSource(**paths, court_map_record=s0(tmp_path, old))
    assert src.sidecar_id != old and src.court_gate_reason


def test_the_provenance_states_the_unmapped_count(tmp_path):
    src = source(tmp_path)
    assert src.court_gate_reason is None
    text = src.search_provenance()
    assert "snap" in text and src.sidecar_id in text
    assert "1 of 5 indexed clusters have no court in the court map (all 1 are absent from the store) and " \
           "cannot surface in a court-scoped search." in text
    assert "equivalence record" not in text  # index and store snapshots are equal in this fixture
    assert "3 store clusters are not in the index and cannot surface in any local search." in text


# rank reuse ----------------------------------------------------------------------------------------

def test_a_second_court_reuses_the_ranking_with_the_same_output(tmp_path):
    paths = files(tmp_path)
    rec = s0(tmp_path, LocalSearchSource(**paths, court_map_record=None).sidecar_id)
    src = LocalSearchSource(**paths, court_map_record=rec)
    asyncio.run(src.search("alpha bravo", jurisdiction="big"))
    assert src.last_stats["rank_cached"] is False and len(src.last_stats["coverage_term_s"]) == 2
    got = ids(asyncio.run(src.search("alpha bravo", jurisdiction="small")))
    assert src.last_stats["rank_cached"] is True
    fresh = LocalSearchSource(**paths, court_map_record=rec)  # the same files; only the cache differs
    assert got == ids(asyncio.run(fresh.search("alpha bravo", jurisdiction="small"))) == ["local-cluster:4"]
    assert fresh.last_stats["rank_cached"] is False


# split source --------------------------------------------------------------------------------------

class _Store(GroundTruthSource):
    name = "store"

    def corpus_version(self):
        return {"source": "store", "snapshot": "snap"}

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return ("resolved", citation)

    async def search(self, query, *, jurisdiction=None, limit=10):
        raise AssertionError("the store source must not be searched")


def test_split_source_resolves_from_the_store_and_searches_locally(tmp_path):
    split = SplitSource(resolve_from=_Store(), search_from=source(tmp_path))
    assert split.name == "store" and split.corpus_version()["source"] == "store"
    assert asyncio.run(split.resolve("1 U.S. 1")) == ("resolved", "1 U.S. 1")
    assert ids(asyncio.run(split.search("alpha", jurisdiction="small"))) == ["local-cluster:4"]
    assert split.search_provenance().startswith("The candidate search was answered from the LOCAL")
    assert split.supports_search
