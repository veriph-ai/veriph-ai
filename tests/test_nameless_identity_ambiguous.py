"""A cite with NO name, on a key naming several different decisions: keep the text,
withhold only what text of a possibly different case cannot support.

This replaces a design that withheld the text, whose kill line fired: the withheld text held a
quotation VERIFIED at 455 F.3d 575, and that verification was what withheld the same
quotation's "not found" against three sibling authorities on path 3 row 62. So
`test_a_found_quotation_still_shields_its_siblings` is the regression test for the
kill, and the rest pin the 2026-09-01 asymmetry for this case: FOUND counts, NOT_FOUND
is not reported, an adverse holding is not reported, and the year is not checked.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from beacon.checks.base import CheckContext
from beacon.checks.citation_date import CitationDateCheck
from beacon.checks.holding import HoldingMisrepresentationCheck
from beacon.checks.quote_integrity import QuoteIntegrityCheck
from beacon.groundtruth.courtlistener import (
    CourtListenerSource,
    Resolution,
    _apply_name_confirmation,
)
from beacon.groundtruth.local_store import LocalOpinionStore
from beacon.schema import Authority, Claim, Determination, MatterContext
from beacon.verifier.base import Adjudication


@pytest.fixture(autouse=True)
def _beacon_network_on(monkeypatch):
    """This file drives the gated CourtListener client; keep its START behaviour."""
    monkeypatch.setenv("BEACON_NETWORK", "on")


KEY = "172 f3d 867"
CITATION = "172 F.3d 867"
PAGE = [
    (16778, "Ayers v. Hilliard"),
    (762925, "United States v. Quintero"),
    (16769, "Ford v. Shaw"),
]
LONG = "The court considered the question at length. " * 40
FOUND_QUOTE = "The court considered the question at length"
ABSENT_QUOTE = "no warrant was needed for the search of the car"
#: A second, single-decision citation whose text does NOT hold FOUND_QUOTE.
SIB_KEY, SIB_CITATION, SIB_CLUSTER = "1 f3d 1", "1 F.3d 1", 555
SIB_TEXT = "An unrelated opinion about a contract dispute and its remedies. " * 40


def _store(tmp_path, page, mapped, *, sibling=False):
    s = LocalOpinionStore(tmp_path / "claims.sqlite")
    s.ensure_claims_table()
    rows = [(cid, name, LONG, KEY) for cid, name in page]
    if sibling:
        rows.append((SIB_CLUSTER, "Smith v. Jones", SIB_TEXT, SIB_KEY))
        s._db.execute("INSERT INTO citation_map VALUES (?, ?)", (SIB_KEY, SIB_CLUSTER))
    for cid, name, text, key in rows:
        s._db.execute("INSERT INTO clusters VALUES (?, ?, ?, ?, ?)", (cid, name, 1999, "Published", 1))
        s._db.execute("INSERT INTO opinion_texts VALUES (?, ?, ?, ?, ?)", (cid, cid, text, "010combined", 3))
        s._db.execute("INSERT INTO opinion_text VALUES (?, ?, ?, ?)", (cid, text, "010combined", 1))
        s._db.execute("INSERT INTO citation_claims VALUES (?, ?)", (key, cid))
    s._db.execute("INSERT INTO citation_map VALUES (?, ?)", (KEY, mapped))
    s._db.commit()
    return s


@pytest.fixture
def store(tmp_path):
    s = _store(tmp_path, PAGE, 762925, sibling=True)
    yield s
    s.close()


def _source(store):
    return CourtListenerSource(api_token="stub-token", local_store=store, local_authoritative=True)


def _resolve(store, asserted, *, need_text=True):
    return asyncio.run(_source(store).resolve(CITATION, need_text=need_text, asserted_name=asserted))


def _has_text(r) -> bool:
    return bool(r.full_text) or bool(r.sub_opinions)


# --- the resolution: flagged, and nothing removed ------------------------------------


def test_local_nameless_cite_on_a_multi_case_key_keeps_text_and_is_flagged(store):
    r = _resolve(store, None)
    assert r.found and r.authority.case_name == "United States v. Quintero"
    assert _has_text(r) and r.unavailable_reason is None
    assert r.identity_ambiguous is True
    assert r.name_confirmed is None  # no name was compared


def test_local_a_claimant_with_no_caption_counts_as_different(tmp_path):
    s = _store(tmp_path, [(1, "United States v. Quintero"), (2, None)], 1)
    try:
        assert _resolve(s, None).identity_ambiguous is True
    finally:
        s.close()


def test_control_local_duplicate_clusters_of_one_case_are_not_flagged(tmp_path):
    s = _store(tmp_path, [(1, "United States v. Quintero"), (2, "U.S. v. Quintero")], 1)
    try:
        assert _resolve(s, None).identity_ambiguous is False
    finally:
        s.close()


def test_control_local_a_single_decision_key_is_not_flagged(store):
    store._db.execute("DELETE FROM citation_claims WHERE norm_cite = ?", (KEY,))
    store._db.commit()
    assert _resolve(store, None).identity_ambiguous is False


def test_control_local_a_named_cite_is_decided_by_its_name(store):
    r = _resolve(store, "United States v. Quintero")
    assert r.identity_ambiguous is False and r.name_confirmed is True and _has_text(r)


def test_control_existence_asks_for_no_text_and_is_not_flagged(store):
    r = _resolve(store, None, need_text=False)
    assert r.found and r.identity_ambiguous is False and r.several_decisions is False


def _api_resolution(names: list[str], *, truncated: bool = False) -> Resolution:
    page = {
        "count": len(names) + (20 if truncated else 0),
        "next": "https://www.courtlistener.com/api/rest/v4/search/?page=2" if truncated else None,
        "results": [
            {"caseName": n, "citation": ["439 U.S. 1046"], "dateFiled": "1979-01-08",
             "absolute_url": f"/opinion/{i}/x/", "opinions": [{"id": i}]}
            for i, n in enumerate(names, start=1)
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=page)

    src = CourtListenerSource(client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
                              min_interval=0.0)
    r = asyncio.run(src._search_by_citation("439 U.S. 1046"))
    r.full_text = LONG
    r.opinion_type = "010combined"
    return r


def test_api_nameless_cite_on_different_decisions_keeps_text_and_is_flagged() -> None:
    r = _apply_name_confirmation(_api_resolution(["Millar v. Commissioner", "Matthews v. United States"]), None)
    assert r.identity_ambiguous is True and _has_text(r) and r.unavailable_reason is None


def test_control_api_agreeing_duplicates_are_not_flagged() -> None:
    r = _apply_name_confirmation(_api_resolution(["Hill v. United States", "Basil Hill v. United States"]), None)
    assert r.identity_ambiguous is False


def test_api_q2_a_cut_off_page_flags_a_nameless_cite() -> None:
    r = _apply_name_confirmation(_api_resolution(["Millar v. Commissioner"], truncated=True), None)
    assert r.identity_ambiguous is True and _has_text(r)


def test_ruled_a_name_agreeing_with_the_first_on_a_cut_off_page_keeps_text_unflagged() -> None:
    """A NAMED cite that agrees with the first case on a cut-off
    page keeps its text."""
    r = _apply_name_confirmation(
        _api_resolution(["Millar v. Commissioner"], truncated=True), "Millar v. Commissioner"
    )
    assert _has_text(r) and r.name_confirmed is True and r.identity_ambiguous is False


def test_control_api_a_single_complete_page_is_not_flagged() -> None:
    assert _apply_name_confirmation(_api_resolution(["Millar v. Commissioner"]), None).identity_ambiguous is False


# --- the quotation check -------------------------------------------------------------


def _quote(store, quote: str, cites: list[str]):
    ctx = SimpleNamespace(ground_truth=_source(store), record_ground_truth=lambda *a, **k: None)
    claim = Claim(
        claim_id="c1",
        text=f'The court said "{quote}." ' + "; ".join(cites) + ".",
        quoted_texts=[quote],
        cited_authorities=[Authority(citation=c) for c in cites],
    )
    return asyncio.run(QuoteIntegrityCheck(accuse=True).run([claim], ctx)).findings


def test_a_quotation_not_found_is_not_reported_against_a_nameless_multi_case_cite(store):
    (f,) = _quote(store, ABSENT_QUOTE, [CITATION])
    assert f.determination is Determination.UNVERIFIED
    assert "GIVES NO CASE NAME" in f.basis and "identity is not confirmed" in f.summary


def test_a_quotation_found_in_the_kept_text_still_verifies(store):
    """The half the other design lost: FOUND in unconfirmed text is still evidence."""
    (f,) = _quote(store, FOUND_QUOTE, [CITATION])
    assert f.determination is Determination.VERIFIED


def test_a_found_quotation_still_shields_its_siblings(store):
    """The kill line's regression test. The quotation is found at the nameless
    multi-case cite and not at the sibling; the sibling's "not found" stays withheld."""
    findings = _quote(store, FOUND_QUOTE, [CITATION, SIB_CITATION])
    assert not [f for f in findings if f.determination is Determination.FLAGGED], findings
    assert any(f.determination is Determination.VERIFIED for f in findings)


# --- the date check ------------------------------------------------------------------


class _Identity:
    def attest(self) -> str:
        return "none/none [test] test direct"


class _Verifier:
    identity = _Identity()

    def __init__(self, answer: str = "") -> None:
        self._answer = answer

    def assert_independent(self) -> None:
        return None

    async def adjudicate(self, **_):
        return Adjudication(answer=self._answer, reasoning="test reasoning")


class _Audit:
    def append(self, *a, **k) -> str:
        return "no-audit"


class _Source:
    name = "test"

    def __init__(self, r: Resolution) -> None:
        self._r = r

    def corpus_version(self):
        return {"snapshot": "test"}

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return self._r

    async def search(self, q, *, jurisdiction=None, limit=10):
        return []


def _ctx(r: Resolution, verifier=None) -> CheckContext:
    return CheckContext(ground_truth=_Source(r), verifier=verifier or _Verifier(), audit=_Audit(),
                        correlation_id="t", context=MatterContext(jurisdiction="ca2"), content_digest="t")


def _dated(ambiguous: bool) -> Resolution:
    r = Resolution(found=True, authority=Authority(citation=CITATION, case_name="United States v. Quintero",
                                                    year=1999, retrieved_from="test"), cluster_id=762925)
    r.decided_year = 1999
    r.year_evidence = 1999
    r.identity_ambiguous = ambiguous
    return r


def _date(r: Resolution):
    claim = Claim(claim_id="c1", text="x", cited_authorities=[Authority(citation=CITATION, year=2004)])
    (f,) = asyncio.run(CitationDateCheck().run([claim], _ctx(r))).findings
    return f


def test_the_year_of_a_nameless_multi_case_cite_is_not_checked() -> None:
    f = _date(_dated(True))
    assert f.determination is Determination.UNVERIFIED and "gives no case name" in f.basis


def test_control_the_same_years_flag_without_the_flag() -> None:
    """Positive control: the brief's 2004 against the record's 1999 is a FLAG, so the
    test above is withholding a real accusation, not an absent one."""
    assert _date(_dated(False)).determination is Determination.FLAGGED


# --- the holding check ---------------------------------------------------------------


def _holding(answer: str, ambiguous: bool):
    r = _dated(ambiguous)
    r.full_text = LONG
    r.opinion_type = "010combined"
    claim = Claim(claim_id="c1", text="The court held X.", cited_authorities=[Authority(citation=CITATION)])
    return asyncio.run(HoldingMisrepresentationCheck()._adjudicate(claim, claim.cited_authorities[0], r, _ctx(r, _Verifier(answer))))


def test_an_adverse_holding_is_not_reported_against_a_nameless_multi_case_cite() -> None:
    f = _holding("CONTRADICTED", True)
    assert f.determination is Determination.UNVERIFIED and "GIVES NO CASE NAME" in f.basis


def test_control_the_same_adverse_verdict_is_reported_without_the_flag() -> None:
    # 2026-10-04: with no name compared the verdict is now withheld too, so
    # the control confirms the name to keep isolating the identity_ambiguous flag.
    r = _dated(False)
    r.name_confirmed = True
    r.full_text = LONG
    r.opinion_type = "010combined"
    claim = Claim(claim_id="c1", text="The court held X.", cited_authorities=[Authority(citation=CITATION)])
    f = asyncio.run(HoldingMisrepresentationCheck()._adjudicate(
        claim, claim.cited_authorities[0], r, _ctx(r, _Verifier("CONTRADICTED"))))
    assert f.determination is Determination.FLAGGED


def test_a_supporting_holding_still_clears_a_nameless_multi_case_cite() -> None:
    assert _holding("SUPPORTED", True).determination is Determination.VERIFIED
