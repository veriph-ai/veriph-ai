"""M10 C2: the gate and the CLI run reported speech (tier 2) behind a switch that is off.

Every gate case goes through `SubmissionGate.verify` with a `StubVerifier`, an empty
registry and a ground truth that resolves nothing. No file is read but the audit log
the test writes, and no socket is opened.
"""

from __future__ import annotations

import asyncio
import json

import pytest

import beacon.gate as gate_module
from beacon import cli
from beacon.checks.base import CheckRegistry
from beacon.gate import (
    ATTRIBUTION_CHECK_ENV,
    ATTRIBUTION_NOT_COVERED,
    ATTRIBUTION_NOT_COVERED_BESIDE_REPORTED,
    ATTRIBUTION_OFF_SUMMARY,
    REPORTED_SPEECH_MAX_CALLS_CLI,
    REPORTED_SPEECH_MAX_CALLS_MCP,
    REPORTED_SPEECH_NOT_COVERED,
    REPORTED_SPEECH_OFF_SUMMARY,
    REPORTED_SPEECH_THIS_RELEASE,
    REPORTED_SPEECH_UNMEASURED,
    SubmissionGate,
    reported_speech_line,
)
from beacon.groundtruth.courtlistener import GroundTruthSource, Resolution
from beacon.provenance import AuditLog, EventType
from beacon.schema import (
    CheckClass,
    DeclaredSourceText,
    Determination,
    Finding,
    GateStatus,
    Severity,
    VerificationRequest,
    VerificationVerdict,
)
from beacon.verifier.base import (
    Adjudication,
    AnthropicVerifier,
    IndependenceViolation,
    ModelTier,
    StubVerifier,
)
from beacon.verifier.choose import REPORTED_SPEECH_CLAUSE, model_statement
# The module is imported from its package: the release-tree scan reads a dotted
# name ending in that module's name as a hostname on the local network.
from beacon.verifier import local as local_verifier

#: A sentence planted in the document only; the audit must never hold it.
PLANTED = "the waiting lists would fall by spring"
DOCUMENT = f"Rachel Reeves said {PLANTED}.\n"
SOURCE_TEXT = "Reeves said the waiting lists would fall by spring, at the clinic."
SOURCES = [DeclaredSourceText(ref="https://e.org/a (kind: article)", text=SOURCE_TEXT)]

OWNERS_CLAUSE = (
    "; with reported-speech checking on, each reported-speech sentence and the "
    "passages chosen from its declared sources also go to that address"
)


class _NoGroundTruth(GroundTruthSource):
    name = "none"

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return Resolution(found=False, unavailable_reason="not in this test")


def _stub(answer: str = "CREDITED") -> StubVerifier:
    return StubVerifier(default=Adjudication(answer=answer, reasoning="r"))


def _gate(tmp_path, verifier, **kwargs) -> SubmissionGate:
    return SubmissionGate(
        registry=CheckRegistry(),
        ground_truth=_NoGroundTruth(),
        verifier=verifier,
        audit=AuditLog(tmp_path / "audit.jsonl"),
        **kwargs,
    )


def _verify(gate, sources=SOURCES, document=DOCUMENT) -> VerificationVerdict:
    return asyncio.run(
        gate.verify(VerificationRequest(output_text=document, declared_sources=sources))
    )


def _reported_rows(verdict) -> list[Finding]:
    return [
        f
        for f in verdict.findings
        if f.check is CheckClass.ATTRIBUTION_INTEGRITY
        and (f.claim_id or "").startswith("reported-")
    ]


def _reported_events(tmp_path) -> list[dict]:
    return [
        r.payload
        for r in AuditLog(tmp_path / "audit.jsonl")
        if r.event_type is EventType.CHECK_EXECUTED and r.payload.get("tier") == "reported"
    ]


@pytest.fixture(autouse=True)
def _tier_1_on(monkeypatch):
    """Tier 2 sits inside tier 1's step, which is off by default in this release.

    Every case here but the ones in section 0 runs with tier 1 switched on.
    """
    monkeypatch.setenv(ATTRIBUTION_CHECK_ENV, "on")


# --- 0. with tier 1 off, tier 2 is never reached ----------------------------------


@pytest.mark.parametrize("switch", [True, False], ids=["tier-2-on", "tier-2-off"])
def test_with_tier_1_off_tier_2_is_never_reached(tmp_path, monkeypatch, switch) -> None:
    monkeypatch.delenv(ATTRIBUTION_CHECK_ENV)

    async def _refuse(*args, **kwargs):
        raise AssertionError("check_reported_attributions ran while tier 1 is off")

    monkeypatch.setattr(gate_module, "check_reported_attributions", _refuse)
    verifier = _stub()
    verdict = _verify(_gate(tmp_path, verifier, reported_speech=switch))
    assert verifier.calls == []
    assert [f.summary for f in verdict.findings if f.check is CheckClass.ATTRIBUTION_INTEGRITY] == [
        ATTRIBUTION_OFF_SUMMARY
    ]
    assert _reported_events(tmp_path) == []


# --- 1. the switch --------------------------------------------------------------


def test_the_switch_is_off_in_this_release() -> None:
    assert REPORTED_SPEECH_THIS_RELEASE is False


def test_switch_off_makes_no_call_and_adds_the_one_row(tmp_path) -> None:
    verifier = _stub()
    verdict = _verify(_gate(tmp_path, verifier))
    assert verifier.calls == []
    rows = [f for f in verdict.findings if f.summary == REPORTED_SPEECH_OFF_SUMMARY]
    assert len(rows) == 1
    assert rows[0].determination is Determination.NOT_APPLICABLE
    assert _reported_rows(verdict) == []
    assert [e["status"] for e in _reported_events(tmp_path)] == ["not_checked_this_release"]


def test_switch_off_with_no_sources_adds_no_row(tmp_path) -> None:
    verdict = _verify(_gate(tmp_path, _stub()), sources=None)
    assert not [f for f in verdict.findings if f.summary == REPORTED_SPEECH_OFF_SUMMARY]


def test_switch_off_with_an_empty_source_list_still_adds_the_row(tmp_path) -> None:
    verdict = _verify(_gate(tmp_path, _stub()), sources=[])
    assert [f.summary for f in verdict.findings].count(REPORTED_SPEECH_OFF_SUMMARY) == 1


def test_the_module_switch_is_read_when_the_argument_is_none(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(gate_module, "REPORTED_SPEECH_THIS_RELEASE", True)
    verifier = _stub()
    gate = _gate(tmp_path, verifier)
    assert gate.reported_speech is True
    _verify(gate)
    assert len(verifier.calls) == 1


def test_switch_on_by_the_constructor_makes_the_call(tmp_path) -> None:
    verifier = _stub()
    verdict = _verify(_gate(tmp_path, verifier, reported_speech=True))
    assert len(verifier.calls) == 1
    [row] = _reported_rows(verdict)
    assert row.determination is Determination.VERIFIED
    assert not [f for f in verdict.findings if f.summary == REPORTED_SPEECH_OFF_SUMMARY]


def test_switch_false_by_the_constructor_overrides_the_module(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(gate_module, "REPORTED_SPEECH_THIS_RELEASE", True)
    verifier = _stub()
    _verify(_gate(tmp_path, verifier, reported_speech=False))
    assert verifier.calls == []


# --- 2. the step's own try ------------------------------------------------------


def _raising(exc):
    async def _check(*_args, **_kwargs):
        raise exc

    return _check


def test_an_independence_violation_aborts_the_run(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        gate_module, "check_reported_attributions", _raising(IndependenceViolation("x"))
    )
    with pytest.raises(IndependenceViolation):
        _verify(_gate(tmp_path, _stub(), reported_speech=True))


def test_an_independence_violation_from_the_verifier_aborts_the_run(tmp_path) -> None:
    class _Proxied(StubVerifier):
        async def adjudicate(self, **_kwargs):
            raise IndependenceViolation("proxied")

    with pytest.raises(IndependenceViolation):
        _verify(_gate(tmp_path, _Proxied(), reported_speech=True))


def test_a_runtime_error_gives_the_row_and_the_run_goes_on(tmp_path, monkeypatch) -> None:
    secret = "SOURCE-FRAGMENT-IN-THE-ERROR"
    monkeypatch.setattr(
        gate_module, "check_reported_attributions", _raising(RuntimeError(secret))
    )
    verdict = _verify(_gate(tmp_path, _stub(), reported_speech=True))
    [row] = [f for f in verdict.findings if f.summary.startswith("reported speech checking failed")]
    assert row.determination is Determination.UNVERIFIED
    assert secret not in row.summary + row.basis
    # Tier 1's summary still comes, with the not-covered text that names reported speech.
    [tier1] = [f for f in verdict.findings if f.summary.startswith("attribution: ")]
    assert tier1.basis.endswith(ATTRIBUTION_NOT_COVERED)
    events = _reported_events(tmp_path)
    assert events == [
        {"check": "attribution_integrity", "tier": "reported", "status": "error", "error": "RuntimeError"}
    ]
    assert CheckClass.ATTRIBUTION_INTEGRITY in verdict.checks_not_run


# --- 3. budget ------------------------------------------------------------------


def test_the_budget_values() -> None:
    assert REPORTED_SPEECH_MAX_CALLS_CLI == 50
    assert REPORTED_SPEECH_MAX_CALLS_MCP == 10


def _many_claims(n: int) -> tuple[str, list[DeclaredSourceText]]:
    names = [f"Alex Name{chr(65 + i // 26)}{chr(97 + i % 26)}" for i in range(n)]
    document = " ".join(f"{name} said the rollout was quick." for name in names) + "\n"
    text = " ".join(f"{name.split()[1]} said the rollout was quick." for name in names)
    return document, [DeclaredSourceText(ref="https://e.org/a (kind: article)", text=text)]


def test_a_gate_built_with_no_budget_gets_the_mcp_value(tmp_path) -> None:
    document, sources = _many_claims(REPORTED_SPEECH_MAX_CALLS_MCP + 2)
    verifier = _stub()
    verdict = _verify(_gate(tmp_path, verifier, reported_speech=True), sources, document)
    assert len(verifier.calls) == REPORTED_SPEECH_MAX_CALLS_MCP
    stopped = [f for f in _reported_rows(verdict) if "call budget" in f.summary]
    assert len(stopped) == 2


def test_the_budget_argument_is_passed_through(tmp_path) -> None:
    document, sources = _many_claims(5)
    verifier = _stub()
    _verify(
        _gate(tmp_path, verifier, reported_speech=True, reported_max_calls=3), sources, document
    )
    assert len(verifier.calls) == 3


# --- 4. the cap for a verifier that was not measured ----------------------------


def test_a_flag_from_an_unmeasured_verifier_reads_unverified(tmp_path) -> None:
    assert gate_module.REPORTED_SPEECH_MEASURED_VERIFIER is None
    verdict = _verify(_gate(tmp_path, _stub("ALTERED"), reported_speech=True))
    [row] = _reported_rows(verdict)
    assert row.determination is Determination.UNVERIFIED
    assert row.severity is None
    assert REPORTED_SPEECH_UNMEASURED in row.summary
    assert REPORTED_SPEECH_UNMEASURED in row.basis
    assert row.model_notes == "r"
    assert row.attribution is not None and row.attribution.outcome is None
    assert verdict.status is not GateStatus.BLOCKED
    [event] = _reported_events(tmp_path)
    assert (event["flagged"], event["capped"], event["altered"]) == (0, 1, 1)


def test_a_flag_from_the_measured_verifier_stays_a_warning(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        gate_module,
        "REPORTED_SPEECH_MEASURED_VERIFIER",
        {"provider": "stub", "model": "stub-v0", "settings": "temperature 0"},
    )
    verdict = _verify(_gate(tmp_path, _stub("OTHER_VOICE"), reported_speech=True))
    [row] = _reported_rows(verdict)
    assert row.determination is Determination.FLAGGED
    assert row.severity is Severity.WARNING
    assert REPORTED_SPEECH_UNMEASURED not in row.summary


def test_another_model_of_the_measured_provider_is_capped(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        gate_module,
        "REPORTED_SPEECH_MEASURED_VERIFIER",
        {"provider": "stub", "model": "another-model", "settings": "temperature 0"},
    )
    verdict = _verify(_gate(tmp_path, _stub("ALTERED"), reported_speech=True))
    [row] = _reported_rows(verdict)
    assert row.determination is Determination.UNVERIFIED


def test_a_credited_answer_is_not_touched_by_the_cap(tmp_path) -> None:
    verdict = _verify(_gate(tmp_path, _stub("CREDITED"), reported_speech=True))
    [row] = _reported_rows(verdict)
    assert row.determination is Determination.VERIFIED
    assert REPORTED_SPEECH_UNMEASURED not in row.summary


# --- 5. audit, summary and disclosure -------------------------------------------


def test_the_audit_holds_counts_and_no_text(tmp_path) -> None:
    verdict = _verify(_gate(tmp_path, _stub("CREDITED"), reported_speech=True))
    [event] = _reported_events(tmp_path)
    assert event["status"] == "ok"
    assert event["named"] == 1 and event["sent"] == 1 and event["credited"] == 1
    assert event["verifier"] == "stub" and event["model"] == "stub-v0"
    assert "answered_by" in event
    raw = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert PLANTED not in raw
    assert "clinic" not in raw
    # Every count is an int; no free text but the verifier's name.
    for key, value in event.items():
        if key not in ("check", "tier", "status", "verifier", "model", "answered_by"):
            assert isinstance(value, int), key
    assert verdict.status is not None


def test_sent_counts_the_verifier_calls(tmp_path) -> None:
    document, sources = _many_claims(4)
    verifier = _stub("not-a-label")
    _verify(_gate(tmp_path, verifier, reported_speech=True), sources, document)
    [event] = _reported_events(tmp_path)
    assert event["sent"] == len(verifier.calls) == 4
    assert event["no_label"] == 4


def test_with_tier_2_run_the_summary_replaces_the_not_covered_text(tmp_path) -> None:
    verdict = _verify(_gate(tmp_path, _stub(), reported_speech=True))
    [tier1] = [f for f in verdict.findings if f.summary.startswith("attribution: ")]
    assert tier1.basis.endswith(ATTRIBUTION_NOT_COVERED_BESIDE_REPORTED)
    assert "reported speech;" not in tier1.basis
    [summary] = [f for f in verdict.findings if f.summary.endswith(" named claims checked")]
    assert summary.summary == "reported speech: 1 of 1 named claims checked"
    assert summary.basis.endswith(REPORTED_SPEECH_NOT_COVERED)
    for limit in ("pronoun", "several sentences", "spelled another way", "`speaker:`", "other speakers' turns"):
        assert limit in summary.basis, limit


def test_with_the_switch_off_the_not_covered_text_stays(tmp_path) -> None:
    verdict = _verify(_gate(tmp_path, _stub()))
    [tier1] = [f for f in verdict.findings if f.summary.startswith("attribution: ")]
    assert tier1.basis.endswith(ATTRIBUTION_NOT_COVERED)
    assert "reported speech;" in ATTRIBUTION_NOT_COVERED


def test_the_clause_is_the_owners_word_for_word() -> None:
    assert REPORTED_SPEECH_CLAUSE == OWNERS_CLAUSE


def _local(monkeypatch) -> local_verifier.LocalOpenAIVerifier:
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_URL", "http://127.0.0.1:8080/v1")
    monkeypatch.setenv("BEACON_LOCAL_VERIFIER_MODEL", "local-model-1")
    return local_verifier.LocalOpenAIVerifier()


def _cloud(monkeypatch) -> AnthropicVerifier:
    monkeypatch.setenv("BEACON_NETWORK", "on")
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    monkeypatch.setenv("BEACON_VERIFIER_API_KEY", "sk-test")
    return AnthropicVerifier(tier=ModelTier.REASONING)


@pytest.mark.parametrize("build", [_local, _cloud], ids=["local", "anthropic"])
def test_the_clause_is_present_only_with_the_switch_on(monkeypatch, build) -> None:
    verifier = build(monkeypatch)
    off = model_statement(verifier)["statement"]
    explicit_off = model_statement(verifier, reported_speech=False)["statement"]
    on = model_statement(verifier, reported_speech=True)["statement"]
    assert OWNERS_CLAUSE not in off
    assert off == explicit_off
    assert OWNERS_CLAUSE in on
    assert on.replace(OWNERS_CLAUSE, "") == off
    monkeypatch.setattr(gate_module, "REPORTED_SPEECH_THIS_RELEASE", True)
    assert model_statement(verifier)["statement"] == on


def test_the_local_clause_follows_the_address_it_names(monkeypatch) -> None:
    on = model_statement(_local(monkeypatch), reported_speech=True)["statement"]
    assert "first hop" + OWNERS_CLAUSE in on


def test_a_statement_that_sends_nothing_gains_no_clause(monkeypatch) -> None:
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    monkeypatch.delenv("BEACON_NETWORK", raising=False)
    verifier = AnthropicVerifier(tier=ModelTier.REASONING)
    assert OWNERS_CLAUSE not in model_statement(verifier, reported_speech=True)["statement"]


#: The accusing-term lexicon, as `tests/test_holding_not_checked_this_release.py`
#: holds it. That file is read as text below, so a change there fails here.
_LEXICON_PATTERN = (
    r"mischaracteri[sz]|misrepresent|misstat|misquot|overstat|overbroad|over-broad|contradict|not support|n't support"
    r"|unsupported|incorrect|inaccura|misleading|erroneous|\bwrong\b"
)


def test_the_off_strings_carry_no_accusing_term() -> None:
    import re
    from pathlib import Path

    holding = (
        Path(__file__).parent / "test_holding_not_checked_this_release.py"
    ).read_text(encoding="utf-8")
    for part in _LEXICON_PATTERN.split("|"):
        assert part in holding, part
    lexicon = re.compile(_LEXICON_PATTERN, re.IGNORECASE)
    for text in (
        gate_module.REPORTED_SPEECH_OFF_SUMMARY,
        gate_module.REPORTED_SPEECH_OFF_BASIS,
        "reported speech: not checked in this release",
        REPORTED_SPEECH_UNMEASURED,
        gate_module.REPORTED_SPEECH_UNMEASURED_BASIS,
    ):
        assert not lexicon.search(text), text
    # Positive control, same pattern.
    assert lexicon.search("the brief misstates the holding")


# --- 8. the CLI -----------------------------------------------------------------


def _run_cli(tmp_path, monkeypatch, capsys, verdict, *, on: bool) -> tuple[dict, str]:
    seen: dict = {}

    class _Gate:
        reported_speech = on

        def __init__(self, **kwargs):
            seen.update(kwargs)

        async def verify(self, _request):
            return verdict

    monkeypatch.setattr(cli, "SubmissionGate", _Gate)
    monkeypatch.setattr(cli, "CourtListenerSource", lambda **_: None)
    monkeypatch.setattr(cli, "_verifier", lambda: None)
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    brief = tmp_path / "brief.txt"
    brief.write_text("Brown v. Board of Education, 347 U.S. 483.", encoding="utf-8")
    capsys.readouterr()
    asyncio.run(cli.check(brief, "wawd", None))
    return seen, capsys.readouterr().out


def _verdict(findings) -> VerificationVerdict:
    return VerificationVerdict(
        status=VerificationVerdict.status_for(findings), findings=findings, audit_event_id="e"
    )


def test_the_cli_passes_its_budget(tmp_path, monkeypatch, capsys) -> None:
    seen, _ = _run_cli(tmp_path, monkeypatch, capsys, _verdict([]), on=False)
    assert seen["reported_max_calls"] == REPORTED_SPEECH_MAX_CALLS_CLI
    assert "reported_speech" not in seen


def test_the_cli_line_with_the_switch_off(tmp_path, monkeypatch, capsys) -> None:
    _, out = _run_cli(tmp_path, monkeypatch, capsys, _verdict([]), on=False)
    assert "reported speech: not checked in this release" in out


def test_the_cli_line_with_the_switch_on(tmp_path, monkeypatch, capsys) -> None:
    summary = Finding(
        check=CheckClass.ATTRIBUTION_INTEGRITY,
        determination=Determination.NOT_APPLICABLE,
        reached=False,
        summary="reported speech: 2 of 3 named claims checked",
        basis="b",
    )
    _, out = _run_cli(tmp_path, monkeypatch, capsys, _verdict([summary]), on=True)
    lines = [line.strip() for line in out.splitlines()]
    assert lines.count("reported speech: 2 of 3 named claims checked") >= 1
    assert "reported speech: not checked in this release" not in out


def test_the_line_names_a_failed_run_and_a_run_with_no_sources() -> None:
    failed = Finding(
        check=CheckClass.ATTRIBUTION_INTEGRITY,
        determination=Determination.UNVERIFIED,
        reached=False,
        summary="reported speech checking failed (RuntimeError)",
        basis="b",
    )
    assert reported_speech_line(_verdict([failed]), True) == "reported speech: checking failed"
    assert reported_speech_line(_verdict([]), True) == (
        "reported speech: not checked (this file declares no sources)"
    )


def test_a_real_gate_feeds_the_line(tmp_path) -> None:
    gate = _gate(tmp_path, _stub(), reported_speech=True)
    verdict = _verify(gate)
    assert reported_speech_line(verdict, gate.reported_speech) == (
        "reported speech: 1 of 1 named claims checked"
    )
    off = _gate(tmp_path, _stub())
    assert reported_speech_line(_verify(off), off.reported_speech) == (
        "reported speech: not checked in this release"
    )


def test_json_round_trip_of_the_event_is_counts_only(tmp_path) -> None:
    _verify(_gate(tmp_path, _stub("ABSENT"), reported_speech=True))
    [event] = _reported_events(tmp_path)
    assert json.loads(json.dumps(event))["absent"] == 1
