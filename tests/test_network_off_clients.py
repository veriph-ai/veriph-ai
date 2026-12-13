"""The five gated clients send nothing with the network off, and do send with it on.

Covered: the two reported-speech rows, the stop after a final 429 and its
coupling to the existence check, and the User-Agent at every site. Every test
that runs "on" uses a mock transport or a patched `urlopen`, so the suite's
socket guard still sees nothing.

The off tests assert `conftest.ATTEMPTS` is unchanged, not only that a result
came back: a client that caught a recorded attempt would otherwise look clean.
"""

from __future__ import annotations

import asyncio
import io
import json
import urllib.request

import httpx
import pytest

import conftest
from beacon import cli, netpolicy
from beacon.attribution_check import DeclaredSource
from beacon.attribution_reported import check_reported_attributions
from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.groundtruth import courtlistener_quota as quota
from beacon.groundtruth.courtlistener import CourtListenerSource, GroundTruthUnavailable
from beacon.groundtruth.documents import DocumentCorpusSource, SourceRef
from beacon.schema import SourceKind
from beacon.verifier.base import AnthropicVerifier, ModelTier, StubVerifier

URL = "https://www.courtlistener.com/api/rest/v4/search/"
KEY = "BEACON_VERIFIER_API_KEY"
FOX_LINE = "Its tooling, Fox says, performs at the level of a strong senior associate."
FOX_SOURCE = (
    "Fox said its tooling performs at the level of a strong senior associate, "
    "and that the team had measured it."
)


def _off(monkeypatch):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "off")


def _on(monkeypatch):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "on")


def _mock_async_client(monkeypatch, handler, seen):
    """Make the modules' `httpx.AsyncClient(...)` build a MockTransport client.

    The factory records the keyword arguments the module passed, so a header
    set at client construction is observable without opening a socket.
    """
    real = httpx.AsyncClient

    def factory(**kw):
        seen.append(dict(kw))
        kw.pop("timeout", None)
        # The mock replaces the module's transport, the CourtListener ledger's included;
        # `seen` still records that one was passed.
        kw.pop("transport", None)
        return real(transport=httpx.MockTransport(handler), **kw)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return seen


# --- a. CourtListenerSource._request -------------------------------------------


def test_a_courtlistener_request_off_raises_and_sends_nothing(monkeypatch):
    _off(monkeypatch)
    requests = []
    src = CourtListenerSource(
        client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: requests.append(r) or httpx.Response(200))),
        min_interval=0.0,
    )
    before = len(conftest.ATTEMPTS)

    with pytest.raises(GroundTruthUnavailable, match="lookups are off") as excinfo:
        asyncio.run(src._request("GET", URL))

    assert excinfo.value.args[0] == netpolicy.NETWORK_OFF
    assert requests == []
    assert len(conftest.ATTEMPTS) == before


def test_a_courtlistener_request_on_sends_the_shared_user_agent(monkeypatch):
    _on(monkeypatch)
    requests = []
    seen = []
    _mock_async_client(monkeypatch, lambda r: requests.append(r) or httpx.Response(200, json={}), seen)
    src = CourtListenerSource(min_interval=0.0)

    async def go():
        try:
            return await src._request("GET", URL)
        finally:
            await src.aclose()

    response = asyncio.run(go())

    assert response.status_code == 200
    assert requests
    assert requests[0].headers["user-agent"] == netpolicy.user_agent()
    assert seen[0]["headers"]["User-Agent"] == netpolicy.user_agent()


# --- b. DocumentCorpusSource._get_client ---------------------------------------


def test_a_document_fetch_off_raises_before_a_client_exists(monkeypatch, tmp_path):
    _off(monkeypatch)
    src = DocumentCorpusSource(snapshot_dir=tmp_path)
    before = len(conftest.ATTEMPTS)

    with pytest.raises(GroundTruthUnavailable, match="the document was not fetched") as excinfo:
        src._get_client()

    assert excinfo.value.args[0] == netpolicy.DOCUMENT_NETWORK_OFF
    assert src._client is None
    assert len(conftest.ATTEMPTS) == before


def test_a_document_client_on_carries_the_shared_user_agent(monkeypatch, tmp_path):
    _on(monkeypatch)
    seen = []
    _mock_async_client(monkeypatch, lambda r: httpx.Response(200), seen)
    src = DocumentCorpusSource(snapshot_dir=tmp_path)

    client = src._get_client()
    try:
        assert client.headers["user-agent"] == netpolicy.user_agent()
    finally:
        asyncio.run(src.aclose())
    assert seen[0]["headers"]["User-Agent"] == netpolicy.user_agent()


# --- c. _probe_courtlistener ---------------------------------------------------


def test_the_doctor_probe_off_reports_not_checked_and_sends_nothing(monkeypatch):
    _off(monkeypatch)
    before = len(conftest.ATTEMPTS)

    assert asyncio.run(cli._probe_courtlistener("token")) == (
        False,
        "not checked: BEACON_NETWORK is off",
    )
    assert len(conftest.ATTEMPTS) == before


def test_the_doctor_probe_on_sends_and_carries_the_shared_user_agent(monkeypatch):
    _on(monkeypatch)
    requests = []
    seen = []
    _mock_async_client(monkeypatch, lambda r: requests.append(r) or httpx.Response(200, json={}), seen)

    assert asyncio.run(cli._probe_courtlistener("token")) == (True, "accepted")
    assert requests
    assert requests[0].headers["user-agent"] == netpolicy.user_agent()


# --- d. courtlistener_quota._accounted -----------------------------------------


def _patch_quota(monkeypatch):
    monkeypatch.setattr(quota, "account", lambda soft_budget=None: {})
    calls = []

    def fake_urlopen(req, timeout=60):
        calls.append(req)
        return io.BytesIO(json.dumps({}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return calls


def test_the_quota_client_off_raises_before_urlopen(monkeypatch):
    _off(monkeypatch)
    calls = _patch_quota(monkeypatch)
    before = len(conftest.ATTEMPTS)

    with pytest.raises(RuntimeError, match="the quota tool sends nothing to CourtListener") as excinfo:
        # Anonymous: no credential is needed to prove the network check fires
        # first, and the test sets none.
        quota.get("https://www.courtlistener.com/api/rest/v4/parties/", authenticated=False)

    assert str(excinfo.value) == netpolicy.QUOTA_NETWORK_OFF
    assert calls == []
    assert len(conftest.ATTEMPTS) == before


def test_the_quota_client_on_sends_the_shared_user_agent(monkeypatch):
    _on(monkeypatch)
    calls = _patch_quota(monkeypatch)

    quota.get("https://www.courtlistener.com/api/rest/v4/parties/", authenticated=False)
    quota.post(
        "https://www.courtlistener.com/api/rest/v4/citation-lookup/",
        {"text": "347 U.S. 483"},
        authenticated=False,
    )

    assert len(calls) == 2
    for request in calls:
        assert request.get_header("User-agent") == netpolicy.user_agent()
    assert quota.UA == netpolicy.user_agent()


# --- e. AnthropicVerifier ------------------------------------------------------


def test_the_model_verifier_off_reports_the_network_not_the_key(monkeypatch):
    before = len(conftest.ATTEMPTS)
    _on(monkeypatch)
    monkeypatch.setenv(KEY, "dummy-key")
    _off(monkeypatch)
    verifier = AnthropicVerifier(tier=ModelTier.REASONING)

    assert verifier.credential_missing() == netpolicy.NETWORK_ENV

    with pytest.raises(RuntimeError, match="this verifier sends to a model on another host") as excinfo:
        verifier._get_client()
    assert str(excinfo.value) == netpolicy.MODEL_NETWORK_OFF
    assert verifier._client is None
    assert len(conftest.ATTEMPTS) == before


def test_the_model_verifier_on_reports_the_key_as_at_start(monkeypatch):
    before = len(conftest.ATTEMPTS)
    _on(monkeypatch)
    verifier = AnthropicVerifier(tier=ModelTier.REASONING)

    monkeypatch.delenv(KEY, raising=False)
    assert verifier.credential_missing() == KEY

    monkeypatch.setenv(KEY, "dummy-key")
    assert verifier.credential_missing() is None
    assert len(conftest.ATTEMPTS) == before


# --- an invalid setting is not a lookup failure --------------------------------


def test_resolve_raises_an_invalid_setting_instead_of_an_unreachable_result(monkeypatch):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "ON")
    requests = []
    src = CourtListenerSource(
        client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: requests.append(r) or httpx.Response(200))),
        min_interval=0.0,
    )

    with pytest.raises(netpolicy.NetworkSettingInvalid):
        asyncio.run(src.resolve("123 F.3d 456"))

    assert requests == []


# --- the stop after a final 429 ---------------------------------------------


def _always_429(monkeypatch, counter):
    _on(monkeypatch)

    def handler(request):
        counter.append(request)
        return httpx.Response(429, headers={"Retry-After": "0"})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_a_final_429_stops_every_later_request_on_that_source(monkeypatch):
    counter = []
    src = CourtListenerSource(client=_always_429(monkeypatch, counter), min_interval=0.0, max_backoff=0.0)

    async def go():
        first = await src._request("GET", URL, retries=2)
        with pytest.raises(GroundTruthUnavailable) as excinfo:
            await src._request("GET", URL)
        return first, excinfo.value

    first, refusal = asyncio.run(go())

    assert first.status_code == 429
    assert len(counter) == 3, "the first call must make retries + 1 requests"
    assert src.skipped_after_rate_limit == 1
    assert str(refusal) == netpolicy.RATE_LIMITED.format(retries=2)


def test_a_new_source_after_a_429_sends_again(monkeypatch):
    counter = []
    first = CourtListenerSource(client=_always_429(monkeypatch, counter), min_interval=0.0, max_backoff=0.0)
    asyncio.run(first._request("GET", URL, retries=0))
    assert first.skipped_after_rate_limit == 0

    second = CourtListenerSource(client=_always_429(monkeypatch, counter), min_interval=0.0, max_backoff=0.0)
    response = asyncio.run(second._request("GET", URL, retries=0))

    assert response.status_code == 429
    assert len(counter) == 2


def _reason_after_network_off(monkeypatch):
    _off(monkeypatch)
    src = CourtListenerSource(min_interval=0.0)
    return asyncio.run(src.resolve("123 F.3d 456")).unavailable_reason


def _reason_after_429_stop(monkeypatch):
    counter = []
    src = CourtListenerSource(client=_always_429(monkeypatch, counter), min_interval=0.0, max_backoff=0.0)
    asyncio.run(src.resolve("123 F.3d 456"))
    return asyncio.run(src.resolve("234 F.3d 567")).unavailable_reason


def test_the_existence_check_reads_both_unasked_reasons_as_retrieval_failures(monkeypatch):
    for reason in (_reason_after_network_off(monkeypatch), _reason_after_429_stop(monkeypatch)):
        assert reason and "unreachable" in reason
        assert CitationExistenceCheck._is_retrieval_failure(reason) is True
    # Positive control: the source answering "no" is not a retrieval failure.
    assert CitationExistenceCheck._is_retrieval_failure("no opinion matched citation '999 F.3d 1234'") is False


# --- the two reported-speech rows -------------------------------------------


class _MissingCredential(StubVerifier):
    def __init__(self, credential: str) -> None:
        super().__init__()
        self._credential = credential

    def credential_missing(self) -> str | None:
        return self._credential


def _reported(credential: str):
    source = DeclaredSource(
        SourceRef(raw="article", kind="url", target="article", source_kind=SourceKind.ARTICLE),
        FOX_SOURCE,
    )
    verifier = _MissingCredential(credential)
    result = asyncio.run(check_reported_attributions(FOX_LINE, [source], verifier))
    return result, verifier


def test_reported_speech_network_off_writes_the_network_text_on_each_claim():
    result, verifier = _reported(netpolicy.NETWORK_ENV)
    (finding,) = result.findings
    assert finding.summary == "not run: BEACON_NETWORK is off"
    assert finding.basis == (
        "BEACON_NETWORK is off, so the verifier was not called and nothing was sent."
    )
    assert verifier.calls == []


def test_reported_speech_network_off_writes_the_network_text_on_the_coverage_note():
    result, _ = _reported(netpolicy.NETWORK_ENV)
    (note,) = [n for n in result.coverage if n.summary.startswith("not run: BEACON_NETWORK")]
    assert note.summary == (
        "not run: BEACON_NETWORK is off; no reported claim with a named speaker was examined"
    )
    assert note.basis == (
        "BEACON_NETWORK is off, so the verifier was not called. That is a positive "
        "check made before any call, so nothing was sent."
    )


def test_another_missing_credential_keeps_the_start_text():
    result, _ = _reported(KEY)
    (finding,) = result.findings
    assert finding.summary == f"not checked: no key ({KEY})"
    note = next(n for n in result.coverage if n.summary.startswith(f"not checked: no key ({KEY})"))
    assert note.summary.startswith(f"not checked: no key ({KEY})")
