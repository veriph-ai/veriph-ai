"""The walk over src/beacon, and the class list it is pinned to.

It does not see a library or call not on its lists, a new use inside a module
already classed, a call through an alias or a passed reference, a same-named
call that opens nothing, a dependency's own network use, a child process that
contacts a host, a library reached by attribute, or an import made at run time.
Calls are matched by their last name only, so a same-named call that opens
nothing (platform.system()) is classed too, and a call through an alias (from
asyncio import open_connection as oc), a passed reference (run_in_executor(None,
os.system, c)) or getattr is not seen.

The walk reads every ``.py`` file under ``src/beacon`` with ``ast.walk``. A
module that starts importing a library on the list, or making a call on it,
fails `test_the_walk_matches_the_class_list` until it is given a class here.
"""

from __future__ import annotations

import asyncio
import ast
from pathlib import Path

import httpx
import pytest

import beacon
import conftest

REPO_ROOT = Path(__file__).resolve().parents[1]
#: The package `import beacon` loads: src/beacon in the source tree, site-packages in an
#: installed wheel. The walk reads what runs.
SRC_BEACON = Path(beacon.__file__).resolve().parent

#: The two parts release 1 leaves out (the owner's ruling, 2026-11-27). Their pairs are classed in
#: tests/test_left_out_declarations.py, which runs on the development tree only; the
#: comparison here covers every other module, so it passes on a release tree.
LEFT_OUT = ("beacon.filings", "beacon.production")


def _left_out(module: str) -> bool:
    return any(module == name or module.startswith(name + ".") for name in LEFT_OUT)


def _kept(pairs: set[tuple[str, str]]) -> set[tuple[str, str]]:
    return {pair for pair in pairs if not _left_out(pair[0])}

#: Libraries that can reach another host, or start another kind of I/O.
NETWORK_CAPABLE_NAMES = (
    "httpx",
    "httpcore",
    "requests",
    "aiohttp",
    "anthropic",
    "openai",
    "websockets",
    "grpc",
    "huggingface_hub",
    "urllib3",
    "socket",
    "ssl",
    "http.client",
    "http.server",
    "urllib.request",
    "urllib.robotparser",
    "smtplib",
    "ftplib",
    "imaplib",
    "poplib",
    "nntplib",
    "telnetlib",
    "xmlrpc.client",
    "xmlrpc.server",
    "socketserver",
    "webbrowser",
    "subprocess",
    "multiprocessing",
    "ctypes",
    "pty",
    "mcp.client",
    "mcp.ClientSession",
    "jwt.PyJWKClient",
    "jwt.jwks_client",
    "uvicorn",
)

#: Calls that open a socket, start a process, or load a module by name.
CALL_NAMES = (
    "create_connection",
    "create_datagram_endpoint",
    "sock_connect",
    "open_connection",
    "open_unix_connection",
    "start_server",
    "start_unix_server",
    "create_server",
    "create_unix_connection",
    "create_unix_server",
    "subprocess_exec",
    "subprocess_shell",
    "create_subprocess_exec",
    "create_subprocess_shell",
    "forkpty",
    "startfile",
    "urlopen",
    "getaddrinfo",
    "system",
    "popen",
    "fork",
    "posix_spawn",
    "posix_spawnp",
    "import_module",
    "__import__",
)

#: Families of exec/spawn calls, matched by prefix.
CALL_PREFIXES = ("execl", "execv", "spawnl", "spawnv")

#: The class of every (module, library) pair the walk finds in src/beacon.
#: The table is pinned by `FROZEN_CLASSES`; edit both together or the pin fails.
CLASSES = {
    ("beacon.cli", "httpx"): (
        "gated",
        "the doctor probe",
        "tests/test_network_off_clients.py",
    ),
    ("beacon.groundtruth.courtlistener", "httpx"): (
        "gated",
        "the CourtListener client",
        "tests/test_network_off_clients.py",
    ),
    ("beacon.groundtruth.documents", "httpx"): (
        "gated",
        "the document fetcher",
        "tests/test_network_off_clients.py",
    ),
    ("beacon.groundtruth.courtlistener_quota", "urllib"): (
        "gated",
        "the quota tool",
        "tests/test_network_off_clients.py",
    ),
    ("beacon.groundtruth.courtlistener_quota", "urlopen"): (
        "gated",
        "the quota tool's one send",
        "tests/test_network_off_clients.py",
    ),
    ("beacon.verifier.base", "anthropic"): (
        "gated",
        "the cloud model verifier",
        "tests/test_network_off_clients.py",
    ),
    ("beacon.verifier.typesafe", "httpx"): (
        "gated",
        "the TypeSafe verifier",
        "tests/test_typesafe_network.py",
    ),
    ("beacon.groundtruth.remote_lookup", "httpx"): (
        "sends nothing itself",
        "its own client is a mock transport that refuses (`remote_lookup.py:153-154`, "
        "`:186`); it sends only through a transport its caller passes, and no module "
        "in src passes one (pin 1). A real transport, when built, is gated in the job "
        "that builds it",
        "none",
    ),
    ("beacon.mcp_auth", "jwt"): (
        "sends nothing itself",
        "checks tokens on our own listener with keys read from a file "
        "(`mcp_auth.py:266-290`); it builds no key client (pin 2)",
        "none",
    ),
    ("beacon.mcp_server", "uvicorn"): (
        "listens",
        "the MCP server's HTTP mode; it listens and does not contact a host",
        "none",
    ),
    ("beacon.pdf_sandbox", "subprocess"): (
        "local process",
        "runs the pinned PDF tools named by its settings, in a sandbox; not checked "
        "here that no argument can be a URL",
        "none",
    ),
    ("beacon.user_settings", "ctypes"): (
        "sends nothing itself",
        "on Windows only, reads the current user's SID from the process token and sets and "
        "reads back the saved files' DACL (advapi32) (W-TOKEN K2)",
        "tests/test_token_command.py",
    ),
    ("beacon.user_settings", "subprocess"): (
        "local process",
        "runs icacls on Windows only, with a path in the user's own settings folder, to list "
        "the ACL of a file it refuses to keep, for the error's cause (W-TOKEN K2)",
        "tests/test_token_command.py",
    ),
    ("beacon.verifier.local", "httpx"): (
        "gated",
        "the local model verifier",
        "tests/test_local_clients_network.py",
    ),
    ("beacon.verifier.openai_cloud", "httpx"): (
        "gated",
        "the OpenAI cloud verifier",
        "tests/test_openai_verifier.py",
    ),
    ("beacon.bias_reviewer", "httpx"): (
        "gated",
        "the bias reviewer",
        "tests/test_local_clients_network.py",
    ),
}

#: The 16 (module, library, kind) triples above, as a second literal. The test
#: asserts the dict's triples equal this, so a class cannot be changed silently.
FROZEN_CLASSES = [
    ("beacon.cli", "httpx", "gated"),
    ("beacon.groundtruth.courtlistener", "httpx", "gated"),
    ("beacon.groundtruth.documents", "httpx", "gated"),
    ("beacon.groundtruth.courtlistener_quota", "urllib", "gated"),
    ("beacon.groundtruth.courtlistener_quota", "urlopen", "gated"),
    ("beacon.verifier.base", "anthropic", "gated"),
    ("beacon.verifier.typesafe", "httpx", "gated"),
    ("beacon.groundtruth.remote_lookup", "httpx", "sends nothing itself"),
    ("beacon.mcp_auth", "jwt", "sends nothing itself"),
    ("beacon.mcp_server", "uvicorn", "listens"),
    ("beacon.pdf_sandbox", "subprocess", "local process"),
    ("beacon.user_settings", "ctypes", "sends nothing itself"),
    ("beacon.user_settings", "subprocess", "local process"),
    ("beacon.verifier.local", "httpx", "gated"),
    ("beacon.bias_reviewer", "httpx", "gated"),
    ("beacon.verifier.openai_cloud", "httpx", "gated"),
]


# ---------------------------------------------------------------- the matcher


def _import_hits(name: str) -> set[str]:
    """Libraries hit by `import <name>`: equal, under it, or containing it."""
    return {
        x.split(".")[0]
        for x in NETWORK_CAPABLE_NAMES
        if name == x or name.startswith(x + ".") or x.startswith(name + ".")
    }


def _import_from_hits(name: str) -> set[str]:
    """Libraries hit by a name in `from ... import ...`: equal or under it only."""
    return {
        x.split(".")[0]
        for x in NETWORK_CAPABLE_NAMES
        if name == x or name.startswith(x + ".")
    }


def _call_hit(name: str) -> str | None:
    if name in CALL_NAMES or name.startswith(CALL_PREFIXES):
        return name
    return None


def _pairs_in_tree(tree: ast.AST, module: str) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                for library in _import_hits(alias.name):
                    pairs.add((module, library))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                continue
            base = node.module or ""
            for alias in node.names:
                names = [base]
                names.append(f"{base}.{alias.name}" if base else alias.name)
                for name in names:
                    for library in _import_from_hits(name):
                        pairs.add((module, library))
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute):
                last = func.attr
            elif isinstance(func, ast.Name):
                last = func.id
            else:
                continue
            hit = _call_hit(last)
            if hit is not None:
                pairs.add((module, hit))
    return pairs


def _module_name(path: Path, root: Path) -> str:
    parts = list(path.relative_to(root.parent).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _walk(root: Path) -> set[tuple[str, str]]:
    """Every pair in every `.py` file under `root`, a package folder."""
    pairs: set[tuple[str, str]] = set()
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        pairs |= _pairs_in_tree(tree, _module_name(path, root))
    return pairs


def _planted(text: str) -> set[tuple[str, str]]:
    return _pairs_in_tree(ast.parse(text), "planted")


# ------------------------------------------------------- the planted matcher


_IMPORT_CASES = [
    ("import httpx", "httpx"),
    ("import urllib.request", "urllib"),
    ("from urllib import request", "urllib"),
    ("from urllib.request import urlopen", "urllib"),
    ("import http.client", "http"),
    ("from http import client", "http"),
    ("import jwt", "jwt"),
    ("from jwt import PyJWKClient", "jwt"),
    ("from mcp.client import x", "mcp"),
    ("import subprocess as sp", "subprocess"),
    ("def f():\n    import socket", "socket"),
    ("try:\n    import requests\nexcept ImportError:\n    pass", "requests"),
    (
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import aiohttp",
        "aiohttp",
    ),
]

_IMPORT_ONLY_NAMES = (
    "imaplib",
    "poplib",
    "nntplib",
    "telnetlib",
    "xmlrpc.client",
    "xmlrpc.server",
    "http.server",
    "socketserver",
    "webbrowser",
    "pty",
    "urllib.robotparser",
    "grpc",
    "httpcore",
    "huggingface_hub",
    "urllib3",
    "ssl",
    "smtplib",
    "ftplib",
    "multiprocessing",
    "ctypes",
    "websockets",
    "openai",
    "anthropic",
    "uvicorn",
)

_CALL_CASES = [
    (f"loop.{name}()", name)
    for name in CALL_NAMES
    if name not in {"system", "popen", "fork", "posix_spawn", "import_module", "__import__"}
] + [
    ('os.system("x")', "system"),
    ('os.execv("a", [])', "execv"),
    ('os.posix_spawn("a", [], {})', "posix_spawn"),
    ('importlib.import_module("x")', "import_module"),
    ('__import__("x")', "__import__"),
    ('os.execl("a", "b")', "execl"),
    ('os.spawnlp(0, "a", "b")', "spawnlp"),
]

_NO_PAIR_TEXTS = [
    "import urllib.parse",
    "from urllib.parse import quote",
    "from urllib import parse",
    "import json",
    "from mcp.server import x",
    "import os",
    "import asyncio",
    "from http import HTTPStatus",
    "from jwt.algorithms import RSAAlgorithm",
    "from . import httpx",
    "import httpx_like",
    "import sockets",
]


@pytest.mark.parametrize(("text", "library"), _IMPORT_CASES)
def test_an_import_is_matched(text, library):
    assert _planted(text) == {("planted", library)}


@pytest.mark.parametrize("name", _IMPORT_ONLY_NAMES)
def test_each_import_only_library_is_matched(name):
    assert _planted(f"import {name}") == {("planted", name.split(".")[0])}


@pytest.mark.parametrize(("text", "call"), _CALL_CASES)
def test_a_call_is_matched(text, call):
    assert _planted(text) == {("planted", call)}


@pytest.mark.parametrize("text", _NO_PAIR_TEXTS)
def test_these_give_no_pair(text):
    assert _planted(text) == set()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "from asyncio import open_connection as oc\noc()", set(), id="alias"
        ),
        pytest.param(
            "import os\nloop.run_in_executor(None, os.system, c)",
            set(),
            id="passed-reference",
        ),
        pytest.param(
            'import socket\ngetattr(socket, "create_connection")()',
            {("planted", "socket")},
            id="getattr",
        ),
    ],
)
def test_the_stated_blind_spots_are_not_seen(text, expected):
    """These are the blind spots the module docstring names, pinned so that a
    change to the walk shows up here."""
    assert _planted(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "loop.open_connection()",
            {("planted", "open_connection")},
            id="alias-direct",
        ),
        pytest.param(
            'os.system("x")', {("planted", "system")}, id="passed-reference-direct"
        ),
        pytest.param(
            "socket.create_connection()",
            {("planted", "create_connection")},
            id="getattr-direct",
        ),
    ],
)
def test_the_seen_forms_of_the_blind_spots_are_seen(text, expected):
    """The control: the walk does see the direct form of each blind-spot call."""
    assert _planted(text) == expected


def test_the_walker_reads_a_planted_tree(tmp_path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("import httpx\n", encoding="utf-8")
    sub = pkg / "sub"
    sub.mkdir()
    (sub / "mod.py").write_text("import subprocess\n", encoding="utf-8")

    assert _walk(pkg) == {("pkg", "httpx"), ("pkg.sub.mod", "subprocess")}


# -------------------------------------------------------------- the real tree


def test_the_walk_reads_the_beacon_package():
    assert SRC_BEACON.is_dir()
    assert (SRC_BEACON / "__init__.py").is_file() and (SRC_BEACON / "cli.py").is_file()
    assert Path(beacon.__file__).resolve() == SRC_BEACON / "__init__.py"
    kept = [p for p in SRC_BEACON.rglob("*.py") if not _left_out(_module_name(p, SRC_BEACON))]
    assert len(kept) >= 70  # with test_left_out_declarations' 17, the old floor of 87


def test_the_left_out_names_are_frozen():
    assert LEFT_OUT == ("beacon.filings", "beacon.production")
    filings, production = LEFT_OUT
    assert _left_out(production + ".natives_av") and _left_out(filings)
    assert not _left_out(production + "s") and not _left_out(filings + "_x")


def _classes_agree(pairs, classes, frozen) -> bool:
    triples = {(module, library, kind) for (module, library), (kind, _, _) in classes.items()}
    return set(classes) == pairs and triples == set(frozen)


def test_the_walk_matches_the_class_list():
    assert _classes_agree(_kept(_walk(SRC_BEACON)), CLASSES, FROZEN_CLASSES)


def test_the_class_list_is_frozen():
    triples = {(module, library, kind) for (module, library), (kind, _, _) in CLASSES.items()}
    assert triples == set(FROZEN_CLASSES)


@pytest.mark.parametrize("pair", sorted(CLASSES), ids=[f"{m}:{l}" for m, l in sorted(CLASSES)])
def test_removing_an_entry_fails_the_comparison(pair):
    copy = dict(CLASSES)
    del copy[pair]
    assert not _classes_agree(_kept(_walk(SRC_BEACON)), copy, FROZEN_CLASSES)


@pytest.mark.parametrize("pair", sorted(CLASSES), ids=[f"{m}:{l}" for m, l in sorted(CLASSES)])
def test_adding_a_made_up_entry_fails_the_comparison(pair):
    copy = dict(CLASSES)
    copy[("beacon.imaginary", "httpx")] = (
        "gated",
        "a module that is not there",
        "tests/test_network_off_clients.py",
    )
    assert not _classes_agree(_kept(_walk(SRC_BEACON)), copy, FROZEN_CLASSES)


# ---------------------------------------------------------------- the classes


def _module_path(module: str) -> Path:
    parts = module.split(".")
    assert parts[0] == "beacon"
    if len(parts) == 1:
        return SRC_BEACON / "__init__.py"
    return SRC_BEACON.joinpath(*parts[1:]).with_suffix(".py")


def test_each_gated_module_calls_the_gate():
    for (module, _library), (kind, _reason, test_path) in CLASSES.items():
        if kind != "gated":
            continue
        tree = ast.parse(_module_path(module).read_text(encoding="utf-8"))

        imports_gate = any(
            isinstance(node, ast.ImportFrom)
            and node.level == 0
            and node.module == "beacon"
            and any(alias.name == "netpolicy" for alias in node.names)
            for node in ast.walk(tree)
        )
        assert imports_gate, module

        # Two gates since W-TOKEN v4 K3 (2026-12-01): CourtListener lookups read
        # netpolicy.lookups_enabled (which a saved answer can turn on); every other send
        # reads netpolicy.network_enabled (BEACON_NETWORK only).
        calls_gate = any(
            isinstance(node, ast.Call)
            and ast.unparse(node.func) in ("netpolicy.network_enabled", "netpolicy.lookups_enabled")
            for node in ast.walk(tree)
        )
        assert calls_gate, module

        assert (REPO_ROOT / test_path).is_file(), (module, test_path)


def test_no_pair_is_not_gated():
    not_gated = sorted(
        (module, library)
        for (module, library), (kind, _, _) in CLASSES.items()
        if kind == "NOT gated"
    )
    assert not_gated == [], "every pair must now be classed; none is NOT gated"


# -------------------------------------------------------------------- the pins


def _all_trees() -> dict[str, ast.AST]:
    return {
        _module_name(path, SRC_BEACON): ast.parse(path.read_text(encoding="utf-8"))
        for path in sorted(SRC_BEACON.rglob("*.py"))
    }


def _imports_name(node: ast.AST, name: str) -> bool:
    if isinstance(node, ast.ImportFrom):
        return any(alias.name == name for alias in node.names)
    if isinstance(node, ast.Import):
        return any(alias.name == name or alias.name.split(".")[-1] == name for alias in node.names)
    return False


def _refers_to(tree: ast.AST, name: str) -> bool:
    for node in ast.walk(tree):
        if _imports_name(node, name):
            return True
        if isinstance(node, ast.Name) and node.id == name:
            return True
        if isinstance(node, ast.Attribute) and node.attr == name:
            return True
    return False


def _call_holds_name(tree: ast.AST, name: str) -> bool:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for inner in ast.walk(node.func):
            if isinstance(inner, ast.Name) and inner.id == name:
                return True
            if isinstance(inner, ast.Attribute) and inner.attr == name:
                return True
    return False


_REMOTE_LOOKUP_ALLOWED = {"beacon.groundtruth.remote_lookup", "beacon.lookup_client"}


def _remote_lookup_problems(modules: dict[str, ast.AST]) -> set[str]:
    problems: set[str] = set()
    for module, tree in modules.items():
        refers = _refers_to(tree, "RemoteLookupSource")
        if module in _REMOTE_LOOKUP_ALLOWED:
            if module == "beacon.lookup_client" and _call_holds_name(tree, "RemoteLookupSource"):
                problems.add(module)
        elif refers:
            problems.add(module)
    return problems


def test_no_other_module_refers_to_remote_lookup_source():
    assert _remote_lookup_problems(_all_trees()) == set()


@pytest.mark.parametrize(
    "text",
    [
        "from beacon.groundtruth.remote_lookup import RemoteLookupSource\nRemoteLookupSource(t)",
        "from beacon.groundtruth.remote_lookup import RemoteLookupSource as R",
        "from beacon.groundtruth.remote_lookup import RemoteLookupSource\nRemoteLookupSource.from_x()",
        "from beacon.groundtruth.remote_lookup import RemoteLookupSource\nclass X(RemoteLookupSource):\n    pass",
    ],
    ids=["call", "alias-import", "attribute-call", "subclass"],
)
def test_a_planted_module_that_refers_to_remote_lookup_source_fails(text):
    assert _remote_lookup_problems({"planted": ast.parse(text)}) == {"planted"}


def test_a_planted_lookup_client_that_calls_remote_lookup_source_fails():
    text = (
        "from beacon.groundtruth.remote_lookup import RemoteLookupSource\n"
        "RemoteLookupSource(t)"
    )
    assert _remote_lookup_problems({"beacon.lookup_client": ast.parse(text)}) == {
        "beacon.lookup_client"
    }


_JWK_NAMES = {"PyJWKClient", "jwks_client"}


def _jwk_problems(modules: dict[str, ast.AST]) -> set[str]:
    problems: set[str] = set()
    for module, tree in modules.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if any(alias.name in _JWK_NAMES for alias in node.names):
                    problems.add(module)
            elif isinstance(node, ast.Import):
                if any(alias.name.split(".")[-1] in _JWK_NAMES for alias in node.names):
                    problems.add(module)
            elif isinstance(node, ast.Name) and node.id in _JWK_NAMES:
                problems.add(module)
            elif isinstance(node, ast.Attribute) and node.attr in _JWK_NAMES:
                problems.add(module)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                value = node.value
                if "jwks" in value.lower() and ("http://" in value or "https://" in value):
                    problems.add(module)
    return problems


def test_no_module_uses_a_jwk_client_or_a_jwks_url():
    assert _jwk_problems(_all_trees()) == set()


@pytest.mark.parametrize(
    "text",
    [
        "from jwt import PyJWKClient",
        "import jwt\njwt.PyJWKClient",
        'MESSAGE = "https://example.invalid/.well-known/jwks.json"',
    ],
    ids=["import", "attribute", "string"],
)
def test_a_planted_module_with_a_jwk_client_or_jwks_url_fails(text):
    assert _jwk_problems({"planted": ast.parse(text)}) == {"planted"}


# --------------------------------------------------------- remote_lookup's client


def test_remote_lookups_own_client_carries_no_caller_transport():
    from beacon.groundtruth.remote_lookup import RemoteLookupSource

    calls = []

    def transport(keys):
        calls.append(list(keys))
        raise AssertionError("the source's own client must not call the transport")

    source = RemoteLookupSource(transport)
    assert source._transport is transport

    async def go():
        try:
            with pytest.raises(httpx.ConnectError):
                await source._resolver._client.get("https://example.invalid/x")
        finally:
            await source.aclose()

    before = len(conftest.ATTEMPTS)
    asyncio.run(go())

    assert calls == []
    assert len(conftest.ATTEMPTS) == before
