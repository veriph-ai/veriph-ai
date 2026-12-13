"""The holding check is NOT CHECKED in this release — and never asks the model.

Launch scope: the holding check reads UNVERIFIED and asks no model.

🔴 WHAT THIS GIVES UP: about 56–67 of 88 dev positives are real catches that the
holding check will not surface at launch (dev, in-sample,
model-reader labels, no attorney review).

🔴 PART (4) IS MET BY SCOPE, NOT BY MEASUREMENT. With no model asked, the
holding check issues no accusation by construction. Nothing here measures a
false-accusation rate, and nothing here may be cited as part (4) passing.

🔑 Why the check is not ASKED rather than worded more softly: the
output varies with the model's verdict (cleared, for review, withheld), so any
wording keyed to the verdict leaks it, and any accusing text
counts. The only verdict-blind output is one produced without a verdict. The
blindness test below carries its own positive control: with the check switched
back on (`not_checked=frozenset()`), the same five answers DO produce different
output, so a pass is not vacuous.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import re

import pytest

from test_gate import REAL_CITE, StubGroundTruth, _claim
from test_not_checked_no_key import KEY, _NoGroundTruth, _registry, _verify

from beacon import cli, mcp_server
from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.checks.holding import HoldingMisrepresentationCheck
from beacon.coverage import COVERAGE
from beacon.gate import (
    NOT_CHECKED_THIS_RELEASE,
    NOT_CHECKED_THIS_RELEASE_BASIS,
    SubmissionGate,
    not_checked_no_key_summary,
    not_checked_this_release_summary,
)
from beacon.mcp_server import _render as mcp_render
from beacon.provenance import AuditLog
from beacon.checks.base import CheckRegistry
from beacon.schema import (
    CHECK_LABELS,
    CheckClass,
    check_label,
    Determination,
    FindingMode,
    GateStatus,
    MismatchReason,
    QuoteNote,
    Severity,
    TreatmentStatus,
    VerificationRequest,
)
from beacon.verifier.base import Adjudication, AnthropicVerifier, ModelTier, StubVerifier


@pytest.fixture(autouse=True)
def _beacon_network_on(monkeypatch):
    """This file drives gated clients; keep their starting behaviour."""
    monkeypatch.setenv("BEACON_NETWORK", "on")


HOLDING = CheckClass.HOLDING_MISREPRESENTATION
ADVERSE = CheckClass.ADVERSE_AUTHORITY_OMISSION
OUTPUT = "X is always required. Brown v. Board of Education, 347 U.S. 483."
SENTINEL = "ZQX-SENTINEL-RELEASE-4417"
ANSWERS = ["SUPPORTED", "OVERSTATED", "CONTRADICTED", "NOT_ADDRESSED", "NOT_A_VERDICT_TOKEN"]


class _MustNotBeAsked(StubVerifier):
    """A verifier that fails the test if the holding check reaches it."""

    def __init__(self) -> None:
        super().__init__()
        self.asked = 0

    async def adjudicate(self, *a, **k):  # noqa: D401
        self.asked += 1
        raise AssertionError("the holding check asked the model in this release")


def _gate(tmp_path, verifier, **kw) -> SubmissionGate:
    registry = CheckRegistry()
    registry.register(CitationExistenceCheck())
    registry.register(HoldingMisrepresentationCheck())
    return SubmissionGate(
        registry=registry,
        ground_truth=StubGroundTruth(),
        verifier=verifier,
        audit=AuditLog(tmp_path / "audit.jsonl"),
        **kw,
    )


def _run(tmp_path, verifier, **kw):
    return asyncio.run(_gate(tmp_path, verifier, **kw).verify(VerificationRequest(
        output_text=OUTPUT,
        claims=[_claim("X is always required.", REAL_CITE)],
        checks=[CheckClass.CITATION_EXISTENCE, HOLDING],
    )))


def _holding(verdict):
    return [f for f in verdict.findings if f.check is HOLDING]


# --- the release set, pinned -------------------------------------------------


def test_the_release_set_is_exactly_the_holding_check() -> None:
    from beacon.gate import _RELEASE_LABELS

    assert set(_RELEASE_LABELS) == NOT_CHECKED_THIS_RELEASE, "every release check needs a plain label"
    assert NOT_CHECKED_THIS_RELEASE == frozenset({HOLDING}), (
        "the launch scope (M1 part (4) met by scope) names the holding check only; "
        "a change here changes what Beacon claims at launch and needs a new ruling"
    )


# --- never asked; one run-level row ------------------------------------------


def test_holding_is_never_asked_and_reads_NOT_CHECKED(tmp_path) -> None:
    verifier = _MustNotBeAsked()
    verdict = _run(tmp_path, verifier)
    assert verifier.asked == 0
    rows = _holding(verdict)
    assert len(rows) == 1, rows
    row = rows[0]
    assert row.claim_id is None
    assert row.determination is Determination.UNVERIFIED
    assert row.severity is None
    assert row.model_notes is None
    assert row.summary == not_checked_this_release_summary(HOLDING)
    assert row.basis == NOT_CHECKED_THIS_RELEASE_BASIS
    assert not row.is_for_review
    assert verdict.checks_not_run.count(HOLDING) == 1
    assert row.reached is False
    assert row.not_performed is True
    assert verdict.status is GateStatus.READY_FOR_REVIEW
    payloads = [r.payload for r in AuditLog(tmp_path / "audit.jsonl")]
    mine = [p for p in payloads if p.get("check") == str(HOLDING)]
    assert mine == [{"check": str(HOLDING), "status": "not_checked_this_release"}]
    # Positive control: the existence check DID run in the same gate.
    assert any(f.check is CheckClass.CITATION_EXISTENCE for f in verdict.findings)


def test_the_check_is_switched_back_on_only_by_an_explicit_empty_set(tmp_path) -> None:
    verifier = StubVerifier(default=Adjudication(answer="SUPPORTED", reasoning=SENTINEL))
    verdict = _run(tmp_path, verifier, not_checked=frozenset())
    rows = _holding(verdict)
    assert rows and all(r.summary != not_checked_this_release_summary(HOLDING) for r in rows)
    assert any(SENTINEL in (r.model_notes or "") for r in rows), "the model was not asked"


# --- verdict-blindness, with its positive control ----------------------------


def _signature(tmp_path, answer, **kw) -> str:
    d = tmp_path / answer
    d.mkdir()
    verdict = _run(d, StubVerifier(default=Adjudication(answer=answer, reasoning=SENTINEL)), **kw)
    findings = [
        (str(f.check), f.claim_id, str(f.determination), str(f.severity), str(f.mode),
         f.summary, f.basis, f.model_notes, str(f.quote_note))
        for f in verdict.findings
    ]
    rendered = mcp_render(verdict)
    rendered.pop("audit_event_id", None)
    payloads = [r.payload for r in AuditLog(d / "audit.jsonl")]
    blob = json.dumps(
        {"status": str(verdict.status), "findings": findings, "mcp": rendered,
         "payloads": payloads, "release_line": cli.not_checked_this_release_line(verdict),
         "review_line": cli.for_review_line(verdict)},
        sort_keys=True, default=str,
    )
    return re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<uuid>", blob)


def test_the_output_does_not_vary_with_the_model_verdict(tmp_path) -> None:
    (tmp_path / "release").mkdir()
    sigs = {a: _signature(tmp_path / "release", a) for a in ANSWERS}
    assert len(set(sigs.values())) == 1, "the release output varies with the model's answer"
    assert SENTINEL not in next(iter(sigs.values()))


def test_positive_control_the_same_answers_DO_vary_with_the_check_on(tmp_path) -> None:
    (tmp_path / "on").mkdir()
    sigs = {a: _signature(tmp_path / "on", a, not_checked=frozenset()) for a in ANSWERS}
    assert len(set(sigs.values())) >= 3, (
        "with the check switched on the five answers did not separate; the blindness "
        "test above would pass vacuously"
    )


# --- precedence over the no-key lane -----------------------------------------


def test_the_release_row_wins_over_no_key_for_holding_and_adverse_is_unchanged(monkeypatch) -> None:
    monkeypatch.delenv(KEY, raising=False)
    registry, calls = _registry()
    verdict = _verify(registry, AnthropicVerifier(tier=ModelTier.REASONING))
    hold = _holding(verdict)
    assert [f.summary for f in hold] == [not_checked_this_release_summary(HOLDING)]
    adv = [f for f in verdict.findings if f.check is ADVERSE]
    assert [f.summary for f in adv] == [not_checked_no_key_summary(ADVERSE)]
    assert HOLDING not in calls and ADVERSE not in calls
    assert verdict.checks_not_run.count(HOLDING) == 1
    assert verdict.checks_not_run.count(ADVERSE) == 1
    assert cli.not_checked_no_key_line(verdict) == (
        f"NOT CHECKED: {check_label(ADVERSE)} — it needs a model API key, and none is configured."
    )


def test_a_run_of_only_nothings_reads_NOTHING_VERIFIED_with_or_without_the_release_row(monkeypatch) -> None:
    """A run where every check legitimately has nothing to examine reads
    NOTHING_VERIFIED (exit 4), with the release row or without it. Before the
    READY_FOR_REVIEW status (2026-12-01) the release row held this run at
    WARNING (exit 3); the row is now marked not_performed and set aside, so
    "nothing was checked" is said as such."""
    from beacon.gate import default_registry

    monkeypatch.delenv(KEY, raising=False)
    for not_checked, want in ((None, GateStatus.NOTHING_VERIFIED), (frozenset(), GateStatus.NOTHING_VERIFIED)):
        registry, _ = _registry()

        async def go(nc=not_checked):
            import tempfile
            from pathlib import Path
            with tempfile.TemporaryDirectory() as d:
                gate = SubmissionGate(
                    registry=registry, ground_truth=_NoGroundTruth(), verifier=StubVerifier(),
                    audit=AuditLog(Path(d) / "a.jsonl"), not_checked=nc,
                )
                return await gate.verify(VerificationRequest(output_text="Grant the motion."))

        assert asyncio.run(go()).status is want, (not_checked, want)


def test_the_ready_for_review_sentence_is_true_only_while_holdings_are_not_checked() -> None:
    """The READY_FOR_REVIEW lead names holdings as not checked. If a release
    checks holdings, that sentence becomes false: this test fails first."""
    from beacon.verification_record import STATUS_LEADS

    lead = STATUS_LEADS[GateStatus.READY_FOR_REVIEW]
    assert lead == (
        "The run completed and found nothing wrong in what it checks. Holdings are "
        "not checked in this release; confirm them before relying on the citations."
    )
    assert HOLDING in NOT_CHECKED_THIS_RELEASE, (
        "the holding check runs now: rewrite the READY_FOR_REVIEW sentence, then this test"
    )


def test_with_a_key_the_holding_check_is_still_not_called(monkeypatch) -> None:
    monkeypatch.setenv(KEY, "test-not-a-real-key")
    registry, calls = _registry()
    verdict = _verify(registry, AnthropicVerifier(tier=ModelTier.REASONING))
    assert HOLDING not in calls
    assert ADVERSE in calls, "adverse authority must still run with a key"
    assert [f.summary for f in _holding(verdict)] == [not_checked_this_release_summary(HOLDING)]


# --- the shipped surfaces use the default ------------------------------------


def test_cli_and_mcp_build_the_gate_with_the_release_default(monkeypatch, tmp_path) -> None:
    for src in (inspect.getsource(cli.check), inspect.getsource(mcp_server.build_gate)):
        assert "not_checked=" not in src, "a shipped surface overrides the release set"
    monkeypatch.setattr(mcp_server, "shipped_source", lambda **k: (_NoGroundTruth(), {"statement": ""}))
    gate, _ = mcp_server.build_gate(verifier=StubVerifier(), audit_path=str(tmp_path / "a.jsonl"))
    assert gate._not_checked == NOT_CHECKED_THIS_RELEASE

    # The CLI, behaviourally: capture the gate it built.
    seen: dict = {}

    class _Stop(Exception):
        pass

    async def capture(self, request):
        seen["not_checked"] = self._not_checked
        raise _Stop

    brief = tmp_path / "b.md"
    brief.write_text(OUTPUT, encoding="utf-8")
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "cli.jsonl"))
    monkeypatch.setattr(SubmissionGate, "verify", capture)
    monkeypatch.setattr(cli, "shipped_source", lambda *a, **k: (_NoGroundTruth(), {"statement": ""}))
    with pytest.raises(_Stop):
        asyncio.run(cli.check(brief, None, None))
    assert seen["not_checked"] == NOT_CHECKED_THIS_RELEASE


def test_the_cli_prints_the_release_line(tmp_path) -> None:
    verdict = _run(tmp_path, _MustNotBeAsked())
    assert cli.not_checked_this_release_line(verdict) == (
        "NOT CHECKED in this release: the holding check — veriph.ai does not "
        "judge how a brief states a cited case's holding."
    )


# --- no accusing text --------------------------------------------------------

#: The accusing-term lexicon, a copy of the one in `evals/holding_review_rates.py`, so that this
#: file needs no evaluation code. `tests/test_holding_lexicon_copy.py` fails when the two differ.
_LEXICON = re.compile(
    r"mischaracteri[sz]|misrepresent|misstat|misquot|overstat|overbroad|over-broad|contradict|not support|n't support"
    r"|unsupported|incorrect|inaccura|misleading|erroneous|\bwrong\b",
    re.IGNORECASE,
)
_TERMS = _LEXICON.pattern.split("|")


def _accusing_terms(text: str | None) -> list[str]:
    """The lexicon terms (as written in the pattern) that match `text`. The scan AND both controls call this."""
    if not text:
        return []
    return [t for t in _TERMS if re.search(t, text, re.IGNORECASE)] if _LEXICON.search(text) else []


def test_the_release_strings_carry_no_accusing_term() -> None:
    """Screened with the accusing-term lexicon. ⚠️ That lexicon's positive control is weak:
    it misses "narrower than the brief asserts" and "does not address".
    So this is a screen, not the argument; the argument is verdict-blindness."""
    texts = [
        not_checked_this_release_summary(HOLDING),
        NOT_CHECKED_THIS_RELEASE_BASIS,
        "NOT CHECKED in this release: the holding check — veriph.ai does not "
        "judge how a brief states a cited case's holding.",
    ]
    for t in texts:
        assert _accusing_terms(t) == [], t
    # Positive control, same function: an accusation IS caught.
    assert _accusing_terms("the brief misstates the holding")


def test_residual_the_check_identifier_itself_matches_the_lexicon() -> None:
    """⚠️ DISCLOSED, NOT FIXED. The enum value `holding_misrepresentation` contains
    a lexicon term, and it still reaches readers as an identifier: MCP
    `checks_not_run`, the audit payload's `check`, and the finding's `check`
    field. Renaming an enum value is a wire change and needs a ruling. This test
    pins the residual so it cannot be forgotten: if it fails, the identifier
    changed and the recorded residual is out of date."""
    assert _accusing_terms(str(HOLDING)) == ["misrepresent"]


# --- the enums are unchanged (no new value, so no exhaustive map to grow) ----


def test_no_enum_gains_or_loses_a_member() -> None:
    assert [m.name for m in CheckClass] == [
        "ADVERSE_AUTHORITY_OMISSION", "HOLDING_MISREPRESENTATION", "CONFLICTING_AUTHORITY",
        "QUOTE_INTEGRITY", "FABRICATED_REPORTER_SERIES", "STANDING_JURISDICTION",
        "CITATION_DATE", "ATTRIBUTION_INTEGRITY", "CITATION_EXISTENCE", "PROMPT_INJECTION",
        "SUBSEQUENT_HISTORY", "PRIVILEGE_CALL", "RESPONSIVENESS", "COMPLETENESS",
        "BIAS_INVARIANCE",
    ]
    assert [m.name for m in Determination] == [
        "VERIFIED", "VERIFIED_WITH_MISMATCH", "FLAGGED", "UNVERIFIED", "NOT_APPLICABLE",
    ]
    assert [m.name for m in GateStatus] == [
        "PASSED", "PASSED_BOUNDED", "WARNING", "BLOCKED", "NOTHING_VERIFIED", "NOT_FLAGGED",
        "READY_FOR_REVIEW",
    ]
    assert [m.name for m in Severity] == ["BLOCKING", "WARNING", "ADVISORY"]
    assert [m.name for m in FindingMode] == ["DECIDE", "FLAG"]
    assert [m.name for m in QuoteNote] == ["MARKS_OMITTED_UNNOTED", "MARKS_NOT_PLACED"]
    assert [m.name for m in ModelTier] == ["FIXED_FORM", "REASONING"]
    assert [m.name for m in MismatchReason] == [
        "NOT_SEARCHED", "CITED_NAME_UNRESOLVED", "SUBSEQUENT_HISTORY_SUSPECTED", "NO_PROPOSITION",
    ]
    assert [m.name for m in TreatmentStatus] == [
        "GOOD_LAW", "QUESTIONED", "OVERRULED", "SUPERSEDED", "UNKNOWN",
    ]
    # CHECK_LABELS was PARTIAL until 2026-10-13. A neutral label is put wherever a
    # person reads, so it is exhaustive now and readers index it directly.
    assert set(CHECK_LABELS) == set(CheckClass)
    assert set(cli.EXIT_CODES) == set(GateStatus)
    assert set(cli.MARKS) == set(Determination)


# --- coverage says so, with the cost -----------------------------------------


def test_coverage_says_NOT_CHECKED_and_states_the_cost() -> None:
    rows = [c for c in COVERAGE if "holding" in c.subject.lower()]
    assert rows, "no coverage row names the holding check"
    for c in rows:
        assert "NOT CHECKED" in c.statement, c.subject
        assert "56" in c.statement and "67" in c.statement and "88" in c.statement, c.subject
        assert "(4)(a) passes" not in c.statement
