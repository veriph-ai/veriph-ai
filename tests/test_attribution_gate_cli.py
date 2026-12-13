"""The attribution check reaches the gate and the CLI, and its limits are stated.

These tests use the deterministic fakes the existing gate tests use: no model and
no network. They cover the gate step (its findings, its cap, its failure lane and
its audit payload), the local source reader (every rule of the boundary, the
read limits and the non-fetching entry kinds), and the CLI surface.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from test_gate import StubGroundTruth
from test_record_cli import snap_store  # noqa: F401  (fixture)
from test_store_build import isolated  # noqa: F401  (fixture)
from test_store_opens_read_only import wal_store  # noqa: F401  (fixture)

from beacon import cli
from beacon.checks.base import CheckRegistry, CheckResult
from beacon.declared_sources import read_declared_sources
from beacon.gate import (
    ATTRIBUTION_CAP_SENTENCE,
    ATTRIBUTION_NOT_COVERED,
    SubmissionGate,
)
from beacon.provenance import AuditLog, EventType
from beacon.schema import (
    CheckClass,
    DeclaredSourceText,
    Determination,
    Finding,
    GateStatus,
    Severity,
    VerificationRequest,
)
from beacon.verifier.base import StubVerifier


@pytest.fixture(autouse=True)
def _attribution_check_on(monkeypatch):
    # Tier 1 is off by default in release 1 (tests/test_scope2.py). These tests
    # drive it through the gate, the CLI or MCP, so they switch it on.
    monkeypatch.setenv("BEACON_ATTRIBUTION_CHECK", "on")

QUOTE_DOC = '"You can show your work," Jane Smith said.'
SOURCE_REF = "source.md (kind: article)"
SECRET = "distinctive-SOURCE-TEXT-9f3a"
SECRET_IN_ERROR = "runtime-secret-20chars"


def _gate(tmp_path) -> SubmissionGate:
    """A gate with no registered checks: only the gate's own steps emit."""
    return SubmissionGate(
        registry=CheckRegistry(),
        ground_truth=StubGroundTruth(),
        verifier=StubVerifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"),
        not_checked=frozenset(),
    )


def _request(document: str = QUOTE_DOC, sources=None) -> VerificationRequest:
    return VerificationRequest(
        output_text=document,
        checks=[],
        declared_sources=sources,
    )


def _findings(verdict, check=CheckClass.ATTRIBUTION_INTEGRITY):
    return [f for f in verdict.findings if f.check is check]


def _summary(verdict):
    """Tier 1's summary row. M10 C2 added reported speech's own row beside it
    ("reported speech: ..."), pinned in tests/test_reported_speech_gate.py."""
    rows = [
        f
        for f in _findings(verdict)
        if f.determination is Determination.NOT_APPLICABLE
        and not f.summary.startswith("reported speech")
    ]
    assert len(rows) == 1, [f.summary for f in _findings(verdict)]
    return rows[0]


def _recorded_events(path: Path):
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


# --- 1. no declared sources: the step says and adds nothing -------------------


async def test_no_declared_sources_adds_no_finding_no_note_and_no_audit_event(tmp_path):
    verdict = await _gate(tmp_path).verify(_request())
    assert [
        f for f in verdict.findings if f.check is CheckClass.ATTRIBUTION_INTEGRITY
    ] == []
    assert [
        n for n in verdict.coverage_log if n.check is CheckClass.ATTRIBUTION_INTEGRITY
    ] == []
    executed = [
        r
        for r in _recorded_events(tmp_path / "audit.jsonl")
        if r["event_type"] == str(EventType.CHECK_EXECUTED)
        and r["payload"].get("check") == str(CheckClass.ATTRIBUTION_INTEGRITY)
    ]
    assert executed == []


# --- 2. the cap: nothing about attribution leaves the gate above WARNING ------


async def test_a_speaker_mismatch_from_the_real_check_is_capped_at_warning(tmp_path):
    verdict = await _gate(tmp_path).verify(
        _request(
            sources=[DeclaredSourceText(ref=SOURCE_REF, text='"You can show your work," Klapper said.')]
        )
    )
    [finding] = [
        f
        for f in _findings(verdict)
        if f.determination is Determination.FLAGGED
    ]
    assert finding.severity is Severity.WARNING, (
        "the schema maps SPEAKER_MISMATCH to BLOCKING; the gate must cap it"
    )
    assert finding.basis.endswith(ATTRIBUTION_CAP_SENTENCE)
    assert verdict.status is GateStatus.WARNING
    assert verdict.status is not GateStatus.BLOCKED


@pytest.mark.parametrize(
    ("determination", "summary"),
    [
        (Determination.FLAGGED, "the quotation's wording was altered"),
        (Determination.VERIFIED_WITH_MISMATCH, "the quotation verifies with a mismatch"),
    ],
)
async def test_a_blocking_check_finding_is_capped_at_warning(
    tmp_path, monkeypatch, determination, summary
):
    def fake(document, sources):
        return CheckResult.of(
            [
                Finding(
                    check=CheckClass.ATTRIBUTION_INTEGRITY,
                    determination=determination,
                    severity=Severity.BLOCKING,
                    summary=summary,
                    basis="the check's own basis.",
                )
            ]
        )

    monkeypatch.setattr("beacon.gate.check_attributions", fake)
    verdict = await _gate(tmp_path).verify(
        _request(sources=[DeclaredSourceText(ref=SOURCE_REF, text="source")])
    )
    [finding] = [
        f
        for f in _findings(verdict)
        if f.determination is not Determination.NOT_APPLICABLE
    ]
    assert finding.severity is Severity.WARNING
    assert finding.basis == "the check's own basis. " + ATTRIBUTION_CAP_SENTENCE
    assert verdict.status is GateStatus.WARNING
    assert verdict.status is not GateStatus.BLOCKED


# --- 3/4. a correct attribution and an unreadable source ----------------------


async def test_a_correct_attribution_verifies_and_the_summary_carries_the_counts(tmp_path):
    verdict = await _gate(tmp_path).verify(
        _request(sources=[DeclaredSourceText(ref=SOURCE_REF, text=QUOTE_DOC)])
    )
    attributed = [
        f for f in _findings(verdict) if f.determination is Determination.VERIFIED
    ]
    assert len(attributed) == 1
    summary = _summary(verdict)
    assert summary.summary == (
        "attribution: 1 declared source(s), 0 could not be read, "
        "1 quotation finding(s)"
    )
    assert summary.basis == ATTRIBUTION_CAP_SENTENCE + " " + ATTRIBUTION_NOT_COVERED


async def test_a_source_without_text_makes_the_miss_unverified_not_flagged(tmp_path):
    verdict = await _gate(tmp_path).verify(
        _request(sources=[DeclaredSourceText(ref=SOURCE_REF, text=None)])
    )
    [finding] = [
        f
        for f in _findings(verdict)
        if f.determination is not Determination.NOT_APPLICABLE
    ]
    assert finding.determination is Determination.UNVERIFIED
    assert finding.determination is not Determination.FLAGGED
    assert _summary(verdict).summary == (
        "attribution: 1 declared source(s), 1 could not be read, "
        "1 quotation finding(s)"
    )


# --- 5. the check raises ------------------------------------------------------


async def test_a_raising_check_names_its_type_only_and_is_not_a_block(tmp_path, monkeypatch):
    def boom(document, sources):
        raise RuntimeError(SECRET_IN_ERROR)

    monkeypatch.setattr("beacon.gate.check_attributions", boom)
    verdict = await _gate(tmp_path).verify(
        _request(sources=[DeclaredSourceText(ref=SOURCE_REF, text=QUOTE_DOC)])
    )
    [failure] = [
        f
        for f in _findings(verdict)
        if f.determination is Determination.UNVERIFIED
    ]
    assert "RuntimeError" in failure.summary
    assert "RuntimeError" in failure.basis
    assert SECRET_IN_ERROR not in failure.summary
    assert SECRET_IN_ERROR not in failure.basis
    assert CheckClass.ATTRIBUTION_INTEGRITY in verdict.checks_not_run
    assert _summary(verdict).summary == (
        "attribution: 1 declared source(s), 0 could not be read, "
        "0 quotation finding(s)"
    )
    assert verdict.status is GateStatus.WARNING
    assert verdict.status is not GateStatus.BLOCKED

    error_events = [
        r
        for r in _recorded_events(tmp_path / "audit.jsonl")
        if r["event_type"] == str(EventType.CHECK_EXECUTED)
        and r["payload"].get("check") == str(CheckClass.ATTRIBUTION_INTEGRITY)
        # Tier 1's event: M10 C2 added reported speech's, marked tier: reported.
        and r["payload"].get("tier") != "reported"
    ]
    [event] = error_events
    assert event["payload"] == {
        "check": str(CheckClass.ATTRIBUTION_INTEGRITY),
        "status": "error",
        "error": "RuntimeError",
    }


# --- 6. the audit log carries a digest, never the source text -----------------


async def test_the_audit_log_records_a_source_digest_and_never_the_text(tmp_path):
    source_text = f"an article body. {SECRET} and more."
    await _gate(tmp_path).verify(
        _request(document="No quotations here.", sources=[
            DeclaredSourceText(ref=SOURCE_REF, text=source_text)
        ])
    )
    audit_path = tmp_path / "audit.jsonl"
    raw = audit_path.read_text(encoding="utf-8")
    assert SECRET not in raw

    [requested] = [
        r
        for r in _recorded_events(audit_path)
        if r["event_type"] == str(EventType.VERIFICATION_REQUESTED)
    ]
    [declared] = requested["payload"]["declared_sources"]
    assert declared["ref"] == SOURCE_REF
    assert declared["text_sha256"] == hashlib.sha256(
        source_text.encode("utf-8")
    ).hexdigest()


# --- 7. read_declared_sources: the boundary -----------------------------------


def _manifest(*entries: str) -> str:
    return (
        "---\nsources:\n"
        + "".join(f"  - {entry}\n" for entry in entries)
        + "---\nbody\n"
    )


def _read(tmp_path: Path, entries: list[str], *, document_dir: Path, roots: list[Path]):
    return read_declared_sources(
        _manifest(*entries), document_dir=document_dir, roots=roots
    )


def _write(path: Path, text: str = "text") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_an_absolute_path_outside_every_folder_is_refused(tmp_path):
    doc_dir = tmp_path / "docs"
    doc_dir.mkdir()
    outside = _write(tmp_path / "outside.md")
    sources, reasons = _read(
        tmp_path, [str(outside)], document_dir=doc_dir, roots=[]
    )
    assert [s.text for s in sources] == [None]
    assert reasons == [f"{outside}: outside the source folders"]


def test_a_dot_dot_path_is_refused(tmp_path):
    doc_dir = tmp_path / "docs"
    doc_dir.mkdir()
    _write(tmp_path / "outside.md")
    sources, reasons = _read(
        tmp_path, ["../outside.md"], document_dir=doc_dir, roots=[]
    )
    assert sources[0].text is None
    assert reasons == ["../outside.md: outside the source folders"]


def test_a_symlink_inside_a_folder_pointing_outside_is_refused(symlinks_allowed, tmp_path):
    doc_dir = tmp_path / "docs"
    doc_dir.mkdir()
    outside = _write(tmp_path / "outside.md")
    link = doc_dir / "link.md"
    link.symlink_to(outside)
    # "link.md" has no separator: it is prose by the manifest grammar, so use the
    # absolute form the grammar reads as a file.
    sources, reasons = _read(tmp_path, [str(link)], document_dir=doc_dir, roots=[])
    assert sources[0].text is None
    assert reasons == [f"{link}: outside the source folders"]


def test_an_absolute_path_inside_a_root_is_read(tmp_path):
    root = tmp_path / "root"
    inside = _write(root / "inside.md", "the source text")
    sources, reasons = _read(tmp_path, [str(inside)], document_dir=tmp_path, roots=[root])
    assert sources[0].text == "the source text"
    assert reasons == []


def test_a_relative_path_is_read_from_the_document_folder_before_a_root(tmp_path):
    doc_dir = tmp_path / "docs"
    doc_dir.mkdir()
    _write(doc_dir / "note.md", "from the document folder")
    root = tmp_path / "root"
    _write(root / "note.md", "from the root")
    sources, reasons = _read(
        tmp_path, ["./note.md"], document_dir=doc_dir, roots=[root]
    )
    assert sources[0].text == "from the document folder"
    assert reasons == []


def test_a_symlinked_root_is_covered_by_its_real_path(symlinks_allowed, tmp_path):
    real_root = tmp_path / "real-root"
    _write(real_root / "sub" / "a.md", "under the real root")
    linked = tmp_path / "linked-root"
    linked.symlink_to(real_root, target_is_directory=True)
    sources, reasons = _read(
        tmp_path, ["sub/a.md"], document_dir=tmp_path / "docs", roots=[linked]
    )
    assert sources[0].text == "under the real root"
    assert reasons == []


# --- 7. wikilinks -------------------------------------------------------------


def test_a_wikilink_with_one_match_is_read(tmp_path):
    root = tmp_path / "root"
    _write(root / "note.md", "the note body")
    sources, reasons = _read(tmp_path, ["[[note]]"], document_dir=tmp_path, roots=[root])
    assert sources[0].text == "the note body"
    assert reasons == []


def test_a_wikilink_with_two_matches_is_reported_and_nothing_is_read(
    tmp_path, monkeypatch
):
    root_a, root_b = tmp_path / "a", tmp_path / "b"
    _write(root_a / "note.md", "one")
    _write(root_b / "note.md", "two")
    calls: list[str] = []
    monkeypatch.setattr(
        "beacon.declared_sources._read_candidate",
        lambda real, folders: (calls.append(real), ("read", None))[1],
    )
    sources, reasons = _read(
        tmp_path, ["[[note]]"], document_dir=tmp_path / "docs", roots=[root_a, root_b]
    )
    assert sources[0].text is None
    assert reasons == ["[[note]]: matches 2 files"]
    assert calls == []


# --- 7. read failures ---------------------------------------------------------


def test_a_folder_is_not_a_regular_file(tmp_path):
    folder = tmp_path / "folder"
    folder.mkdir()
    sources, reasons = _read(tmp_path, [str(folder)], document_dir=tmp_path, roots=[])
    assert sources[0].text is None
    assert reasons == [f"{folder}: not a regular file"]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="Windows has no FIFOs")
def test_a_fifo_is_not_a_regular_file_and_does_not_hang(tmp_path):
    fifo = tmp_path / "pipe.md"
    os.mkfifo(fifo)
    sources, reasons = _read(tmp_path, [str(fifo)], document_dir=tmp_path, roots=[])
    assert sources[0].text is None
    assert reasons == [f"{fifo}: not a regular file"]


def test_a_missing_file_is_not_found(tmp_path):
    sources, reasons = _read(tmp_path, ["./missing.md"], document_dir=tmp_path, roots=[])
    assert sources[0].text is None
    assert reasons == ["./missing.md: not found"]


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="mode 0 does not block reading on Windows, or for root",
)
def test_an_unreadable_file_says_could_not_be_read(tmp_path):
    blocked = _write(tmp_path / "blocked.md", "secret")
    blocked.chmod(0)
    try:
        sources, reasons = _read(
            tmp_path, [str(blocked)], document_dir=tmp_path, roots=[]
        )
    finally:
        blocked.chmod(stat.S_IRUSR | stat.S_IWUSR)
    assert sources[0].text is None
    assert reasons == [f"{blocked}: could not be read (PermissionError)"]


def test_a_nul_byte_is_not_text(tmp_path):
    path = tmp_path / "nul.md"
    path.write_bytes(b"hello\x00world")
    sources, reasons = _read(tmp_path, [str(path)], document_dir=tmp_path, roots=[])
    assert sources[0].text is None
    assert reasons == [f"{path}: not text (NUL byte)"]


def test_invalid_utf8_is_not_text(tmp_path):
    path = tmp_path / "bad.md"
    path.write_bytes(b"\xff\xfe bad")
    sources, reasons = _read(tmp_path, [str(path)], document_dir=tmp_path, roots=[])
    assert sources[0].text is None
    assert reasons == [f"{path}: not text (not UTF-8)"]


def test_the_size_limit_is_read_from_the_module_constant(tmp_path, monkeypatch):
    monkeypatch.setattr("beacon.declared_sources.MAX_SOURCE_BYTES", 10)
    too_big = _write(tmp_path / "big.md", "abcdefghijk")  # 11 bytes
    just_right = _write(tmp_path / "ok.md", "abcdefghij")  # 10 bytes
    sources, reasons = _read(
        tmp_path, [str(too_big), str(just_right)], document_dir=tmp_path, roots=[]
    )
    assert [s.text for s in sources] == [None, "abcdefghij"]
    assert reasons == [f"{too_big}: too large"]


# --- 7. entries that are not read ---------------------------------------------


def test_a_url_is_not_fetched_and_builds_no_client(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a client was built for a URL")

    monkeypatch.setattr(httpx, "AsyncClient", refuse)
    sources, reasons = _read(
        tmp_path, ["https://example.com/page"], document_dir=tmp_path, roots=[]
    )
    assert sources[0].text is None
    assert reasons == [
        "https://example.com/page: not fetched (this release fetches no URL)"
    ]


def test_a_file_url_is_prose(tmp_path):
    sources, reasons = _read(
        tmp_path, ["file:///tmp/note"], document_dir=tmp_path, roots=[]
    )
    assert sources[0].text is None
    assert reasons == [
        "file:///tmp/note: a descriptive entry, not a source veriph.ai can read"
    ]


def test_more_entries_than_the_cap_raise_before_any_file_is_opened(tmp_path, monkeypatch):
    opened: list[object] = []
    monkeypatch.setattr(
        "beacon.declared_sources.os.open", lambda *a, **k: opened.append(a)
    )
    entries = [f"[[note-{i}]]" for i in range(51)]
    with pytest.raises(ValueError, match="at most 50"):
        _read(tmp_path, entries, document_dir=tmp_path, roots=[])
    assert opened == []


# --- 8/9. the CLI -------------------------------------------------------------


def _cli_doc(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "brief.md"
    path.write_text(body, encoding="utf-8")
    return path


def test_the_cli_says_attribution_was_not_checked_without_a_manifest(
    isolated, tmp_path, capsys  # noqa: F811
):
    path = _cli_doc(tmp_path, "The court granted the motion.\n")
    cli.main(["check", str(path)])
    out = capsys.readouterr().out
    assert "attribution: not checked (this file declares no sources)" in out


def test_the_cli_prints_the_reason_for_an_unreadable_entry(
    isolated, tmp_path, capsys  # noqa: F811
):
    path = _cli_doc(
        tmp_path,
        _manifest("[[missing]]") + "The court granted the motion.\n",
    )
    cli.main(["check", str(path)])
    out = capsys.readouterr().out
    assert "[[missing]]: not found" in out


def test_a_source_root_that_is_not_a_folder_refuses_before_stdout(
    isolated, tmp_path, capsys  # noqa: F811
):
    path = _cli_doc(tmp_path, "The court granted the motion.\n")
    not_a_folder = _write(tmp_path / "a-file.txt")
    code = cli.main(["check", str(path), "--source-root", str(not_a_folder)])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "refusing to run:" in captured.err


def test_a_manifest_over_the_cap_refuses_before_stdout(
    isolated, tmp_path, capsys  # noqa: F811
):
    path = _cli_doc(
        tmp_path,
        _manifest(*[f"[[note-{i}]]" for i in range(51)]) + "Body.\n",
    )
    code = cli.main(["check", str(path)])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "refusing to run:" in captured.err


def test_the_record_carries_the_summary_and_the_cap_sentence(snap_store, tmp_path):
    source = _write(tmp_path / "note.md", QUOTE_DOC)
    path = _cli_doc(
        tmp_path,
        _manifest(f"./{source.name} (kind: article)") + QUOTE_DOC + "\n",
    )
    out = tmp_path / "record.md"
    code = cli.main(
        [
            "check",
            str(path),
            "--record",
            str(out),
            "--filing",
            "Opening Brief",
            "--caption",
            "Doe v. Roe, No. 26-1",
            "--forum",
            "9th Cir.",
        ]
    )
    assert code in cli.EXIT_CODES.values()
    record = out.read_text(encoding="utf-8")
    assert (
        "attribution: 1 declared source(s), 0 could not be read, "
        "1 quotation finding(s)"
    ) in record
    assert ATTRIBUTION_CAP_SENTENCE in record


# --- 10. the request refuses an over-long list --------------------------------


def test_a_request_with_more_than_the_cap_fails_validation():
    with pytest.raises(ValidationError):
        VerificationRequest(
            output_text="x",
            declared_sources=[
                DeclaredSourceText(ref=f"[[note-{i}]]", text=None) for i in range(51)
            ],
        )
