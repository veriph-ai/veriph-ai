"""Every finding built by the holding and quote checks passes `about_citation=`.

The field is carried as data so a consumer can tell which citation a finding is
about. A site that relies on the schema default would silently drop that
information, and no rendering test reaches every site, so this walks the two
source files with `ast` — read as code, not text, so a docstring mentioning
`Finding(` is not a site.

The positive control removes one keyword from a copy of each real file and shows
the same walk finds it.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

CHECKS = pathlib.Path(__file__).resolve().parents[1] / "src" / "beacon" / "checks"
FILES = ("holding.py", "quote_integrity.py")
BUILDERS = frozenset({"Finding", "_unverified", "_not_applicable"})


def _finding_sites(source: str):
    """Every call that builds a finding: `Finding(...)` or one of the helpers."""
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
        if fn in BUILDERS:
            yield node


def _missing(source: str, name: str) -> list[str]:
    """The sites that do not pass `about_citation=`."""
    return [
        f"{name}:{node.lineno}"
        for node in _finding_sites(source)
        if "about_citation" not in {k.arg for k in node.keywords}
    ]


def test_every_finding_construction_passes_about_citation():
    missing = []
    for name in FILES:
        source = (CHECKS / name).read_text(encoding="utf-8")
        assert list(_finding_sites(source)), f"the walk found no finding sites in {name}"
        missing += _missing(source, name)
    assert missing == []


@pytest.mark.parametrize("name", FILES)
def test_the_walk_catches_one_removed_keyword(name):
    """Positive control, on each real file: remove one keyword and the walk fails."""
    real = (CHECKS / name).read_text(encoding="utf-8")
    assert _missing(real, name) == []
    mutant = real.replace("about_citation=cited.citation,", "", 1)
    assert mutant != real
    assert len(_missing(mutant, name)) == 1
