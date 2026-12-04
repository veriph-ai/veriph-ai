"""§6 — a result without an identified corpus snapshot is uncomparable.

The canary separates **model** drift (movement with a static commit) from **code**
drift (movement elsewhere with a stable canary). ⚠️ **Corpus drift is invisible to
both**: a reload moves ground truth underneath a static commit and a static model,
so the canary reports movement it will attribute to one of the two causes it exists
to separate. F6, 2026-08-20.

**The load-bearing property here is refusal.** Counting 10M rows takes minutes, so
the counts are cached — and a cache that does not notice the file changed beneath
it is the failure this project keeps finding. `beacon.stats.json` was exactly that:
pre-reload opinion counts, no knowledge of `opinion_texts`, and no way to tell.
"""

from __future__ import annotations

import json

import pytest

from beacon.groundtruth.local_store import (
    SNAPSHOT_SIDECAR,
    LocalOpinionStore,
    snapshot_manifest,
)


@pytest.fixture
def corpus(tmp_path):
    db = tmp_path / "t.sqlite"
    s = LocalOpinionStore(db)
    s._db.execute("INSERT INTO citation_map VALUES (?, ?)", ("347 us 483", 1))
    s._db.execute("INSERT INTO clusters VALUES (?,?,?,?,?)", (1, "Brown", 1954, "Published", 0))
    s._db.commit()
    s.close()
    return db


class TestItRefusesRatherThanGuessing:
    def test_no_sidecar_yields_no_snapshot_id(self, corpus):
        m = snapshot_manifest(corpus)
        assert m["snapshot_id"] is None
        assert m["stale"] is True
        assert "NOT identified" in m["reason"]

    def test_a_stale_sidecar_is_refused_not_used(self, corpus):
        first = snapshot_manifest(corpus, recompute=True)
        assert first["snapshot_id"]

        # The corpus changes underneath the cache — the real failure mode.
        s = LocalOpinionStore(corpus)
        s._db.execute("INSERT INTO citation_map VALUES (?, ?)", ("410 us 113", 2))
        s._db.commit()
        s.close()

        again = snapshot_manifest(corpus)
        assert again["snapshot_id"] is None, (
            "a changed corpus returned its old snapshot id — every comparison "
            "against it would be silently wrong"
        )
        assert again["stale"] is True

    def test_recompute_after_a_change_yields_a_DIFFERENT_id(self, corpus):
        before = snapshot_manifest(corpus, recompute=True)["snapshot_id"]
        s = LocalOpinionStore(corpus)
        s._db.execute("INSERT INTO citation_map VALUES (?, ?)", ("410 us 113", 2))
        s._db.commit()
        s.close()
        after = snapshot_manifest(corpus, recompute=True)["snapshot_id"]

        assert before and after and before != after, (
            "a corpus change did not change the snapshot id — the canary could "
            "not see the reload"
        )


class TestTheIdIsStableAndCheap:
    def test_the_same_corpus_yields_the_same_id(self, corpus):
        a = snapshot_manifest(corpus, recompute=True)["snapshot_id"]
        b = snapshot_manifest(corpus, recompute=True)["snapshot_id"]
        assert a == b

    def test_a_cached_lookup_reads_the_sidecar_rather_than_recounting(self, corpus):
        """The hot path must not COUNT(*) — minutes on the real corpus.

        Proved structurally: a sentinel written into the sidecar comes back out.
        If the lookup recomputed, the sentinel would be overwritten by the real
        count and this would fail.
        """
        snapshot_manifest(corpus, recompute=True)
        sidecar = corpus.parent / SNAPSHOT_SIDECAR

        data = json.loads(sidecar.read_text())
        data["counts"]["clusters"] = -12345
        sidecar.write_text(json.dumps(data))

        m = snapshot_manifest(corpus)
        assert m["counts"]["clusters"] == -12345, "the cache was bypassed"
        assert m["stale"] is False

    def test_the_sidecar_records_what_the_id_is_derived_from(self, corpus):
        snapshot_manifest(corpus, recompute=True)
        data = json.loads((corpus.parent / SNAPSHOT_SIDECAR).read_text())
        assert "counts" in data and "fingerprint" in data
        assert "opinion_texts" in data["counts"], (
            "the sub-opinion table is not in the fingerprint, so the 2026-08-20 "
            "reload would not have changed the id"
        )


class TestTheResolutionCarriesIt:
    def test_corpus_version_reports_the_snapshot_and_its_staleness(self, corpus):
        from beacon.groundtruth.courtlistener import CourtListenerSource

        store = LocalOpinionStore(corpus)
        v = CourtListenerSource(local_store=store).corpus_version()
        assert "snapshot_id" in v and "snapshot_stale" in v
        # No sidecar yet -> must not claim reproducibility.
        assert v["snapshot_stale"] is True
        assert v["reproducible"] is False
        store.close()

    def test_an_identified_snapshot_is_reproducible(self, corpus):
        from beacon.groundtruth.courtlistener import CourtListenerSource

        snapshot_manifest(corpus, recompute=True)
        store = LocalOpinionStore(corpus)
        v = CourtListenerSource(local_store=store).corpus_version()
        assert v["snapshot_id"]
        assert v["snapshot_stale"] is False
        assert v["reproducible"] is True
        store.close()
