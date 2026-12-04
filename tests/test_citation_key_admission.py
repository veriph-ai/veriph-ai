"""Key admission for the citation map — the Seeright and Boumediene shapes.

Each fixture reproduces a shape MEASURED in the live store on 2026-09-02
(``beacon/01_design/FINDING-88-percent-blocked-…-2026-09-02.md``), rebuilds a
temporary store from a bulk-shaped CSV, and asserts both directions: the wrong
key goes, and the right key does NOT vanish. The direction check is there
because a spec written for "removes X" is no guard at all against "also removed
Y" (diligence.md, instance 4).
"""

from __future__ import annotations

import csv

import pytest

from beacon.groundtruth.citation_keys import (
    Claimant,
    adjudicate_pair,
    editions_by_token,
    prefer_claimant,
    same_page_pairs,
    year_evidence,
)
from beacon.groundtruth.local_store import LocalOpinionStore

SEERIGHT, VELASCO, AUNYX = 593920, 4800525, 593290
BOUM_OPINION, BOUM_ORDER = 145795, 145944

_HEADER = ["id", "volume", "reporter", "page", "type", "cluster_id", "date_created", "date_modified"]


def _csv(tmp_path, rows):
    p = tmp_path / "citations.csv"
    with p.open("w", newline="") as fh:
        w = csv.writer(fh, quoting=csv.QUOTE_ALL)
        w.writerow(_HEADER)
        for i, (vol, rep, page, cid) in enumerate(rows, 1):
            w.writerow([str(i), vol, rep, page, "1", str(cid), "", ""])
    return p


def _store(tmp_path, clusters, texts=(), initial_map=()):
    s = LocalOpinionStore(tmp_path / "store.sqlite")
    s._db.executemany("INSERT INTO clusters VALUES (?, ?, ?, ?, ?)", clusters)
    s._db.executemany("INSERT INTO opinion_texts VALUES (?, ?, ?, ?, ?)", texts)
    s._db.executemany("INSERT INTO citation_map VALUES (?, ?)", initial_map)
    s._db.commit()
    return s


def _map(s):
    return dict(s._db.execute("SELECT norm_cite, cluster_id FROM citation_map"))


# ---------------------------------------------------------------- the detector


def test_detector_tokens_come_from_the_canonicaliser_not_typing():
    """The population scan typed ``so2d`` and the store spells it ``so 2d`` — an
    empty query that reported the Southern Reporter as clean. The detector must
    see it."""
    assert "so 2d" in editions_by_token()
    assert same_page_pairs(["500 so 2d 10", "500 so 3d 10"]) == [("500 so 2d 10", "500 so 3d 10")]


def test_detector_fires_on_the_seeright_keys_and_not_on_a_clean_cluster():
    assert same_page_pairs(["978 f2d 842", "978 f3d 842", "1992 wl 296844"]) == [
        ("978 f2d 842", "978 f3d 842")
    ]
    assert same_page_pairs(["978 f2d 842", "1992 wl 296844", "36 fed r serv 1399"]) == []
    # different page in two series is NOT this shape (an F.3d/F.4th transition case)
    assert same_page_pairs(["999 f3d 199", "11 f4th 239"]) == []


# ---------------------------------------------------------------- adjudication


@pytest.mark.parametrize(
    "older, newer, year, refused",
    [
        ("978 f2d 842", "978 f3d 842", 1992, "978 f3d 842"),  # the Seeright shape
        ("978 f2d 1409", "978 f3d 1409", 2020, "978 f2d 1409"),  # the mirror: an F.3d case wearing an F.2d key
        ("286 cal rptr 728", "286 cal rptr 2d 728", 1991, "286 cal rptr 2d 728"),  # transition year, volume decides
        ("1000 f2d 5", "1000 f3d 5", 1993, "1000 f2d 5"),  # beyond F.2d's last volume 999
    ],
)
def test_the_year_or_the_volume_names_the_wrong_key(older, newer, year, refused):
    verdict = adjudicate_pair(older, newer, year)
    assert verdict is not None and verdict.key == refused
    assert verdict.kept_key == (older if refused == newer else newer)


@pytest.mark.parametrize(
    "older, newer, year",
    [
        ("12 cal rptr 728", "12 cal rptr 2d 728", 1991),  # transition year, low volume: ambiguous
        ("978 f2d 842", "978 f3d 842", None),  # no cluster year
        ("978 f2d 842", "978 f3d 842", 1850),  # fits neither: the YEAR is the wrong field
    ],
)
def test_when_nothing_names_the_wrong_key_neither_is_refused(older, newer, year):
    assert adjudicate_pair(older, newer, year) is None


# ---------------------------------------------------------------- preference


def test_the_opinion_beats_the_order_about_it_in_either_arrival_order():
    opinion = Claimant(BOUM_OPINION, "Published", 1000, 282_139)
    order = Claimant(BOUM_ORDER, "Relating-to", 0, 2_626)
    for cands in ([opinion, order], [order, opinion]):
        winner, why = prefer_claimant(cands)
        assert winner.cluster_id == BOUM_OPINION
        assert why.startswith("precedential")


def test_csv_garbage_in_the_precedential_column_ranks_as_unknown_not_worse_than_an_order():
    junk = Claimant(10, " and", 5, 40_000)
    order = Claimant(11, "Relating-to", 5, 40_000)
    assert prefer_claimant([order, junk])[0].cluster_id == 10


def test_same_status_falls_to_text_length_then_count_then_id():
    a = Claimant(2, "Published", 5, 100)
    b = Claimant(1, "Published", 50, 100)
    assert prefer_claimant([a, b])[0].cluster_id == 1  # count
    c = Claimant(3, "Published", 50, 100)
    assert prefer_claimant([c, b])[0].cluster_id == 1  # id, deterministic


def test_year_evidence_reads_the_clusters_own_westlaw_key():
    assert year_evidence(["978 f2d 842", "1992 wl 296844", "1992 us app lexis 26915"]) == 1992
    assert year_evidence(["978 f2d 842"]) is None
    assert year_evidence(["1992 wl 1", "1993 wl 2"]) is None  # disagreeing evidence is no evidence


# ---------------------------------------------------------------- the rebuild, end to end


@pytest.fixture
def seeright_store(tmp_path):
    s = _store(
        tmp_path,
        clusters=[
            (SEERIGHT, "United States v. Seeright", 1992, "Published", 176),
            (VELASCO, "Velasco Lopez v. Decker", 2020, "Published", 161),
            (AUNYX, "Aunyx Corp. v. Canon U.S.A.", 1992, "Published", 105),
        ],
        # the map AS THE STORE HELD IT: file order gave both keys to Seeright
        initial_map=[("978 f2d 842", SEERIGHT), ("978 f3d 842", SEERIGHT), ("978 f2d 3", AUNYX), ("978 f3d 3", AUNYX)],
    )
    yield s
    s.close()


def test_rebuild_repoints_the_contested_key_and_refuses_the_sole_wrong_claim(tmp_path, seeright_store):
    rows = [
        ("978", "F.2d", "842", SEERIGHT),
        ("978", "F.3d", "842", VELASCO),  # the genuine 2020 case
        ("978", "F.3d", "842", SEERIGHT),  # the batch's wrong claim, arriving LAST
        ("978", "F.2d", "3", AUNYX),
        ("978", "F.3d", "3", AUNYX),  # wrong, and the only claimant
        ("1992", "WL", "296844", SEERIGHT),
    ]
    assert seeright_store.same_page_pair_count() == 2
    report = seeright_store.rebuild_citation_map(_csv(tmp_path, rows), control_clusters=(SEERIGHT, AUNYX))
    m = _map(seeright_store)
    # the wrong keys go
    assert m["978 f3d 842"] == VELASCO
    assert "978 f3d 3" not in m, "a sole wrong claim leaves the key absent — an abstention, not a wrong case"
    # the right keys do NOT vanish
    assert m["978 f2d 842"] == SEERIGHT and m["978 f2d 3"] == AUNYX and m["1992 wl 296844"] == SEERIGHT
    assert len(m) == 4
    # the report says what happened, with the direction of each change
    assert len(report.refused) == 2
    assert [(k, o, n, why) for k, o, n, why in report.repointed] == [("978 f3d 842", SEERIGHT, VELASCO, "refused")]
    assert report.unreachable == [("978 f3d 3", AUNYX)]
    assert report.controls == {
        f"before:{SEERIGHT}:pair_detected": True,
        f"before:{AUNYX}:pair_detected": True,
        f"after:{SEERIGHT}:pair_detected": False,
        f"after:{AUNYX}:pair_detected": False,
        "after:same_page_pair_count": 0,
    }
    assert seeright_store.same_page_pair_count() == 0
    # year evidence written from the cluster's own WL key
    assert dict(seeright_store._db.execute("SELECT * FROM cluster_year_evidence")) == {SEERIGHT: 1992}
    # and a store that was merely OPENED has no such table — opening never writes
    fresh = LocalOpinionStore(tmp_path / "opened-only.sqlite")
    assert fresh._db.execute("SELECT name FROM sqlite_master WHERE name='cluster_year_evidence'").fetchone() is None
    assert fresh.year_evidence(1) is None
    fresh.close()
    # and the store resolves the re-pointed key to the right case
    hit = seeright_store.resolve("978 F.3d 842")
    assert hit is not None and hit.cluster_id == VELASCO
    assert seeright_store.resolve("978 F.3d 3") is None


def test_rebuild_refuses_to_report_when_its_control_does_not_fire(tmp_path):
    s = _store(tmp_path, clusters=[(SEERIGHT, "x", 1992, "Published", 1)])
    with pytest.raises(RuntimeError, match="detector was not shown to work"):
        s.rebuild_citation_map(_csv(tmp_path, [("978", "F.2d", "842", SEERIGHT)]), control_clusters=(SEERIGHT,))
    s.close()


@pytest.mark.parametrize("order_first", [True, False])
def test_rebuild_gives_boumediene_to_the_opinion_whichever_claim_arrives_last(tmp_path, order_first):
    s = _store(
        tmp_path,
        clusters=[
            (BOUM_OPINION, "Boumediene v. Bush", 2008, "Published", 1000),
            (BOUM_ORDER, "Boumediene v. Bush", 2007, "Relating-to", 0),
        ],
        texts=[(1, BOUM_OPINION, "x" * 5000, "010combined", 3), (2, BOUM_ORDER, "y" * 50, "010combined", 3)],
        initial_map=[("553 us 723", BOUM_ORDER), ("128 s ct 2229", BOUM_ORDER)],
    )
    claims = [("553", "U.S.", "723", BOUM_OPINION), ("128", "S. Ct.", "2229", BOUM_OPINION)]
    orders = [("553", "U.S.", "723", BOUM_ORDER), ("128", "S. Ct.", "2229", BOUM_ORDER)]
    rows = orders + claims if order_first else claims + orders
    # under the ruling (preference="none") the order KEEPS the keys — declined, not fixed
    kept = s.rebuild_citation_map(_csv(tmp_path, rows))
    assert _map(s) == {"553 us 723": BOUM_ORDER, "128 s ct 2229": BOUM_ORDER}
    assert kept.preference_reasons == {"kept current": 2} and not kept.repointed
    # the status preference, asked for explicitly, moves them to the opinion
    report = s.rebuild_citation_map(_csv(tmp_path, rows), preference="status")
    m = _map(s)
    assert m == {"553 us 723": BOUM_OPINION, "128 s ct 2229": BOUM_OPINION}
    assert report.contested_keys == 2 and len(report.repointed) == 2
    assert all(why == "preference" for *_, why in report.repointed)
    assert report.preference_reasons == {"precedential": 2}
    s.close()


def test_a_transition_year_pair_with_a_low_volume_keeps_both_keys_and_counts_it(tmp_path):
    s = _store(tmp_path, clusters=[(7, "People v. X", 1991, "Published", 3)])
    report = s.rebuild_citation_map(_csv(tmp_path, [("12", "Cal. Rptr.", "728", 7), ("12", "Cal. Rptr. 2d", "728", 7)]))
    assert set(_map(s)) == {"12 cal rptr 728", "12 cal rptr 2d 728"}
    assert report.pairs_ambiguous == 1 and not report.refused
    s.close()


def test_a_status_tie_keeps_the_current_assignment_and_says_so(tmp_path):
    """Two Published clusters claim one key — a page with two short decisions.
    Neither text length nor file order knows which the brief meant, so the
    current assignment stays (no churn) and the report counts the tie."""
    s = _store(
        tmp_path,
        clusters=[(20, "People v. Arroyo", 2011, "Published", 3), (21, "Saunders v. AIMCO", 2011, "Published", 1)],
        texts=[(1, 20, "x" * 300, "010combined", 3), (2, 21, "y" * 50, "010combined", 3)],
        initial_map=[("88 ad3d 613", 21)],
    )
    rows = [("88", "A.D.3d", "613", 20), ("88", "A.D.3d", "613", 21)]
    report = s.rebuild_citation_map(_csv(tmp_path, rows))
    assert _map(s) == {"88 ad3d 613": 21}
    assert report.preference_reasons == {"kept current": 1} and not report.repointed
    # the full tiebreak, asked for explicitly, moves it to the longer text — and says that too
    report2 = s.rebuild_citation_map(_csv(tmp_path, rows), preference="rank")
    assert _map(s) == {"88 ad3d 613": 20}
    assert report2.preference_reasons == {"tie fallback: opinion": 1} and len(report2.repointed) == 1
    s.close()


def test_a_status_tie_with_no_current_assignment_falls_to_the_deterministic_tiebreak(tmp_path):
    s = _store(tmp_path, clusters=[(20, "A v. B", 2011, "Published", 3), (21, "C v. D", 2011, "Published", 3)])
    report = s.rebuild_citation_map(_csv(tmp_path, [("88", "A.D.3d", "613", 21), ("88", "A.D.3d", "613", 20)]))
    assert _map(s) == {"88 ad3d 613": 20}  # lower id, never file order
    assert report.preference_reasons == {"tie fallback: lower": 1}
    s.close()
