"""The CLI prints a mark beside every finding. Before 2026-09-24 the mark map was built
inline with four of the five Determination members, so a VERIFIED_WITH_MISMATCH finding
(emitted by citation_existence.py whenever a cited case name disagrees) crashed
`beacon check` with a KeyError."""

from __future__ import annotations

import asyncio

from beacon import cli
from beacon.schema import (
    CheckClass,
    Determination,
    Finding,
    GateStatus,
    Severity,
    VerificationVerdict,
)


def test_the_mark_map_covers_every_determination():
    """The guard EXIT_CODES already has. A new Determination with no mark fails here,
    not in a user's terminal."""
    assert set(cli.MARKS) == set(Determination), sorted(set(Determination) - set(cli.MARKS), key=str)


def _run_cli(tmp_path, monkeypatch, capsys, verdict) -> tuple[int, str]:
    class _Gate:
        def __init__(self, **_):
            pass

        async def verify(self, _request):
            return verdict

    monkeypatch.setattr(cli, "SubmissionGate", _Gate)
    monkeypatch.setattr(cli, "CourtListenerSource", lambda **_: None)
    monkeypatch.setattr(cli, "_verifier", lambda: None)
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    brief = tmp_path / "brief.txt"
    brief.write_text("Brown v. Board of Education, 347 U.S. 483.", encoding="utf-8")
    capsys.readouterr()
    code = asyncio.run(cli.check(brief, "wawd", None))
    return code, capsys.readouterr().out


def test_a_name_mismatch_prints_rather_than_crashing(tmp_path, monkeypatch, capsys):
    """The shape citation_existence.py emits: VERIFIED_WITH_MISMATCH at WARNING."""
    finding = Finding(
        check=CheckClass.CITATION_EXISTENCE,
        claim_id="c1",
        determination=Determination.VERIFIED_WITH_MISMATCH,
        severity=Severity.WARNING,
        summary="347 U.S. 483 resolves, but the brief names a different case",
        basis="The citation resolves to Brown v. Board of Education; the brief says Brown v. Topeka.",
    )
    verdict = VerificationVerdict(
        status=VerificationVerdict.status_for([finding]), findings=[finding], audit_event_id="evt-m"
    )
    code, out = _run_cli(tmp_path, monkeypatch, capsys, verdict)
    assert "MISMATCH" in out and finding.summary in out
    assert "audit event: evt-m" in out, "the run must reach the end of its output"
    assert code == cli.EXIT_CODES[verdict.status]
    assert verdict.status is GateStatus.WARNING and code != 0
