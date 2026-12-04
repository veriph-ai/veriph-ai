"""The Host and Origin checks on every loopback bind `http_app` accepts.

`is_loopback` accepts every address in `127.0.0.0/8` and every bare spelling of
`::1`, but mcp 2.3.0 turns its DNS-rebinding protection on by itself only for
exactly `127.0.0.1`, `localhost` and `::1`. `http_app` now passes settings for
every loopback bind, and these tests drive the app it returns through
Starlette's `TestClient` — no test here opens a socket.

In mcp 2.3.0 one app's session manager can be started only once, so each
`with` block builds a fresh app; several requests may share one block.
"""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

import beacon.mcp_server as m
from test_mcp_auth_app import (
    AUTH_ENV,
    MCP_HEADERS,
    app_config,
    app_token,
    auth_headers,
)

#: (bind host, the host's own spelling as a client writes it in a URL). The
#: three IPv6 spellings are bracketed in the own spelling.
BIND_HOSTS = [
    ("127.0.0.1", "127.0.0.1"),
    ("127.0.0.2", "127.0.0.2"),
    ("127.255.255.254", "127.255.255.254"),
    ("localhost", "localhost"),
    ("::1", "[::1]"),
    ("0::1", "[0::1]"),
    ("0:0:0:0:0:0:0:1", "[0:0:0:0:0:0:0:1]"),
]
BIND_HOST_IDS = [bind for bind, _ in BIND_HOSTS]

#: The bind hosts whose own spelling is an IPv6 literal.
IPV6_BIND_HOSTS = [
    ("::1", "[::1]"),
    ("0::1", "[0::1]"),
    ("0:0:0:0:0:0:0:1", "[0:0:0:0:0:0:0:1]"),
]
IPV6_BIND_HOST_IDS = [bind for bind, _ in IPV6_BIND_HOSTS]

#: The three spellings mcp 2.3.0 builds for itself, written out literally.
SDK_ALLOWED_HOSTS = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
SDK_ALLOWED_ORIGINS = [
    "http://127.0.0.1:*",
    "http://localhost:*",
    "http://[::1]:*",
]

FOREIGN_HOST = "evil.example:8000"
FOREIGN_ORIGIN = "http://evil.example:8000"

_INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}


@pytest.fixture(autouse=True)
def _restore_module_state(monkeypatch):
    """Restore the module state `http_app` records, and clear auth env."""
    monkeypatch.setattr(m, "_AUTH", m._AUTH)
    monkeypatch.setattr(m, "_TRANSPORT", m._TRANSPORT)
    monkeypatch.setattr(m, "_lookup", m._lookup)
    for name in AUTH_ENV:
        monkeypatch.delenv(name, raising=False)


def _initialize(client: TestClient, *, host: str, origin: str | None = None,
                token: str | None = None):
    """POST a JSON-RPC initialize to /mcp with an explicit Host and Origin."""
    headers = {**MCP_HEADERS, "Host": host}
    if origin is not None:
        headers["Origin"] = origin
    if token is not None:
        headers.update(auth_headers(token))
    return client.post("/mcp", json=_INITIALIZE, headers=headers)


# --------------------------------------------------------------------------
# No authentication
# --------------------------------------------------------------------------


@pytest.mark.parametrize(("bind", "own"), BIND_HOSTS, ids=BIND_HOST_IDS)
def test_without_auth_a_foreign_host_gets_421(bind, own):
    with TestClient(m.http_app(None, host=bind)) as client:
        response = _initialize(client, host=FOREIGN_HOST)
    assert response.status_code == 421, (bind, response.status_code, response.text)
    assert "Invalid Host header" in response.text, (
        bind,
        response.status_code,
        response.text,
    )


@pytest.mark.parametrize(("bind", "own"), BIND_HOSTS, ids=BIND_HOST_IDS)
def test_without_auth_the_own_host_gets_200(bind, own):
    with TestClient(m.http_app(None, host=bind)) as client:
        response = _initialize(client, host=own + ":8000")
    assert response.status_code == 200, (bind, response.status_code, response.text)


@pytest.mark.parametrize(("bind", "own"), IPV6_BIND_HOSTS, ids=IPV6_BIND_HOST_IDS)
def test_without_auth_the_sdk_ipv6_host_gets_200(bind, own):
    with TestClient(m.http_app(None, host=bind)) as client:
        response = _initialize(client, host="[::1]:8000")
    assert response.status_code == 200, (bind, response.status_code, response.text)


@pytest.mark.parametrize(("bind", "own"), BIND_HOSTS, ids=BIND_HOST_IDS)
def test_without_auth_a_foreign_origin_gets_403(bind, own):
    with TestClient(m.http_app(None, host=bind)) as client:
        response = _initialize(client, host=own + ":8000", origin=FOREIGN_ORIGIN)
    assert response.status_code == 403, (bind, response.status_code, response.text)
    assert "Invalid Origin header" in response.text, (
        bind,
        response.status_code,
        response.text,
    )


@pytest.mark.parametrize(("bind", "own"), BIND_HOSTS, ids=BIND_HOST_IDS)
def test_without_auth_the_own_origin_gets_200(bind, own):
    with TestClient(m.http_app(None, host=bind)) as client:
        response = _initialize(
            client, host=own + ":8000", origin=f"http://{own}:8000"
        )
    assert response.status_code == 200, (bind, response.status_code, response.text)


# --------------------------------------------------------------------------
# With authentication
# --------------------------------------------------------------------------


@pytest.mark.parametrize(("bind", "own"), BIND_HOSTS, ids=BIND_HOST_IDS)
def test_with_auth_a_foreign_host_gets_421(bind, own, tmp_path):
    config = app_config(tmp_path)
    token = app_token()
    with TestClient(m.http_app(config, host=bind)) as client:
        response = _initialize(client, host=FOREIGN_HOST, token=token)
    assert response.status_code == 421, (bind, response.status_code, response.text)
    assert "Invalid Host header" in response.text, (
        bind,
        response.status_code,
        response.text,
    )


@pytest.mark.parametrize(("bind", "own"), BIND_HOSTS, ids=BIND_HOST_IDS)
def test_with_auth_the_own_host_gets_200(bind, own, tmp_path):
    config = app_config(tmp_path)
    token = app_token()
    with TestClient(m.http_app(config, host=bind)) as client:
        response = _initialize(client, host=own + ":8000", token=token)
    assert response.status_code == 200, (bind, response.status_code, response.text)


@pytest.mark.parametrize(("bind", "own"), BIND_HOSTS, ids=BIND_HOST_IDS)
def test_with_auth_a_foreign_origin_gets_403(bind, own, tmp_path):
    config = app_config(tmp_path)
    token = app_token()
    with TestClient(m.http_app(config, host=bind)) as client:
        response = _initialize(
            client, host=own + ":8000", origin=FOREIGN_ORIGIN, token=token
        )
    assert response.status_code == 403, (bind, response.status_code, response.text)
    assert "Invalid Origin header" in response.text, (
        bind,
        response.status_code,
        response.text,
    )


@pytest.mark.parametrize(("bind", "own"), BIND_HOSTS, ids=BIND_HOST_IDS)
def test_with_auth_a_foreign_host_and_no_token_gets_401(bind, own, tmp_path):
    config = app_config(tmp_path)
    with TestClient(m.http_app(config, host=bind)) as client:
        response = _initialize(client, host=FOREIGN_HOST)
    assert response.status_code == 401, (bind, response.status_code, response.text)


# --------------------------------------------------------------------------
# The settings themselves
# --------------------------------------------------------------------------

_EXPECTED_SETTINGS = [
    ("127.0.0.1", SDK_ALLOWED_HOSTS, SDK_ALLOWED_ORIGINS),
    (
        "127.0.0.2",
        ["127.0.0.1:*", "localhost:*", "[::1]:*", "127.0.0.2:*"],
        [
            "http://127.0.0.1:*",
            "http://localhost:*",
            "http://[::1]:*",
            "http://127.0.0.2:*",
        ],
    ),
    (
        "127.255.255.254",
        ["127.0.0.1:*", "localhost:*", "[::1]:*", "127.255.255.254:*"],
        [
            "http://127.0.0.1:*",
            "http://localhost:*",
            "http://[::1]:*",
            "http://127.255.255.254:*",
        ],
    ),
    ("localhost", SDK_ALLOWED_HOSTS, SDK_ALLOWED_ORIGINS),
    ("::1", SDK_ALLOWED_HOSTS, SDK_ALLOWED_ORIGINS),
    (
        "0::1",
        ["127.0.0.1:*", "localhost:*", "[::1]:*", "[0::1]:*"],
        [
            "http://127.0.0.1:*",
            "http://localhost:*",
            "http://[::1]:*",
            "http://[0::1]:*",
        ],
    ),
    (
        "0:0:0:0:0:0:0:1",
        ["127.0.0.1:*", "localhost:*", "[::1]:*", "[0:0:0:0:0:0:0:1]:*"],
        [
            "http://127.0.0.1:*",
            "http://localhost:*",
            "http://[::1]:*",
            "http://[0:0:0:0:0:0:0:1]:*",
        ],
    ),
    ("[::1]", SDK_ALLOWED_HOSTS, SDK_ALLOWED_ORIGINS),
]


@pytest.mark.parametrize(
    ("host", "expected_hosts", "expected_origins"),
    _EXPECTED_SETTINGS,
    ids=[host for host, _, _ in _EXPECTED_SETTINGS],
)
def test_the_settings_allow_the_sdk_spellings_and_the_own_spelling(
    host, expected_hosts, expected_origins
):
    settings = m._transport_security_for(host)
    assert settings is not None, host
    assert settings.enable_dns_rebinding_protection is True, host
    assert settings.allowed_hosts == expected_hosts, host
    assert settings.allowed_origins == expected_origins, host


# --------------------------------------------------------------------------
# Not loopback
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host", ["0.0.0.0", "::", "[0::1]", "beacon.example"]
)
def test_a_non_loopback_host_gets_no_settings(host):
    assert m._transport_security_for(host) is None, host


def test_a_non_loopback_bind_has_no_host_check():
    """In mcp 2.3.0 a non-loopback bind has no Host check.

    The request here sends no Origin, so it records the Host check only; this
    test says the fix above does not spread to a non-loopback bind.
    """
    with TestClient(m.http_app(None, host="0.0.0.0")) as client:
        response = _initialize(client, host=FOREIGN_HOST)
    assert response.status_code != 421, response.text
