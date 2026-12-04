"""The TypeSafe verifier obeys `BEACON_NETWORK`.

Off must refuse before a client is built or a key is read, and before a request
is sent. The tests assert `conftest.ATTEMPTS` is unchanged on every off path:
a client that caught a recorded attempt would otherwise look clean.

On is exercised on a `httpx.MockTransport`, so the suite's socket guard still
sees nothing.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

import conftest
from beacon import netpolicy
from beacon.verifier.base import IndependenceViolation
from beacon.verifier.typesafe import ENDPOINT, TypeSafeVerifier

OPTIONS = {"SUPPORTED": "the source supports the claim", "NOT_SUPPORTED": "it does not"}
KEY = "BEACON_TYPESAFE_API_KEY"


def _v() -> TypeSafeVerifier:
    return TypeSafeVerifier(OPTIONS)


def _off(monkeypatch):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "off")


def _on(monkeypatch):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "on")


# --------------------------------------------------------------- network off


def test_off_with_a_key_refuses_and_builds_nothing(monkeypatch):
    _off(monkeypatch)
    monkeypatch.setenv(KEY, "dummy-key")
    v = _v()

    assert v.credential_missing() == "BEACON_NETWORK"

    with pytest.raises(RuntimeError) as excinfo:
        v._get_client()
    assert str(excinfo.value) == netpolicy.MODEL_NETWORK_OFF
    assert v._client is None

    constructed = []
    real_async_client = httpx.AsyncClient

    def factory(*args, **kwargs):
        constructed.append((args, kwargs))
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    before = len(conftest.ATTEMPTS)
    with pytest.raises(RuntimeError) as post_excinfo:
        asyncio.run(v._post({}))
    assert str(post_excinfo.value) == netpolicy.MODEL_NETWORK_OFF
    assert constructed == []
    assert len(conftest.ATTEMPTS) == before


def test_off_with_a_client_already_set_still_refuses(monkeypatch):
    """A client built while the setting was on must not keep sending."""
    _off(monkeypatch)
    monkeypatch.setenv(KEY, "dummy-key")
    requests = []
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: requests.append(r) or httpx.Response(200))
    )
    v = _v()
    v._client = client
    before = len(conftest.ATTEMPTS)

    try:
        with pytest.raises(RuntimeError) as excinfo:
            v._get_client()
    finally:
        asyncio.run(client.aclose())

    assert str(excinfo.value) == netpolicy.MODEL_NETWORK_OFF
    assert requests == []
    assert len(conftest.ATTEMPTS) == before


def test_off_without_a_key_reports_the_network_not_the_key(monkeypatch):
    """The client is checked before the key, so the refusal comes first."""
    _off(monkeypatch)
    monkeypatch.delenv(KEY, raising=False)
    v = _v()
    before = len(conftest.ATTEMPTS)

    with pytest.raises(RuntimeError) as excinfo:
        asyncio.run(v._post({}))

    assert str(excinfo.value) == netpolicy.MODEL_NETWORK_OFF
    assert not isinstance(excinfo.value, IndependenceViolation)
    assert len(conftest.ATTEMPTS) == before


# ---------------------------------------------------------------- network on


def test_on_behaves_as_at_start(monkeypatch):
    _on(monkeypatch)
    monkeypatch.setenv(KEY, "dummy-key")
    v = _v()

    assert v.credential_missing() is None

    client = v._get_client()
    assert isinstance(client, httpx.AsyncClient)
    asyncio.run(client.aclose())

    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"ok": True})

    sent = _v()
    sent._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        body = asyncio.run(sent._post({}))
    finally:
        asyncio.run(sent._client.aclose())

    assert body == {"ok": True}
    assert len(requests) == 1
    assert str(requests[0].url) == ENDPOINT


# ------------------------------------------------------------ invalid setting


def test_an_invalid_setting_raises_from_both_methods(monkeypatch):
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "ON")
    v = _v()

    with pytest.raises(netpolicy.NetworkSettingInvalid):
        v.credential_missing()
    with pytest.raises(netpolicy.NetworkSettingInvalid):
        v._get_client()
