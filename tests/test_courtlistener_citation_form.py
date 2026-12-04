"""How the API path spells a citation to the index, and how it reads the answer.

Two defects upstream of the reporter-miss rule were found, each reporting a real
case as fabricated:

- the index answered "208 Cal.App.3d 202" with a record bearing "208 Cal. App. 3d
  202", and the comparator, which kept internal spaces, discarded it (7 citations);
- the index does not match "529 US 803" or "639 Fed. Appx. 1023" at all (0 of 10).

Both defects are fixed. The near-neighbor tests are the other half: a comparator
loosened too far would pass a fabrication that happens to sit one page from a
real case. These cases were pre-registered.
"""

from __future__ import annotations

import httpx
import pytest

from beacon.groundtruth.courtlistener import CourtListenerSource


@pytest.fixture(autouse=True)
def _beacon_network_on(monkeypatch):
    """This file drives the gated CourtListener client; keep its earlier behaviour."""
    monkeypatch.setenv("BEACON_NETWORK", "on")


def _record(*citations: str, name: str = "Anderson v. Heart Federal") -> dict:
    return {
        "caseName": name,
        "citation": list(citations),
        "dateFiled": "1989-01-01",
        "absolute_url": "/opinion/1/x/",
        "opinions": [{"id": 1}],
    }


def _source(results: list[dict], seen: list[str] | None = None) -> CourtListenerSource:
    def handler(request: httpx.Request) -> httpx.Response:
        q = request.url.params.get("q", "")
        if seen is not None:
            seen.append(q)
        if q.startswith("citation:("):
            return httpx.Response(200, json={"count": len(results), "results": results})
        return httpx.Response(200, json={"count": 0, "results": []})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return CourtListenerSource(client=client, min_interval=0.0)


async def test_a_hit_spelled_with_spaces_is_not_discarded() -> None:
    """The index's spacing differs from the brief's; it is the same citation."""
    resolution = await _source([_record("208 Cal. App. 3d 202")]).resolve("208 Cal.App.3d 202")
    assert resolution.found


async def test_a_near_neighbour_is_never_the_cited_case() -> None:
    """One digit off in the page or volume, or another series, is a different case."""
    results = [
        _record("208 Cal. App. 3d 203"),
        _record("209 Cal. App. 3d 202"),
        _record("208 Cal. App. 4th 202"),
    ]
    resolution = await _source(results).resolve("208 Cal.App.3d 202")
    assert resolution.found is False


async def test_removing_spaces_cannot_move_a_digit_between_volume_and_page() -> None:
    """"12 F.3d 345" is not "123 F.3d 45"."""
    resolution = await _source([_record("123 F.3d 45")]).resolve("12 F.3d 345")
    assert resolution.found is False


async def test_us_without_periods_is_searched_as_the_index_spells_it() -> None:
    """The index has no "529 US 803"; it has "529 U.S. 803"."""
    seen: list[str] = []
    resolution = await _source([_record("529 U.S. 803")], seen).resolve("529 US 803")
    assert seen[0] == 'citation:("529 U.S. 803")'
    assert resolution.found


async def test_fed_appx_is_searched_as_f_app_x() -> None:
    """Fed. Appx. is searched as F. App'x."""
    seen: list[str] = []
    resolution = await _source([_record("639 F. App'x 1023")], seen).resolve("639 Fed. Appx. 1023")
    assert seen[0] == "citation:(\"639 F. App'x 1023\")"
    assert resolution.found


async def test_a_spacing_only_variant_is_sent_as_written() -> None:
    """The index found every spacing-only variant (7 of 7)."""
    seen: list[str] = []
    await _source([_record("394 So. 2d 678")], seen).resolve("394 So.2d 678")
    assert seen[0] == 'citation:("394 So.2d 678")'


async def test_a_reporter_eyecite_does_not_rewrite_is_sent_as_written() -> None:
    """A citation whose reporter eyecite does not rewrite is sent as written."""
    seen: list[str] = []
    await _source([], seen).resolve("42 Cal. 284")
    assert seen[0] == 'citation:("42 Cal. 284")'


def test_neutral_and_westlaw_citations_are_never_rewritten() -> None:
    """"2007 ND 20" must not become the North Dakota Reports' "N.D."."""
    for base in ("2007 ND 20", "2010 OK 20", "2015 ME 12", "2020 OK CIV APP 5", "2023 WL 2760322"):
        assert CourtListenerSource._query_form(base) == base
