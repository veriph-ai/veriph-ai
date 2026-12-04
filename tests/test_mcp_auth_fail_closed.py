"""The auth app fails closed if the SDK stops reading the settings it is given.

`http_app` sets `mcp` SDK private attributes (`settings.auth`,
`_token_verifier`). The pin `mcp>=2.3,<3` admits a release that could ignore
them and serve `/mcp` unauthenticated without raising. Item 8 of the MCP tip
fix round sends one in-process request without a token and refuses to serve if
the answer is not 401.

These tests patch the build so the settings have no effect, and patch the
probe's client out, and assert the same refusal in both cases.
"""

from __future__ import annotations

import pytest

import beacon.mcp_server as m
from test_mcp_auth_app import app_config

REFUSAL = (
    "could not confirm that the mcp SDK requires a token on /mcp; "
    "refusing to serve with authentication configured"
)


@pytest.fixture(autouse=True)
def _restore_module_state(monkeypatch):
    """A built app writes these module globals; restore them for other tests."""
    for name in ("_AUTH", "_TRANSPORT", "_lookup"):
        monkeypatch.setattr(m, name, getattr(m, name))


def test_the_probe_passes_and_the_built_app_requires_a_token(tmp_path):
    """POSITIVE CONTROL: with the real SDK, the build succeeds and an
    unauthenticated GET on /mcp is 401 — the probe is not refusing blindly."""
    from starlette.testclient import TestClient

    app = m.http_app(app_config(tmp_path))
    assert TestClient(app).get("/mcp").status_code == 401


def test_http_app_refuses_to_serve_when_the_sdk_ignores_the_verifier(
    tmp_path, monkeypatch
):
    """The setting has no effect on the build: the app comes back without auth,
    and the probe's request without a token is not refused."""
    config = app_config(tmp_path)
    real_build = m._mcp.streamable_http_app

    def build_without_auth(*args, **kwargs):
        saved = (m._mcp.settings.auth, m._mcp._token_verifier)
        m._mcp.settings.auth = None
        m._mcp._token_verifier = None
        try:
            return real_build(*args, **kwargs)
        finally:
            m._mcp.settings.auth, m._mcp._token_verifier = saved

    monkeypatch.setattr(m._mcp, "streamable_http_app", build_without_auth)
    with pytest.raises(RuntimeError) as exc:
        m.http_app(config)
    assert str(exc.value) == REFUSAL


def test_http_app_refuses_to_serve_when_the_probe_cannot_run(
    tmp_path, monkeypatch
):
    config = app_config(tmp_path)

    def cannot_run(*args, **kwargs):
        raise RuntimeError("the test client could not start")

    monkeypatch.setattr("starlette.testclient.TestClient", cannot_run)
    with pytest.raises(RuntimeError) as exc:
        m.http_app(config)
    assert str(exc.value) == REFUSAL
