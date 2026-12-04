"""A reasoning check run with no model key is reported as NOT CHECKED — before it runs.

Gap 4 and gap 2 (A), the project owner's rulings 2026-10-03 (an internal record
`an internal record` §1 and §3, accepted by a project session
with GA-1 and GA-2 in `an internal record`).

Before this, one cause read two ways: the CLI said "produced no finding at all" (the
silence lane) and MCP said "failed to complete" (the exception lane). Neither named it.

🔑 BOTH DIRECTIONS are pinned, because the hazard runs both ways:
  - no key  -> the NOT CHECKED line, and the check is never called;
  - a key present and the check raising -> still "failed to complete". A real failure
    must never be relabeled as a configuration problem, which is what keying the lane
    on exception text would do.

Nothing here reaches a network: every check's `run` is replaced, the ground truth is a
placeholder no check touches, and the "key" is a fake value no client is built from.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

import pytest

from beacon import cli, netpolicy
from beacon.checks.base import CheckResult
from beacon.gate import (
    NOT_CHECKED_NO_KEY_BASIS,
    SubmissionGate,
    default_registry,
    not_checked_no_key_summary,
)
from beacon.groundtruth.courtlistener import GroundTruthSource
from beacon.provenance import AuditLog
from beacon.schema import CheckClass, Determination, Finding, GateStatus, VerificationRequest, check_label
from beacon.verifier.base import AnthropicVerifier, ModelTier, StubVerifier

KEY = "BEACON_VERIFIER_API_KEY"
REASONING = (CheckClass.HOLDING_MISREPRESENTATION, CheckClass.ADVERSE_AUTHORITY_OMISSION)
# M1 launch scope (2026-10-07): the holding check is NOT CHECKED in the release and
# reads the release row, with or without a key (its lane is tested before this one).
# The no-key lane now carries the reasoning checks that still run in the release.
from beacon.gate import NOT_CHECKED_THIS_RELEASE, not_checked_this_release_summary  # noqa: E402


@pytest.fixture(autouse=True)
def _beacon_network_on(monkeypatch):
    """This file drives the no-key lane; keep its START behaviour."""
    monkeypatch.setenv("BEACON_NETWORK", "on")


NO_KEY_LANE = tuple(c for c in REASONING if c not in NOT_CHECKED_THIS_RELEASE)
BRIEF = "The rule is settled. See Jones v. Buchanan, 325 F.3d 520, 527 (4th Cir. 2003)."


class _NoGroundTruth(GroundTruthSource):
    """Placeholder ground truth. Every check's `run` is replaced, so nothing resolves
    through it; if anything tries, it fails loudly rather than reaching a network."""

    name = "test-placeholder"

    async def resolve(self, citation, **kwargs):
        raise AssertionError("no check should resolve in this test")


def _registry(*, raise_in_reasoning: bool = False, silent: CheckClass | None = None):
    """The real arena, with every check's `run` replaced. Returns (registry, calls)."""
    registry = default_registry()
    calls: list[CheckClass] = []
    for check in registry.all():
        cls = check.check_class

        async def run(claims, ctx, _cls=cls):
            calls.append(_cls)
            if _cls is silent:
                return CheckResult.of([])
            if _cls in REASONING and raise_in_reasoning:
                raise RuntimeError("injected failure")
            return CheckResult.of([Finding(
                check=_cls, determination=Determination.NOT_APPLICABLE,
                summary=f"{_cls}: nothing to examine", basis="test stub",
            )])

        check.run = run
    return registry, calls


def _verify(registry, verifier, checks=None):
    async def go():
        with tempfile.TemporaryDirectory() as d:
            gate = SubmissionGate(
                registry=registry,
                ground_truth=_NoGroundTruth(),
                verifier=verifier,
                audit=AuditLog(Path(d) / "a.jsonl"),
            )
            return await gate.verify(VerificationRequest(output_text=BRIEF, checks=checks))

    return asyncio.run(go())


def _for(verdict, cls):
    return [f for f in verdict.findings if f.check is cls]


# --- (i) no key: the line, and the check is never called ---------------------


def test_no_key_reports_NOT_CHECKED_and_never_calls_the_check(monkeypatch) -> None:
    monkeypatch.delenv(KEY, raising=False)
    registry, calls = _registry()
    verdict = _verify(registry, AnthropicVerifier(tier=ModelTier.REASONING))
    for cls in NOT_CHECKED_THIS_RELEASE:
        assert [f.summary for f in _for(verdict, cls)] == [not_checked_this_release_summary(cls)]
        assert cls not in calls
    for cls in NO_KEY_LANE:
        rows = _for(verdict, cls)
        assert len(rows) == 1, rows
        assert rows[0].determination is Determination.UNVERIFIED
        assert rows[0].summary == (
            f"{check_label(cls)} was NOT CHECKED: it needs a model API key, and none is configured"
        )
        assert rows[0].basis == NOT_CHECKED_NO_KEY_BASIS
        assert cls not in calls, f"{cls} ran with no key"
        # GA-1: exactly once, so the silence lane did not also fire for it
        assert verdict.checks_not_run.count(cls) == 1
        assert not any("produced no finding at all" in f.summary for f in rows)
    assert verdict.status is GateStatus.WARNING


# --- (ii) a key present and a raise: still "failed to complete" -------------


def test_a_failure_with_a_key_present_is_still_a_failure(monkeypatch) -> None:
    monkeypatch.setenv(KEY, "test-not-a-real-key")
    registry, calls = _registry(raise_in_reasoning=True)
    verdict = _verify(registry, AnthropicVerifier(tier=ModelTier.REASONING))
    for cls in NO_KEY_LANE:
        assert cls in calls, f"{cls} did not run with a key present"
        rows = _for(verdict, cls)
        assert [f.summary for f in rows] == [f"Check {check_label(cls)} failed to complete"]
        assert not any("NOT CHECKED: it needs" in f.summary for f in verdict.findings)


# --- (iii) a verifier with no credential concept is unchanged ----------------


def test_a_stub_verifier_has_no_credential_to_miss(monkeypatch) -> None:
    monkeypatch.delenv(KEY, raising=False)
    assert StubVerifier().credential_missing() is None
    registry, calls = _registry()
    verdict = _verify(registry, StubVerifier())
    assert set(NO_KEY_LANE) <= set(calls)
    assert not any("NOT CHECKED: it needs" in f.summary for f in verdict.findings)


def test_the_credential_check_reads_the_environment_only(monkeypatch) -> None:
    monkeypatch.delenv(KEY, raising=False)
    v = AnthropicVerifier(tier=ModelTier.REASONING)
    assert v.credential_missing() == KEY
    assert v._client is None, "the probe built a client"
    monkeypatch.setenv(KEY, "test-not-a-real-key")
    assert v.credential_missing() is None
    assert v._client is None


# --- (iv) a fixed-form check still runs under a no-key verifier --------------


def test_fixed_form_checks_still_run_with_no_key(monkeypatch) -> None:
    monkeypatch.delenv(KEY, raising=False)
    registry, calls = _registry()
    _verify(registry, AnthropicVerifier(tier=ModelTier.REASONING))
    ran = {c for c in calls}
    assert ran == {c.check_class for c in registry.all() if c.tier is not ModelTier.REASONING}
    assert ran, "no fixed-form check in the arena"


# --- GA-1: the silence lane still fires for any OTHER unheard check ----------


def test_the_silence_lane_still_fires_for_another_check(monkeypatch) -> None:
    monkeypatch.delenv(KEY, raising=False)
    registry, _ = _registry(silent=CheckClass.QUOTE_INTEGRITY)
    verdict = _verify(registry, AnthropicVerifier(tier=ModelTier.REASONING))
    rows = _for(verdict, CheckClass.QUOTE_INTEGRITY)
    assert [f.summary for f in rows] == [f"Check {check_label(CheckClass.QUOTE_INTEGRITY)} produced no finding at all"]
    assert verdict.checks_not_run.count(CheckClass.QUOTE_INTEGRITY) == 1


# --- (v) gap 2 (A): the headline line, when and only when ---------------------


def test_the_headline_names_the_NOT_CHECKED_checks(monkeypatch) -> None:
    monkeypatch.delenv(KEY, raising=False)
    registry, _ = _registry()
    verdict = _verify(registry, AnthropicVerifier(tier=ModelTier.REASONING))
    line = cli.not_checked_no_key_line(verdict)
    names = [check_label(f.check) for f in verdict.findings if f.check in NO_KEY_LANE]
    verb = "it needs" if len(names) == 1 else "they need"
    assert line == (
        f"NOT CHECKED: {', '.join(names)} — {verb} a model API key, and none is configured."
    )
    assert not any(str(c) in line for c in NO_KEY_LANE), "a raw key in a line a person reads"


def test_no_headline_line_when_a_keyed_check_fails(monkeypatch) -> None:
    monkeypatch.setenv(KEY, "test-not-a-real-key")
    registry, _ = _registry(raise_in_reasoning=True)
    verdict = _verify(registry, AnthropicVerifier(tier=ModelTier.REASONING))
    assert cli.not_checked_no_key_line(verdict) is None


def test_the_headline_and_the_gate_share_one_phrase() -> None:
    for cls in REASONING:
        assert not_checked_no_key_summary(cls).startswith(f"{check_label(cls)} was NOT CHECKED: ")


# --- G3: the CLI's no-key request is exactly five checks ---------------------


def test_the_cli_no_key_request_names_exactly_five_checks(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv(KEY, raising=False)
    brief = tmp_path / "b.md"
    brief.write_text(BRIEF, encoding="utf-8")
    seen: dict = {}

    class _Stop(Exception):
        pass

    async def capture(self, request):
        seen["checks"] = request.checks
        seen["verifier"] = self._verifier
        raise _Stop

    monkeypatch.setattr(SubmissionGate, "verify", capture)
    monkeypatch.setattr(cli, "shipped_source", lambda *a, **k: (_NoGroundTruth(), {"statement": ""}))
    with pytest.raises(_Stop):
        asyncio.run(cli.check(brief, None, None))
    assert seen["checks"] == [
        CheckClass.CITATION_EXISTENCE,
        CheckClass.QUOTE_INTEGRITY,
        CheckClass.CITATION_DATE,
        CheckClass.HOLDING_MISREPRESENTATION,
        CheckClass.ADVERSE_AUTHORITY_OMISSION,
    ]
    assert seen["verifier"].credential_missing() == netpolicy.NO_MODEL
