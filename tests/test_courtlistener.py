"""CourtListener adapter, against a mocked transport.

The regression test here guards the worst bug this system can have. An earlier
implementation resolved citations with a bare quoted query — `q="347 U.S. 483"`
— which is a *full-text* search. It returns the ~2,900 opinions that cite Brown
v. Board, and none of them is Brown. Every correctly cited landmark case
therefore resolved to "not found," and the citation-existence check reported real
authority as a probable fabrication.

A verification tool that falsely accuses a correct citation is worse than no tool
at all: it trains its users to ignore it, and the one time it is right they will.
"""

from __future__ import annotations

import httpx
import pytest

from beacon.groundtruth.courtlistener import CourtListenerSource


@pytest.fixture(autouse=True)
def _beacon_network_on(monkeypatch):
    """This file drives the gated CourtListener client; keep its START behaviour."""
    monkeypatch.setenv("BEACON_NETWORK", "on")


BROWN = {
    "caseName": "Brown v. Board of Education",
    "citation": ["347 U.S. 483", "74 S. Ct. 686", "98 L. Ed. 873"],
    "court": "Supreme Court of the United States",
    "court_id": "scotus",
    "dateFiled": "1954-05-17",
    "absolute_url": "/opinion/105221/brown-v-board-of-education/",
    "opinions": [{"id": 105221}],
}

# What a full-text search for the citation string actually returns: opinions
# that *cite* Brown, not Brown.
CITING_BROWN = {
    "caseName": "Some Later Case Citing Brown",
    "citation": ["196 Wash. App. 148"],
    "court": "Washington Court of Appeals",
    "court_id": "washctapp",
    "dateFiled": "2016-01-01",
    "absolute_url": "/opinion/999/some-later-case/",
    "opinions": [{"id": 999}],
}


def _source(handler) -> CourtListenerSource:
    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport)
    return CourtListenerSource(client=client, min_interval=0.0)


async def test_resolution_uses_the_citation_field_not_full_text() -> None:
    """The query must target the indexed citation field."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        query = request.url.params.get("q", "")
        seen.append(query)
        if query.startswith("citation:("):
            return httpx.Response(200, json={"count": 1, "results": [BROWN]})
        # Full-text search: returns citing opinions, never the case itself.
        return httpx.Response(200, json={"count": 2905, "results": [CITING_BROWN]})

    source = _source(handler)
    resolution = await source.resolve("347 U.S. 483")

    assert seen, "the adapter made no request"
    assert seen[0] == 'citation:("347 U.S. 483")', (
        f"expected an indexed citation-field query, got {seen[0]!r}. A bare "
        "full-text search resolves landmark cases to 'not found'."
    )
    assert resolution.found
    assert resolution.authority is not None
    assert resolution.authority.case_name == "Brown v. Board of Education"
    assert resolution.authority.is_grounded
    assert resolution.opinion_id == 105221


async def test_real_citation_is_never_reported_as_fabricated() -> None:
    """End-to-end guard on the false-accusation failure mode."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("q", "").startswith("citation:("):
            return httpx.Response(200, json={"count": 1, "results": [BROWN]})
        return httpx.Response(200, json={"count": 0, "results": []})

    resolution = await _source(handler).resolve("347 U.S. 483")
    assert resolution.found
    assert resolution.unavailable_reason is None


async def test_absent_citation_reports_corpus_limits() -> None:
    """A miss must be stated honestly: strong evidence, not proof."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"count": 0, "results": []})

    resolution = await _source(handler).resolve("999 F.3d 12345")
    assert resolution.found is False
    reason = resolution.unavailable_reason or ""
    assert "coverage" in reason
    assert "not conclusive" in reason


async def test_partial_citation_match_does_not_count() -> None:
    """A result must actually bear the citation, not merely resemble it."""

    def handler(request: httpx.Request) -> httpx.Response:
        near_miss = dict(BROWN, citation=["347 U.S. 484"])
        return httpx.Response(200, json={"count": 1, "results": [near_miss]})

    resolution = await _source(handler).resolve("347 U.S. 483")
    assert resolution.found is False


async def test_network_failure_is_unreachable_not_absent() -> None:
    """A down citator and an absent citation are different facts.

    Collapsing them would either accuse correct citations when the network
    blips, or pass fabrications when it does not.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    resolution = await _source(handler).resolve("347 U.S. 483")
    assert resolution.found is False
    assert "unreachable" in (resolution.unavailable_reason or "")


async def test_text_requires_token_and_says_so() -> None:
    """Token-free mode confirms existence but must not imply textual accuracy."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"count": 1, "results": [BROWN]})

    resolution = await _source(handler).resolve("347 U.S. 483", need_text=True)
    assert resolution.found
    assert resolution.full_text is None
    assert resolution.can_support_representational_check is False
    assert "token" in (resolution.unavailable_reason or "").lower()


async def test_search_scopes_to_jurisdiction() -> None:
    """Adverse-authority work needs binding authority, so the court filter matters."""
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.url.params))
        return httpx.Response(200, json={"count": 1, "results": [BROWN]})

    results = await _source(handler).search("equal protection schools", jurisdiction="scotus")
    assert seen.get("court") == "scotus"
    assert seen.get("type") == "o"
    assert len(results) == 1


async def test_search_failure_is_distinguishable_from_no_results() -> None:
    """A failed search must not look like a search that found nothing.

    For adverse-authority work the two are opposites: "I searched and found no
    contrary authority" is a finding, while "the search never ran" is the absence
    of one. Collapsing them lets an outage be reported as a clean brief.
    """
    from beacon.groundtruth.courtlistener import GroundTruthUnavailable

    def failing(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(GroundTruthUnavailable, match="search against"):
        await _source(failing).search("anything")

    def empty(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"count": 0, "results": []})

    assert await _source(empty).search("anything") == []


async def test_results_are_cached_within_a_session() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"count": 1, "results": [BROWN]})

    source = _source(handler)
    await source.resolve("347 U.S. 483")
    await source.resolve("347 U.S. 483")
    assert calls == 1


def test_source_declares_search_support() -> None:
    assert CourtListenerSource().supports_search is True
