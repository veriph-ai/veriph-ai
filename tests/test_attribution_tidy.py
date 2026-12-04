"""The attribution tidy job: path rules, the bounded wikilink walk, provenance text.

Each test here pins one behaviour of the attribution path that had no test
before: a `~/` entry, a sibling folder whose name starts with the root's, the
coverage row's statement about an empty `sources:` list, the schema change log,
the bound on the wikilink search, the commit a threshold row names, and the two
source-entry shapes MCP accepts without comment.
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path

import pytest
from test_attribution_mcp import (  # noqa: F401  (real_gate is a fixture)
    ARTICLE,
    DOC,
    SOURCE_CREDITS_JANE,
    _summary_finding,
    real_gate,
)
from test_store_build import isolated  # noqa: F401  (fixture)
from test_thresholds_are_declared import DECLARED

import beacon.declared_sources as declared_sources
import beacon.mcp_server as m
import beacon.schema as schema
from beacon import cli
from beacon.coverage import COVERAGE
from beacon.declared_sources import read_declared_sources


@pytest.fixture(autouse=True)
def _attribution_check_on(monkeypatch):
    # Tier 1 is off by default in release 1 (tests/test_scope2.py). These tests
    # drive it through the gate, the CLI or MCP, so they switch it on.
    monkeypatch.setenv("BEACON_ATTRIBUTION_CHECK", "on")


def _manifest(*entries: str) -> str:
    return (
        "---\nsources:\n"
        + "".join(f"  - {entry}\n" for entry in entries)
        + "---\nbody\n"
    )


# --- item 1: a source path that starts with `~/` ------------------------------


def test_a_home_relative_path_inside_a_root_is_read(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "s.md").write_text("the source text", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))  # where Windows expands ~ from
    doc_dir = tmp_path / "docs"
    doc_dir.mkdir()

    sources, reasons = read_declared_sources(
        _manifest("~/s.md"), document_dir=doc_dir, roots=[home]
    )

    assert [source.text for source in sources] == ["the source text"]
    assert reasons == []


def test_a_home_relative_path_outside_every_folder_is_refused(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "s.md").write_text("the source text", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))  # where Windows expands ~ from
    doc_dir = tmp_path / "docs"
    doc_dir.mkdir()

    sources, reasons = read_declared_sources(
        _manifest("~/s.md"), document_dir=doc_dir, roots=[]
    )

    assert [source.text for source in sources] == [None]
    assert reasons == ["~/s.md: outside the source folders"]


# --- item 2: a sibling folder whose name starts with the root's name ----------


def test_an_absolute_path_in_a_sibling_prefix_folder_is_refused(tmp_path):
    doc_dir = tmp_path / "a" / "b"
    doc_dir.mkdir(parents=True)
    sibling_file = tmp_path / "a" / "bc" / "s.md"
    sibling_file.parent.mkdir()
    sibling_file.write_text("the source text", encoding="utf-8")

    sources, reasons = read_declared_sources(
        _manifest(str(sibling_file)), document_dir=doc_dir, roots=[]
    )

    assert [source.text for source in sources] == [None]
    assert reasons == [f"{sibling_file}: outside the source folders"]


def test_a_relative_path_into_a_sibling_prefix_folder_is_refused(tmp_path):
    doc_dir = tmp_path / "a" / "b"
    doc_dir.mkdir(parents=True)
    sibling_file = tmp_path / "a" / "bc" / "s.md"
    sibling_file.parent.mkdir()
    sibling_file.write_text("the source text", encoding="utf-8")

    sources, reasons = read_declared_sources(
        _manifest("../bc/s.md"), document_dir=doc_dir, roots=[]
    )

    assert [source.text for source in sources] == [None]
    assert reasons == ["../bc/s.md: outside the source folders"]


# --- item 4: the coverage row says what an empty `sources:` list does ---------


def test_the_coverage_row_says_an_empty_sources_list_reads_as_none():
    rows = [claim for claim in COVERAGE if claim.subject.startswith("Attribution claims")]
    assert len(rows) == 1
    statement = rows[0].statement

    # Release 1 switches the check off (brief S4): the claim no longer
    # describes the empty-list rule, which tests below still pin on the CLI.
    assert "switched off by default" in statement
    assert "still accept declared sources" in statement
    assert "MCP's `verify_filing` and" in statement


@pytest.mark.parametrize(
    "frontmatter",
    [
        "---\nsources:\n---\n",
        "---\nsources: []\n---\n",
    ],
    ids=["key-with-no-entries", "flow-empty-list"],
)
def test_an_empty_sources_block_is_not_checked_by_the_cli(
    isolated, tmp_path, capsys, frontmatter  # noqa: F811
):
    path = tmp_path / "brief.md"
    path.write_text(frontmatter + "The court granted the motion.\n", encoding="utf-8")

    cli.main(["check", str(path)])

    out = capsys.readouterr().out
    assert "attribution: not checked (this file declares no sources)" in out


# --- item 5: the schema change log names the new request field ----------------


def test_the_schema_change_log_names_declared_sources():
    path = Path(__file__).resolve().parents[1] / "src" / "beacon" / "schema.py"
    before_version: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("SCHEMA_VERSION ="):
            break
        before_version.append(line)

    assert any(
        line.lstrip().startswith("#") and "declared_sources" in line
        for line in before_version
    )
    assert schema.SCHEMA_VERSION == "0.3.0"


# --- item 8: a ref of spaces is refused for its length, not for being empty ---


def test_a_ref_of_spaces_over_the_limit_is_too_long():
    refusal = m._sources_refusal(
        [{"ref": " " * (m.MAX_SOURCE_REF_CHARS + 1), "text": None}]
    )
    assert refusal[0] == "ref_too_long"


def test_a_ref_of_spaces_at_the_limit_is_empty():
    refusal = m._sources_refusal([{"ref": " " * m.MAX_SOURCE_REF_CHARS, "text": None}])
    assert refusal[0] == "empty_ref"


# --- item 9: a duplicate ref and an empty text over MCP ----------------------


@pytest.mark.parametrize("tool_name", ["verify", "verify_filing"])
def test_two_entries_with_one_ref_are_both_counted(real_gate, tool_name):
    tool = getattr(m, tool_name)

    out = asyncio.run(
        tool(
            DOC,
            sources=[
                {"ref": ARTICLE, "text": SOURCE_CREDITS_JANE},
                {"ref": ARTICLE, "text": SOURCE_CREDITS_JANE},
            ],
        )
    )

    assert "refused" not in out
    summary = _summary_finding(out)["summary"]
    assert summary.startswith("attribution: 2 declared source(s), 0 could not be read")
    assert summary == (
        "attribution: 2 declared source(s), 0 could not be read, "
        "1 quotation finding(s)"
    )


@pytest.mark.parametrize("tool_name", ["verify", "verify_filing"])
def test_an_empty_text_counts_as_read(real_gate, tool_name):
    tool = getattr(m, tool_name)

    out = asyncio.run(tool(DOC, sources=[{"ref": ARTICLE, "text": ""}]))

    assert "refused" not in out
    summary = _summary_finding(out)["summary"]
    assert summary.startswith("attribution: 1 declared source(s), 0 could not be read")
    assert summary == (
        "attribution: 1 declared source(s), 0 could not be read, "
        "1 quotation finding(s)"
    )


# --- item 7: the five attribution threshold rows name a commit -----------------


def test_the_attribution_threshold_rows_name_a_commit():
    expected = {
        "beacon.declared_sources:MAX_SOURCE_BYTES": "9884102 2026-11-18",
        "beacon.schema:MAX_DECLARED_SOURCES": "9884102 2026-11-18",
        "beacon.mcp_server:MAX_SOURCE_REF_CHARS": "c990eb9 2026-11-18",
        "beacon.mcp_server:MAX_SOURCE_TEXT_CHARS": "c990eb9 2026-11-18",
        "beacon.mcp_server:MAX_SOURCES_TOTAL_CHARS": "c990eb9 2026-11-18",
    }
    for key, set_by in expected.items():
        declared_set_by = DECLARED[key][2]
        assert re.match(r"^[0-9a-f]{7,40} \d{4}-\d{2}-\d{2}$", declared_set_by), (
            key,
            declared_set_by,
        )
        assert declared_set_by == set_by, (key, declared_set_by)


# --- item 6: the wikilink walk is bounded and does not follow symlinked folders


def _doc_folder(tmp_path):
    path = tmp_path / "docs"
    path.mkdir()
    return path


def test_the_wikilink_walk_stops_at_the_bound(tmp_path, monkeypatch):
    monkeypatch.setattr(declared_sources, "MAX_WIKILINK_WALK_ENTRIES", 5)
    doc_dir = _doc_folder(tmp_path)
    for number in range(10):
        (doc_dir / f"note{number}.md").write_text("text", encoding="utf-8")

    sources, reasons = read_declared_sources(
        _manifest("[[absent]]"), document_dir=doc_dir, roots=[]
    )

    assert [source.text for source in sources] == [None]
    assert reasons == ["[[absent]]: not searched in full (more than 5 entries)"]


def test_the_wikilink_walk_stops_even_when_a_match_was_seen(tmp_path, monkeypatch):
    monkeypatch.setattr(declared_sources, "MAX_WIKILINK_WALK_ENTRIES", 5)
    doc_dir = _doc_folder(tmp_path)
    (doc_dir / "target.md").write_text("the target text", encoding="utf-8")
    nested = doc_dir / "one" / "two"
    nested.mkdir(parents=True)
    for number in range(5):
        (doc_dir / f"note{number}.md").write_text("text", encoding="utf-8")
        (nested / f"deep{number}.md").write_text("text", encoding="utf-8")

    sources, reasons = read_declared_sources(
        _manifest("[[target]]"), document_dir=doc_dir, roots=[]
    )

    assert [source.text for source in sources] == [None]
    assert reasons == ["[[target]]: not searched in full (more than 5 entries)"]


def test_the_wikilink_walk_does_not_enter_a_symlinked_folder(symlinks_allowed, tmp_path):
    doc_dir = _doc_folder(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "target.md").write_text("the target text", encoding="utf-8")
    os.symlink(outside, doc_dir / "linked", target_is_directory=True)

    sources, reasons = read_declared_sources(
        _manifest("[[target]]"), document_dir=doc_dir, roots=[]
    )

    assert [source.text for source in sources] == [None]
    assert reasons == ["[[target]]: not found"]


def test_the_wikilink_walk_ends_on_a_symlink_loop(symlinks_allowed, tmp_path, monkeypatch):
    monkeypatch.setattr(declared_sources, "MAX_WIKILINK_WALK_ENTRIES", 50)
    doc_dir = _doc_folder(tmp_path)
    for number in range(3):
        (doc_dir / f"note{number}.md").write_text("text", encoding="utf-8")
    os.symlink(doc_dir, doc_dir / "self", target_is_directory=True)

    sources, reasons = read_declared_sources(
        _manifest("[[absent]]"), document_dir=doc_dir, roots=[]
    )

    assert [source.text for source in sources] == [None]
    assert reasons == ["[[absent]]: not found"]


def test_under_the_bound_one_match_is_still_read(tmp_path):
    doc_dir = _doc_folder(tmp_path)
    nested = doc_dir / "one" / "two"
    nested.mkdir(parents=True)
    (nested / "target.md").write_text("the target text", encoding="utf-8")

    sources, reasons = read_declared_sources(
        _manifest("[[target]]"), document_dir=doc_dir, roots=[]
    )

    assert [source.text for source in sources] == ["the target text"]
    assert reasons == []


# --- part 2: only a file ending in `.md` answers a wikilink -------------------


def test_a_wikilink_does_not_match_a_file_that_is_not_md(tmp_path):
    doc_dir = _doc_folder(tmp_path)
    sub = doc_dir / "sub"
    sub.mkdir()
    (sub / "target.txt").write_text("not the note", encoding="utf-8")

    sources, reasons = read_declared_sources(
        _manifest("[[target]]"), document_dir=doc_dir, roots=[]
    )

    assert [source.text for source in sources] == [None]
    assert reasons == ["[[target]]: not found"]


def test_a_wikilink_beside_a_non_md_twin_reads_the_note(tmp_path):
    doc_dir = _doc_folder(tmp_path)
    sub = doc_dir / "sub"
    sub.mkdir()
    (sub / "target.md").write_text("the note", encoding="utf-8")
    (sub / "target.txt").write_text("not the note", encoding="utf-8")

    sources, reasons = read_declared_sources(
        _manifest("[[target]]"), document_dir=doc_dir, roots=[]
    )

    assert [source.text for source in sources] == ["the note"]
    assert reasons == []


# --- part 3: the walk's bound counts folders and every name, and the boundary --


def test_the_wikilink_bound_counts_the_folders_the_walk_visits(tmp_path, monkeypatch):
    monkeypatch.setattr(declared_sources, "MAX_WIKILINK_WALK_ENTRIES", 3)
    doc_dir = _doc_folder(tmp_path)
    (doc_dir / "a.md").write_text("the note", encoding="utf-8")
    for number in range(3):
        (doc_dir / f"sub{number}").mkdir()

    sources, reasons = read_declared_sources(
        _manifest("[[absent]]"), document_dir=doc_dir, roots=[]
    )

    assert [source.text for source in sources] == [None]
    assert reasons == ["[[absent]]: not searched in full (more than 3 entries)"]


def test_the_wikilink_bound_counts_names_that_are_not_md(tmp_path, monkeypatch):
    monkeypatch.setattr(declared_sources, "MAX_WIKILINK_WALK_ENTRIES", 3)
    doc_dir = _doc_folder(tmp_path)
    for number in range(5):
        (doc_dir / f"n{number}.txt").write_text("text", encoding="utf-8")

    sources, reasons = read_declared_sources(
        _manifest("[[absent]]"), document_dir=doc_dir, roots=[]
    )

    assert [source.text for source in sources] == [None]
    assert reasons == ["[[absent]]: not searched in full (more than 3 entries)"]


def test_two_roots_holding_the_note_give_a_match_count(tmp_path):
    doc_dir = _doc_folder(tmp_path)
    root_one = tmp_path / "one"
    root_one.mkdir()
    (root_one / "target.md").write_text("the first note", encoding="utf-8")
    root_two = tmp_path / "two"
    root_two.mkdir()
    (root_two / "target.md").write_text("the second note", encoding="utf-8")

    sources, reasons = read_declared_sources(
        _manifest("[[target]]"),
        document_dir=doc_dir,
        roots=[root_one, root_two],
    )

    assert [source.text for source in sources] == [None]
    assert reasons == ["[[target]]: matches 2 files"]


def test_a_symlinked_note_whose_target_is_in_another_root_is_read(symlinks_allowed, tmp_path):
    doc_dir = _doc_folder(tmp_path)
    root = tmp_path / "root"
    root.mkdir()
    real = root / "real.md"
    real.write_text("the note", encoding="utf-8")
    os.symlink(real, doc_dir / "linked.md")

    sources, reasons = read_declared_sources(
        _manifest("[[linked]]"), document_dir=doc_dir, roots=[root]
    )

    assert [source.text for source in sources] == ["the note"]
    assert reasons == []


def test_a_symlinked_note_whose_target_is_outside_every_root_is_refused(symlinks_allowed, tmp_path):
    doc_dir = _doc_folder(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    real = outside / "real.md"
    real.write_text("the note", encoding="utf-8")
    os.symlink(real, doc_dir / "linked.md")

    sources, reasons = read_declared_sources(
        _manifest("[[linked]]"), document_dir=doc_dir, roots=[]
    )

    assert [source.text for source in sources] == [None]
    assert reasons == ["[[linked]]: outside the source folders"]


def test_the_wikilink_walk_finds_what_rglob_finds_beside_a_symlinked_folder(symlinks_allowed, tmp_path):
    doc_dir = _doc_folder(tmp_path)
    real = doc_dir / "real"
    real.mkdir()
    (real / "x.md").write_text("text x", encoding="utf-8")
    deep = doc_dir / "deep" / "inner"
    deep.mkdir(parents=True)
    (deep / "y.md").write_text("text y", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "z.md").write_text("text z", encoding="utf-8")
    os.symlink(outside, doc_dir / "link", target_is_directory=True)

    for name in ("x", "y", "z"):
        by_rglob = [
            path for path in doc_dir.rglob("*.md") if path.name[:-3] == name
        ]
        sources, reasons = read_declared_sources(
            _manifest(f"[[{name}]]"), document_dir=doc_dir, roots=[]
        )
        if not by_rglob:
            assert [source.text for source in sources] == [None], name
            assert reasons == [f"[[{name}]]: not found"], name
        else:
            assert len(by_rglob) == 1, name
            assert [source.text for source in sources] == [
                by_rglob[0].read_text(encoding="utf-8")
            ], name
            assert reasons == [], name
