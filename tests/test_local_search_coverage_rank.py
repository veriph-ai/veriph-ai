"""R0 v2 §1: the local search orders clusters by COVERAGE (distinct query terms a row holds), then
bm25, then cluster id.

The fixture is built so the two orders DISAGREE: a short row holding one query term, repeated, beats
a long row holding all three on bm25 -- asserted first, so the coverage assertion could fail. Within
one coverage tier, bm25 decides.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest

from beacon.groundtruth.local_search import LocalSearchSource

FILLER = " ".join(f"filler{i}" for i in range(400))
ROWS = {
    # rowid: (cluster_id, body)
    1: (101, "alpha alpha alpha alpha alpha"),                      # 1 of 3 terms, short
    2: (102, f"alpha bravo charlie {FILLER}"),                      # 3 of 3, long
    3: (103, f"alpha bravo charlie {FILLER[: len(FILLER) // 4]}"),  # 3 of 3, shorter
}
# common rows make "bravo" and "charlie" low-IDF, so "alpha" is the rare term bm25 rewards
ROWS.update({10 + i: (200 + i, f"bravo charlie delta{i}") for i in range(30)})


@pytest.fixture
def src(tmp_path):
    fts = sqlite3.connect(tmp_path / "fts.sqlite")
    fts.execute("CREATE VIRTUAL TABLE ft USING fts5(body, cluster_id UNINDEXED, opinion_id UNINDEXED, "
                "tokenize='porter')")
    for rowid, (cid, body) in ROWS.items():
        fts.execute("INSERT INTO ft(rowid, body, cluster_id, opinion_id) VALUES (?, ?, ?, ?)",
                    (rowid, body, cid, cid))
    fts.execute("CREATE TABLE provenance (key TEXT, value TEXT)")
    fts.execute("INSERT INTO provenance VALUES ('source_snapshot_id', 'snap')")
    fts.commit()
    store = sqlite3.connect(tmp_path / "store.sqlite")
    store.execute("CREATE TABLE clusters (cluster_id INTEGER, case_name TEXT, year INTEGER)")
    store.commit()
    side = sqlite3.connect(tmp_path / "side.sqlite")
    side.execute("CREATE TABLE cluster_cites (cluster_id INTEGER, cite TEXT)")
    side.commit()
    (tmp_path / "snap.json").write_text(json.dumps({"snapshot_id": "snap"}))

    def make(rank):
        return LocalSearchSource(fts_path=str(tmp_path / "fts.sqlite"), store_path=str(tmp_path / "store.sqlite"),
                                 sidecar_path=str(tmp_path / "side.sqlite"),
                                 snapshot_sidecar=str(tmp_path / "snap.json"), rank=rank)
    return make


def order(source, query="alpha bravo charlie", limit=40):
    return [a.source_uri for a in asyncio.run(source.search(query, limit=limit))]


def test_bm25_prefers_the_short_one_term_row(src):
    # the precondition that makes the coverage test able to fail
    assert order(src("bm25"))[0] == "local-cluster:101"


def test_coverage_puts_rows_holding_every_term_first(src):
    got = order(src("coverage"))
    assert got[:2] == ["local-cluster:103", "local-cluster:102"]  # 3/3 tier, bm25 inside it
    assert set(got[2:32]) == {f"local-cluster:{200 + i}" for i in range(30)}  # 2/3 tier
    assert got[32:] == ["local-cluster:101"]  # 1/3, though bm25 ranks it first


def test_unknown_rank_mode_is_refused(src):
    with pytest.raises(ValueError):
        src("idf")
