"""A case can exist at more than one citation. Disclose that; never match across it.

*Thai v. Ashcroft* is 366 F.3d 790 (original) and 389 F.3d 967 (amended) — two
clusters. A quotation from the amended opinion, checked against the original, is
absent for an innocent reason, and that was the original multi-opinion report's
across-cluster half.

🛑 **The fix is disclosure, not resolution, and the reason is measured.**
`case_name` is the only join this corpus offers and it is not an identity:

    18,612 clusters share "Untitled Texas Attorney General Opinion"
    17,661 clusters share "Opinion No."
     7,074 clusters share "Opinion Number"

**Matching across those would let a quotation "found" in one of 18,612 unrelated
documents clear a fabricated quote — a false CLEAR, which is worse than the false
FLAG it would prevent.** So siblings are surfaced for a human and never resolved
against.
"""

from __future__ import annotations

import pytest

from beacon.groundtruth.local_store import LocalOpinionStore


@pytest.fixture
def store(tmp_path):
    s = LocalOpinionStore(tmp_path / "t.sqlite")
    rows = [
        (1, "Tuan Thai v. John Ashcroft, Attorney General", 2004),
        (2, "Tuan Thai v. John Ashcroft, Attorney General", 2004),  # amended
        (3, "Smith v. Jones", 1999),
    ]
    for cid, name, year in rows:
        s._db.execute("INSERT INTO clusters VALUES (?,?,?,?,?)", (cid, name, year, "Published", 0))
    # A generic caption shared by many clusters — the hazard.
    for cid in range(100, 120):
        s._db.execute("INSERT INTO clusters VALUES (?,?,?,?,?)", (cid, "Opinion No.", 2000, "Published", 0))
    s._db.commit()
    yield s
    s.close()


class TestADistinctiveNameYieldsSiblings:
    def test_the_amended_opinion_is_found(self, store):
        sibs = store.sibling_clusters(1)
        assert [cid for cid, _ in sibs] == [2]

    def test_it_is_symmetric(self, store):
        assert [cid for cid, _ in store.sibling_clusters(2)] == [1]

    def test_a_case_with_no_sibling_yields_nothing(self, store):
        assert store.sibling_clusters(3) == []


class TestAGenericNameIsRefused:
    def test_a_shared_caption_yields_no_siblings(self, store):
        """🛑 The false-CLEAR guard. 20 clusters share this caption."""
        assert store.sibling_clusters(100) == [], (
            "a generic caption produced siblings — a quotation could be cleared "
            "against an unrelated document"
        )

    def test_a_short_name_is_refused_even_if_rare(self, store):
        store._db.execute("INSERT INTO clusters VALUES (?,?,?,?,?)", (200, "In re X", 2001, "Published", 0))
        store._db.commit()
        assert store.sibling_clusters(200) == []


class TestTheFindingDisclosesRatherThanResolves:
    def test_a_flag_names_the_other_records(self):
        from beacon.checks.quote_integrity import QuoteIntegrityCheck
        from beacon.groundtruth.courtlistener import Resolution

        r = Resolution(
            found=True,
            full_text="x" * 5000,
            opinion_type="010combined",
            sibling_clusters=[(788428, "Tuan Thai v. Ashcroft")],
        )
        caveat = QuoteIntegrityCheck._sibling_caveat(r)
        assert "also appears in the corpus" in caveat
        assert "NOT checked against those" in caveat

    def test_no_siblings_means_no_caveat(self):
        """A caveat on every finding is noise, and noise is not disclosure."""
        from beacon.checks.quote_integrity import QuoteIntegrityCheck
        from beacon.groundtruth.courtlistener import Resolution

        r = Resolution(found=True, full_text="x" * 5000, opinion_type="010combined")
        assert QuoteIntegrityCheck._sibling_caveat(r) == ""
