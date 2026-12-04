"""Two abstentions that look identical, from opposite ground truth.

🔴 Measured 2026-08-21, and it is the practitioner-facing finding of the whole
eval:

    NONEXISTENT stratum    14 fabricated citations   -> 14 ABSTAIN
    coverage-hole stratum  13 REAL citations withheld -> 13 ABSTAIN

**Same output. Opposite ground truth. The eval scores both 100% correct, and it is
right to** — fail-closed abstention is the correct behaviour in both cases.

> **But a lawyer reading ABSTAIN cannot tell whether to strike the citation or go
> check Westlaw, and those are different actions.**

The discriminator existed — in the eval pipeline, built 2026-08-20 for
ground-truth construction, where it stopped five real citations entering ground
truth as verified fabrications. **It was never considered for the product.**

**It does not change the outcome.** Fail-closed still abstains. It says which kind
of abstention the reader is looking at.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from beacon.datapaths import data_root_if_set
from beacon.groundtruth.local_store import LocalOpinionStore

_DATA_ROOT = data_root_if_set()
LIVE = _DATA_ROOT / "courtlistener/beacon.sqlite" if _DATA_ROOT is not None else None
HOLE = Path(__file__).resolve().parents[1] / "evals/citation_eval/coverage_hole/coverage-hole.sqlite"

pytestmark = pytest.mark.skipif(
    LIVE is None or not LIVE.exists() or not HOLE.exists(),
    reason=("$BEACON_DATA_ROOT is not set — the corpora are absent, so the discriminator is NOT verified"
            if LIVE is None else "corpora absent — the discriminator is NOT verified"),
)


class TestItSeparatesTheTwoStrata:
    def test_a_withheld_real_citation_reports_an_empty_neighbourhood(self):
        store = LocalOpinionStore(HOLE)
        n = store.neighbourhood_count("347 U.S. 483")
        store.close()
        assert n == 0, (
            "a real citation withheld from this snapshot did not report an empty "
            "neighbourhood, so the reader cannot tell coverage from fabrication"
        )

    def test_the_same_citation_is_populated_in_the_live_corpus(self):
        """The control: the discriminator tracks the corpus, not the citation."""
        store = LocalOpinionStore(LIVE)
        n = store.neighbourhood_count("347 U.S. 483")
        store.close()
        assert n and n > 1

    def test_the_empty_result_is_not_an_artefact_of_snapshot_size(self):
        """🔑 The check that makes the separation meaningful.

        If most citations PRESENT in the small snapshot were also 'alone', an
        empty neighbourhood would say nothing about the withheld ones — it would
        just say the snapshot is small.
        """
        store = LocalOpinionStore(HOLE)
        present = [
            r[0] for r in store._db.execute("SELECT norm_cite FROM citation_map LIMIT 200")
        ]
        populated = sum(1 for c in present if (store.neighbourhood_count(c) or 0) > 1)
        store.close()
        assert populated == len(present), (
            f"only {populated}/{len(present)} present citations sit in a populated "
            "neighbourhood — the empty result for withheld items would be an "
            "artefact of snapshot size rather than a signal"
        )


class TestTheAbstentionSaysWhichKindItIs:
    @pytest.mark.asyncio
    async def test_an_empty_neighbourhood_tells_the_reader_to_look_elsewhere(self):
        from beacon.groundtruth.courtlistener import CourtListenerSource

        store = LocalOpinionStore(HOLE)
        r = await CourtListenerSource(
            local_store=store, local_authoritative=True
        ).resolve("347 U.S. 483")
        store.close()

        assert r.found is False and r.coverage_gap is True
        assert r.neighbourhood == 0
        assert "NOT a signal about the citation" in r.unavailable_reason

    @pytest.mark.asyncio
    async def test_a_populated_neighbourhood_says_it_covers_the_vintage(self):
        from beacon.groundtruth.courtlistener import CourtListenerSource

        store = LocalOpinionStore(LIVE)
        r = await CourtListenerSource(
            local_store=store, local_authoritative=True
        ).resolve("347 U.S. 99998")
        store.close()

        assert r.found is False
        assert (r.neighbourhood or 0) > 0
        assert "does cover this vintage" in r.unavailable_reason

    @pytest.mark.asyncio
    async def test_the_outcome_is_unchanged_either_way(self):
        """Fail-closed still abstains. This informs; it does not decide."""
        from beacon.groundtruth.courtlistener import CourtListenerSource

        for db in (LIVE, HOLE):
            store = LocalOpinionStore(db)
            r = await CourtListenerSource(
                local_store=store, local_authoritative=True
            ).resolve("347 U.S. 483")
            store.close()
            assert r.coverage_gap is True or r.found is True
