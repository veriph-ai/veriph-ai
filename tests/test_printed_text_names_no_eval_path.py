"""Printed text must not send a reader to a path the installed package lacks.

`evals/` is part of the development repository, not of the package. The no-store
statement once ended with a path under `evals/`, and every install printed a
pointer to a file it did not ship. Docstrings may still cite the repository; only string
literals that can reach output are checked here.
"""
from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "beacon"


def _printed_literals():
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
                first = node.body[0]
                if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                    docstrings.add(id(first.value))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                yield path.relative_to(SRC), node.lineno, node.value


def test_the_scan_reaches_the_package():
    literals = list(_printed_literals())
    assert len(literals) > 1000, len(literals)
    assert any("CourtListener API" in text for _, _, text in literals)


def test_no_printed_literal_points_into_evals():
    hits = [f"{p}:{n}" for p, n, text in _printed_literals() if "evals/" in text]
    assert hits == [], hits
