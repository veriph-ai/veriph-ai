"""One reporter page can carry several decisions; the brief's caption picks one.

🔴 THE DEFECT: `citation_map` holds exactly ONE cluster per volume-and-page key,
and a cert-denial or memorandum page carries many. Measured 2026-09-02 over the
7,967 keys that a label set resolves — 1,093 keys are claimed by more than one
cluster, and 152 of those are genuinely different decisions on one page, one
carrying 24 dispositions and another 42. When the store held the wrong one, the
brief was told its case name was wrong: 17 of 277 name false flags.

⭐ THIS IS NOT A LENIENCY CHANGE, and that is why it carries no worst-input arm.
The comparison is untouched. The CANDIDATE SET is completed — today the brief is
checked against the one caption the store happens to hold, and with the claims
table against every decision on the page. "None of 42 captions matches" is
strictly stronger evidence of a wrong name than "the one we hold does not", so
both directions improve.

⚠️ Held constant across every parametrisation below: the store contains a claims
table and the brief asserts a name. Those are the two conditions that make a row
mean anything, and neither is visible in a parameter list.
"""

from __future__ import annotations

import asyncio

import pytest

from beacon.groundtruth.courtlistener import CourtListenerSource
from beacon.groundtruth.local_store import LocalOpinionStore

KEY = "172 f3d 867"
CITATION = "172 F.3d 867"
#: The shape from the corpus: a page of unpublished dispositions where the store
#: holds one and the brief cites another.
PAGE = [
    (16778, "Ayers v. Hilliard"),
    (762925, "United States v. Quintero"),
    (16769, "Ford v. Shaw"),
    (16783, "United States v. Hernandez"),
]
LONG = "The court considered the question at length. " * 40


@pytest.fixture
def store(tmp_path):
    s = LocalOpinionStore(tmp_path / "claims.sqlite")
    s.ensure_claims_table()
    for cid, name in PAGE:
        s._db.execute("INSERT INTO clusters VALUES (?, ?, ?, ?, ?)", (cid, name, 1999, "Published", 1))
        s._db.execute("INSERT INTO opinion_texts VALUES (?, ?, ?, ?, ?)", (cid, cid, LONG, "010combined", 3))
        s._db.execute("INSERT INTO citation_claims VALUES (?, ?)", (KEY, cid))
    # the map holds ONE of them — not the one the brief will name
    s._db.execute("INSERT INTO citation_map VALUES (?, ?)", (KEY, 762925))
    s._db.commit()
    yield s
    s.close()


def _resolve(store, asserted: str | None):
    src = CourtListenerSource(api_token="stub-token", local_store=store, local_authoritative=True)
    return asyncio.run(src.resolve(CITATION, asserted_name=asserted))


def test_the_brief_names_a_decision_the_map_does_not_hold_and_gets_it(store):
    r = _resolve(store, "Ayers v. Hilliard")
    assert r.found and r.authority.case_name == "Ayers v. Hilliard"
    assert r.cluster_id == 16778
    assert r.claimant_count == 4


def test_positive_control_without_the_claims_table_the_map_wins(store):
    """The same brief against the same map, with the claims table emptied. If
    this also returned Ayers, the test above would be proving nothing about the
    table."""
    store._db.execute("DELETE FROM citation_claims")
    store._db.commit()
    r = _resolve(store, "Ayers v. Hilliard")
    assert r.authority.case_name == "United States v. Quintero"
    assert r.claimant_count is None


def test_a_name_matching_the_maps_own_choice_is_left_alone(store):
    r = _resolve(store, "United States v. Quintero")
    assert r.cluster_id == 762925 and r.claimant_count == 4


def test_no_claimant_matches_so_the_map_stands_and_the_denominator_is_reported(store):
    """The accusation direction, and it gets STRONGER: the flag now rests on all
    four captions rather than on the one the map held."""
    r = _resolve(store, "Nobody v. Nothing")
    assert r.cluster_id == 762925
    assert r.claimant_count == 4


def test_several_claimants_matching_is_a_duplicated_case_and_nothing_moves(tmp_path):
    """Two clusters for ONE case — 725 of the 1,093 multi-claimant keys. Either
    resolves correctly, so switching would be churn, and the map's choice is
    already right."""
    s = LocalOpinionStore(tmp_path / "dup.sqlite")
    s.ensure_claims_table()
    for cid in (100, 101):
        s._db.execute("INSERT INTO clusters VALUES (?, ?, ?, ?, ?)", (cid, "Smith v. Jones", 2001, "Published", 1))
        s._db.execute("INSERT INTO opinion_texts VALUES (?, ?, ?, ?, ?)", (cid, cid, LONG, "010combined", 3))
        s._db.execute("INSERT INTO citation_claims VALUES (?, ?)", (KEY, cid))
    s._db.execute("INSERT INTO citation_map VALUES (?, ?)", (KEY, 100))
    s._db.commit()
    try:
        r = _resolve(s, "Smith v. Jones")
        assert r.cluster_id == 100 and r.claimant_count == 2
    finally:
        s.close()


def test_no_asserted_name_costs_no_query_and_reports_no_denominator(store):
    """A citation with no name asserted has nothing to disambiguate WITH, so the
    claims table is not consulted at all."""
    r = _resolve(store, None)
    assert r.cluster_id == 762925 and r.claimant_count is None


def test_a_store_with_no_claims_table_reports_nothing_rather_than_failing(tmp_path):
    """An older corpus. `claimants` must return empty, not raise, and an empty
    result must never be read as 'this key names one decision'."""
    s = LocalOpinionStore(tmp_path / "old.sqlite")
    s._db.execute("INSERT INTO clusters VALUES (1, 'A v. B', 2000, 'Published', 1)")
    s._db.execute("INSERT INTO citation_map VALUES (?, 1)", (KEY,))
    s._db.commit()
    try:
        assert s.claimants(CITATION) == []
        r = _resolve(s, "C v. D")
        assert r.found and r.claimant_count is None
    finally:
        s.close()


def test_the_coverage_statement_declares_the_rule_and_its_limits():
    from beacon.coverage import COVERAGE, CoverageStatus

    claim = next(c for c in COVERAGE if c.subject == "One reporter page carrying several decisions")
    assert claim.status is CoverageStatus.PARTIAL
    for phrase in ("not a loosening", "NOT reached", "1,093", "152"):
        assert phrase in claim.statement


def test_the_cache_key_is_injective_where_the_joined_form_was_not():
    """The property that actually changed, tested as a property of the KEY.

    🔴 MY FIRST VERSION OF THIS TEST DID NOT DISCRIMINATE and I claimed it did.
    It appended the delimiter to the LAST field, which only lengthens the final
    segment, so the old joined key stayed distinct and the test passed before
    and after the change. It was caught by simulating both schemes against the
    test's own two calls.

    A collision needs the delimiter to MOVE A FIELD BOUNDARY, which requires the
    earlier fields to vary too. Neither input below is one this system can
    receive — no reporter citation contains a pipe — which is precisely why this
    tests the key function rather than `resolve()`: the invariant is injectivity
    of the key, and a test routed through `resolve()` could only reach it with
    an input already argued to be impossible.

    Held constant: nothing. Both triples vary together; that is the point.
    """
    from beacon.groundtruth.courtlistener import resolve_cache_key

    a = ("172 F.3d 867", False, "Ayers v. Hilliard|True|X")
    b = ("172 F.3d 867|False|Ayers v. Hilliard", True, "X")

    def joined(t):
        return f"{t[0]}|{t[1]}|{t[2]}"

    assert joined(a) == joined(b), (
        "the negative control failed: these triples must collide under the OLD "
        "scheme, or this test says nothing about what changed"
    )
    assert resolve_cache_key(*a) != resolve_cache_key(*b)


def test_the_asserted_name_is_part_of_the_key(store):
    """A REGRESSION GUARD, not a control for the tuple change — the property was
    already true and the baseline confirmed it. It is here because it is the
    property that made the claims-table change safe: without it, one
    caption's answer would be served to another caption's question, and no test
    in that route would have failed.

    Held constant: one citation, one store. Only the asserted name varies.
    """
    src = CourtListenerSource(api_token="stub-token", local_store=store, local_authoritative=True)
    a = asyncio.run(src.resolve(CITATION, asserted_name="Ayers v. Hilliard"))
    b = asyncio.run(src.resolve(CITATION, asserted_name="United States v. Quintero"))
    assert a.authority.case_name == "Ayers v. Hilliard"
    assert b.authority.case_name == "United States v. Quintero"
    assert all(isinstance(k, tuple) for k in src._cache)


def test_disambiguation_is_capped_where_it_was_measured_to_be_safe(tmp_path):
    """🔴 THE CAP, and it corrects a claim I made without it.

    This was described as "not a leniency change" because only the candidate
    set is completed. True on a small page, FALSE on a large one: `names_agree`
    is permissive by design, so among many candidates an unrelated caption can
    be the only one that agrees, and resolving to it turns a correct FLAG into a
    false CLEAR against the wrong case.

    Measured 2026-09-03 — unrelated names matching exactly one claimant:
    0.00% at 2-3 and 4-9 claimants (3,000 trials each), 8.67% at 10-29,
    9.30% at 30-99, 16.33% at 100-400.

    Held constant: one citation, one asserted name that matches exactly one
    claimant. Only the SIZE of the page varies, which is the axis under test.
    """
    from beacon.groundtruth.courtlistener import MAX_CLAIMANTS_FOR_DISAMBIGUATION as CAP

    def build(n_claimants: int):
        s = LocalOpinionStore(tmp_path / f"page{n_claimants}.sqlite")
        s.ensure_claims_table()
        for i in range(n_claimants):
            cid = 1000 + i
            name = "Ayers v. Hilliard" if i == 0 else f"Filler{i} v. Nobody{i}"
            s._db.execute("INSERT INTO clusters VALUES (?, ?, ?, ?, ?)", (cid, name, 1999, "Published", 1))
            s._db.execute("INSERT INTO opinion_texts VALUES (?, ?, ?, ?, ?)", (cid, cid, LONG, "010combined", 3))
            s._db.execute("INSERT INTO citation_claims VALUES (?, ?)", (KEY, cid))
        s._db.execute("INSERT INTO citation_map VALUES (?, ?)", (KEY, 1001))  # NOT the match
        s._db.commit()
        return s

    at_cap = build(CAP)
    try:
        r = _resolve(at_cap, "Ayers v. Hilliard")
        assert r.authority.case_name == "Ayers v. Hilliard", "at the cap the rule must still apply"
    finally:
        at_cap.close()

    over = build(CAP + 1)
    try:
        r = _resolve(over, "Ayers v. Hilliard")
        assert r.authority.case_name != "Ayers v. Hilliard", (
            "above the cap the map's own choice must stand — the single match is "
            "no longer strong enough evidence to move the resolution"
        )
        assert r.claimant_count == CAP + 1, (
            "the denominator is still reported above the cap: the accusation keeps "
            "the larger denominator even though the resolution does not move"
        )
    finally:
        over.close()


def test_the_cap_is_the_measured_value():
    from beacon.groundtruth.courtlistener import MAX_CLAIMANTS_FOR_DISAMBIGUATION

    assert MAX_CLAIMANTS_FOR_DISAMBIGUATION == 9, (
        "9 is the top of the band measured at 0.00% spurious single matches; "
        "10-29 measured 8.67%. Moving it needs a measurement, not a preference."
    )


def test_the_coverage_statement_carries_the_cap_and_its_measurement():
    from beacon.coverage import COVERAGE

    claim = next(c for c in COVERAGE if c.subject == "One reporter page carrying several decisions")
    for phrase in ("ONLY UP TO NINE CLAIMANTS", "16.33%", "0.00%", "false clearance"):
        assert phrase in claim.statement
