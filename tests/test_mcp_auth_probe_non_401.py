"""The auth probe refuses an answer that is not 401, not only a probe that raises.

`tests/test_mcp_auth_fail_closed.py` reaches the refusal through the probe's
`except` branch. This test makes the probe run and answer: a stand-in client
whose `get("/mcp")` returns 200 without raising. Deleting the probe's
`if status != 401:` check leaves the build succeeding and this test fails.

No socket is opened: the stand-in replaces `TestClient` for the probe only.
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


class _Answer:
    """What `.get("/mcp")` returns: a response carrying only a status code."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class _ClientAnswering:
    """An in-process stand-in for `starlette.testclient.TestClient`.

    It accepts the app as the real one does and answers a non-401 without
    raising, so the probe reaches its status check. It records each `get` it
    answers, so the test can show the refusal came from the status branch and
    not from the stand-in raising by accident.
    """

    calls: list[str] = []
    answered: int = 0

    def __init__(self, *args, **kwargs) -> None:
        pass

    def get(self, path: str) -> _Answer:
        type(self).calls.append(path)
        type(self).answered += 1
        return _Answer(200)


def test_http_app_refuses_to_serve_when_the_probe_sees_a_non_401(
    tmp_path, monkeypatch
):
    """The build must refuse a 200, not accept it silently.

    The refusal has to come from `if status != 401:`: the raised error must
    have no `__cause__` (the `except` branch chains one), and the stand-in's
    `get` must have been called and returned 200. Without both, an accidental
    raise inside the stand-in would pass the test through the wrong branch.
    """
    _ClientAnswering.calls.clear()
    _ClientAnswering.answered = 0
    monkeypatch.setattr("starlette.testclient.TestClient", _ClientAnswering)
    with pytest.raises(RuntimeError) as exc:
        m.http_app(app_config(tmp_path))
    assert str(exc.value) == REFUSAL
    assert exc.value.__cause__ is None, "the refusal came from the `except` branch"
    assert _ClientAnswering.calls == ["/mcp"], "the probe never asked the client"
    assert _ClientAnswering.answered == 1, "the stand-in raised instead of returning"
