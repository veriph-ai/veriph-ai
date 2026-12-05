"""No shipped command reaches the TypeSafe verifier, and the README says so.

1.0.0's README listed TypeSafe among the hosts a run contacts with the network
on (and among the clients the network switch stops), though no command or
server tool imports `beacon.verifier.typesafe`. These tests keep both facts
together: the entry points do not import it, and the README does not name it as
a destination.

The import walk is static: it reads every `import` and `from ... import` in each
module it reaches, including imports inside functions, and follows those inside
the `beacon` package. A module named only in a string (importlib, entry points)
is not seen.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
ENTRY_POINTS = ("beacon.cli", "beacon.mcp_server")
TYPESAFE = "beacon.verifier.typesafe"


def _module_file(name: str) -> Path | None:
    base = SRC.joinpath(*name.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _imports(name: str, path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    package = name if path.name == "__init__.py" else name.rpartition(".")[0]
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = package.split(".")
                base = ".".join(parts[: len(parts) - node.level + 1])
                mod = f"{base}.{node.module}" if node.module else base
            else:
                mod = node.module or ""
            found.add(mod)
            # `from beacon.verifier import typesafe` names a submodule.
            found.update(f"{mod}.{alias.name}" for alias in node.names)
    return {m for m in found if m == "beacon" or m.startswith("beacon.")}


def reachable(starts: tuple[str, ...]) -> set[str]:
    seen: set[str] = set()
    todo = list(starts)
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        path = _module_file(name)
        if path is None:
            continue
        seen.add(name)
        # A package's __init__ runs on import of any module inside it.
        parts = name.split(".")
        todo.extend(".".join(parts[:i]) for i in range(1, len(parts)))
        todo.extend(_imports(name, path))
    return seen


def test_the_walk_can_see_typesafe():
    """The positive control: from claim_ranker, which does import it, the walk finds it."""
    assert TYPESAFE in reachable(("beacon.verifier.claim_ranker",))


def test_the_walk_reaches_known_modules_from_the_entry_points():
    seen = reachable(ENTRY_POINTS)
    assert "beacon.groundtruth.courtlistener" in seen
    assert "beacon.netpolicy" in seen


def test_no_entry_point_imports_the_typesafe_verifier():
    assert TYPESAFE not in reachable(ENTRY_POINTS)


def test_readme_does_not_name_typesafe_as_a_destination():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    section = text.split("## What leaves this machine", 1)[1].split("\n## ", 1)[0]
    network_row = next(line for line in section.splitlines() if line.startswith("| `BEACON_NETWORK`"))
    assert "TypeSafe" not in network_row
    proxy = next(line for line in section.splitlines() if line.startswith("The proxy rule above"))
    assert "TypeSafe" not in proxy
    assert "No command or server tool in this release runs it" in section
