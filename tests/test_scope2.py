"""Attribution tier 1 is switched off in release 1, and only the exact setting `on` runs it.

The gate, `beacon-verify check` and both MCP tools still accept declared sources and
record their digests. With the setting unset they compare nothing, and a run with
declared sources carries one finding that says the check did not run. The words are
pinned here as served, so a change to them is a change to this file.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import beacon.mcp_server as m
from beacon import cli
from beacon.checks.base import CheckRegistry
from beacon.coverage import COVERAGE, CoverageStatus
from beacon.gate import (
    ATTRIBUTION_CHECK_ENV,
    SubmissionGate,
    attribution_check_on,
)
from beacon.provenance import AuditLog, EventType
from beacon.schema import (
    CheckClass,
    DeclaredSourceText,
    Determination,
    GateStatus,
    VerificationRequest,
)
from beacon.verifier.base import StubVerifier
from test_gate import FAKE_CITE, StubGroundTruth, _claim
from test_gate import _gate as _gate_with_checks
from test_store_build import isolated  # noqa: F401  (fixture)

W2 = (
    "NOT CHECKED in this release: the attribution check. veriph.ai does not "
    "compare credited quotations with the declared sources"
)
W3 = (
    "This release of veriph.ai does not compare a quotation credited to a named "
    "person with the sources the document declares. Their digests are recorded; "
    "nothing was compared. Its absence is not a pass."
)
W4 = (
    "In this release the attribution check is switched off by default. "
    "veriph.ai accepts sources, applies the limits stated for them, and records "
    "each source's SHA-256 digest, never its text. It compares no quotation "
    "with them, sends their text to no model and no API, and returns one "
    "finding that says the check did not run. The description of `sources` "
    "describes the check as it runs when it is switched on."
)
W6 = (
    "Attribution claims (\"X says Y\"), tier 1: switched off in this release"
)
W7 = (
    "UPDATED 2026-11-27. The attribution check (tier 1: `beacon.attribution` "
    "and `beacon.attribution_check`) is in this release's files but switched "
    "off by default. The gate, `veriph-ai check` and MCP's `verify_filing` "
    "and `verify` still accept declared sources and record their digests, and "
    "compare nothing; a run with declared sources carries one finding that says "
    "the check did not run. On a test set it questioned a correctly credited "
    "quote in 16 of 305 trials, above the 3% limit. Its absence is not a pass."
)
W8 = (
    "| Attribution | Nothing. It is switched off in this release. | A run whose "
    "file declares sources carries a row that says so. Its absence is not a "
    "pass. |"
)
B1 = (
    "- **Attribution check, tier 1.** Its code is in this release's files, but "
    "it is switched off. On a test set it questioned a correctly credited quote "
    "in 16 of 305 trials, above our 3% limit. A fix is planned for a later "
    "release."
)
B2 = (
    "- **Bias-invariance check.** Its code is in this release's files, but no "
    "command and no MCP tool runs it. The \"bias reviewer\" named under \"What "
    "leaves this machine\" is part of it."
)

DOC = '"You can show your work," Jane Smith said.'
SOURCE_CREDITS_JANE = '"You can show your work," Jane Smith said.'
SOURCE_REF = "source.md (kind: article)"
ON_SUMMARY = (
    "attribution: 1 declared source(s), 0 could not be read, 1 quotation finding(s)"
)
NO_MANIFEST_LINE = "attribution: not checked (this file declares no sources)"
README = Path(__file__).resolve().parents[1] / "README.md"


@pytest.fixture(autouse=True)
def _setting_unset(monkeypatch):
    monkeypatch.delenv(ATTRIBUTION_CHECK_ENV, raising=False)


def _refuse(*args, **kwargs):
    raise AssertionError("check_attributions ran while the check is off")


def _gate(tmp_path) -> SubmissionGate:
    return SubmissionGate(
        registry=CheckRegistry(),
        ground_truth=StubGroundTruth(),
        verifier=StubVerifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"),
        not_checked=frozenset(),
    )


def _sources(text: str | None = SOURCE_CREDITS_JANE) -> list[DeclaredSourceText]:
    return [DeclaredSourceText(ref=SOURCE_REF, text=text)]


def _attribution(verdict):
    return [f for f in verdict.findings if f.check is CheckClass.ATTRIBUTION_INTEGRITY]


def _executed(audit_path: Path) -> list[dict]:
    rows = [
        json.loads(line)
        for line in audit_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return [
        r
        for r in rows
        if r["event_type"] == str(EventType.CHECK_EXECUTED)
        and r["payload"].get("check") == str(CheckClass.ATTRIBUTION_INTEGRITY)
    ]


# --- the setting ---------------------------------------------------------------


@pytest.mark.parametrize("value", ["", "On", "ON", "1", "true", "yes", " on", "on ", "off"])
def test_attribution_is_off_in_this_release(monkeypatch, value):
    assert ATTRIBUTION_CHECK_ENV == "BEACON_ATTRIBUTION_CHECK"
    assert attribution_check_on() is False, "the default must be off in this release"
    monkeypatch.setenv(ATTRIBUTION_CHECK_ENV, value)
    assert attribution_check_on() is False, value
    monkeypatch.setenv(ATTRIBUTION_CHECK_ENV, "on")
    assert attribution_check_on() is True


def test_the_setting_is_read_on_each_call_not_at_import(monkeypatch):
    assert attribution_check_on() is False
    monkeypatch.setenv(ATTRIBUTION_CHECK_ENV, "on")
    assert attribution_check_on() is True
    monkeypatch.delenv(ATTRIBUTION_CHECK_ENV)
    assert attribution_check_on() is False


# --- S1, the gate -----------------------------------------------------------------


async def test_off_the_check_is_not_called_and_one_finding_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr("beacon.gate.check_attributions", _refuse)
    verdict = await _gate(tmp_path).verify(
        VerificationRequest(output_text=DOC, checks=[], declared_sources=_sources())
    )
    [finding] = _attribution(verdict)
    assert finding.determination is Determination.NOT_APPLICABLE
    assert finding.reached is False
    assert finding.summary == W2
    assert finding.basis == W3
    assert finding.attribution is None
    assert CheckClass.ATTRIBUTION_INTEGRITY not in verdict.checks_not_run
    assert [
        n for n in verdict.coverage_log if n.check is CheckClass.ATTRIBUTION_INTEGRITY
    ] == []
    assert _executed(tmp_path / "audit.jsonl") == []


async def test_off_the_request_audit_still_records_the_source_digest(tmp_path):
    text = "distinctive-SOURCE-TEXT-scope2"
    await _gate(tmp_path).verify(
        VerificationRequest(output_text=DOC, checks=[], declared_sources=_sources(text))
    )
    log = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert text not in log
    assert SOURCE_REF in log
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() in log


@pytest.mark.parametrize("sources", [_sources(), _sources(None), []], ids=["read", "unread", "empty"])
async def test_off_status_and_other_findings_equal_a_run_without_sources(
    tmp_path, monkeypatch, sources
):
    monkeypatch.setattr("beacon.gate.check_attributions", _refuse)
    text = "Segregation is unlawful. See Smith v. Jones, 999 F.3d 1234. " + DOC

    async def run(folder: str, declared):
        path = tmp_path / folder
        path.mkdir()
        gate = _gate_with_checks(path, StubGroundTruth(), StubVerifier())
        return await gate.verify(
            VerificationRequest(
                output_text=text,
                claims=[_claim("Segregation is unlawful.", FAKE_CITE)],
                checks=[CheckClass.CITATION_EXISTENCE],
                declared_sources=declared,
            )
        )

    with_sources = await run("with", sources)
    without = await run("without", None)
    assert without.status is GateStatus.BLOCKED, "the comparison needs a finding to compare"
    assert with_sources.status is without.status
    assert [f.model_dump() for f in with_sources.findings if f.check is not CheckClass.ATTRIBUTION_INTEGRITY] == [
        f.model_dump() for f in without.findings
    ]
    assert [f.summary for f in _attribution(with_sources)] == [W2]
    assert with_sources.checks_not_run == without.checks_not_run


async def test_off_with_no_sources_adds_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr("beacon.gate.check_attributions", _refuse)
    verdict = await _gate(tmp_path).verify(
        VerificationRequest(output_text=DOC, checks=[], declared_sources=None)
    )
    assert _attribution(verdict) == []
    assert [
        n for n in verdict.coverage_log if n.check is CheckClass.ATTRIBUTION_INTEGRITY
    ] == []
    assert _executed(tmp_path / "audit.jsonl") == []


async def test_on_runs_the_check_as_before(tmp_path, monkeypatch):
    monkeypatch.setenv(ATTRIBUTION_CHECK_ENV, "on")
    verdict = await _gate(tmp_path).verify(
        VerificationRequest(output_text=DOC, checks=[], declared_sources=_sources())
    )
    summaries = [f.summary for f in _attribution(verdict)]
    assert ON_SUMMARY in summaries
    assert W2 not in summaries
    assert any(f.attribution is not None for f in _attribution(verdict))
    # Tier 1's own events only: reported speech (M10) adds a `tier: reported` event
    # of its own while tier 1 is on (the owner's "Allow it", 2026-11-30).
    assert [
        e["payload"]["status"]
        for e in _executed(tmp_path / "audit.jsonl")
        if e["payload"].get("tier") != "reported"
    ] == ["ok"]


@pytest.mark.parametrize("value", ["On", "1", "true", ""])
async def test_a_value_other_than_on_leaves_it_off(tmp_path, monkeypatch, value):
    monkeypatch.setenv(ATTRIBUTION_CHECK_ENV, value)
    monkeypatch.setattr("beacon.gate.check_attributions", _refuse)
    verdict = await _gate(tmp_path).verify(
        VerificationRequest(output_text=DOC, checks=[], declared_sources=_sources())
    )
    assert [f.summary for f in _attribution(verdict)] == [W2]


# --- S2, the CLI -------------------------------------------------------------------


def _cli_doc(tmp_path: Path, manifest: bool) -> Path:
    source = tmp_path / "note.md"
    source.write_text(SOURCE_CREDITS_JANE + "\n", encoding="utf-8")
    head = f"---\nsources:\n  - ./{source.name} (kind: article)\n---\n" if manifest else ""
    path = tmp_path / ("with.md" if manifest else "without.md")
    path.write_text(head + DOC + "\n", encoding="utf-8")
    return path


def test_the_cli_with_a_manifest_prints_the_off_line_once(
    isolated, tmp_path, capsys, monkeypatch  # noqa: F811
):
    monkeypatch.setattr("beacon.gate.check_attributions", _refuse)
    code_with = cli.main(["check", str(_cli_doc(tmp_path, manifest=True))])
    out_with = capsys.readouterr().out
    code_without = cli.main(["check", str(_cli_doc(tmp_path, manifest=False))])
    out_without = capsys.readouterr().out
    assert out_with.count(W2) == 1, out_with
    assert NO_MANIFEST_LINE not in out_with
    assert code_with == code_without
    assert NO_MANIFEST_LINE in out_without
    assert W2 not in out_without


def test_the_cli_with_the_setting_on_prints_the_counts(
    isolated, tmp_path, capsys, monkeypatch  # noqa: F811
):
    monkeypatch.setenv(ATTRIBUTION_CHECK_ENV, "on")
    cli.main(["check", str(_cli_doc(tmp_path, manifest=True))])
    out = capsys.readouterr().out
    assert ON_SUMMARY in out
    assert W2 not in out


# --- S3, MCP -------------------------------------------------------------------------


class _GroundTruth:
    name = "stub-ground-truth"

    def corpus_version(self):
        return {"snapshot": "s", "source": "src"}


@pytest.fixture
def real_gate(monkeypatch, tmp_path):
    audit = AuditLog(tmp_path / "audit.jsonl")
    gate = SubmissionGate(
        registry=CheckRegistry(),
        ground_truth=_GroundTruth(),
        verifier=StubVerifier(),
        audit=audit,
    )
    monkeypatch.setattr(m, "_gate", gate)
    monkeypatch.setattr(m, "_audit", audit)
    monkeypatch.setattr(m, "_AUTH", m._AUTH)
    monkeypatch.setattr(m, "_TRANSPORT", m._TRANSPORT)
    return SimpleNamespace(gate=gate, audit=audit)


@pytest.mark.parametrize("tool", ["verify", "verify_filing"])
def test_both_tools_with_sources_return_the_off_finding(real_gate, monkeypatch, tool):
    monkeypatch.setattr("beacon.gate.check_attributions", _refuse)
    call = getattr(m, tool)
    out = asyncio.run(call(DOC, sources=[{"ref": SOURCE_REF, "text": SOURCE_CREDITS_JANE}]))
    rows = [
        f for f in out["findings"] if f.get("check") == str(CheckClass.ATTRIBUTION_INTEGRITY)
    ]
    assert [r["summary"] for r in rows] == [W2], out["findings"]
    assert "attribution" not in rows[0]
    assert out["status"] == asyncio.run(call(DOC))["status"]


@pytest.mark.parametrize("tool", ["verify", "verify_filing"])
def test_both_tools_still_refuse_a_malformed_source(real_gate, tool):
    out = asyncio.run(getattr(m, tool)(DOC, sources=[{"ref": 1, "text": None}]))
    assert set(out) == {"refused", "reason"}


def test_the_attribution_note_says_the_check_is_off():
    assert m._ATTRIBUTION_NOTE == W4


#: Addendum A1 (the owner's words): the MCP record has an attribution status row only
#: when the check is switched on.
RECORD_ROW_NEW = (
    "When sources were declared and the attribution check is switched on, one "
    "more status row records it: the number of declared sources, the number "
    "that could not be read and the number of quotation findings, or the "
    "error's type name when the check raised."
)
RECORD_ROW_OLD = (
    "When sources were declared, one more status row records the attribution "
    "check: the number of declared sources, the number that could not be read "
    "and the number of quotation findings, or the error's type name when the "
    "check raised."
)


def test_the_record_contents_say_the_attribution_row_needs_the_check_on():
    assert m._RECORD_CONTENTS.count(RECORD_ROW_NEW) == 1
    assert RECORD_ROW_OLD not in m._RECORD_CONTENTS


# --- S4, the coverage statement -------------------------------------------------------


def test_the_coverage_claim_says_the_check_is_off():
    rows = [c for c in COVERAGE if c.subject.startswith("Attribution claims")]
    assert len(rows) == 1, [c.subject for c in COVERAGE]
    row = rows[0]
    assert row.subject == W6
    assert row.status is CoverageStatus.NOT_CHECKED
    assert row.statement == W7
    assert row.as_of == "2026-11-27"
    assert row.pinned_by == "tests/test_scope2.py::test_attribution_is_off_in_this_release"
    assert callable(globals()["test_attribution_is_off_in_this_release"])


# --- S5, the README -----------------------------------------------------------------


def test_the_readme_states_both_checks_are_out_of_release_1():
    lines = README.read_text(encoding="utf-8").splitlines()
    quotation = next(
        i for i, line in enumerate(lines) if line.startswith("- **Quotation accusations.**")
    )
    reported = next(
        i for i, line in enumerate(lines) if line.startswith("- **Reported speech.**")
    )
    assert lines[quotation + 1] == B1
    assert lines[reported + 1] == B2
    assert [line for line in lines if line.startswith("| Attribution |")] == [W8]
    assert not any("attribution, when the file declares sources" in line for line in lines)
    assert ATTRIBUTION_CHECK_ENV not in "\n".join(lines)
