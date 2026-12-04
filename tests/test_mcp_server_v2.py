"""The mcp 2.x server: what it advertises, and that a real client can reach it.

The port to mcp 2.3.0 replaced FastMCP with MCPServer. These tests pin the
properties a port is most likely to quietly change — the server's advertised
name, the eight tool names, their required inputs and annotations, and the
descriptions' honesty about the holding check — and then exercise the installed
command through a real MCP client over stdio.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

import beacon.mcp_server as m

TOOL_NAMES = {
    "verify_filing",
    "verify_citations",
    "verify_adverse_authority",
    "get_verification_audit",
    "verify",
    "get_record",
    "list_grounding_sources",
    "lookup_citations",
}

#: The arguments each tool requires, from the pre-port server. A port that
#: dropped a default would make an optional parameter required (or vice versa);
#: this is the caller-facing contract, so it is asserted rather than inferred.
REQUIRED = {
    "verify_filing": {"text"},
    "verify_citations": {"text"},
    "verify_adverse_authority": {"jurisdiction", "text"},
    "get_verification_audit": {"audit_event_id"},
    "verify": {"work_product"},
    "get_record": {"record_id"},
    "list_grounding_sources": set(),
    "lookup_citations": {"keys"},
}


def _tools() -> dict[str, object]:
    return {t.name: t for t in asyncio.run(m._mcp.list_tools())}


#: The annotations of every tool, frozen as fix 1 froze the titles and schemas.
#: Values read off the start commit: the seven read-only tools declare
#: readOnlyHint and openWorldHint and leave the other two hints at the schema's
#: unset default; lookup_citations is the one closed-world tool.
FROZEN_ANNOTATIONS = {
    name: {"read_only_hint": True, "destructive_hint": None,
           "idempotent_hint": None, "open_world_hint": True}
    for name in TOOL_NAMES - {"lookup_citations"}
}
FROZEN_ANNOTATIONS["lookup_citations"] = {
    "read_only_hint": True, "destructive_hint": None,
    "idempotent_hint": None, "open_world_hint": False,
}


def test_the_server_advertises_the_name_veriph_ai():
    assert m._mcp.name == "veriph.ai"


def test_every_tool_annotation_is_frozen():
    """All four hints, on every tool, against the start commit's values.

    A hint that appears, changes or disappears silently changes how a calling
    agent may treat the tool (cacheability, side effects, world access); the
    same argument that froze fix 1's titles and schemas covers these.
    """
    for name, tool in _tools().items():
        a = tool.annotations
        frozen = FROZEN_ANNOTATIONS[name]
        got = (a.read_only_hint, a.destructive_hint,
               a.idempotent_hint, a.open_world_hint)
        want = (frozen["read_only_hint"], frozen["destructive_hint"],
                frozen["idempotent_hint"], frozen["open_world_hint"])
        assert got == want, (name, got, want)


def test_all_eight_tools_keep_their_names_titles_and_required_inputs():
    tools = _tools()
    assert set(tools) == TOOL_NAMES
    for name, tool in tools.items():
        assert tool.title, f"{name} lost its title"
        assert set(tool.input_schema.get("required", [])) == REQUIRED[name], name


def test_every_tool_is_read_only_and_only_lookup_is_closed_world():
    for name, tool in _tools().items():
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True, name
        if name == "lookup_citations":
            assert tool.annotations.open_world_hint is False
        else:
            assert tool.annotations.open_world_hint is True, name


def test_verify_filing_no_longer_claims_to_check_a_holding():
    description = _tools()["verify_filing"].description
    assert "misstate" not in description
    assert "does NOT check" in description and "holding" in description


def test_every_description_mentioning_a_holding_says_it_is_not_checked():
    """The instructions already say this; a description that omits it over-reads a verdict."""
    for name, tool in _tools().items():
        text = (tool.description or "").lower()
        # "a party holding the file" is not a case's holding; match the legal sense.
        if "case's holding" in text or "case’s holding" in text:
            assert "does not check" in text or "not check" in text, name


def test_the_instructions_are_the_shipped_text():
    assert "does NOT check how a brief states a cited case's holding" in " ".join(m._mcp.instructions.split())


def test_cli_defaults_to_stdio_and_sets_the_http_port(monkeypatch, capsys):
    # P2a fix 1: the fake's `host` and `allow_remote` are keyword-only with no
    # defaults, so a `cli` that stopped passing either one fails here, and a
    # `--host` that never reached `main` fails the call list.
    calls = []

    def fake_main(transport, port=None, *, host, allow_remote):
        calls.append((transport, port, host, allow_remote))

    monkeypatch.setattr(m, "main", fake_main)
    assert m.cli([]) == 0
    assert m.cli(["--http", "--port", "9123"]) == 0
    assert m.cli(["--http", "--host", "127.0.0.1"]) == 0
    assert calls == [
        ("stdio", None, None, False),
        ("streamable-http", 9123, None, False),
        ("streamable-http", None, "127.0.0.1", False),
    ]
    assert capsys.readouterr().out == "", "the command writes nothing to stdout"


def test_port_without_http_is_an_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        m.cli(["--port", "9000"])
    assert excinfo.value.code == 2
    assert capsys.readouterr().out == ""


def test_host_without_http_is_an_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        m.cli(["--host", "127.0.0.1"])
    assert excinfo.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "--host" in captured.err


def _raise(error):
    def fake_main(transport, port=None, *, host, allow_remote):
        raise error

    return fake_main


def test_a_value_error_prints_exactly_one_line_and_returns_2(monkeypatch, capsys):
    monkeypatch.setattr(m, "main", _raise(ValueError("first line\nsecond line")))
    assert m.cli(["--http"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert len(captured.err.splitlines()) == 1
    assert "first line second line" in captured.err


def test_a_pydantic_validation_error_is_one_line_too(monkeypatch, capsys):
    from pydantic import TypeAdapter, ValidationError

    try:
        TypeAdapter(int).validate_python("not a number")
    except ValidationError as error:
        validation_error = error
    else:  # pragma: no cover - pydantic contract
        raise AssertionError("expected a ValidationError")
    assert "\n" in str(validation_error), "the message is multi-line to begin with"
    monkeypatch.setattr(m, "main", _raise(validation_error))
    assert m.cli(["--http"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert len(captured.err.splitlines()) == 1
    assert captured.err.startswith("error: ")
    assert captured.err.endswith("\n")


def _server_env(tmp_path: Path) -> dict[str, str]:
    """An isolated child: this tree's src on the path, and no per-user store."""
    return {
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        "BEACON_AUDIT_LOG": str(tmp_path / "audit.jsonl"),
        "XDG_DATA_HOME": str(tmp_path / "xdg"),
    }


#: The draft the stdio round trip verifies. One citation, so one authority has
#: to cross the gate for the verdict to be worth anything.
STDIO_DRAFT = "The rule is settled. See Jones v. Buchanan, 325 F.3d 520 (4th Cir. 2003)."
STDIO_CITED = "325 F.3d 520"

#: The prelude every served child runs, as `-c` code. It
#:
#:   1. installs the same connect and name-lookup guard as tests/conftest.py,
#:      imported from that file so the two cannot drift. The guard raises on
#:      any non-local attempt and the attempt is ALSO appended to the netlog,
#:      because the code under test catches connection errors -- a raised
#:      error alone would be swallowed and the child would look clean;
#:   2. replaces `beacon.mcp_server.shipped_source` with a stub answering from
#:      an in-memory ground truth that resolves the draft's one citation and
#:      opens no socket, so no citation is resolved against the CourtListener
#:      API (the child is a subprocess, which the conftest guard does not
#:      cover -- the seam is the one place to intercept the store build).
#:
#: The stdio round trip and the loopback streamable-http server both run it:
#: a subprocess is invisible to the conftest guard, so each child guards
#: itself and records its attempts where its test can check them.
CHILD_PREAMBLE = """\
import importlib.util
import os

_spec = importlib.util.spec_from_file_location(
    "beacon_test_conftest", os.environ["BEACON_CONFTEST_PATH"])
_guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_guard)

import json

_netlog = os.environ["BEACON_NETLOG"]
_guarded_blocked = _guard._blocked


def _blocked_and_recorded(what):
    error = _guarded_blocked(what)
    with open(_netlog, "a") as fh:
        fh.write(json.dumps(what) + "\\n")
    return error


_guard._blocked = _blocked_and_recorded

import beacon.mcp_server as m
from beacon.groundtruth.courtlistener import GroundTruthSource, Resolution
from beacon.schema import Authority


class _InMemorySource(GroundTruthSource):
    name = "in-memory-source"

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        if citation != %(cited)r:
            return Resolution(found=False, unavailable_reason=f"not held: {citation}")
        return Resolution(
            found=True,
            authority=Authority(
                citation=%(cited)r, case_name="Jones v. Buchanan",
                court="4th Cir.", year=2003, retrieved_from=self.name,
            ),
            full_text=(
                "The question presented is whether the entry was reasonable. "
                "We hold that it was. " * 40
            ),
            name_confirmed=True,
        )


m.shipped_source = lambda **kwargs: (
    _InMemorySource(),
    {"store": None, "mode": "in-memory",
      "statement": "store: in-memory test stub"},
)
""" % {"cited": STDIO_CITED}

#: What both children are for: run the CLI. (`-c` argv[1:] carries the
#: `--http --port N` arguments for the loopback child.)
CHILD_MAIN = """\
from beacon.mcp_server import cli
raise SystemExit(cli())
"""

CHILD_PROGRAM = CHILD_PREAMBLE + CHILD_MAIN


def test_the_cli_serves_stdio_to_a_real_client(tmp_path):
    """Initialize, list the tools, then run a real verification over stdio.

    Calling `verify_citations` with empty text proved the transport but not the
    product twice over: no citation ever crossed the wire, and the gate was
    built against whatever `shipped_source` found -- on this machine the
    CourtListener API, a network call the conftest guard never sees because it
    runs in a subprocess. The child now builds its gate from the in-memory
    stub through the `shipped_source` seam, guards its own sockets, and
    records every attempt where the test can check it.
    """
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    netlog = tmp_path / "child-network-attempts.jsonl"
    netlog.touch()
    env = {**os.environ, **_server_env(tmp_path),
           "BEACON_CONFTEST_PATH": str(Path(__file__).parent / "conftest.py"),
           "BEACON_NETLOG": str(netlog)}
    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", CHILD_PROGRAM],
        env=env,
    )

    async def round_trip():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                tools = await session.list_tools()
                refused = await session.call_tool("lookup_citations", {"keys": ["347 us 483"]})
                verified = await session.call_tool("verify_citations", {"text": STDIO_DRAFT})
                return init, tools, refused, verified

    init, tools, refused, verified = asyncio.run(round_trip())
    assert init.server_info.name == "veriph.ai"
    assert {t.name for t in tools.tools} == TOOL_NAMES
    # lookup_citations is refused over stdio, by design, and the refusal is the call's answer.
    assert refused.is_error is False
    assert refused.structured_content == {
        "refused": "lookup_citations is served over streamable-http only"
    }
    # And a verification call returns the verdict, not merely an empty envelope.
    verdict = verified.structured_content
    assert verified.is_error is False
    assert verdict["status"] == "warning"
    assert "holding_misrepresentation" in verdict["checks_not_run"]
    assert "findings" in verdict and "status_reason" in verdict
    # The draft's citation crossed the gate and came back decided -- grounded,
    # in the response, on the resolved authority itself.
    verified_citations = [
        f for f in verdict["findings"]
        if f["check"] == "citation_existence" and f["determination"] == "verified"
    ]
    assert any(
        any(a["citation"] == STDIO_CITED for a in f.get("checked_against", []))
        for f in verified_citations
    ), verdict["findings"]
    # And the child, which the conftest guard cannot see, stayed off the wire.
    assert netlog.read_text(encoding="utf-8").strip() == "", "the child reached the network"


def _loopback_unavailable_reason() -> str | None:
    """None when a loopback TCP connect works; otherwise WHY, as the original
    OSError's type and text.

    A sandbox refusal (`PermissionError: [Errno 1] Operation not permitted`)
    and a port clash must not read the same in the failure message, so the
    exception travels verbatim instead of being flattened to a boolean.
    """
    import socket

    srv = socket.socket()
    try:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        cli = socket.socket()
        try:
            cli.settimeout(1)
            cli.connect(srv.getsockname())
            return None
        except OSError as exc:
            return f"{type(exc).__name__}: {exc}"
        finally:
            cli.close()
    except OSError as exc:
        return f"{type(exc).__name__}: {exc}"
    finally:
        srv.close()


def test_the_cli_serves_streamable_http_on_loopback_at_mcp(tmp_path):
    """`--http --port N` answers a real MCP client at /mcp on 127.0.0.1.

    🛑 THIS TEST FAILS, IT DOES NOT SKIP, when loopback is unavailable. It is
    the only test of the `--http` transport; a skip let the suite report
    success while the transport was never exercised at all. The failure carries
    the OSError's type and text, so a sandbox PermissionError reads
    differently from a port clash or a refused connect.
    """
    unreachable = _loopback_unavailable_reason()
    if unreachable is not None:
        pytest.fail(
            "This test and the --http transport cannot run: this environment "
            "cannot open a loopback TCP connection (127.0.0.1) — the loopback "
            f"probe raised {unreachable}. The failure names the cause; it is "
            "not a reason to report the transport as covered."
        )
    import socket
    import subprocess
    import time

    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    netlog = tmp_path / "child-network-attempts.jsonl"
    netlog.touch()
    env = {**os.environ, **_server_env(tmp_path),
           "BEACON_CONFTEST_PATH": str(Path(__file__).parent / "conftest.py"),
           "BEACON_NETLOG": str(netlog),
           "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
    # the served child guards itself, exactly as the stdio one does: it is a
    # subprocess, so the conftest guard never sees its sockets
    proc = subprocess.Popen(
        [sys.executable, "-B", "-c", CHILD_PREAMBLE + CHILD_MAIN,
         "--http", "--port", str(port)],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    try:
        connected = False
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                connected = True
                break
            except OSError:
                if proc.poll() is not None:
                    pytest.fail(proc.stderr.read().decode()[-2000:])
                time.sleep(0.1)
        if not connected:
            # Stop the child before reading its pipe: reading the stderr of a
            # live child can block.
            proc.terminate()
            proc.wait(timeout=10)
            pytest.fail(
                f"the child accepted no connection on 127.0.0.1:{port} during "
                "the wait; its stderr ended with:\n"
                + proc.stderr.read().decode()[-2000:]
            )

        async def round_trip():
            async with streamable_http_client(f"http://127.0.0.1:{port}/mcp") as (read, write):
                async with ClientSession(read, write) as session:
                    init = await session.initialize()
                    tools = await session.list_tools()
                    out = await session.call_tool("verify_citations", {"text": ""})
                    return init, tools, out

        init, tools, out = asyncio.run(round_trip())
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        proc.stderr.close()
    assert init.server_info.name == "veriph.ai"
    assert {t.name for t in tools.tools} == TOOL_NAMES
    assert out.is_error is False and out.structured_content["status"] == "warning"
    assert netlog.read_text(encoding="utf-8").strip() == "", "the child reached the network"


# --------------------------------------------------------------------------
# The module seams
# --------------------------------------------------------------------------


def test_the_lookup_seam_is_used_when_set(monkeypatch):
    """`_lookup`, when set, answers `lookup_citations` — no store is built."""
    class _Service:
        def handle(self, keys, *, key_id):
            return {"served": list(keys), "key_id": key_id}

    monkeypatch.setattr(m, "_lookup", _Service())
    monkeypatch.setattr(m, "_TRANSPORT", "streamable-http")
    out = asyncio.run(m.lookup_citations(["347 us 483"]))
    assert out == {"served": ["347 us 483"], "key_id": m._UNAUTHENTICATED_KEY_ID}


def test_lookup_citations_refuses_before_main_has_run(monkeypatch):
    """`_TRANSPORT` is None until `main()` runs — the pre-serve value.

    The refusal keys on the transport check, not on the stdio value: a client
    that reaches the tool before the server has been started is refused too.
    """
    monkeypatch.setattr(m, "_TRANSPORT", None)
    out = asyncio.run(m.lookup_citations(["347 us 483"]))
    assert out == {"refused": "lookup_citations is served over streamable-http only"}


def test_the_audit_seam_is_used_when_set(monkeypatch, tmp_path):
    """`_audit`, when set, is the log `get_record` reads — no gate is built."""
    from beacon.provenance import AuditLog, EventType

    audit = AuditLog(tmp_path / "audit.jsonl")
    record = audit.append(
        EventType.CHECK_EXECUTED, correlation_id="c1", payload={"check": "citation_existence"}
    )
    monkeypatch.setattr(m, "_audit", audit)
    monkeypatch.setattr(m, "_gate", None)
    assert m._get_audit() is audit
    out = asyncio.run(m.get_record(record.event_id))
    assert out["found"] is True and out["correlation_id"] == "c1"


# --------------------------------------------------------------------------
# The installed command
# --------------------------------------------------------------------------


def test_veriph_ai_mcp_is_the_registered_installed_command():
    """`veriph-ai-mcp` must be registered and point at `beacon.mcp_server:cli`."""
    import importlib
    import tomllib

    pyproject = tomllib.loads(
        (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    )
    target = pyproject["project"]["scripts"]["veriph-ai-mcp"]
    assert target == "beacon.mcp_server:cli"
    module_name, attr = target.split(":")
    assert getattr(importlib.import_module(module_name), attr) is m.cli
