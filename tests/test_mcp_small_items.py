"""The small items of the MCP tip fix round (item 10: b, c, d, e, f, h).

Each test here holds one exact claim the brief makes: which host spellings are
loopback on every supported Python, that `main` refuses a misplaced bracket
pair with exactly one message, that `_is_number` refuses NaN and infinity,
that the module docstring counts the tools, that a ValueError raised while
serving is not reported as a configuration error, that `--allow-remote`'s help
says the token travels in clear, and that a real unwritable `CallLog` reaches
stderr as exactly one line.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import beacon.mcp_server as m
from beacon.mcp_auth import _is_number, is_loopback
from beacon.schema import CheckClass

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _restore_module_state(monkeypatch):
    """`main` writes module globals; restore them for other tests."""
    for name in ("_AUTH", "_TRANSPORT", "_SERVING", "_lookup"):
        monkeypatch.setattr(m, name, getattr(m, name))

#: The forms the docstring refuses, and the forms it accepts, with the answer
#: each must get. The same table is run under 3.12 and 3.14.
_LOOPBACK_ANSWERS = {
    "localhost": True,
    "127.0.0.1": True,
    "127.0.0.0": True,
    "127.255.255.255": True,
    "::1": True,
    "[::1]": True,
    "[127.0.0.1]": False,
    "::ffff:127.0.0.1": False,
    "::1%lo0": False,
    "0.0.0.0": False,
    "::": False,
    "10.0.0.1": False,
    "example.com": False,
}

_EXTRACT_SCRIPT = r"""
import ast, ipaddress, json, sys

path = sys.argv[1]
tree = ast.parse(open(path, encoding="utf-8").read())
fn = next(n for n in tree.body
          if isinstance(n, ast.FunctionDef) and n.name == "is_loopback")
module = ast.Module(body=[fn], type_ignores=[])
namespace = {"ipaddress": ipaddress}
exec(compile(module, path, "exec"), namespace)
hosts = json.loads(sys.argv[2])
print(json.dumps({h: namespace["is_loopback"](h) for h in hosts}))
"""


def _answers_under(executable: str) -> dict[str, bool]:
    """Run the real `is_loopback` source under `executable`, stdlib only.

    The 3.12 interpreter on this machine has no project dependencies, so the
    function's own source is extracted rather than importing the package: the
    code exercised is the shipped code, on that version's `ipaddress`.
    """
    result = subprocess.run(
        [executable, "-c", _EXTRACT_SCRIPT,
         str(REPO_ROOT / "src" / "beacon" / "mcp_auth.py"),
         json.dumps(list(_LOOPBACK_ANSWERS))],
        capture_output=True, text=True, timeout=60, cwd=REPO_ROOT,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize("version", ["3.12", "3.14"])
def test_loopback_answers_are_identical_on_312_and_314(version):
    executable = (
        sys.executable if sys.version_info[:2] == tuple(map(int, version.split(".")))
        else shutil.which(f"python{version}")
    )
    if executable is None:
        pytest.skip(f"python{version} is not installed here")
    assert _answers_under(executable) == _LOOPBACK_ANSWERS


def test_the_refused_forms_in_process():
    for host, expected in _LOOPBACK_ANSWERS.items():
        assert is_loopback(host) is expected, host


def test_main_refuses_brackets_that_do_not_hold_an_ipv6_literal(monkeypatch):
    monkeypatch.setattr(m, "http_app", lambda *a, **k: object())
    monkeypatch.setattr(m, "_serve_http", lambda *a, **k: None)
    for host in ("[127.0.0.1]", "[localhost]"):
        with pytest.raises(ValueError) as exc:
            m.main("streamable-http", host=host)
        assert str(exc.value) == (
            f"refusing to serve on {host!r}: brackets are for an IPv6 literal "
            "only"
        )


def test_main_still_accepts_a_bracketed_ipv6_loopback(monkeypatch):
    calls = []
    monkeypatch.setattr(m, "http_app", lambda auth, *, host: calls.append(host) or object())
    monkeypatch.setattr(m, "_serve_http", lambda *a, **k: None)
    m.main("streamable-http", host="[::1]")
    assert calls == ["::1"]


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_a_non_finite_number_is_not_a_number(value):
    assert _is_number(value) is False


@pytest.mark.parametrize("value", [0, 1, -3, 0.0, 1.5, -2.25])
def test_a_finite_number_is_a_number(value):
    assert _is_number(value) is True


@pytest.mark.parametrize("value", [True, False, "1", None, [1]])
def test_a_non_number_is_not_a_number(value):
    assert _is_number(value) is False


def test_the_module_docstring_counts_the_eight_tools():
    assert (
        "Eight tools, not one per internal check class: four verification "
        "tools, two record tools, one source list and one citation lookup."
    ) in " ".join((m.__doc__ or "").split())


def test_a_value_error_raised_while_serving_is_not_a_configuration_error(
    monkeypatch, capsys
):
    for name in (
        "BEACON_AUTH_ISSUER", "BEACON_AUTH_RESOURCE",
        "BEACON_AUTH_JWKS", "BEACON_AUTH_SCOPE",
    ):
        monkeypatch.delenv(name, raising=False)

    def falls_over(app, host, port):
        raise ValueError("the server fell over while serving")

    monkeypatch.setattr(m, "http_app", lambda *a, **k: object())
    monkeypatch.setattr(m, "_serve_http", falls_over)
    with pytest.raises(ValueError) as exc:
        m.cli(["--http"])
    assert str(exc.value) == "the server fell over while serving"
    captured = capsys.readouterr()
    assert captured.err == "", "a serving error is not a one-line config error"
    assert captured.out == ""


def test_allow_remote_help_says_the_token_travels_unencrypted(capsys):
    with pytest.raises(SystemExit) as exc:
        m.cli(["--help"])
    assert exc.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    assert (
        "; the bearer token travels unencrypted over plain HTTP unless "
        "something in front of the server adds TLS"
    ) in help_text


class _StubGate:
    _ground_truth = SimpleNamespace(
        corpus_version=lambda: {"snapshot": "s", "source": "src"}
    )
    _registry = SimpleNamespace(
        resolve=lambda requested: [
            SimpleNamespace(check_class=CheckClass.CITATION_EXISTENCE)
        ]
    )


def test_a_real_unwritable_call_log_reaches_stderr_as_one_line(
    tmp_path, monkeypatch, capsys
):
    """Not a replaced `_get_call_log`: a real `CallLog` whose path's parent is
    a file cannot be built, and the wrapper names the exception's type."""
    blocker = tmp_path / "a-file"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setenv("BEACON_CALL_LOG", str(blocker / "calls"))
    monkeypatch.setattr(m, "_gate", _StubGate())

    out = asyncio.run(m._mcp.call_tool("list_grounding_sources", {}))
    assert out.is_error is False
    captured = capsys.readouterr()
    assert captured.out == ""
    # On Windows, making the folder under a file fails as "path not found",
    # then making that file's name a folder fails with FileExistsError.
    expected = "FileExistsError" if sys.platform == "win32" else "NotADirectoryError"
    assert captured.err == (
        "call record failed for tool 'list_grounding_sources': "
        f"{expected}\n"
    )
