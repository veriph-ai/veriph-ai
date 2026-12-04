"""The mcp extra must resolve to a version the server can import.

History: found on a fresh venv (2026-09-05), where
`mcp>=1.10` resolved to mcp 2.1.1, where `mcp.server.fastmcp` no longer exists.
The suite here passed because this venv held a 1.x — a "works on my machine" a
new machine would not reproduce.

The server now targets mcp 2.x's MCPServer API, so the extra must admit 2.3.0
and later 2.x releases and exclude both 1.x and 3.x.

This file deliberately imports NOTHING from beacon.mcp_server: a broken install
would fail that import at collection, so a version assertion inside those files
could never run. This one reads pyproject and the installed metadata.
"""
from __future__ import annotations

import importlib.metadata
import re
from pathlib import Path

import pytest


def _pyproject_mcp_spec() -> str:
    text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^mcp\s*=\s*\[\s*"([^"]+)"', text, re.M)
    assert m, "pyproject.toml has no `mcp = [...]` extra"
    return m.group(1)


def _spec_parts(spec: str) -> list[tuple[str, tuple[int, ...]]]:
    parts = []
    body = spec.removeprefix("mcp")
    for clause in body.split(","):
        m = re.fullmatch(r"\s*(>=|==|<|>)\s*(\d+(?:\.\d+)*)\s*", clause)
        assert m, f"unparsed mcp spec clause {clause!r} in {spec!r}"
        parts.append((m.group(1), tuple(int(x) for x in m.group(2).split("."))))
    return parts


def test_the_mcp_extra_admits_mcp_2_3_and_later_2x():
    spec = _pyproject_mcp_spec().replace(" ", "")
    parts = _spec_parts(spec)
    assert (">=", (2, 3)) in parts, f"mcp extra {spec!r} must admit mcp 2.3.0"
    assert ("<", (3,)) in parts, f"mcp extra {spec!r} must exclude mcp 3.x"


def test_the_mcp_extra_excludes_1x():
    spec = _pyproject_mcp_spec().replace(" ", "")
    lower = next(v for op, v in _spec_parts(spec) if op == ">=")
    assert lower[:2] >= (2, 3), f"mcp extra {spec!r} would still admit 1.x"


def test_the_installed_mcp_is_the_one_the_server_targets():
    try:
        version = importlib.metadata.version("mcp")
    except importlib.metadata.PackageNotFoundError:
        pytest.skip("mcp extra not installed in this environment")
    major, minor = (int(x) for x in version.split(".")[:2])
    assert (major, minor) >= (2, 3) and major < 3, (
        f"installed mcp {version} is not in the 2.3+ range mcp_server.py targets"
    )
