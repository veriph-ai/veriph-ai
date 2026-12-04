"""Each model verifier is built in one place only.

The walk covers ``src/beacon`` only. ``evals/`` and ``toolkit/`` build their own
verifiers and are out of scope.

A call is a construction when its function is the bare name `AnthropicVerifier`,
an attribute named `AnthropicVerifier`, or a name bound by
``from ... import AnthropicVerifier as <alias>``. The same holds for
`LocalOpenAIVerifier`. Only ``src/beacon/verifier/choose.py`` may make one.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_BEACON = REPO_ROOT / "src" / "beacon"
CHOOSE = SRC_BEACON / "verifier" / "choose.py"

NAMES = ("AnthropicVerifier", "LocalOpenAIVerifier")


def _aliases(tree: ast.AST) -> dict[str, str]:
    """The local names an ``import ... as`` binds to one of the two classes."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name in NAMES and alias.asname:
                    aliases[alias.asname] = alias.name
    return aliases


def _constructed(tree: ast.AST) -> list[str]:
    """The names of the model verifiers this tree constructs, in walk order."""
    aliases = _aliases(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            if func.id in NAMES:
                found.append(func.id)
            elif func.id in aliases:
                found.append(aliases[func.id])
        elif isinstance(func, ast.Attribute) and func.attr in NAMES:
            found.append(func.attr)
    return found


def test_no_module_builds_a_model_verifier_outside_choose():
    for path in sorted(SRC_BEACON.rglob("*.py")):
        if path.resolve() == CHOOSE.resolve():
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        assert _constructed(tree) == [], (
            f"{path.relative_to(REPO_ROOT)} builds a model verifier; "
            "beacon.verifier.choose is the one place that may"
        )


def test_choose_builds_each_exactly_once():
    # A control on the walk itself: a walk that reads nothing finds nothing.
    found = _constructed(ast.parse(CHOOSE.read_text(encoding="utf-8")))
    for name in NAMES:
        assert found.count(name) == 1, (name, found)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("x = AnthropicVerifier(tier=t)", ["AnthropicVerifier"]),
        ("base.AnthropicVerifier()", ["AnthropicVerifier"]),
        (
            "from beacon.verifier.base import AnthropicVerifier as A\nA()",
            ["AnthropicVerifier"],
        ),
        ("x = LocalOpenAIVerifier()", ["LocalOpenAIVerifier"]),
        ("local.LocalOpenAIVerifier()", ["LocalOpenAIVerifier"]),
        (
            "from beacon.verifier.local import LocalOpenAIVerifier as L\nL()",
            ["LocalOpenAIVerifier"],
        ),
    ],
)
def test_the_matcher_catches(text, expected):
    assert _constructed(ast.parse(text)) == expected


def test_the_matcher_leaves_a_mention_alone():
    # A name used other than as the call's function is not a construction.
    text = "from beacon.verifier.base import AnthropicVerifier\nisinstance(v, AnthropicVerifier)"
    assert _constructed(ast.parse(text)) == []
