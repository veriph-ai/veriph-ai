"""The three dry-run wording rules.

1. Mode words: every finding shows DECIDE, FLAG or UNREACHED, and UNREACHED rows carry their
   own label, apart from rows the check reached and did not confirm.
2. Neutral labels wherever a person reads; raw check keys only in the machine-readable block.
3. The record opens with STATUS and its one-line reason, the same text the CLI prints.

Scope was WORDING ONLY. `reached` is display data: no status reads it. An invariance run
is the evidence that no verdict moved; these tests pin the wording.
"""

from __future__ import annotations

import ast
import os
import pathlib
import re

import pytest

from beacon import cli
from beacon.schema import (
    CHECK_LABELS,
    Authority,
    CheckClass,
    Determination,
    Finding,
    FindingMode,
    Severity,
    GateStatus,
    VerificationVerdict,
)
from beacon.verification_record import (
    SKELETON_MACHINE_READABLE,
    SKELETON_MODES,
    SKELETON_NO_SEARCH,
    STATUS_LEADS,
    _mode_label,
    status_line,
    status_reason,
)

from test_verification_record_export import _chain, _findings, CORR, DIGEST  # noqa: F401
from test_record_cli import IDS, _doc, snap_store  # noqa: F401  (fixture)
from test_store_opens_read_only import wal_store  # noqa: F401  (fixture)
from test_store_build import isolated  # noqa: F401  (fixture)

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "beacon"


# --- every UNVERIFIED construction is stamped -------------------------------------------------


def _unstamped(source: str, name: str) -> list[str]:
    """Calls that build an UNVERIFIED finding without saying whether the source was reached."""
    out = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
        kws = {k.arg: k.value for k in node.keywords}
        if fn == "_unverified":
            pass
        elif fn == "Finding":
            det = kws.get("determination")
            if not (isinstance(det, ast.Attribute) and det.attr == "UNVERIFIED"):
                continue
        else:
            continue
        if "reached" not in kws:
            out.append(f"{name}:{node.lineno}")
    return out


def test_every_unverified_construction_carries_reached():
    missing = []
    for p in sorted(SRC.rglob("*.py")):
        missing += _unstamped(p.read_text(encoding="utf-8"), str(p.relative_to(SRC)))
    assert missing == []


def test_the_stamp_scan_sees_a_missing_stamp():
    """Positive control on the same function: one stamp removed from real code is found."""
    p = SRC / "checks" / "citation_date.py"
    real = p.read_text(encoding="utf-8")
    assert _unstamped(real, "x") == []
    mutant = real.replace("reached=False,", "", 1)
    assert mutant != real
    assert len(_unstamped(mutant, "x")) == 1
    gate = (SRC / "gate.py").read_text(encoding="utf-8")
    assert len(_unstamped(gate.replace("reached=False,", "", 1), "g")) == 1


def test_the_unverified_helper_requires_the_stamp():
    from beacon.checks.base import Check
    import inspect

    p = inspect.signature(Check._unverified).parameters["reached"]
    assert p.kind is inspect.Parameter.KEYWORD_ONLY and p.default is inspect.Parameter.empty


# --- 1. mode words ---------------------------------------------------------------------------


def _f(det, reached=None, mode=FindingMode.DECIDE, **kw):
    if det is Determination.VERIFIED:
        kw.setdefault("checked_against", [Authority(citation="477 U.S. 317", case_name="Celotex",
                                                    retrieved_from="courtlistener-local")])
    return Finding(check=CheckClass.CITATION_EXISTENCE, claim_id="c1", determination=det,
                   summary="s", basis="b", mode=mode, reached=reached, **kw)


def test_unreached_and_reached_not_confirmed_have_different_labels():
    unreached = _mode_label(_f(Determination.UNVERIFIED, reached=False))
    compared = _mode_label(_f(Determination.UNVERIFIED, reached=True))
    assert unreached == "UNREACHED · UNVERIFIED"
    assert compared == "DECIDE · UNVERIFIED"
    assert unreached != compared


def test_an_unstamped_unverified_reads_unreached_never_compared():
    assert _mode_label(_f(Determination.UNVERIFIED)).startswith("UNREACHED")


def test_mode_words_for_decided_and_model_judged_rows():
    assert _mode_label(_f(Determination.VERIFIED)) == "DECIDE · VERIFIED"
    assert _mode_label(_f(Determination.FLAGGED, severity=Severity.BLOCKING)) == "DECIDE · FLAGGED"
    flag = _mode_label(_f(Determination.VERIFIED, mode=FindingMode.FLAG))
    assert flag == "FLAG · NOT FLAGGED (model-judged)"
    assert "VERIFIED" not in flag


# --- 2. neutral labels ---------------------------------------------------------------------------


def test_every_check_has_a_neutral_label():
    assert set(CHECK_LABELS) == set(CheckClass)
    for c, label in CHECK_LABELS.items():
        assert c.value not in label and "_" not in label


# Single-word keys that are also English ("completeness") cannot be told apart in prose.
RAW_KEYS = [c.value for c in CheckClass if "_" in c.value]


def _render(tmp_path, findings, status=GateStatus.WARNING, not_run=()):
    from beacon.coverage import render_statement  # noqa: F401
    from beacon.verification_record import render_verification_record

    v = VerificationVerdict(status=status, findings=findings, audit_event_id="evt-1",
                            checks_not_run=list(not_run))
    return v, render_verification_record(
        v, _chain(tmp_path), document_digest=DIGEST, filing="Motion",
        case_caption="A v. B, No. 1", forum="W.D. Wash.", corpus_snapshot="a9e8bb2cfc0be99d",
        coverage_edition="2026-08-26",
    )


def _outside_machine_block(rec: str) -> str:
    head, sep, tail = rec.partition("```jsonl")
    assert sep, "no machine-readable block"
    _, close, rest = tail.partition("```")
    assert close
    assert SKELETON_MACHINE_READABLE in head
    return head + rest


def test_no_raw_check_key_outside_the_machine_readable_block(tmp_path):
    _, rec = _render(tmp_path, _findings())
    prose = _outside_machine_block(rec)
    hits = [k for k in RAW_KEYS if re.search(rf"\b{k}\b", prose)]
    assert hits == []
    # Positive control, same scan: the chain block DOES carry a raw key.
    assert re.search(r"\bcitation_existence\b", rec)


# --- 3. status line ------------------------------------------------------------------------------


@pytest.mark.parametrize("status", list(GateStatus))
def test_every_status_has_a_fixed_reason(status):
    assert STATUS_LEADS[status]


def test_the_record_opens_with_status_and_its_reason(tmp_path):
    v, rec = _render(tmp_path, _findings())
    lines = [ln for ln in rec.splitlines() if ln.strip()]
    assert lines[0].startswith("# ")
    assert lines[1] == f"**{status_line(v)}** — {status_reason(v)}"


def test_cli_prints_the_record_reason_verbatim(snap_store, tmp_path, capsys):  # noqa: F811
    out = tmp_path / "record.md"
    cli.main(["check", str(_doc(tmp_path)), "--record", str(out), *IDS])
    printed = capsys.readouterr().out
    first = [ln for ln in out.read_text(encoding="utf-8").splitlines() if ln.strip()][1]
    m = re.fullmatch(r"\*\*(STATUS: [A-Z_]+)\*\* — (.+)", first)
    assert m, first
    assert m.group(1) in printed.splitlines()
    assert m.group(2) in printed


def test_counts_separate_unreached_from_compared(tmp_path):
    fs = [_f(Determination.UNVERIFIED, reached=False), _f(Determination.UNVERIFIED, reached=False),
          _f(Determination.UNVERIFIED, reached=True), _f(Determination.VERIFIED)]
    v, _ = _render(tmp_path, fs)
    assert "2 UNREACHED, 0 NOT IN CORPUS, 1 compared and not confirmed." in status_reason(v)


# --- §5: when the search did not run ------------------------------------------------------------


def test_section5_says_no_search_when_adverse_did_not_run(tmp_path):
    fs = [f for f in _findings() if f.check is not CheckClass.ADVERSE_AUTHORITY_OMISSION]
    _, rec = _render(tmp_path, fs, not_run=[CheckClass.ADVERSE_AUTHORITY_OMISSION])
    assert SKELETON_NO_SEARCH in rec
    _, ran = _render(tmp_path, _findings())
    assert SKELETON_NO_SEARCH not in ran


# --- v2: a citation missing from the corpus has its own exact label -------------------------


def _existence(resolution):
    import asyncio

    from beacon.checks.base import CheckContext
    from beacon.checks.citation_existence import CitationExistenceCheck
    from beacon.schema import Claim, MatterContext

    class _Id:
        def attest(self): return "none/none [test] test direct"

    class _V:
        identity = _Id()
        def assert_independent(self): return None

    class _A:
        def append(self, *a, **k): return "no-audit"

    class _S:
        name = "test"
        def corpus_version(self): return {"snapshot": "test"}
        async def resolve(self, citation, *, need_text=False, asserted_name=None): return resolution
        async def search(self, q, *, jurisdiction=None, limit=10): return []

    ctx = CheckContext(ground_truth=_S(), verifier=_V(), audit=_A(), correlation_id="t",
                       context=MatterContext(jurisdiction="scotus"), content_digest="t")
    claim = Claim(claim_id="c1", text="x",
                  cited_authorities=[Authority(citation="999 F.4th 123", case_name="A v. B")])
    return asyncio.run(CitationExistenceCheck().run([claim], ctx)).findings[0]


def test_a_store_miss_reads_not_in_corpus_and_stays_unverified():
    from beacon.groundtruth.courtlistener import Resolution

    f = _existence(Resolution(found=False, coverage_gap=True,
                              unavailable_reason="not in the local corpus"))
    assert f.determination is Determination.UNVERIFIED
    assert f.not_in_corpus is True
    assert _mode_label(f) == "NOT IN CORPUS · UNVERIFIED"


def test_an_unavailable_source_still_reads_unreached_not_not_in_corpus():
    from beacon.groundtruth.courtlistener import Resolution

    f = _existence(Resolution(found=False, unavailable_reason="ground truth unreachable: timeout"))
    assert f.determination is Determination.UNVERIFIED
    assert f.not_in_corpus is False
    assert _mode_label(f) == "UNREACHED · UNVERIFIED"


def test_the_three_unverified_kinds_have_three_labels():
    labels = {
        _mode_label(_f(Determination.UNVERIFIED, reached=False)),
        _mode_label(_f(Determination.UNVERIFIED, reached=True)),
        _mode_label(_f(Determination.UNVERIFIED, reached=False, not_in_corpus=True)),
    }
    assert labels == {"UNREACHED · UNVERIFIED", "DECIDE · UNVERIFIED", "NOT IN CORPUS · UNVERIFIED"}


def test_counts_give_not_in_corpus_its_own_number(tmp_path):
    fs = [_f(Determination.UNVERIFIED, reached=False),
          _f(Determination.UNVERIFIED, reached=False, not_in_corpus=True),
          _f(Determination.UNVERIFIED, reached=False, not_in_corpus=True),
          _f(Determination.UNVERIFIED, reached=True)]
    v, _ = _render(tmp_path, fs)
    assert "1 UNREACHED, 2 NOT IN CORPUS, 1 compared and not confirmed." in status_reason(v)


def test_the_legend_explains_not_in_corpus():
    assert "NOT IN CORPUS:" in SKELETON_MODES and "made-up citation" in SKELETON_MODES


# --- v2: the coverage statement carries no internal provenance ---------------

_PROVENANCE = re.compile(
    r"toolkit/|evals/|"
    r"\bM[1-5]\b|ruling|\b(?=[0-9a-f]*[a-f])(?=[0-9a-f]*\d)[0-9a-f]{7,12}\b"
)


def _provenance_hits(text: str) -> list[str]:
    return [m.group(0) for m in _PROVENANCE.finditer(text)]


def test_the_coverage_statement_names_no_person_session_hash_or_internal_path():
    """Public forms only. Private names are checked by
    `test_the_coverage_statement_holds_no_private_term`, and only where the owner's
    pattern file is present."""
    from beacon.coverage import render_statement

    planted = "decided (a ruling, toolkit/x at 0a1b2c3, evals/x/RESULT.md, M1)"
    assert len(_provenance_hits(planted)) >= 5, "the scan must fire on a planted line"
    assert _provenance_hits(render_statement()) == []


def test_the_intake_record_names_no_internal_file(tmp_path):
    """The spec string only. Private names are checked by
    `test_the_intake_source_holds_no_private_term`, and only where the owner's pattern
    file is present."""
    import inspect

    from beacon import intake

    src = inspect.getsource(intake.run_intake)
    assert '"spec": "document intake, 2026-10-12"' in src


# The private terms are in a file the owner holds. No message here prints a term, a match or a
# line of that file: pytest prints compared values and tracebacks, so each failure is a
# `pytest.fail` without one.

_PRIVATE_VARIABLE = "RELEASE_PRIVATE_PATTERNS"


def _compiles(expression: str) -> re.Pattern[str] | None:
    try:
        return re.compile(expression)
    except (re.error, OverflowError, RecursionError):
        return None


def _read_text(path: pathlib.Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _private_rows(path: pathlib.Path) -> list[tuple[str, re.Pattern[str]]]:
    """(id, expression) for every row but the W- rows. Fails on a file it cannot read whole."""
    text = _read_text(path)
    if text is None:
        pytest.fail("private pattern file: not readable", pytrace=False)
    rows = []
    for number, line in enumerate(text.split("\n"), 1):
        line = line.removesuffix("\r")
        if not line.strip() or line.startswith("#"):
            continue
        row_id, tab, expression = line.partition("\t")
        compiled = _compiles(expression) if row_id and tab else None
        if compiled is None or compiled.search("") is not None:
            pytest.fail(f"private pattern file: line {number} is not valid", pytrace=False)
        if not row_id.startswith("W-"):
            rows.append((row_id, compiled))
    if not rows:
        pytest.fail("private pattern file: no row to check", pytrace=False)
    return rows


def _owner_rows() -> list[tuple[str, re.Pattern[str]]]:
    named = os.environ.get(_PRIVATE_VARIABLE, "")
    path = pathlib.Path(named)
    if not named or not path.is_file() or path.stat().st_size == 0:
        pytest.skip(f"{_PRIVATE_VARIABLE} is unset, missing or empty: private terms were NOT checked")
    return _private_rows(path)


def _fail_on_private(what: str, text: str, rows: list[tuple[str, re.Pattern[str]]]) -> None:
    hits = sorted({row_id for row_id, expression in rows if expression.search(text)})
    if hits:
        pytest.fail(f"{what}: private pattern rows hit: {', '.join(hits)}", pytrace=False)


@pytest.mark.private
def test_the_coverage_statement_holds_no_private_term():
    from beacon.coverage import render_statement

    _fail_on_private("coverage statement", render_statement(), _owner_rows())


@pytest.mark.private
def test_the_intake_source_holds_no_private_term():
    import inspect

    from beacon import intake

    _fail_on_private("run_intake source", inspect.getsource(intake.run_intake), _owner_rows())


def test_the_private_term_check_fires_and_prints_no_term(tmp_path, monkeypatch):
    """On a made-up pattern file, so the check itself runs where the owner's file is absent."""
    made_up = tmp_path / "patterns.tsv"
    monkeypatch.setenv(_PRIVATE_VARIABLE, str(made_up))

    made_up.write_text("# made up\n\nname-a\tZorvel Quandry\nbox\tquandry-box[0-9]+\nW-x\tgranule\n")
    rows = _owner_rows()
    assert [row_id for row_id, _ in rows] == ["name-a", "box"]
    _fail_on_private("clean", "a granule in a plain sentence", rows)
    with pytest.raises(pytest.fail.Exception) as hit:
        _fail_on_private("planted", "told Zorvel Quandry of quandry-box77", rows)
    assert str(hit.value) == "planted: private pattern rows hit: box, name-a"
    assert hit.value.pytrace is False

    for bad in ("no tab here\n", "\tZorvel\n", "name-a\tZorvel(\n", "name-a\tZorvel|\n", "name-a\t\n"):
        made_up.write_text("ok\tquandry\n" + bad)
        with pytest.raises(pytest.fail.Exception) as refused:
            _owner_rows()
        assert str(refused.value) == "private pattern file: line 2 is not valid"
        assert refused.value.pytrace is False
        assert refused.value.__cause__ is None and refused.value.__context__ is None

    made_up.write_text("W-x\tgranule\n")
    with pytest.raises(pytest.fail.Exception, match="no row to check"):
        _owner_rows()
    for absent in ("", str(tmp_path / "none")):
        monkeypatch.setenv(_PRIVATE_VARIABLE, absent)
        with pytest.raises(pytest.skip.Exception, match="private terms were NOT checked"):
            _owner_rows()


def test_mcp_view_carries_not_in_corpus_only_when_set():
    from beacon.mcp_server import _render
    from beacon.schema import GateStatus, VerificationVerdict

    miss = _f(Determination.UNVERIFIED, reached=False, not_in_corpus=True)
    other = _f(Determination.UNVERIFIED, reached=False).model_copy(update={"claim_id": "c2"})
    out = _render(VerificationVerdict(status=GateStatus.WARNING, findings=[miss, other],
                                      conflict_log=[], audit_event_id="test"))
    views = {v["claim_id"]: v for v in out["findings"]}
    assert views["c1"]["not_in_corpus"] is True
    assert "not_in_corpus" not in views["c2"]
