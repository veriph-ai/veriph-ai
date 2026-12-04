"""What the HTTP access log keeps out of its lines, in uvicorn 0.54.0.

The tests here run a request through uvicorn 0.54.0's h11 protocol with
`_stderr_log_config()`. A token in the query string never reaches the
access log in uvicorn 0.54.0: the logged target keeps its path with the
query string replaced by `?<query removed>`, and the status stays in the
line. A request with no query string logs only its path in uvicorn 0.54.0.
A plain query string (`a=1`) and a token in the query string each give the
logged target `/mcp?<query removed>` in uvicorn 0.54.0. In uvicorn 0.54.0,
the filter rewrites a five-item access record whose third item is a string,
and leaves a six-item record unchanged. After `_stderr_log_config()`,
uvicorn's shared logging configuration in uvicorn 0.54.0 still sends the
access handler to stdout and has no `filters` key at its top level or in
its `default` or `access` handler. The tests exercise only the h11 protocol
class in uvicorn 0.54.0; the httptools class is not installed here.
"""

import asyncio
import io
import logging
import sys
import time

import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol
from uvicorn.server import ServerState

import beacon.mcp_server as m

_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


class _FakeTransport:
    """Enough of an asyncio transport for uvicorn's h11 protocol. No socket."""

    def __init__(self) -> None:
        self.written = bytearray()
        self.closed = False

    def get_extra_info(self, name, default=None):
        return {"peername": ("127.0.0.1", 50000), "sockname": ("127.0.0.1", 8000)}.get(name, default)

    def write(self, data) -> None:
        self.written.extend(data)

    def close(self) -> None:
        self.closed = True

    def is_closing(self) -> bool:
        return self.closed

    def pause_reading(self) -> None:
        pass

    def resume_reading(self) -> None:
        pass

    def set_protocol(self, protocol) -> None:
        pass


async def _answer_401(scope, receive, send):
    await send({"type": "http.response.start", "status": 401, "headers": [(b"content-length", b"0")]})
    await send({"type": "http.response.body", "body": b""})


def access_log_for(target: str) -> str:
    """Run one `GET <target>` through uvicorn's h11 protocol with `_stderr_log_config()`, and return stderr.

    `target` is the request target: a path, with or without a query string.
    """
    saved = {
        name: (lg.level, list(lg.handlers), list(lg.filters), lg.propagate, lg.disabled)
        for name in _UVICORN_LOGGERS
        for lg in [logging.getLogger(name)]
    }
    captured = io.StringIO()
    real_stderr = sys.stderr
    sys.stderr = captured  # before Config: uvicorn binds ext://sys.stderr when it applies the configuration
    try:
        config = uvicorn.Config(_answer_401, log_config=m._stderr_log_config())
        config.load()

        async def run() -> None:
            transport = _FakeTransport()
            protocol = H11Protocol(config=config, server_state=ServerState(), app_state={})
            protocol.connection_made(transport)
            protocol.data_received(
                f"GET {target} HTTP/1.1\r\nHost: 127.0.0.1:8000\r\n\r\n".encode("ascii")
            )
            deadline = time.monotonic() + 2.0
            while '" 401' not in captured.getvalue() and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            protocol.connection_lost(None)

        asyncio.run(run())
    finally:
        sys.stderr = real_stderr
        for name, (level, handlers, filters, propagate, disabled) in saved.items():
            lg = logging.getLogger(name)
            lg.setLevel(level)
            lg.handlers[:] = handlers
            lg.filters[:] = filters
            lg.propagate = propagate
            lg.disabled = disabled
    return captured.getvalue()


def _access_lines(output: str) -> list[str]:
    """Access lines as uvicorn 0.54.0 writes them: a line holding a double quote, then `GET `."""
    return [line for line in output.splitlines() if '"GET ' in line]


def test_a_token_in_the_query_string_never_reaches_the_access_log() -> None:
    token = "TOKEN-abcdefghijklmnop"
    output = access_log_for(f"/mcp?access_token={token}")
    lines = _access_lines(output)
    assert len(lines) == 1, output
    assert 'GET /mcp?<query removed> HTTP/1.1" 401' in lines[0], output
    assert token not in output, output


def test_a_request_without_a_query_string_logs_only_the_path() -> None:
    output = access_log_for("/mcp")
    lines = _access_lines(output)
    assert len(lines) == 1, output
    assert 'GET /mcp HTTP/1.1" 401' in lines[0], output
    assert "?" not in lines[0], output


def test_a_query_string_is_marked_as_removed() -> None:
    output = access_log_for("/mcp?a=1")
    lines = _access_lines(output)
    assert len(lines) == 1, output
    assert 'GET /mcp?<query removed> HTTP/1.1" 401' in lines[0], output


def test_the_shared_uvicorn_logging_config_is_unchanged() -> None:
    m._stderr_log_config()
    logging_config = uvicorn.config.LOGGING_CONFIG
    assert logging_config["handlers"]["access"]["stream"] == "ext://sys.stdout"
    assert "filters" not in logging_config
    assert "filters" not in logging_config["handlers"]["default"]
    assert "filters" not in logging_config["handlers"]["access"]


def test_the_filter_rewrites_only_a_five_item_access_record() -> None:
    access = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=(
            "127.0.0.1:50000",
            "GET",
            "/mcp?access_token=TOKEN-abcdefghijklmnop",
            "1.1",
            401,
        ),
        exc_info=None,
    )
    assert m._RedactAccessQuery().filter(access) is True
    assert access.args[2] == "/mcp?<query removed>"

    other = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="not the access template",
        args=(
            "127.0.0.1:50000",
            "GET",
            "/x?secret=SECRET-abcdefghijklmnop",
            "1.1",
            401,
            "extra",
        ),
        exc_info=None,
    )
    before = other.args
    assert m._RedactAccessQuery().filter(other) is True
    assert other.args is before
    assert other.args[2] == "/x?secret=SECRET-abcdefghijklmnop"
