"""Beacon does not check currency, and every report must SAY so.

🔑 SPECIFICATION, stated here so these are specified absences rather than
observed ones. Each test below asserts a rule that was decided, not a behaviour
that happened to hold when it was written:

  1. Every report carries a subsequent-history coverage statement. Currency is
     an UNCONDITIONAL fact — no citation in any report has had its subsequent
     history checked — so the statement is unconditional too.
  2. It states the check was NOT PERFORMED. It must never read as a finding
     that citations were examined and found current.
  3. It does not change the gate status. A coverage statement is a scope
     declaration, not a warning, and must not degrade a passing report.
  4. `beacon.groundtruth.treatment` stays unwired. The statement is only true
     while nothing performs the check.

⚠️ WHY THE DOCSTRING CARRIES THE SPECIFICATION. An earlier test in this repo,
`test_federal_fora_carry_no_state_limitation`, asserted a silence with a
rationale that read as sound and locked a real defect in as expected behaviour.
The distinguishing question is not whether a test asserts an absence — it is
whether that absence was SPECIFIED or merely OBSERVED. A silence-asserting test
with no specification in its docstring is the smell.
"""

from __future__ import annotations

import pathlib

import pytest

from beacon.checks.base import CheckRegistry
from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.gate import SubmissionGate
from beacon.provenance import AuditLog
from beacon.schema import (
    CheckClass, Determination, GateStatus, VerificationRequest,
)
from beacon.verifier.base import StubVerifier

from test_gate import StubGroundTruth

pytestmark = pytest.mark.anyio


def _gate(tmp_path):
    registry = CheckRegistry()
    registry.register(CitationExistenceCheck())
    return SubmissionGate(
        registry=registry,
        ground_truth=StubGroundTruth(),
        verifier=StubVerifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"),
    )


def _currency(verdict):
    return [f for f in verdict.findings if f.check is CheckClass.SUBSEQUENT_HISTORY]


async def test_every_report_carries_the_currency_coverage_statement(tmp_path):
    """SPEC 1. Unconditional, because the underlying fact is unconditional."""
    verdict = await _gate(tmp_path).verify(
        VerificationRequest(output_text="Grant the motion.", checks=[])
    )
    assert len(_currency(verdict)) == 1, [f.summary for f in verdict.findings]


async def test_it_survives_a_report_with_no_citations_at_all(tmp_path):
    """SPEC 1, adjacent input. A document with nothing to check still gets the
    statement — the reader of an empty result most needs to know what was not
    examined."""
    verdict = await _gate(tmp_path).verify(
        VerificationRequest(output_text="", checks=[])
    )
    assert len(_currency(verdict)) == 1


async def test_it_says_not_performed_and_never_says_current(tmp_path):
    """SPEC 2. This is the `is_current() -> bool` failure aimed at prose: the
    affirmative branch is the one that reads as a result rather than a gap, so
    the wording is asserted rather than left to whoever edits it next."""
    verdict = await _gate(tmp_path).verify(
        VerificationRequest(output_text="See Brown v. Board.", checks=[])
    )
    f = _currency(verdict)[0]
    text = f"{f.summary} {f.basis}".lower()
    assert "not checked" in text or "not performed" in text
    assert "consistent with every cited case being good law and with none of them being" in text

    # 🔴 A NAIVE FORBIDDEN-SUBSTRING LIST DOES NOT WORK HERE, and the first
    # version of this test proved it: it banned "are current" and then failed on
    # this text's own DENIAL — "not a finding that the citations are current."
    # A substring cannot distinguish an assertion from its negation, and the
    # text most likely to contain the dangerous phrase is the text that exists
    # to deny it. Assert the explicit denial instead.
    assert "not a finding that the citations are current" in text


async def test_the_statement_does_not_degrade_the_gate_status(tmp_path):
    """SPEC 3. UNVERIFIED maps to WARNING in status_for, so using it here would
    make EVERY report a warning and drain the status of information. The
    determination must stay status-neutral."""
    verdict = await _gate(tmp_path).verify(
        VerificationRequest(output_text="Grant the motion.", checks=[])
    )
    assert _currency(verdict)[0].determination is Determination.NOT_APPLICABLE
    assert verdict.status is not GateStatus.WARNING


def test_the_treatment_detector_stays_unwired():
    """SPEC 4. The statement is true only while nothing performs the check.

    `beacon.groundtruth.treatment` is experimental and measurably reports
    Gideon as bad law. Wiring it into a product path would make the coverage
    statement false while leaving it in place — a disclosure contradicted by
    the code it describes. This test fails if anything under beacon/checks or
    beacon/gate.py imports it.
    """
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "src" / "beacon"
    # 🔴 MUST MATCH AN IMPORT, NOT A MENTION. The first version grepped for the
    # module name and flagged gate.py — because gate.py's own comment says "do
    # NOT wire beacon.groundtruth.treatment". A file discussing X is the worst
    # possible place to grep for X, and the comment warning against the defect
    # registered as the defect.
    import re

    IMPORT = re.compile(
        r"^\s*(?:from\s+[\w.]*groundtruth[\w.]*\s+import\s+.*\btreatment\b"
        r"|from\s+[\w.]*\btreatment\b\s+import\b"
        r"|import\s+[\w.]*\btreatment\b)",
        re.M,
    )
    offenders = [
        p.relative_to(root).as_posix()
        for p in list((root / "checks").rglob("*.py")) + [root / "gate.py"]
        if IMPORT.search(p.read_text(encoding="utf-8"))
    ]
    assert not offenders, f"treatment detector wired into a product path: {offenders}"


# --- the published artifact quotes these verbatim --------------------------

#: 🔑 THE DOCUMENT IS READ, NOT COPIED. `docs/beacon-jurisdictional-coverage.md`
#: §3 quotes the shipped currency statement word for word. This test parses that
#: quotation out of the document and compares it to what the gate actually
#: emits — so the coupling holds against a change to EITHER side.
#:
#: ⭐ The earlier version pinned a literal copy of the strings in this file,
#: which caught a runtime reword but could not catch the document drifting. That
#: was the reason for moving the artefact into this repository: with both in one
#: tree, the test compares the real texts instead of a transcription of one.
#:
#: ⚠️ Relocating it found a live instance immediately — §2 quoted an earlier
#: form of the intermediate-court exclusion, carrying a parenthetical removed
#: from the shipped string at 73223b1. A literal-copy pin would never have seen
#: it.
ARTIFACT = pathlib.Path(__file__).resolve().parents[1] / "docs" / "beacon-jurisdictional-coverage.md"


def _quoted_currency_block() -> tuple[str, str]:
    """Pull §3's blockquote out of the published document.

    Returns (summary, basis) as the document states them, with markdown
    blockquote and emphasis markers removed and wrapped lines rejoined.
    """
    text = ARTIFACT.read_text(encoding="utf-8")
    section = text.split("## 3. Currency is not checked at all")[1]
    section = section.split("Three facts")[0]
    lines = [ln[2:] if ln.startswith("> ") else ln[1:] if ln == ">" else None
             for ln in section.splitlines()]
    quoted = [ln for ln in lines if ln is not None]
    blocks, current = [], []
    for ln in quoted:
        if not ln.strip():
            if current:
                blocks.append(" ".join(current))
                current = []
        else:
            current.append(ln.strip())
    if current:
        blocks.append(" ".join(current))
    assert len(blocks) >= 2, f"expected a summary and a basis block, got {len(blocks)}"
    return blocks[0].replace("**", ""), blocks[1].replace("**", "")


def test_the_published_artifact_is_present_and_parseable():
    """Positive control for the parser below.

    🔑 A parse that silently returns nothing would make the comparison test pass
    against empty strings — a check that cannot fail. Assert the extraction
    actually found text before trusting what it reports.
    """
    summary, basis = _quoted_currency_block()
    assert len(summary) > 40 and len(basis) > 200, (len(summary), len(basis))
    assert "Subsequent history" in summary
    assert "citator" in basis


async def test_the_shipped_wording_matches_the_published_artifact(tmp_path):
    """SPEC 5. The published coverage document quotes these strings verbatim.

    A document describing runtime behaviour goes stale the moment the runtime
    changes, and nothing in the document can detect that. This test is the only
    thing standing between a reworded disclosure and a published artifact that
    silently stops being true — and, now that it reads the document rather than
    a copy of it, between an edited document and the runtime it misquotes.

    If this fails, one of the two changed: bring them back into agreement in the
    same commit.
    """
    verdict = await _gate(tmp_path).verify(
        VerificationRequest(output_text="See Brown v. Board.", checks=[])
    )
    f = _currency(verdict)[0]
    doc_summary, doc_basis = _quoted_currency_block()
    assert f.summary == doc_summary, (
        f"runtime summary and docs/beacon-jurisdictional-coverage.md §3 disagree\n"
        f"  runtime: {f.summary!r}\n  document: {doc_summary!r}"
    )
    assert f.basis == doc_basis, (
        f"runtime basis and docs/beacon-jurisdictional-coverage.md §3 disagree\n"
        f"  runtime: {f.basis!r}\n  document: {doc_basis!r}"
    )
