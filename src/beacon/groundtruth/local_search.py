"""Topical search over the LOCAL corpus, for adverse-authority in local-only mode.

Behind the existing `GroundTruthSource.search` interface, so `adverse_authority.py` does not
change.

Three read-only files, none written:
  beacon-fts.sqlite      FTS5 over every sub-opinion (body, cluster_id, opinion_id), porter
  beacon.sqlite          clusters: case_name, year
  adverse-sidecar.sqlite cluster -> cites, cluster -> docket -> court (CourtListener bulk 2026-06-30)

🔴 THE INDEX IS GATED ON ITS SNAPSHOT. The FTS file records the store snapshot it was built from.
A different store snapshot is refused -- raised as `GroundTruthUnavailable`, which the check
reports per court as NOT SEARCHED -- unless an equivalence record (E0) names both ids. A
stale index must never become a confident "nothing found".

⚠️ Not CourtListener's search. CL ranks with its own engine over a live index; this is BM25 over
a 2026-06-30 snapshot. Agreement with CL is not validation, and disagreement is not error.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from pathlib import Path

from beacon.datapaths import data_root
from beacon.groundtruth.courtlistener import GroundTruthSource, GroundTruthUnavailable
from beacon.schema import Authority

#: The defaults are resolved from `$BEACON_DATA_ROOT` when this source is built, never at import:
#: importing the module must work with the variable unset. S0 (condition 5): the record that the
#: sidecar's court map was checked against THIS store lives under the same folder.
_FROM_DATA_ROOT = object()

#: The model is asked for a query "with no operators or quotation marks", but FTS5 syntax would
#: still break on stray punctuation or a bare AND/NOT/NEAR. Every kept token is QUOTED, so each is
#: a literal term and nothing in the model's text is ever parsed as an operator.
_TOKEN = re.compile(r"[a-z0-9]+")
MAX_TOKENS = 32
STOP = frozenset(
    "a an and are as at be by for from has have in is it its of on or that the this to was were "
    "will with not no nor but if then than so such which who whom whose what when where why how "
    "v vs".split()
)
#: Ranked matches read before the court filter. FTS5 cannot filter an UNINDEXED column before
#: ranking, so a small court can be crowded out of a short list; the depth is a measured
#: parameter, not a guarantee, and a court with fewer than `limit` survivors is reported.
RANK_DEPTH = 5000
#: Sub-opinion rows read per cluster kept: the pool is POOL_PER_CLUSTER x the clusters kept (RANK_DEPTH when
#: scoped, `limit` when not), ranked by bm25 before grouping. Rows past it are never seen by either order.
POOL_PER_CLUSTER = 4
#: Clusters are ordered by COVERAGE -- the number of distinct query terms a row holds, every term
#: counted equally -- then by bm25, then by cluster id. The pool is unchanged: the same bm25-ranked
#: rows as before, only
#: re-ordered. ⚠️ No IDF: a row holding more generic words beats one holding fewer specific words, and a
#: long opinion holds more words. "bm25" is the previous order, kept for measuring that cost.
RANK_MODES = ("coverage", "bm25")
#: Ranked lists kept per instance, keyed by (query, depth, order). The check searches ONE query once per binding
#: court, and the court filter runs after ranking, so every court after the first reuses the ranking. Output is
#: unchanged by construction.
RANK_CACHE = 8


def query_terms(text: str) -> list[str]:
    """The distinct kept tokens of the model's query, in order."""
    seen: list[str] = []
    for tok in _TOKEN.findall((text or "").lower()):
        if tok in STOP or len(tok) < 2 or tok in seen:
            continue
        seen.append(tok)
        if len(seen) >= MAX_TOKENS:
            break
    return seen


def fts_query(text: str) -> str | None:
    """The model's query as an FTS5 OR of quoted literal tokens; None if nothing survives."""
    seen = query_terms(text)
    return " OR ".join(f'"{t}"' for t in seen) if seen else None


def _ro(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True, check_same_thread=False)
    return con


def _close_all(obj, names) -> None:
    for n in names:
        con = getattr(obj, n, None)
        if con is not None:
            con.close()
            setattr(obj, n, None)


class LocalSearchSource(GroundTruthSource):
    """`search()` only. Resolution stays with whatever source the caller already wires."""

    name = "local-fts"

    def __init__(
        self,
        *,
        fts_path: str = _FROM_DATA_ROOT,
        store_path: str = _FROM_DATA_ROOT,
        sidecar_path: str = _FROM_DATA_ROOT,
        snapshot_sidecar: str = _FROM_DATA_ROOT,
        equivalence_record: str | None = None,
        court_map_record: str | None = _FROM_DATA_ROOT,
        rank_depth: int = RANK_DEPTH,
        rank: str = "coverage",
    ) -> None:
        # Resolve the defaults from the local data folder BEFORE the try below: an unset or empty
        # $BEACON_DATA_ROOT is a missing setting, not a missing file, and must not become init_error.
        _needs_root = (fts_path is _FROM_DATA_ROOT or store_path is _FROM_DATA_ROOT
                       or sidecar_path is _FROM_DATA_ROOT or snapshot_sidecar is _FROM_DATA_ROOT)
        _court_map_from_root = court_map_record is _FROM_DATA_ROOT
        _root = None
        _court_map_error: str | None = None
        if _needs_root or _court_map_from_root:
            try:
                _root = data_root()
            except ValueError as exc:
                if _needs_root:
                    raise
                # Only the court-map record wanted the folder: treat the record as unreadable, so a
                # court-scoped search is refused, and carry the reason.
                _court_map_error = str(exc)
                court_map_record = None
        if _root is not None:
            if fts_path is _FROM_DATA_ROOT:
                fts_path = str(_root / "courtlistener/beacon-fts.sqlite")
            if store_path is _FROM_DATA_ROOT:
                store_path = str(_root / "courtlistener/beacon.sqlite")
            if sidecar_path is _FROM_DATA_ROOT:
                sidecar_path = str(_root / "adverse-local-search-2026-10-16/sidecar/adverse-sidecar.sqlite")
            if snapshot_sidecar is _FROM_DATA_ROOT:
                snapshot_sidecar = str(_root / "courtlistener/beacon.snapshot.json")
            if _court_map_from_root:
                court_map_record = str(_root / "adverse-local-search-2026-10-16/wiring/s0/s0.json")
        if rank not in RANK_MODES:
            raise ValueError(f"rank must be one of {RANK_MODES}")
        self.rank = rank
        self.rank_depth = rank_depth
        self.last_stats: dict = {}
        self._ranked: OrderedDict[tuple, list] = OrderedDict()
        # Every to_thread search on this source shares its three connections, the shared TEMP table,
        # last_stats, _term_s and the rank cache. Interleaved, they returned wrong results and raised
        # (31 of 160 differed, 65 raised), so a whole search is one critical section per source.
        self._search_lock = threading.Lock()
        self.index_snapshot = self.store_snapshot = None
        self.gate_reason: str | None = None
        self.has_courts = False
        self.sidecar_id: str | None = None
        self.court_map: dict = {}
        self.court_gate_reason: str | None = None
        # 🔴 Condition 4: a missing or unreadable file must not crash the run at construction. It is
        # kept, and every search raises it as GroundTruthUnavailable, which the check reports as
        # NOT SEARCHED.
        self.init_error: str | None = None
        try:
            self._fts = _ro(fts_path)
            self._store = _ro(store_path)
            self._side = _ro(sidecar_path)
            prov = dict(self._fts.execute("SELECT key, value FROM provenance"))
            self.index_snapshot = prov.get("source_snapshot_id")
            side = json.loads(Path(snapshot_sidecar).read_text(encoding="utf-8"))
            self.store_snapshot = None if side.get("stale") else side.get("snapshot_id")
            self.gate_reason = self._gate(equivalence_record)
            tables = {r[0] for r in self._side.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.has_courts = {"cluster_docket", "docket_court"} <= tables
            # The sidecar's id is DERIVED from its own provenance rows (sources, sizes, mtimes, row counts,
            # build times), so no data file is written to name it; a rebuild changes it.
            rows = sorted(self._side.execute("SELECT key, value FROM provenance")) if "provenance" in tables else []
            if rows:
                self.sidecar_id = hashlib.sha256(
                    "".join(f"{k}\t{v}\n" for k, v in rows).encode()).hexdigest()[:16]
                self.court_gate_reason = (_court_map_error if _court_map_error is not None
                                          else self._court_gate(court_map_record))
            else:
                self.court_gate_reason = "the sidecar records no provenance, so no court-map record can name it"
        except (sqlite3.Error, OSError, ValueError) as exc:  # ValueError: a malformed JSON sidecar or record
            self.init_error = f"{type(exc).__name__}: {exc}"

    def _gate(self, equivalence_record: str | None) -> str | None:
        """None when the index may be used; otherwise the reason it may not."""
        if not self.store_snapshot:
            return "the store's snapshot id is unknown or stale"
        # A missing index id must refuse here: below, None would equal a record's missing fts_snapshot.
        if not self.index_snapshot:
            return "the search index's snapshot id is unknown"
        if self.index_snapshot == self.store_snapshot:
            return None
        if equivalence_record:
            rec = json.loads(Path(equivalence_record).read_text(encoding="utf-8"))
            if (rec.get("E0") == "PASS" and rec.get("fts_snapshot") == self.index_snapshot
                    and rec.get("store_snapshot") == self.store_snapshot):
                return None
        return (f"the search index was built from snapshot {self.index_snapshot}, the store is "
                f"{self.store_snapshot}, and no passing equivalence record names both")

    def _court_gate(self, record: str | None) -> str | None:
        """🔴 Condition 5. None when the court map may scope a search; otherwise why it may not.

        The sidecar maps cluster -> docket -> court from CourtListener's bulk files, not from the store, so
        an indexed cluster with no row in it silently can never surface in a court-scoped search. S0 measures
        that over the population the search READS -- every cluster in the index -- and also how many store
        clusters the index does not hold; both are disclosed in `search_provenance`.
        A record for any other sidecar, store or index does not carry over: the change re-runs S0."""
        if not record:
            return "no court-map record (S0) is configured"
        try:
            rec = json.loads(Path(record).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return f"the court-map record (S0) cannot be read: {type(exc).__name__}"
        if rec.get("S0") != "PASS":
            return "the court-map record (S0) is not a PASS"
        made_for = (rec.get("sidecar_id"), rec.get("store_snapshot"), rec.get("fts_snapshot"))
        if made_for != (self.sidecar_id, self.store_snapshot, self.index_snapshot):
            return (f"the court-map record (S0) was made for sidecar, store and index {made_for}, not "
                    f"{(self.sidecar_id, self.store_snapshot, self.index_snapshot)}")
        if not all(isinstance(rec.get(k), int) for k in ("index_no_court", "index_clusters", "store_not_index")):
            return "the court-map record (S0) does not state its index and store counts"
        self.court_map = rec
        return None

    def close(self) -> None:
        """Close the three read-only connections (see `close_shipped_source`)."""
        _close_all(self, ("_fts", "_store", "_side"))

    def search_provenance(self) -> str:
        """The local search population, stated for the record (emitted verbatim by the check)."""
        text = (f"The candidate search was answered from the LOCAL full-text index built from store snapshot "
                f"{self.index_snapshot}, not from CourtListener's search, and is bound to that snapshot.")
        if self.store_snapshot != self.index_snapshot:
            text += f" It is used with store {self.store_snapshot} under a passing equivalence record (E0)."
        if self.court_map:
            n, m = self.court_map["index_no_court"], self.court_map["index_clusters"]
            absent = f" (all {n:,} are absent from the store)" if self.court_map.get(
                "index_no_court_all_absent_from_store") else ""
            text += (f" {n:,} of {m:,} indexed clusters have no court in the court map{absent} and cannot "
                     f"surface in a court-scoped search. {self.court_map['store_not_index']:,} store clusters "
                     f"are not in the index and cannot surface in any local search. Court map: sidecar "
                     f"{self.sidecar_id}.")
        return text

    async def resolve(self, citation: str, *, need_text: bool = False, asserted_name=None):
        raise NotImplementedError("LocalSearchSource searches only; resolve with the store source")

    async def search(self, query: str, *, jurisdiction: str | None = None, limit: int = 10) -> list[Authority]:
        if self.init_error:
            raise GroundTruthUnavailable(f"local search unavailable: {self.init_error}")
        if self.gate_reason:
            raise GroundTruthUnavailable(f"local search refused: {self.gate_reason}")
        if jurisdiction and not self.has_courts:
            raise GroundTruthUnavailable(
                "local search cannot scope to a court: the court map is not built")
        if jurisdiction and self.court_gate_reason:
            raise GroundTruthUnavailable(f"local search cannot scope to a court: {self.court_gate_reason}")
        return await asyncio.to_thread(self._search, query, jurisdiction, limit)

    def _search(self, query: str, jurisdiction: str | None, limit: int) -> list[Authority]:
        with self._search_lock:
            return self._search_locked(query, jurisdiction, limit)

    def _search_locked(self, query: str, jurisdiction: str | None, limit: int) -> list[Authority]:
        q = fts_query(query)
        if not q:
            self.last_stats = {"query": None, "matched_clusters": 0}
            return []
        keep = self.rank_depth if jurisdiction else limit
        pool = POOL_PER_CLUSTER * keep
        key = (q, keep, self.rank)
        hit = self._ranked.get(key)
        if hit is not None:
            ranked, pool_full = hit
            self._ranked.move_to_end(key)
            cached = True
        else:
            ranked = self._rank(q, query, pool, keep)
            pool_full = self._pool_full
            self._ranked[key] = (ranked, pool_full)
            if len(self._ranked) > RANK_CACHE:
                self._ranked.popitem(last=False)
            cached = False
        out: list[Authority] = []
        for cluster_id, _score in ranked:
            court = self._court(cluster_id) if self.has_courts else None
            if jurisdiction and court != jurisdiction:
                continue
            out.append(self._authority(cluster_id, court))
            if len(out) >= limit:
                break
        # The pool is cut at `pool` ROWS, so a full pool holding fewer than rank_depth clusters was cut
        # too, and a court past the cut was not searched to the end.
        exhausted = bool(jurisdiction) and (pool_full or len(ranked) >= self.rank_depth) and len(out) < limit
        self.last_stats = {"query": q, "ranked": len(ranked), "returned": len(out), "depth_exhausted": exhausted,
                           "pool_full": pool_full,
                           "rank_cached": cached, "coverage_term_s": [] if cached else self._term_s}
        if exhausted:
            # 🔴 Condition 3: a court crowded out of the ranked list was NOT searched to the end.
            # Raised per court, so the check reports the position as partially searched, never as a
            # confident "nothing found". The 1-9 results found on it are not used (accepted while
            # the check is OFF in local-only runs; the alternative returns when it is switched on).
            raise GroundTruthUnavailable(
                f"local search: court {jurisdiction} was crowded out of the top {self.rank_depth} ranked "
                f"clusters ({len(out)} of {limit} found), so it was not searched to the end")
        return out

    def _rank(self, q: str, query: str, pool: int, keep: int) -> list:
        self._term_s: list[float] = []
        if self.rank == "bm25":
            ranked = self._fts.execute(
                # bm25 is FTS5's `rank` here. An auxiliary function cannot sit inside an aggregate, and
                # SQLite flattens a plain subquery back into one, so the inner query is ranked and
                # LIMITed (which blocks flattening) over SUB-OPINIONS, and grouped to clusters outside.
                # count(*) gives the rows per cluster: their sum is the pool's rows whenever every cluster is
                # returned. When the outer LIMIT cuts clusters the sum falls short, so len(ranked) >= keep counts as
                # full too. So in this order pool_full is True when the pool was full OR the outer LIMIT
                # returned keep clusters, and it can read True for a pool that was not full (75 of 800
                # synthetic searches). The coverage order counts the pool's rows exactly.
                "SELECT cluster_id, min(s) AS best, count(*) FROM ("
                "  SELECT cluster_id, rank AS s FROM ft WHERE ft MATCH ? ORDER BY rank LIMIT ?"
                ") GROUP BY cluster_id ORDER BY best LIMIT ?",
                (q, pool, keep),
            ).fetchall()
            self._pool_full = sum(n for _, _, n in ranked) >= pool or len(ranked) >= keep
            return [(cluster_id, best) for cluster_id, best, _ in ranked]
        return self._coverage_ranked(q, query_terms(query), pool, keep)

    def _coverage_ranked(self, q: str, terms: list[str], pool: int, keep: int) -> list[tuple[int, tuple]]:
        """The same bm25 pool as the "bm25" order, re-ordered by (coverage desc, bm25, cluster id).
        Coverage is counted per pool row per term, each term quoted as the search quotes it."""
        rows = self._fts.execute(
            "SELECT rowid, cluster_id, rank FROM ft WHERE ft MATCH ? ORDER BY rank LIMIT ?", (q, pool)
        ).fetchall()
        self._pool_full = len(rows) >= pool
        # One posting read per TERM, intersected with the pool, instead of one point probe per pool row
        # per term (20,000 x n_terms queries). Same coverage on every row: the term is quoted exactly as
        # the probe quoted it. Each term's seconds are kept in last_stats.
        # The intersection runs in SQL, the pool's rowids in a TEMP table joined to each term's
        # postings, not row by row in Python. Bench on the slowest search: 4.27 s against 11.28 s, equal
        # counts. The table is safe only under _search_lock: a second search's DELETE and refill landing
        # between this one's fill and its joins would count coverage against its pool.
        cov_of = dict.fromkeys((r[0] for r in rows), 0)
        self._fts.execute("CREATE TEMP TABLE IF NOT EXISTS c2pool (id INTEGER PRIMARY KEY)")
        try:
            # The fill is inside the try, so an error in it still reaches the commit below.
            self._fts.execute("DELETE FROM temp.c2pool")
            self._fts.executemany("INSERT INTO temp.c2pool (id) VALUES (?)", ((r,) for r in cov_of))
            for t in terms:
                t0 = time.perf_counter()
                for (rowid,) in self._fts.execute(
                        "SELECT ft.rowid FROM ft CROSS JOIN temp.c2pool p ON p.id = ft.rowid WHERE ft MATCH ?",
                        (f'"{t}"',)):
                    cov_of[rowid] += 1
                self._term_s.append(round(time.perf_counter() - t0, 3))
        finally:
            self._fts.execute("DELETE FROM temp.c2pool")
            # Close the implicit transaction the TEMP writes opened. Harmless today only because _ro opens
            # immutable=1; an index served live would have a snapshot pinned.
            self._fts.commit()
        best: dict[int, tuple[int, float]] = {}
        for rowid, cluster_id, score in rows:
            key = (-cov_of[rowid], score)
            if cluster_id not in best or key < best[cluster_id]:
                best[cluster_id] = key
        order = sorted(best.items(), key=lambda kv: (kv[1], kv[0]))
        return order[:keep]

    def _court(self, cluster_id: int) -> str | None:
        row = self._side.execute(
            "SELECT d.court_id FROM cluster_docket c JOIN docket_court d USING (docket_id) "
            "WHERE c.cluster_id = ?", (cluster_id,)).fetchone()
        return row[0] if row else None

    def _authority(self, cluster_id: int, court: str | None) -> Authority:
        cites = [r[0] for r in self._side.execute(
            "SELECT cite FROM cluster_cites WHERE cluster_id = ? ORDER BY rowid", (cluster_id,))]
        meta = self._store.execute(
            "SELECT case_name, year FROM clusters WHERE cluster_id = ?", (cluster_id,)).fetchone()
        return Authority(
            citation=cites[0] if cites else "",
            parallel_citations=cites[1:],
            case_name=meta[0] if meta else None,
            year=meta[1] if meta else None,
            court=court,
            source_uri=f"local-cluster:{cluster_id}",
            retrieved_from=f"{self.name}:{self.index_snapshot}",
        )


class SplitSource(GroundTruthSource):
    """Resolve from the store, search from the local index.

    Everything but `search` and `search_provenance` is the resolving source's, so a run's corpus record,
    name and resolution are unchanged; only where the candidate search is answered moves, and the record
    says so verbatim."""

    def __init__(self, resolve_from: GroundTruthSource, search_from: LocalSearchSource) -> None:
        self.resolve_from = resolve_from
        self.search_from = search_from
        self.name = resolve_from.name

    def corpus_version(self) -> dict[str, object]:
        return self.resolve_from.corpus_version()

    def search_provenance(self) -> str | None:
        return self.search_from.search_provenance()

    async def resolve(self, citation: str, *, need_text: bool = False, asserted_name: str | None = None):
        return await self.resolve_from.resolve(citation, need_text=need_text, asserted_name=asserted_name)

    async def search(self, query: str, *, jurisdiction: str | None = None, limit: int = 10) -> list[Authority]:
        return await self.search_from.search(query, jurisdiction=jurisdiction, limit=limit)

    def __getattr__(self, attr: str):
        # Only reached for attributes not defined here: anything else a caller asks of the store source.
        return getattr(self.__dict__["resolve_from"], attr)
