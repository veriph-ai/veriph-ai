"""API mode reads the opinion of the court, and a refused lookup says what to do.

Found in a live run on 2026-12-05 (main 8db7514, no local store):
- CourtListener's search result for Ashcroft v. Iqbal, 556 U.S. 662, listed Justice
  Breyer's short dissent first, and the API path read only the first listed opinion.
  Every quotation from Iqbal was compared against that dissent and read "could not
  confirm".
- With no token, CourtListener answered the search with 401, and the reason printed in
  `doctor` and in the rows was httpx's own text, with its developer link.

Every request here goes to a mocked transport; nothing reaches CourtListener.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from beacon import cli
from beacon.groundtruth import courtlistener as CL
from beacon.groundtruth.courtlistener import CourtListenerSource

CITE = "556 U.S. 662"
QUOTE = "state a claim to relief that is plausible on its face"
LEAD = ("Justice Kennedy delivered the opinion of the Court. To survive a motion to dismiss, a "
        f"complaint must contain sufficient factual matter, accepted as true, to {QUOTE}. " * 40)
DISSENT = "Justice Breyer, dissenting. I agree with Justice Souter and join his dissent."


@pytest.fixture(autouse=True)
def _network_on(monkeypatch):
    monkeypatch.setenv("BEACON_NETWORK", "on")


def _result(opinions):
    return {
        "caseName": "Ashcroft v. Iqbal", "citation": [CITE], "court": "Supreme Court of the United States",
        "court_id": "scotus", "dateFiled": "2009-05-18", "absolute_url": "/opinion/1/ashcroft-v-iqbal/",
        "opinions": [{"id": i} for i in opinions],
    }


OPINIONS = {1: ("040dissent", DISSENT), 2: ("020lead", LEAD), 3: ("040dissent", "Justice Souter, dissenting. " * 50)}


def _source(tmp_path, *, order=(1, 2, 3), opinions=OPINIONS, token="t", search_status=200, seen=None):
    seen = [] if seen is None else seen

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if "/search/" in request.url.path:
            if search_status != 200:
                return httpx.Response(search_status, json={"detail": "Authentication credentials were not provided."},
                                      request=request)
            return httpx.Response(200, json={"count": 1, "results": [_result(order)]})
        oid = int(request.url.path.rstrip("/").split("/")[-1])
        kind, text = opinions[oid]
        return httpx.Response(200, json={"id": oid, "type": kind, "plain_text": text})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return CourtListenerSource(api_token=token, client=client, min_interval=0.0,
                               opinion_cache_dir=str(tmp_path / "cache")), seen


def _fetches(seen):
    return [p for p in seen if "/opinions/" in p]


# --- the court's opinion -----------------------------------------------------------------------


def test_a_dissent_listed_first_is_passed_over_for_the_opinion_of_the_court(tmp_path):
    src, seen = _source(tmp_path)
    r = asyncio.run(src.resolve(CITE, need_text=True))
    assert r.found and r.opinion_id == 2 and r.opinion_type == "020lead"
    assert QUOTE in r.full_text and "dissenting" not in r.full_text
    assert r.opinion_ids == [1, 2, 3]
    # read in the API's order, stopping at the court's opinion: the third is not fetched
    assert len(_fetches(seen)) == 2


def test_the_court_opinion_listed_first_costs_one_fetch(tmp_path):
    src, seen = _source(tmp_path, order=(2, 1, 3))
    r = asyncio.run(src.resolve(CITE, need_text=True))
    assert r.opinion_id == 2 and r.opinion_type == "020lead"
    assert len(_fetches(seen)) == 1


def test_no_court_opinion_keeps_the_first_text_with_its_type(tmp_path):
    src, _ = _source(tmp_path, order=(3, 1))
    r = asyncio.run(src.resolve(CITE, need_text=True))
    assert r.opinion_id == 3 and r.opinion_type == "040dissent" and r.full_text.startswith("Justice Souter")
    # the gates then name it as a separate writing, as for the store
    assert "separate writing" in (r.absence_claim_support or "")


def test_reading_stops_after_the_cap(tmp_path):
    many = {i: ("040dissent", f"Justice {i}, dissenting. " * 200) for i in range(1, 10)}
    many[9] = ("020lead", LEAD)
    src, seen = _source(tmp_path, order=tuple(range(1, 10)), opinions=many)
    r = asyncio.run(src.resolve(CITE, need_text=True))
    assert len(_fetches(seen)) == CL.MAX_OPINIONS_READ
    assert r.opinion_type == "040dissent" and r.opinion_id == 1


def test_citation_lookup_path_reads_the_court_opinion_too(tmp_path):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if "citation-lookup" in request.url.path:
            return httpx.Response(200, json=[{"citation": CITE, "status": 200, "clusters": [{
                "case_name": "Ashcroft v. Iqbal", "citations": [{"volume": 556, "reporter": "U.S.", "page": "662"}],
                "date_filed": "2009-05-18", "absolute_url": "/opinion/1/x/",
                "sub_opinions": [f"https://www.courtlistener.com/api/rest/v4/opinions/{i}/" for i in (1, 2, 3)],
            }]}])
        oid = int(request.url.path.rstrip("/").split("/")[-1])
        kind, text = OPINIONS[oid]
        return httpx.Response(200, json={"id": oid, "type": kind, "plain_text": text})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    src = CourtListenerSource(api_token="t", client=client, min_interval=0.0,
                              opinion_cache_dir=str(tmp_path / "cache"), prefer_citation_lookup=True)
    r = asyncio.run(src.resolve(CITE, need_text=True))
    assert any("citation-lookup" in p for p in seen), seen
    assert r.found and r.opinion_ids == [1, 2, 3] and r.opinion_id == 2 and r.opinion_type == "020lead"


def test_a_text_cached_without_its_type_is_fetched_once_more(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "1.txt").write_text(DISSENT, encoding="utf-8")  # as an 8db7514 run left it
    src, _ = _source(tmp_path)
    r = asyncio.run(src.resolve(CITE, need_text=True))
    assert r.opinion_id == 2
    assert (cache / "1.type").read_text(encoding="utf-8") == "040dissent"
    assert (cache / "2.type").read_text(encoding="utf-8") == "020lead"
    # a second source reads both from the cache, with no request for either
    src2, seen2 = _source(tmp_path)
    r2 = asyncio.run(src2.resolve(CITE, need_text=True))
    assert r2.opinion_id == 2 and _fetches(seen2) == []


def test_the_quote_check_confirms_a_quotation_from_the_court_opinion(tmp_path):
    """End to end on the quote check: the Iqbal quotation is confirmed, not
    'could not confirm', when the dissent is listed first."""
    from beacon.checks.base import CheckContext
    from beacon.checks.quote_integrity import QuoteIntegrityCheck
    from beacon.provenance import AuditLog
    from beacon.schema import Authority, Claim, Determination, MatterContext

    src, _ = _source(tmp_path)
    claim = Claim(claim_id="c1", text=f"A complaint must “{QUOTE}.” Ashcroft v. Iqbal, {CITE}, 678 (2009).",
                  cited_authorities=[Authority(citation=CITE, case_name="Ashcroft v. Iqbal")],
                  quoted_texts=[f"{QUOTE}."])
    ctx = CheckContext(ground_truth=src, verifier=None, audit=AuditLog(tmp_path / "a.jsonl"),
                       correlation_id="x", context=MatterContext(), content_digest="d")
    rows = asyncio.run(QuoteIntegrityCheck().run([claim], ctx)).findings
    quote_rows = [r for r in rows if r.about_citation == CITE]
    assert quote_rows and all(r.determination is Determination.VERIFIED for r in quote_rows), \
        [(r.determination, r.summary) for r in rows]


# --- a refused lookup ----------------------------------------------------------------------------


def test_a_tokenless_401_says_to_set_a_token(tmp_path):
    src, _ = _source(tmp_path, token=None, search_status=401)
    r = asyncio.run(src.resolve(CITE))
    reason = r.unavailable_reason or ""
    assert r.found is False and reason.startswith("ground truth unreachable: ")
    assert "Lookups need a free CourtListener token: run veriph-ai token" in reason
    assert "HTTPStatusError" not in reason and "http" not in reason.lower().replace("http 401", "")


def test_a_rejected_token_says_so(tmp_path):
    src, _ = _source(tmp_path, token="wrong", search_status=403)
    reason = asyncio.run(src.resolve(CITE)).unavailable_reason or ""
    assert "CourtListener rejected the token (HTTP 403)" in reason and "HTTPStatusError" not in reason


def test_another_http_error_keeps_its_own_words(tmp_path):
    src, _ = _source(tmp_path, token="t", search_status=500)
    reason = asyncio.run(src.resolve(CITE)).unavailable_reason or ""
    assert "HTTPStatusError" in reason and "token" not in reason


def test_doctor_prints_the_plain_line_with_no_token(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("COURTLISTENER_API_TOKEN", raising=False)
    monkeypatch.delenv("BEACON_LOCAL_STORE", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("BEACON_LOOKUPS", "on")

    def shipped(api_token=None):
        return _source(tmp_path, token=api_token, search_status=401)[0], {}

    async def close(source):
        return None

    monkeypatch.setattr(cli, "shipped_source", shipped)
    monkeypatch.setattr(cli, "close_shipped_source", close)
    asyncio.run(cli.doctor())
    out = capsys.readouterr().out
    line = next(x for x in out.splitlines() if "citation existence:" in x)
    assert "Lookups need a free CourtListener token: run veriph-ai token" in line
    assert "HTTPStatusError" not in out and "developer.mozilla" not in out


# --- the decision year in API mode (decisions 2026-12-06, "green must work with API lookups") ----
#
# The year check reads D, the opinion's own Decided line. Before this, only the store path set it,
# so every API-mode year read UNVERIFIED and no Word comment could be green.

HEAD_2009 = "SUPREME COURT OF THE UNITED STATES\nArgued December 10, 2008\nDecided May 18, 2009\n\n"
LEAD_DATED = HEAD_2009 + LEAD
DISSENT_DATED = "Decided May 18, 2010\n\n" + DISSENT


def _year_findings(tmp_path, cited_year, opinions):
    from beacon.checks.base import CheckContext
    from beacon.checks.citation_date import CitationDateCheck
    from beacon.provenance import AuditLog
    from beacon.schema import Authority, Claim, MatterContext

    src, _ = _source(tmp_path, opinions=opinions)
    claim = Claim(claim_id="c1", text="x",
                  cited_authorities=[Authority(citation=CITE, case_name="Ashcroft v. Iqbal", year=cited_year)])
    ctx = CheckContext(ground_truth=src, verifier=None, audit=AuditLog(tmp_path / "a.jsonl"),
                       correlation_id="x", context=MatterContext(), content_digest="d")
    found = [f for f in asyncio.run(CitationDateCheck().run([claim], ctx)).findings if f.about_citation == CITE]
    assert len(found) == 1, found
    return found[0]


def test_api_mode_reads_the_decided_line_of_the_court_opinion(tmp_path):
    src, _ = _source(tmp_path, opinions={**OPINIONS, 2: ("020lead", LEAD_DATED)})
    r = asyncio.run(src.resolve(CITE, need_text=True))
    assert r.opinion_type == "020lead" and (r.decided_year, r.decided_line) == (2009, "read")


def test_api_mode_year_that_matches_the_decided_line_is_verified(tmp_path):
    from beacon.schema import Determination
    f = _year_findings(tmp_path, 2009, {**OPINIONS, 2: ("020lead", LEAD_DATED)})
    assert f.determination is Determination.VERIFIED, (f.determination, f.summary)


def test_api_mode_year_that_differs_from_the_decided_line_is_flagged(tmp_path):
    from beacon.schema import Determination
    f = _year_findings(tmp_path, 2008, {**OPINIONS, 2: ("020lead", LEAD_DATED)})
    assert f.determination is Determination.FLAGGED, (f.determination, f.summary)


def test_api_mode_with_no_decided_line_stays_unverified(tmp_path):
    from beacon.schema import Determination
    f = _year_findings(tmp_path, 2009, OPINIONS)  # LEAD has no Decided line
    assert f.determination is Determination.UNVERIFIED, (f.determination, f.summary)


def test_a_dissents_decided_line_is_never_read_for_the_year(tmp_path):
    """The dissent is listed first and dated 2010; the court's opinion has no Decided line."""
    from beacon.schema import Determination
    src, _ = _source(tmp_path, opinions={**OPINIONS, 1: ("040dissent", DISSENT_DATED)})
    r = asyncio.run(src.resolve(CITE, need_text=True))
    assert r.opinion_type == "020lead" and r.decided_year is None
    f = _year_findings(tmp_path / "b", 2010, {**OPINIONS, 1: ("040dissent", DISSENT_DATED)})
    assert f.determination is not Determination.VERIFIED, (f.determination, f.summary)


def test_no_court_opinion_kept_text_is_not_read_for_the_year(tmp_path):
    """None of the listed opinions is the court's: the first text is kept, its year is not read."""
    src, _ = _source(tmp_path, order=(1, 3), opinions={**OPINIONS, 1: ("040dissent", DISSENT_DATED)})
    r = asyncio.run(src.resolve(CITE, need_text=True))
    assert r.opinion_type == "040dissent" and r.decided_year is None and r.decided_line is None

