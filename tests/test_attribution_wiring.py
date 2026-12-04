"""The attribution check is wired into the gate, the CLI and MCP, and nowhere else.

Tier 1b added `beacon.attribution_check.check_attributions` and nothing called
it. This file replaces `tests/test_attribution_is_not_wired.py`, which pinned
that absence; a run now carries attribution findings when the caller supplies
the document's declared sources.

It pins the seams that make that true and the ones that keep it contained:

  1. of `gate.py`, `cli.py` and `mcp_server.py`, only the gate imports an
     attribution module: `beacon.attribution_check`, and since M10 C2
     `beacon.attribution_reported`; `declared_sources.py` imports none. MCP passes the caller's sources to
     `VerificationRequest` and leaves the check to the gate.
  2. the gate performs no source reads and no fetches: no `httpx`, no
     `DocumentCorpusSource`, no `declared_sources` import, and no call to
     `open`, `os.open`, `read_text` or `read_bytes`. The CLI is where files are
     read, and MCP reads none either.
  3. `ATTRIBUTION_INTEGRITY` is named only where it is declared and emitted:
     the schema and the three modules that produce or cap it.
  4. the coverage row that discloses the check's limits pins a test in this
     file.
  5. only `gate.py` imports `beacon.attribution_reported`, the window-building
     path that sends text to a model, and with its switch off a document with
     reported speech and declared sources makes zero verifier calls (M10 C2
     replaced the pin that no module imports it). The MCP tools describe their
     supplied text as reaching no model, and that sentence rests on this test
     while `REPORTED_SPEECH_THIS_RELEASE` is off.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from beacon.coverage import COVERAGE, CoverageStatus

SRC = Path(__file__).resolve().parents[1] / "src" / "beacon"

ATTRIBUTION_MODULES = {
    "attribution.py",
    "attribution_check.py",
    "attribution_reported.py",
}

#: Source that violates every rule the gate must satisfy. The positive control
#: below runs the same scan over it, so a scan that sees nothing cannot pass.
VIOLATING_SOURCE = """
import httpx
from beacon.groundtruth.documents import DocumentCorpusSource
from beacon import declared_sources
from beacon.declared_sources import parse_manifest, read_declared_sources


def read(path):
    handle = open(path)
    descriptor = os.open(path, os.O_RDONLY)
    return path.read_text(), path.read_bytes()
"""


def _files_matching(pattern: str) -> set[str]:
    """Source files in `src/beacon` matching `pattern`, minus coverage.py.

    coverage.py is excluded: it is the DISCLOSURE, and its row names these
    identifiers in prose. Everything else in src/ is a potential emitter.
    """
    regex = re.compile(pattern)
    hits = {
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if regex.search(path.read_text(encoding="utf-8"))
    }
    return hits - {"coverage.py"}


def _imported_attribution_modules(path: Path) -> set[str]:
    """The attribution modules `path` imports, by dotted module name."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("beacon.attribution"):
                    found.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.module.startswith("beacon.attribution"):
                found.add(node.module)
            if node.module == "beacon":
                for alias in node.names:
                    if alias.name in {"attribution", "attribution_check"}:
                        found.add(f"beacon.{alias.name}")
    return found


def _io_violations(source: str) -> list[str]:
    """Everything in `source` the gate is forbidden to do.

    The gate may not fetch (`httpx`), may not construct a corpus reader
    (`DocumentCorpusSource`), may not depend on the CLI's reader module
    (`declared_sources`), and may not open or read a file.
    """
    out: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "httpx" or alias.name.startswith("httpx."):
                    out.append("import httpx")
        elif isinstance(node, ast.ImportFrom):
            if node.module == "httpx" or (node.module or "").startswith("httpx."):
                out.append("import httpx")
            if node.module == "beacon.declared_sources":
                out.append("declared_sources import")
            if node.module == "beacon" and any(
                alias.name == "declared_sources" for alias in node.names
            ):
                out.append("declared_sources import")
            for alias in node.names:
                if alias.name == "DocumentCorpusSource":
                    out.append("DocumentCorpusSource")
        elif isinstance(node, ast.Name) and node.id == "DocumentCorpusSource":
            out.append("DocumentCorpusSource")
        elif isinstance(node, ast.Attribute) and node.attr == "DocumentCorpusSource":
            out.append("DocumentCorpusSource")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id == "open":
                out.append("open")
            elif isinstance(func, ast.Attribute) and func.attr in {
                "open",
                "read_text",
                "read_bytes",
            }:
                out.append(func.attr)
    return out


def _forbidden_wiring_violations(source: str) -> set[str]:
    """Every forbidden wiring in `source`, in the shapes the gate's scan reads.

    MCP supplies a source's text; it may not go and get one. So it may not
    import `httpx`, build a `DocumentCorpusSource`, import the CLI's
    `declared_sources` module or its `parse_manifest`/`read_declared_sources`,
    or name them as attributes.
    """
    forbidden_names = {"DocumentCorpusSource", "parse_manifest", "read_declared_sources"}
    out: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "httpx" or alias.name.startswith("httpx."):
                    out.add("import httpx")
                if alias.name == "beacon.declared_sources":
                    out.add("declared_sources import")
        elif isinstance(node, ast.ImportFrom):
            if node.module == "httpx" or (node.module or "").startswith("httpx."):
                out.add("import httpx")
            if node.module == "beacon.declared_sources":
                out.add("declared_sources import")
            if node.module == "beacon" and any(
                alias.name == "declared_sources" for alias in node.names
            ):
                out.add("declared_sources import")
            for alias in node.names:
                if alias.name in forbidden_names:
                    out.add(alias.name)
        elif isinstance(node, ast.Name) and node.id in forbidden_names:
            out.add(node.id)
        elif isinstance(node, ast.Attribute) and node.attr in forbidden_names:
            out.add(node.attr)
    return out


def _passes_declared_sources(source: str) -> bool:
    """Does `source` build a `VerificationRequest` with `declared_sources=`?"""
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = (
            func.id
            if isinstance(func, ast.Name)
            else func.attr
            if isinstance(func, ast.Attribute)
            else None
        )
        if name == "VerificationRequest" and any(
            keyword.arg == "declared_sources" for keyword in node.keywords
        ):
            return True
    return False


def _imports_attribution_reported(source: str) -> bool:
    """Does `source` import `beacon.attribution_reported`, in any import form?

    Matched on import statements only. The module's own docstrings, comments
    and strings name it, and a bare-word search would see those.
    """
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            if any(
                alias.name == "beacon.attribution_reported"
                for alias in node.names
            ):
                return True
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "beacon.attribution_reported":
                return True
            if module == "beacon" and any(
                alias.name == "attribution_reported" for alias in node.names
            ):
                return True
            if node.level >= 1 and module in {"", "attribution_reported"}:
                if module == "attribution_reported" or any(
                    alias.name == "attribution_reported" for alias in node.names
                ):
                    return True
    return False


def test_only_the_gate_imports_an_attribution_module():
    assert _imported_attribution_modules(SRC / "gate.py") == {
        "beacon.attribution_check",
        "beacon.attribution_reported",
    }
    for name in ("cli.py", "mcp_server.py", "declared_sources.py"):
        assert _imported_attribution_modules(SRC / name) == set(), (
            f"{name} imports an attribution module; the seam moved"
        )


def test_the_gate_does_no_source_reads_or_fetches():
    violations = _io_violations((SRC / "gate.py").read_text(encoding="utf-8"))
    assert violations == [], (
        f"gate.py reads or fetches: {violations}. Only the CLI reads source "
        "files, and nothing in this release fetches."
    )


def test_the_io_scan_sees_each_violation():
    """Positive control: the scan must see one of each on a source that has each."""
    found = set(_io_violations(VIOLATING_SOURCE))
    assert found == {
        "import httpx",
        "DocumentCorpusSource",
        "declared_sources import",
        "open",
        "read_text",
        "read_bytes",
    }


def test_the_wiring_is_the_gate_the_cli_and_mcp():
    """The seam this row discloses: the gate runs it, the CLI reads for it, MCP
    passes the caller's sources to the request and imports the check not at all."""
    gate = (SRC / "gate.py").read_text(encoding="utf-8")
    cli = (SRC / "cli.py").read_text(encoding="utf-8")
    mcp = (SRC / "mcp_server.py").read_text(encoding="utf-8")
    assert "check_attributions" in gate
    assert "read_declared_sources" not in gate
    assert "read_declared_sources" in cli
    assert _imported_attribution_modules(SRC / "mcp_server.py") == set()
    assert "read_declared_sources" not in mcp
    assert _passes_declared_sources(mcp), (
        "mcp_server.py builds no VerificationRequest with declared_sources=, so "
        "over MCP the gate's attribution step never runs"
    )


def test_attribution_integrity_is_named_only_where_it_is_declared_or_emitted():
    # The schema declares it; attribution_check and attribution_reported emit
    # findings under it; the gate caps them. A fifth namer is a new seam and the
    # coverage row must be reconsidered.
    assert _files_matching("ATTRIBUTION_INTEGRITY") == {
        "schema.py",
        "attribution_check.py",
        "attribution_reported.py",
        "gate.py",
    }


def test_the_coverage_row_pins_a_test_in_this_file():
    rows = [c for c in COVERAGE if c.subject.startswith("Attribution claims")]
    assert len(rows) == 1, [c.subject for c in COVERAGE]
    row = rows[0]
    # Release 1 switches the check off: the claim is pinned by the off test in
    # tests/test_scope2.py (brief S4), so this test reads that file.
    pinned_file = Path(__file__).with_name("test_scope2.py")
    assert row.status is CoverageStatus.NOT_CHECKED
    assert row.pinned_by.startswith("tests/test_scope2.py::")
    _, _, pinned_name = row.pinned_by.partition("::")
    assert "::" not in pinned_name, (
        f"pinned_by names more than one test: {row.pinned_by!r}"
    )
    assert "[" not in pinned_name, (
        f"pinned_by carries a parametrization id: {row.pinned_by!r}"
    )
    assert " " not in pinned_name, (
        f"pinned_by's test name contains a space: {row.pinned_by!r}"
    )
    defined_here = {
        node.name
        for node in ast.parse(pinned_file.read_text(encoding="utf-8")).body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert pinned_name in defined_here, (
        f"pinned_by names {pinned_name!r}, which is not a top-level function "
        f"in {pinned_file.name}"
    )
    assert pinned_name.startswith("test_"), (
        f"pinned_by names {pinned_name!r}, which is not a test"
    )
    assert "switched off by default" in row.statement
    assert "record their digests, and compare nothing" in row.statement
    assert "carries one finding that says the check did not run" in row.statement
    assert "Its absence is not a pass" in row.statement


def test_mcp_reads_and_fetches_nothing_for_the_sources_it_is_handed():
    """MCP is handed each source's text; it goes and gets none of it."""
    mcp = (SRC / "mcp_server.py").read_text(encoding="utf-8")
    assert _forbidden_wiring_violations(mcp) == set(), (
        f"mcp_server.py reads or fetches for its sources: "
        f"{sorted(_forbidden_wiring_violations(mcp))}"
    )
    # Positive control: the same scan, on a source that breaks every rule.
    assert _forbidden_wiring_violations(VIOLATING_SOURCE) == {
        "import httpx",
        "declared_sources import",
        "DocumentCorpusSource",
        "parse_manifest",
        "read_declared_sources",
    }


def test_only_the_gate_imports_the_window_building_path_and_off_sends_nothing(tmp_path, monkeypatch):
    """`beacon.attribution_reported` sends windows to a model.

    The MCP tools tell the caller that supplied text reaches no model and no
    API. That sentence is true while only the gate imports the reported-
    attribution path and its switch is off; if this test fails, revisit the
    sentence. (M10 C2 replaced the pin that no module imports it.)
    """
    import asyncio

    import beacon.gate as gate_module
    from beacon.checks.base import CheckRegistry
    from beacon.groundtruth.courtlistener import GroundTruthSource, Resolution
    from beacon.provenance import AuditLog
    from beacon.schema import DeclaredSourceText, VerificationRequest
    from beacon.verifier.base import Adjudication, StubVerifier

    importers = sorted(
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if _imports_attribution_reported(path.read_text(encoding="utf-8"))
    )
    assert importers == ["gate.py"], (
        f"these modules import beacon.attribution_reported: {importers}. "
        "The item 3.1 sentence about declared text reaching no model must be "
        "revisited if that import is intended."
    )
    assert gate_module.REPORTED_SPEECH_THIS_RELEASE is False

    class _NoGroundTruth(GroundTruthSource):
        name = "none"

        async def resolve(self, citation, *, need_text=False, asserted_name=None):
            return Resolution(found=False, unavailable_reason="not in this test")

    # Tier 2 sits inside tier 1's step, off by default in this release. With
    # tier 1 on, the zero below rests on tier 2's own switch alone.
    monkeypatch.setenv(gate_module.ATTRIBUTION_CHECK_ENV, "on")
    # A counting stand-in: StubVerifier records every call it is asked.
    verifier = StubVerifier(default=Adjudication(answer="CREDITED", reasoning="r"))
    gate = gate_module.SubmissionGate(
        registry=CheckRegistry(),
        ground_truth=_NoGroundTruth(),
        verifier=verifier,
        audit=AuditLog(tmp_path / "audit.jsonl"),
    )
    request = VerificationRequest(
        output_text="Rachel Reeves said the waiting lists would fall by spring.\n",
        declared_sources=[
            DeclaredSourceText(
                ref="https://e.org/a (kind: article)",
                text="Reeves said the waiting lists would fall by spring.",
            )
        ],
    )
    asyncio.run(gate.verify(request))
    assert verifier.calls == []
    # Positive control: the same document, gate and verifier with the switch on
    # make the call, so the zero above is not a document tier 2 cannot read.
    on = gate_module.SubmissionGate(
        registry=CheckRegistry(),
        ground_truth=_NoGroundTruth(),
        verifier=verifier,
        audit=AuditLog(tmp_path / "audit-on.jsonl"),
        reported_speech=True,
    )
    asyncio.run(on.verify(request))
    assert len(verifier.calls) == 1
    # Positive control: every import form matches ...
    each_form = (
        "import beacon.attribution_reported\n"
        "from beacon.attribution_reported import check\n"
        "from beacon import attribution_reported\n"
        "from . import attribution_reported\n"
        "from .attribution_reported import check\n"
    )
    assert _imports_attribution_reported(each_form)
    for line in each_form.splitlines():
        assert _imports_attribution_reported(line), line
    # ... and a bare mention in a comment or a string does not.
    mentions_only = (
        "# beacon.attribution_reported sends windows to a model\n"
        'NOTE = "beacon.attribution_reported"\n'
        "import beacon.attribution_check\n"
    )
    assert not _imports_attribution_reported(mentions_only)
    # And the module itself imports no other module under its own name.
    assert not _imports_attribution_reported(
        (SRC / "attribution_reported.py").read_text(encoding="utf-8")
    )
