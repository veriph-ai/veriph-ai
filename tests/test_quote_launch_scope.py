"""Launch scope for the quote check: a miss is never judged this release.

A miss can take nine paths through `QuoteIntegrityCheck.run`. With `accuse=True` each one
says something different, and the difference tells a reader which verdict the check
reached. With the default (`accuse=False`) every path must produce the SAME row, so the
row carries no verdict. This file checks both halves:

- `accuse=True`: each scenario reaches the path it names. Without this, a scenario that
  drifted onto a different path would still pass the identity test below.
- `accuse=False`: the row is the same on every path, in the finding, the CLI lines, the
  MCP view, the gate status and the audit counts. Only the citation and the excerpt vary.

Red at the base commit: there `QuoteIntegrityCheck()` takes no argument, so `_check`
falls back to it and the base behaviour runs. The identity test then fails on the
path-specific rows. That is the failure this file exists to detect.

⚠️ The audit half recomputes the counts `gate.py` writes (`findings`, `flagged`,
`blocking`) over the row. It does not run the gate.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_nameless_identity_ambiguous as NI  # noqa: E402
import test_quote_absence_evidence as AE  # noqa: E402
import test_quote_abstention_policy as AP  # noqa: E402
import test_unconfirmed_identity_quote_accusation as UI  # noqa: E402

import beacon.checks.quote_integrity as Q  # noqa: E402
from beacon.groundtruth.courtlistener import Resolution  # noqa: E402
from beacon.cli import MARKS  # noqa: E402
from beacon.mcp_server import _render  # noqa: E402
from beacon.schema import (  # noqa: E402
    Authority,
    Determination,
    GateStatus,

    Severity,
    VerificationVerdict,
)

_REAL = Q.QuoteIntegrityCheck


def _check(accuse: bool):
    try:
        return _REAL(accuse=accuse)
    except TypeError:  # the base commit: no `accuse` argument
        return _REAL()


@pytest.fixture
def use(monkeypatch):
    """Point every fixture module at a check built with the given `accuse`."""

    def _set(accuse: bool):
        for mod in (NI, AE, AP, UI):
            monkeypatch.setattr(mod, "QuoteIntegrityCheck", lambda **_k: _check(accuse))

    return _set


# ── the nine scenarios ───────────────────────────────────────────────────────────────
# Each returns (findings for the claim under test, the citation, the quotation), and
# names the marker its path writes when `accuse=True`.

def _absence_blocked(_tmp):
    r = Resolution(found=True, full_text="Affirmed." * 20, opinion_type="010combined")
    return AE._run(r), "630 F.3d 952", AE.QUOTE


def _nf_flagged(_tmp):
    r = Resolution(
        found=True, full_text=AE.FULL_OPINION, opinion_type="010combined",
        authority=Authority(citation="630 F.3d 952", case_name="Destfino v. Reiswig",
                            retrieved_from="test"),
    )
    return AE._run_with_coverage(r), "630 F.3d 952", AE.QUOTE


def _name_unconfirmed(_tmp):
    return UI._run(confirmed=False, quote=UI.ABSENT), "630 F.3d 952", UI.ABSENT


def _identity_ambiguous(tmp):
    store = NI._store(tmp, NI.PAGE, 762925, sibling=True)
    return NI._quote(store, NI.ABSENT_QUOTE, [NI.CITATION]), NI.CITATION, NI.ABSENT_QUOTE


def _only(findings, cid="c1"):
    return [f for f in findings if f.claim_id == cid]


#: Long enough to reach NEAR_MISS: the aligned window is the quotation plus 40
#: characters, so a short quotation with a two-word change scores under the 0.85 ratio
#: and lands on NOT_FOUND (the path-reach test caught that on the first draft).
_LONG_PASSAGE = (
    "a party seeking a continuance must show that the delay was necessary to secure "
    "evidence material to the defense and that diligent efforts to obtain that evidence "
    "were made before the scheduled trial date"
)


def _nm_flagged(_tmp):
    q = _LONG_PASSAGE.replace("diligent", "reasonable").replace("necessary", "essential")
    opinion = f"{AP.OPINION_A} {_LONG_PASSAGE} {AP._FILLER}"
    f = AP._run([AP._coverage_claim(), AP._claim("c1", q, ["111 F.3d 1"])],
                {"111 F.3d 1": opinion})
    return _only(f), "111 F.3d 1", q


def _cond2(_tmp):
    f = AP._run(*AP._sibling_scenario())
    return [x for x in _only(f) if "222 F.3d 2" in x.summary], "222 F.3d 2", AP.COVERED


def _cond3(_tmp):
    q = "the court so held"
    f = AP._run([AP._coverage_claim(), AP._claim("c1", q, ["111 F.3d 1"])],
                {"111 F.3d 1": AP.OPINION_A})
    return _only(f), "111 F.3d 1", q


def _cond4(_tmp):
    q = AP.COVERED.replace("denying", "granting")
    f = AP._run([AP._coverage_claim(), AP._claim("c1", q, ["111 F.3d 1"])],
                {"111 F.3d 1": AP.OPINION_A})
    return _only(f), "111 F.3d 1", q


def _cond5(_tmp):
    f = AP._run(*AP._string_cite_scenario())
    return [x for x in _only(f) if "222 F.3d 2" in x.summary], "222 F.3d 2", AP.FABRICATED


#: (path name, scenario, what the path writes when it accuses or withholds)
PATHS = [
    ("absence_blocked", _absence_blocked, lambda f: "source text insufficient" in f.summary),
    ("nf_flagged", _nf_flagged,
     lambda f: f.determination is Determination.FLAGGED and "not found" in f.summary),
    ("nm_flagged", _nm_flagged,
     lambda f: f.determination is Determination.FLAGGED and "misquotes" in f.summary),
    ("name_unconfirmed", _name_unconfirmed, lambda f: "ONLY ONE PARTY" in f.basis),
    ("identity_ambiguous", _identity_ambiguous, lambda f: "GIVES NO CASE NAME" in f.basis),
    ("cond2", _cond2, lambda f: "[sibling_verified_this_quotation]" in f.summary),
    ("cond3", _cond3, lambda f: "[not_a_quotation]" in f.summary),
    ("cond4", _cond4, lambda f: "[transcription_delta]" in f.summary),
    ("cond5", _cond5, lambda f: "[not_attached]" in f.summary),
]


def _one(findings):
    assert len(findings) == 1, [f.summary for f in findings]
    return findings[0]


@pytest.mark.parametrize("name,scenario,marker", PATHS, ids=[p[0] for p in PATHS])
def test_with_accuse_each_scenario_reaches_its_path(name, scenario, marker, use, tmp_path):
    use(True)
    findings, _cit, _q = scenario(tmp_path)
    assert any(marker(f) for f in findings), (name, [f.summary for f in findings])


def _shown(q: str) -> str:
    return q if len(q) <= 70 else q[:67] + "…"


def _neutral(f, citation: str, quote: str) -> dict:
    """The row with its two row-specific values replaced, so rows from different
    scenarios can be compared field by field."""
    d = f.model_dump(mode="json")
    d.pop("claim_id", None)
    d.pop("checked_against", None)  # the authority, which varies by fixture
    d["summary"] = d["summary"].replace(citation, "<CIT>").replace(_shown(quote), "<Q>")
    if d["about_citation"] == citation:
        d["about_citation"] = "<CIT>"
    return d


def _views(f, citation, quote):
    """What a reader sees of the row: finding, CLI lines, MCP view, status, audit counts."""
    cli = (f"{MARKS[f.determination]} {f.summary}\n            {f.basis}"
           .replace(citation, "<CIT>").replace(_shown(quote), "<Q>"))
    verdict = VerificationVerdict(
        status=VerificationVerdict.status_for([f]), findings=[f], audit_event_id="t"
    )
    mcp = [
        {k: v for k, v in view.items() if k not in ("claim_id", "checked_against")}
        for view in _render(verdict)["findings"]
    ]
    for view in mcp:
        view["summary"] = view["summary"].replace(citation, "<CIT>").replace(_shown(quote), "<Q>")
    audit = {
        "findings": 1,
        "flagged": int(f.determination is Determination.FLAGGED),
        "blocking": int(f.determination is Determination.FLAGGED
                        and f.severity is Severity.BLOCKING),
    }
    return {
        "finding": _neutral(f, citation, quote),
        "cli": cli,
        "mcp": mcp,
        "status": str(verdict.status),
        "audit": audit,
    }


#: The one path whose launch-scope row differs, and why (decisions 2026-12-06, "Word write-back
#: finding 8", option 1). On `cond2` the same quotation verified under another
#: citation in the passage, so the row carries the `[sibling_verified_this_quotation]` tag and
#: one more sentence of basis. The tag states a fact the same output already shows (that
#: citation's VERIFIED row), not a verdict on this pairing, so the row still says nothing about
#: whether the quotation is accurate. Without the tag the Word copy read a confirmed quotation
#: UNVERIFIED (finding 8). Every other path still gives the same row.
SAME_ROW_EXCEPT = {"cond2"}


def test_without_accuse_every_path_gives_the_same_row(use, tmp_path):
    use(False)
    seen = {}
    for name, scenario, _m in PATHS:
        findings, citation, quote = scenario(tmp_path / name)
        f = _one(findings)
        seen[name] = _views(f, citation, quote)
    first = seen["absence_blocked"]
    differs = {n: v for n, v in seen.items() if v != first and n not in SAME_ROW_EXCEPT}
    assert not differs, {n: v["finding"]["summary"] for n, v in differs.items()}
    # The exception differs only by the tag and the added basis sentence.
    tagged = seen["cond2"]["finding"]
    assert tagged["summary"] == first["finding"]["summary"].replace(
        " not verified: ", f" not verified [{Q.AbstentionKind.SIBLING_VERIFIED_THIS_QUOTATION}]: ")
    assert tagged["basis"] == first["finding"]["basis"] + Q.SIBLING_VERIFIED_MISS_BASIS
    assert {k: v for k, v in tagged.items() if k not in ("summary", "basis")} == {
        k: v for k, v in first["finding"].items() if k not in ("summary", "basis")}
    assert {k: v for k, v in seen["cond2"].items() if k not in ("finding", "cli", "mcp")} == {
        k: v for k, v in first.items() if k not in ("finding", "cli", "mcp")}
    assert first["status"] == str(GateStatus.WARNING)
    assert first["audit"] == {"findings": 1, "flagged": 0, "blocking": 0}
    assert first["finding"]["determination"] == str(Determination.UNVERIFIED)
    assert first["finding"]["severity"] is None


def test_the_row_text_is_the_ruled_text(use, tmp_path):
    use(False)
    findings, citation, quote = _nf_flagged(tmp_path)
    f = _one(findings)
    assert f.summary == f"Quotation from {citation} not verified: “{_shown(quote)}”"
    assert f.basis == Q.NOT_ACCUSED_BASIS
    assert f.quote_note is None


def test_accusation_is_off_by_default():
    """Pins the release default. Changing it is a ruling, not a refactor."""
    assert Q.QUOTE_ACCUSATIONS_THIS_RELEASE is False
    assert _REAL().accuse is False
    assert Q._NOT_ACCUSED_TIERS == Q._ABSENCE_TIERS


def test_the_registered_check_uses_the_default():
    """The gate registers `QuoteIntegrityCheck()`, so the CLI and MCP paths get the default."""
    from beacon.gate import default_registry

    checks = [c for c in default_registry()._checks.values() if isinstance(c, _REAL)]
    assert len(checks) == 1 and checks[0].accuse is False
