"""C2's intersection runs in SQL, the pool's rowids in a TEMP table on the FTS connection, and a whole search holds one
lock per source, because every to_thread search shares the source's connections and state.

  exact      SQL coverage gives the ranked list the Python loop gave, on every fixture query
  race       fired BOTH ways (10-27): with the lock disabled, at least one of N x TRIES concurrent searches
             differs from its solo run -- so the test can see the race; with the lock, every one equals its solo run,
             plain and with a pause before each C2 join
  lock-held  a search waits while the lock is held, and returns its solo result once released
  full pool  a pool cut at its row limit is exhausted even when it holds fewer
             clusters than the depth, in both orders; and no search leaves a transaction open
  pool cut   pool_full reads True when the bm25 order's outer LIMIT cuts clusters; an error in
             C2's fill still leaves no transaction open

Each fixture query has its own pool, disjoint from the others', and its coverage order is the reverse of its bm25
order, so a search counted against another search's pool falls back to bm25 order and is visibly wrong.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
import threading
import time

import pytest

from beacon.groundtruth import local_search as ls
from beacon.groundtruth.courtlistener import GroundTruthUnavailable
from beacon.groundtruth.local_search import LocalSearchSource

N = 8          # concurrent searches per try
TRIES = 20     # tries per direction: N x TRIES = 160 searches
PAUSE_S = 0.02  # after the fill, before each join


def files(tmp_path):
    fts = sqlite3.connect(tmp_path / "fts.sqlite")
    fts.execute("CREATE VIRTUAL TABLE ft USING fts5(body, cluster_id UNINDEXED, opinion_id UNINDEXED, "
                "tokenize='porter')")
    rid = 0
    for k in range(N):
        a, b = f"apple{k}x", f"berry{k}x"
        # one term, short and repeated: first by bm25; both terms, long: first by coverage
        for body in (f"{a} {a} {a}", f"{a} {b} " + " ".join(f"pad{j}" for j in range(40))):
            rid += 1
            fts.execute("INSERT INTO ft(rowid, body, cluster_id, opinion_id) VALUES (?, ?, ?, ?)", (rid, body, rid, rid))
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
    return dict(fts_path=str(tmp_path / "fts.sqlite"), store_path=str(tmp_path / "store.sqlite"),
                sidecar_path=str(tmp_path / "side.sqlite"), snapshot_sidecar=str(tmp_path / "snap.json"),
                court_map_record=None)


QUERIES = [f"apple{k}x berry{k}x" for k in range(N)]


def ids(results):
    return [a.source_uri for a in results]


def solo(paths):
    return {q: ids(asyncio.run(LocalSearchSource(**paths).search(q, limit=2))) for q in QUERIES}


class _PausedJoins:
    """The source's FTS connection, with a pause (which releases the GIL) before each C2 join."""

    def __init__(self, con):
        self._con = con

    def execute(self, sql, *args):
        if "temp.c2pool p" in sql:
            time.sleep(PAUSE_S)
        return self._con.execute(sql, *args)

    def __getattr__(self, attr):
        return getattr(self._con, attr)


def concurrent(paths, *, lock, pause):
    src = LocalSearchSource(**paths)  # fresh each try: the rank cache would skip C2 on a repeat
    if pause:
        src._fts = _PausedJoins(src._fts)
    if not lock:
        src._search_lock = contextlib.nullcontext()

    async def run():
        return await asyncio.gather(*(src.search(q, limit=2) for q in QUERIES), return_exceptions=True)
    # an exception is a result that differs from the solo run
    return {q: (type(r).__name__ if isinstance(r, BaseException) else ids(r)) for q, r in zip(QUERIES, asyncio.run(run()))}


def differing(paths, **kw):
    alone = solo(paths)
    return [sum(got[q] != alone[q] for q in QUERIES) for got in (concurrent(paths, **kw) for _ in range(TRIES))]


def test_the_fixture_can_show_a_wrong_pool(tmp_path):
    paths = files(tmp_path)
    alone = solo(paths)
    bm25 = {q: ids(asyncio.run(LocalSearchSource(**paths, rank="bm25").search(q, limit=2))) for q in QUERIES}
    assert all(alone[q] != bm25[q] for q in QUERIES)  # zero coverage would visibly change every result


def test_sql_coverage_gives_the_python_loops_ranked_list(tmp_path):
    paths = files(tmp_path)
    src = LocalSearchSource(**paths)
    for q in QUERIES:
        fq, terms = ls.fts_query(q), ls.query_terms(q)
        pool, keep = ls.POOL_PER_CLUSTER * 2, 2
        rows = src._fts.execute("SELECT rowid, cluster_id, rank FROM ft WHERE ft MATCH ? ORDER BY rank LIMIT ?",
                                (fq, pool)).fetchall()
        cov_of = dict.fromkeys((r[0] for r in rows), 0)
        for t in terms:  # the earlier Python loop, verbatim in effect
            for (rowid,) in src._fts.execute("SELECT rowid FROM ft WHERE ft MATCH ?", (f'"{t}"',)):
                if rowid in cov_of:
                    cov_of[rowid] += 1
        best = {}
        for rowid, cluster_id, score in rows:
            k = (-cov_of[rowid], score)
            if cluster_id not in best or k < best[cluster_id]:
                best[cluster_id] = k
        assert src._rank(fq, q, pool, keep) == sorted(best.items(), key=lambda kv: (kv[1], kv[0]))[:keep]


def test_without_the_lock_the_race_is_seen(tmp_path, capsys):
    got = differing(files(tmp_path), lock=False, pause=False)
    with capsys.disabled():
        print(f"\nA1s race, lock DISABLED, no pause: N={N} tries={TRIES} differing={sum(got)}/{N * TRIES} per try={got}")
    assert sum(got) > 0, "the race was not seen: this test cannot detect it, and must not count as a pass"


def test_with_the_lock_every_result_equals_its_solo_run(tmp_path, capsys):
    paths = files(tmp_path)
    for pause in (False, True):
        got = differing(paths, lock=True, pause=pause)
        with capsys.disabled():
            print(f"\nA1s race, lock IN PLACE, pause={PAUSE_S if pause else 0}s: N={N} tries={TRIES} "
                  f"differing={sum(got)}/{N * TRIES}")
        assert got == [0] * TRIES


def test_a_search_waits_while_the_lock_is_held(tmp_path):
    paths = files(tmp_path)
    q = QUERIES[0]
    want = solo(paths)[q]
    src = LocalSearchSource(**paths)
    out = {}
    src._search_lock.acquire()
    try:
        t = threading.Thread(target=lambda: out.setdefault("ids", ids(asyncio.run(src.search(q, limit=2)))))
        t.start()
        t.join(0.5)
        assert t.is_alive() and "ids" not in out  # blocked on the lock
    finally:
        src._search_lock.release()
    t.join(5)
    assert not t.is_alive() and out["ids"] == want


# --- Condition 3 on a full pool, and no open transaction -----------------------------------------------------------
# The fixture: cluster 1 ("big") holds 8 strong sub-opinion
# rows, cluster 2 ("small") 1 weak row, 9th by bm25. At rank_depth=2 the pool is 4 x 2 = 8 rows, all cluster 1, so
# ONE cluster is ranked (< rank_depth) and "small" was never reached: it must raise, not come back empty.

def court_files(tmp_path):
    bodies = [(1, "alpha bravo alpha bravo")] * 8 + [(2, "alpha " + " ".join(f"pad{j}" for j in range(60)))]
    fts = sqlite3.connect(tmp_path / "fts.sqlite")
    fts.execute("CREATE VIRTUAL TABLE ft USING fts5(body, cluster_id UNINDEXED, opinion_id UNINDEXED, "
                "tokenize='porter')")
    for rid, (cid, body) in enumerate(bodies, 1):
        fts.execute("INSERT INTO ft(rowid, body, cluster_id, opinion_id) VALUES (?, ?, ?, ?)", (rid, body, cid, rid))
    fts.execute("CREATE TABLE provenance (key TEXT, value TEXT)")
    fts.execute("INSERT INTO provenance VALUES ('source_snapshot_id', 'snap')")
    fts.commit()
    store = sqlite3.connect(tmp_path / "store.sqlite")
    store.execute("CREATE TABLE clusters (cluster_id INTEGER, case_name TEXT, year INTEGER)")
    store.commit()
    side = sqlite3.connect(tmp_path / "side.sqlite")
    for sql in ("CREATE TABLE cluster_cites (cluster_id INTEGER, cite TEXT)",
                "CREATE TABLE cluster_docket (cluster_id INTEGER, docket_id INTEGER)",
                "CREATE TABLE docket_court (docket_id INTEGER, court_id TEXT)",
                "CREATE TABLE provenance (key TEXT, value TEXT)"):
        side.execute(sql)
    for cid, court in ((1, "big"), (2, "small")):
        side.execute("INSERT INTO cluster_docket VALUES (?, ?)", (cid, 100 + cid))
        side.execute("INSERT INTO docket_court VALUES (?, ?)", (100 + cid, court))
    side.execute("INSERT INTO provenance VALUES ('k', 'v')")
    side.commit()
    (tmp_path / "snap.json").write_text(json.dumps({"snapshot_id": "snap"}))
    paths = dict(fts_path=str(tmp_path / "fts.sqlite"), store_path=str(tmp_path / "store.sqlite"),
                 sidecar_path=str(tmp_path / "side.sqlite"), snapshot_sidecar=str(tmp_path / "snap.json"))
    sid = LocalSearchSource(**paths, court_map_record=None).sidecar_id
    (tmp_path / "s0.json").write_text(json.dumps({
        "S0": "PASS", "sidecar_id": sid, "store_snapshot": "snap", "fts_snapshot": "snap",
        "index_clusters": 2, "index_no_court": 0, "store_not_index": 0}))
    return dict(paths, court_map_record=str(tmp_path / "s0.json"))


@pytest.mark.parametrize("rank", ls.RANK_MODES)
def test_a_full_pool_with_fewer_clusters_than_the_depth_is_exhausted(tmp_path, rank):
    src = LocalSearchSource(**court_files(tmp_path), rank=rank, rank_depth=2)
    with pytest.raises(GroundTruthUnavailable):
        asyncio.run(src.search("alpha bravo", jurisdiction="small", limit=10))
    assert src.last_stats["ranked"] < 2 and src.last_stats["depth_exhausted"]


@pytest.mark.parametrize("rank", ls.RANK_MODES)
def test_a_pool_that_is_not_full_reaches_the_small_court(tmp_path, rank):
    src = LocalSearchSource(**court_files(tmp_path), rank=rank, rank_depth=5000)
    assert ids(asyncio.run(src.search("alpha bravo", jurisdiction="small", limit=10))) == ["local-cluster:2"]
    assert not src.last_stats["depth_exhausted"]


@pytest.mark.parametrize("rank", ls.RANK_MODES)
@pytest.mark.parametrize("court", [None, "big"])
def test_no_search_leaves_a_transaction_open(tmp_path, rank, court):
    # The open implicit transaction was harmless only because _ro opens immutable=1.
    src = LocalSearchSource(**court_files(tmp_path), rank=rank)
    asyncio.run(src.search("alpha bravo", jurisdiction=court, limit=2))
    assert not any(c.in_transaction for c in (src._fts, src._store, src._side))


# --- pool_full under a cutting LIMIT, and no open transaction --------------------------------------------------------

class _FailingFill:
    """The source's FTS connection, raising at C2's INSERT -- after the DELETE has opened a transaction."""

    def __init__(self, con):
        self._con = con

    def executemany(self, sql, *args):
        if "temp.c2pool" in sql:
            raise sqlite3.OperationalError("injected at the C2 fill")
        return self._con.executemany(sql, *args)

    def __getattr__(self, attr):
        return getattr(self._con, attr)


def test_an_error_in_the_c2_fill_leaves_no_transaction_open(tmp_path):
    src = LocalSearchSource(**court_files(tmp_path), rank="coverage")
    con = src._fts
    src._fts = _FailingFill(con)
    with pytest.raises(sqlite3.OperationalError, match="injected"):
        asyncio.run(src.search("alpha bravo", limit=2))
    assert not con.in_transaction


def spread_files(tmp_path):
    # 4 clusters of 2 equal rows: an unscoped limit=1 search reads a full pool of 4 rows from more than one
    # cluster, and the bm25 order's outer LIMIT keeps one, so the kept clusters' rows sum to less than the pool.
    fts = sqlite3.connect(tmp_path / "fts.sqlite")
    fts.execute("CREATE VIRTUAL TABLE ft USING fts5(body, cluster_id UNINDEXED, opinion_id UNINDEXED, "
                "tokenize='porter')")
    for rid in range(1, 9):
        fts.execute("INSERT INTO ft(rowid, body, cluster_id, opinion_id) VALUES (?, ?, ?, ?)",
                    (rid, "alpha alpha", (rid + 1) // 2, rid))
    fts.execute("CREATE TABLE provenance (key TEXT, value TEXT)")
    fts.execute("INSERT INTO provenance VALUES ('source_snapshot_id', 'snap')")
    fts.commit()
    return files_beside(tmp_path)


def files_beside(tmp_path):
    store = sqlite3.connect(tmp_path / "store.sqlite")
    store.execute("CREATE TABLE clusters (cluster_id INTEGER, case_name TEXT, year INTEGER)")
    store.commit()
    side = sqlite3.connect(tmp_path / "side.sqlite")
    side.execute("CREATE TABLE cluster_cites (cluster_id INTEGER, cite TEXT)")
    side.commit()
    (tmp_path / "snap.json").write_text(json.dumps({"snapshot_id": "snap"}))
    return dict(fts_path=str(tmp_path / "fts.sqlite"), store_path=str(tmp_path / "store.sqlite"),
                sidecar_path=str(tmp_path / "side.sqlite"), snapshot_sidecar=str(tmp_path / "snap.json"),
                court_map_record=None)


@pytest.mark.parametrize("rank", ls.RANK_MODES)
def test_pool_full_reads_true_when_the_outer_limit_cuts_clusters(tmp_path, rank):
    src = LocalSearchSource(**spread_files(tmp_path), rank=rank)
    asyncio.run(src.search("alpha", limit=1))
    assert src.last_stats["ranked"] == 1 and src.last_stats["pool_full"]
