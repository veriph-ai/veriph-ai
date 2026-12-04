"""The record's snapshot must not silently cover the search population.

🔴 THE DEFECT (2026-08-26, found in the first real rendered record): with a
local store attached and `local_authoritative=True`, `corpus_version()` names
a snapshot and reports `reproducible: True` — while `search()` answers from
the live CourtListener API, which that flag never governed. Two runs of the
same brief on different days can differ while carrying identical provenance
headers: the record asserts a reproducibility the search path does not have.

The fix is a stated split, not a caveat: `search_provenance()` is the
SOURCE's own verbatim statement of where search was answered from (reported
by the adverse-authority check as a document-scoped finding), and
`corpus_version()["search"]` carries the honest live-api / not-reproducible
marker that was previously reachable only in the no-store case.
"""

from __future__ import annotations

from beacon.groundtruth.courtlistener import CourtListenerSource, GroundTruthSource
from beacon.groundtruth.local_store import LocalOpinionStore


def test_a_snapshot_bound_source_states_none():
    """SPECIFIED silence (base docstring): None means the search population
    IS bound to corpus_version() — nothing to disclaim, nothing fabricated."""

    class _Bound(GroundTruthSource):
        name = "bound"

        async def resolve(self, citation, *, need_text=False, asserted_name=None):
            raise NotImplementedError

    assert _Bound().search_provenance() is None


def test_live_search_with_a_store_states_the_split(tmp_path):
    """The statement must say BOTH halves: the search population is bound to
    the run date, AND resolution/text are bound to the snapshot. A statement
    naming only the unreproducible half would leave the reader to guess how
    far the snapshot claim reaches — the original defect in softer form."""
    store = LocalOpinionStore(tmp_path / "corpus.sqlite")
    try:
        source = CourtListenerSource(
            api_token=None, local_store=store, local_authoritative=True
        )
        stated = source.search_provenance()
        assert "live CourtListener API" in stated
        assert "run date" in stated
        assert "NOT reproducible" in stated
        assert "are bound to it" in stated  # the snapshot-bound half, named
    finally:
        store.close()


def test_live_search_without_a_store_states_run_date_binding():
    source = CourtListenerSource(api_token=None)
    stated = source.search_provenance()
    assert "live CourtListener API" in stated
    assert "run date" in stated


def test_corpus_version_with_a_store_carries_the_search_marker(tmp_path):
    """`reproducible: True` covers resolution and text only; the `search`
    sub-dict must say the search population is not covered. This makes the
    honest live-api branch reachable WITH a store attached, not only without
    one — and it rides into the audit chain wherever corpus_version() is
    recorded."""
    store = LocalOpinionStore(tmp_path / "corpus.sqlite")
    try:
        source = CourtListenerSource(
            api_token=None, local_store=store, local_authoritative=True
        )
        version = source.corpus_version()
        assert version["search"]["source"] == "live-api"
        assert version["search"]["reproducible"] is False
        assert "run date" in version["search"]["note"]
    finally:
        store.close()
