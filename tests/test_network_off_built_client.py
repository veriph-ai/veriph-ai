"""A client built while BEACON_NETWORK was on must not keep sending after it is turned off.

The setting is read at every call (netpolicy). Each client that keeps an HTTP client between calls is built with
the network on, sends once, then the setting is turned off: the next call must refuse with the off reason and the
transport must see nothing more. A check placed only where the client is first built passes every test that uses a
fresh object, so these tests reuse the same object across the change.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

import conftest
from beacon import netpolicy


def _recording(seen):
    return httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: seen.append(r) or httpx.Response(200, json={"results": []}, text="<title>t</title>x")))


def test_courtlistener_source_refuses_after_the_setting_turns_off(monkeypatch):
    from beacon.groundtruth.courtlistener import CourtListenerSource, GroundTruthUnavailable
    monkeypatch.setenv("BEACON_NETWORK", "on")
    seen = []
    src = CourtListenerSource(client=_recording(seen), min_interval=0.0)
    asyncio.run(src._request("GET", "https://www.courtlistener.com/x"))
    assert len(seen) == 1
    monkeypatch.setenv("BEACON_NETWORK", "off")
    before = len(conftest.ATTEMPTS)
    with pytest.raises(GroundTruthUnavailable) as exc:
        asyncio.run(src._request("GET", "https://www.courtlistener.com/x"))
    assert str(exc.value) == netpolicy.NETWORK_OFF
    assert len(seen) == 1 and len(conftest.ATTEMPTS) == before


@pytest.mark.parametrize("owned", [False, True], ids=["passed-client", "own-client"])
def test_document_fetcher_refuses_after_the_setting_turns_off(monkeypatch, tmp_path, owned):
    from beacon.groundtruth.courtlistener import GroundTruthUnavailable
    from beacon.groundtruth.documents import DocumentCorpusSource, SourceRef
    monkeypatch.setenv("BEACON_NETWORK", "on")
    seen = []
    if owned:
        real = httpx.AsyncClient
        monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: real(
            *a, transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, text="x")), **k))
        src = DocumentCorpusSource(snapshot_dir=str(tmp_path))
    else:
        src = DocumentCorpusSource(snapshot_dir=str(tmp_path), client=_recording(seen))
    ref = SourceRef(raw="https://example.invalid/a", kind="url", target="https://example.invalid/a")
    asyncio.run(src._fetch_url(ref))
    assert len(seen) == 1
    monkeypatch.setenv("BEACON_NETWORK", "off")
    before = len(conftest.ATTEMPTS)
    with pytest.raises(GroundTruthUnavailable) as exc:
        asyncio.run(src._fetch_url(ref))
    assert str(exc.value) == netpolicy.DOCUMENT_NETWORK_OFF
    assert len(seen) == 1 and len(conftest.ATTEMPTS) == before


def test_anthropic_verifier_refuses_after_the_setting_turns_off(monkeypatch):
    from beacon.verifier.base import AnthropicVerifier, ModelTier
    monkeypatch.setenv("BEACON_NETWORK", "on")
    monkeypatch.setenv("BEACON_VERIFIER_API_KEY", "dummy")
    v = AnthropicVerifier(tier=ModelTier.REASONING)
    built = v._get_client()
    assert built is not None and v._client is built
    monkeypatch.setenv("BEACON_NETWORK", "off")
    with pytest.raises(RuntimeError) as exc:
        v._get_client()
    assert str(exc.value) == netpolicy.MODEL_NETWORK_OFF
    assert v.credential_missing() == "BEACON_NETWORK"
