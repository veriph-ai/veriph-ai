"""Federal statute and regulation existence check.

Hermetic: every test builds a small index in `tmp_path` in the real file layout, so
nothing here depends on a statutes folder in the local data folder being mounted. The
reproduction of the standalone check over 1,790 texts and 1,917 citations,
byte-identical, was run against the real index outside the suite and is not re-run here.

Every row of the check is exercised in both directions where it has two: a hyphenated
section that EXISTS must verify, and one that does not must abstain rather than flag.
"""

from __future__ import annotations

import hashlib
import json
import socket

import conftest

import pytest

from beacon.checks.base import CheckRegistry
from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.extract import (
    LINE_NUMBER_AS_SECTION,
    LINE_NUMBER_BEFORE,
    extract_law_citations,
    extract_law_citations_guarded,
)
from beacon.gate import SubmissionGate
from beacon.groundtruth.courtlistener import GroundTruthSource, Resolution
from beacon.provenance import AuditLog
from beacon.schema import CheckClass, Determination, GateStatus, Severity, VerificationRequest
from beacon.statutes import IndexUnavailable, StatuteIndex, default_index, load_default
from beacon.verifier.base import StubVerifier

POINTS = [
    {"date": "2013-12-20", "rp": "113-65", "year": 2013},
    {"date": "2020-01-01", "rp": "116-91", "year": 2020},
    {"date": "2026-09-18", "rp": "119-111", "year": 2026},
]
CUR = "2"


def _write(d, name, obj):
    p = d / name
    p.write_text(json.dumps(obj))
    (d / (name.rsplit(".", 1)[0] + ".SHA256")).write_text(
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {name}\n"
    )


@pytest.fixture
def index_dir(tmp_path):
    d = tmp_path / "statutes"
    d.mkdir()
    _write(d, "usc_index.json", {
        "points": POINTS,
        "sections": {
            "42/1983": {"0": "current", "1": "current", CUR: "current"},
            "42/2000e": {CUR: "current"},
            "42/2000e-2": {CUR: "current"},        # hyphenated, exists
            "29/1002": {CUR: "current"},
            "29/621": {CUR: "current"},
            "29/624": {CUR: "current"},            # 621-624 exists only as a range
            "18/4201": {"0": "current"},           # live once, gone now
            "42/11607": {CUR: "transferred"},      # never live in the held range
            "42/300aa-1": {CUR: "current"},        # 300aa itself is not a section
            "31/3729": {CUR: "current"},
        },
        "ranges": [{"title": "42", "lo": "1981", "hi": "1982", "point": 2, "status": "current"}],
        "counts": [],
    })
    _write(d, "ecfr_index.json", {
        "files": [{"title": "29", "up_to_date_as_of": "2026-09-24"},
                  {"title": "20", "up_to_date_as_of": "2026-09-24"},
                  {"title": "12", "up_to_date_as_of": "2026-09-24"}],
        "sections": {"29/1910.1200": "current", "20/404.1520": "current",
                     "29/778.107": "current", "29/778.109": "current",
                     "20/404.1545": "reserved", "12/1.501(c)(3)-1": "current",
                     "20/416.920(a)-1": "current"},
        "parts": {"29/1910": "current", "20/404": "current"},
        "ranges": [{"title": "20", "lo": "404.1600", "hi": "404.1610", "status": "current"}],
        "counts": [],
    })
    _write(d, "ecfr_history.json", {
        "coverage_from": "2017-01-03",
        "sections": {"12/560.2": "2018-10-11"},
        "parts": {"12/560": "2018-10-11"},
    })
    return d


@pytest.fixture
def ix(index_dir):
    return StatuteIndex(index_dir)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """The check must never reach the network: a query would send a brief's citations out."""
    def refuse(*a, **k):
        raise AssertionError("statute check attempted a network connection")
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    # asyncio's event loop makes a socketpair; on Windows that is a loopback connect.
    conftest.allow_socketpair(monkeypatch)


# ---- every row

@pytest.mark.parametrize("citation,det,row", [
    ("42 U.S.C. § 1983", "VERIFIED", "present"),
    ("42 U.S.C. 1983(a)", "VERIFIED", "present"),
    ("42 U.S.C. § 1981", "VERIFIED", "present"),                 # inside a held range
    ("42 U.S.C. §§ 1981-1983", "VERIFIED", "present"),           # a range tests its first
    ("42 U.S.C. § 1983)", "VERIFIED", "present"),                # unbalanced ")"
    ("18 U.S.C. § 4201", "FLAGGED", "removed"),
    ("42 U.S.C. § 11607", "FLAGGED", "removed"),                 # current status named
    ("28 U.S.C. § 1002(32)", "FLAGGED", "absent_everywhere"),    # the Esquenazi shape
    ("53 U.S.C. § 1", "FLAGGED", "impossible_title"),
    ("60 U.S.C. § 1", "FLAGGED", "impossible_title"),
    ("42 U.S.C. § 300aa", "UNVERIFIED", "series_or_truncated"),
    ("Fed. R. Civ. P. 56", "UNVERIFIED", "unparseable"),
    ("124 Stat. 1376", "UNVERIFIED", "unparseable"),
    ("29 C.F.R. § 1910.1200(b)(1)", "VERIFIED", "present"),
    ("29 C.F.R. Part 1910", "UNVERIFIED", "unparseable"),        # "Part" is not read
    ("29 C.F.R. 1910", "VERIFIED", "present"),                   # part-level
    ("20 C.F.R. § 404.1605", "VERIFIED", "present"),             # inside a held range
    ("12 C.F.R. § 1.501(c)(3)-1", "VERIFIED", "present"),        # longest candidate first
    ("20 C.F.R. § 404.1545", "FLAGGED", "removed"),              # reserved now
    ("12 C.F.R. § 560.2(c)", "FLAGGED", "removed"),              # history only
    ("12 C.F.R. Part 560", "UNVERIFIED", "unparseable"),
    ("12 C.F.R. 560", "FLAGGED", "removed"),                     # part in history
    ("20 C.F.R. § 404.9999", "FLAGGED", "absent_everywhere"),
    ("35 C.F.R. § 1.1", "FLAGGED", "impossible_title"),          # not an index file here
    ("20 C.F.R. § 416.920", "UNVERIFIED", "series_or_truncated"),
])
def test_rows(ix, citation, det, row):
    r = ix.check(citation)
    assert (r.determination, r.row) == (det, row), r.wording
    assert r.severity == ("WARNING" if det == "FLAGGED" else None)


def test_flagged_is_never_blocking(ix):
    for c in ("28 U.S.C. § 1002", "53 U.S.C. § 1", "18 U.S.C. § 4201", "12 C.F.R. § 560.2"):
        assert ix.check(c).severity == "WARNING"


# ---- hyphen ambiguity, both directions

def test_hyphenated_section_that_exists_verifies(ix):
    r = ix.check("42 U.S.C. § 2000e-2")
    assert (r.determination, r.row) == ("VERIFIED", "present")


def test_hyphen_reading_as_a_range_abstains_rather_than_flags(ix):
    r = ix.check("29 U.S.C. 621-624")
    assert (r.determination, r.row) == ("UNVERIFIED", "ambiguous")


def test_hyphen_with_one_half_missing_is_not_ambiguous(ix):
    r = ix.check("29 U.S.C. 621-9999")
    assert r.row != "ambiguous"


def test_cfr_hyphen_reading_as_a_range_abstains(ix):
    r = ix.check("29 C.F.R. 778.107-109")
    assert (r.determination, r.row) == ("UNVERIFIED", "ambiguous")


def test_cfr_range_marked_with_section_signs_tests_its_first(ix):
    assert ix.check("29 C.F.R. §§ 778.107-109").row == "present"


# ---- wording

def test_absent_wording_names_the_range_and_the_three_explanations(ix):
    w = ix.check("28 U.S.C. § 1002").wording
    assert "2013 (PL 113-65) to PL 119-111" in w
    assert "removed before 2013" in w and "never have existed" in w and "does not read" in w
    assert "not found" not in w.lower() and "does not exist" not in w.lower()


def test_cfr_absent_wording_names_the_history_start(ix):
    w = ix.check("20 C.F.R. § 404.9999").wording
    assert "2026-09-24" in w and "since 2017-01-03" in w and "removed before 2017" in w


def test_removed_wording_says_it_may_have_been_valid(ix):
    w = ix.check("18 U.S.C. § 4201").wording
    assert "present through 2013" in w and "may have been valid when written" in w


def test_present_wording_disclaims_the_text(ix):
    assert "Its text was not compared with the brief." in ix.check("42 U.S.C. § 1983").wording


# ---- the index must be vouched for

def test_hash_mismatch_refuses_the_index(index_dir):
    p = index_dir / "usc_index.json"
    p.write_text(p.read_text().replace("119-111", "119-112"))
    with pytest.raises(IndexUnavailable):
        StatuteIndex(index_dir)


@pytest.mark.parametrize("content", ["", "\n", "not-a-hash  usc_index.json\n"])
def test_empty_or_malformed_sidecar_is_a_hash_failure_not_a_crash(index_dir, content):
    (index_dir / "usc_index.SHA256").write_text(content)
    with pytest.raises(IndexUnavailable) as e:
        StatuteIndex(index_dir)
    assert e.value.kind == "hash_mismatch"


def test_unreadable_file_says_unreadable(index_dir, monkeypatch):
    import beacon.statutes as st
    def boom(p):
        raise PermissionError(13, "Permission denied", str(p))
    monkeypatch.setattr(st, "_sha256", boom)
    with pytest.raises(IndexUnavailable) as e:
        StatuteIndex(index_dir)
    assert e.value.kind == "unreadable"


def _load_from(monkeypatch, d):
    monkeypatch.setenv("BEACON_STATUTE_DIR", str(d))
    load_default.cache_clear()
    try:
        return load_default(), default_index()
    finally:
        load_default.cache_clear()


def test_missing_index_gives_no_index_and_says_absent(tmp_path, monkeypatch):
    got, ix = _load_from(monkeypatch, tmp_path / "nowhere")
    assert ix is None
    assert isinstance(got, IndexUnavailable) and got.kind == "absent"


def _load_unset(monkeypatch, tmp_path):
    monkeypatch.delenv("BEACON_STATUTE_DIR", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    load_default.cache_clear()
    try:
        return load_default()
    finally:
        load_default.cache_clear()


def test_unset_dir_finds_the_index_in_the_user_data_directory(index_dir, tmp_path, monkeypatch):
    home = tmp_path / "xdg" / "beacon" / "statutes"
    home.parent.mkdir(parents=True)
    index_dir.rename(home)
    got = _load_unset(monkeypatch, tmp_path)
    assert isinstance(got, StatuteIndex)


def test_no_machine_specific_default_dir():
    import beacon.statutes as st

    assert not hasattr(st, "LEGACY_DIR")
    assert all("/Volumes/" not in str(d) for d in st.default_dirs())


def test_unset_dir_with_no_index_anywhere_names_the_variable(tmp_path, monkeypatch):
    got = _load_unset(monkeypatch, tmp_path)
    assert isinstance(got, IndexUnavailable) and got.kind == "absent"
    assert "BEACON_STATUTE_DIR" in got.reason and str(tmp_path / "xdg") in got.reason


def test_a_set_dir_never_falls_through_to_a_default_index(index_dir, tmp_path, monkeypatch):
    home = tmp_path / "xdg" / "beacon" / "statutes"
    home.parent.mkdir(parents=True)
    index_dir.rename(home)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    got, ix = _load_from(monkeypatch, tmp_path / "nowhere")
    assert ix is None
    assert isinstance(got, IndexUnavailable) and got.kind == "absent"


def test_hash_failed_index_gives_no_index_and_says_so(index_dir, monkeypatch):
    p = index_dir / "ecfr_history.json"
    p.write_text(p.read_text().replace("2017-01-03", "2017-01-04"))
    got, ix = _load_from(monkeypatch, index_dir)
    assert ix is None
    assert isinstance(got, IndexUnavailable) and got.kind == "hash_mismatch"
    assert "ecfr_history.json" in got.reason


# ---- extractor

def test_em_dash_inside_a_section_is_a_hyphen():
    assert [a.citation for a in extract_law_citations("see 42 U.S.C. § 300aa—12(g).")] == [
        "42 U.S.C. § 300aa-12(g)"
    ]


@pytest.mark.parametrize("text,reason", [
    ("text 42 18 U.S.C. § 1983 more", LINE_NUMBER_BEFORE),
    ("text 28\n 10 U.S.C. § 1552 more", LINE_NUMBER_BEFORE),
    ("under 11 U.S.C. \n4" + " " * 80 + "§ 523", LINE_NUMBER_AS_SECTION),
])
def test_line_number_guard_fires(text, reason):
    (a, got), *_ = extract_law_citations_guarded(text)
    assert got == reason


@pytest.mark.parametrize("text", [
    "see 42 U.S.C. § 1983",
    "in 2012 42 U.S.C. § 1983 was",
    "Title 42 U.S.C. § 1983",
    "(2) 42 U.S.C. § 1983",
    "at 5. 42 U.S.C. § 1983",
    "42 U.S.C. § 1983 § 1985",      # a § after a section that already has one
])
def test_line_number_guard_does_not_fire(text):
    assert extract_law_citations_guarded(text)[0][1] is None


# ---- the gate

class _NoCases(GroundTruthSource):
    name = "stub"

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return Resolution(found=False, unavailable_reason="no case")


def _gate(tmp_path, statutes):
    registry = CheckRegistry()
    registry.register(CitationExistenceCheck())
    return SubmissionGate(registry=registry, ground_truth=_NoCases(), verifier=StubVerifier(),
                          audit=AuditLog(tmp_path / "audit.jsonl"), statutes=statutes)


async def _law(tmp_path, statutes, text):
    v = await _gate(tmp_path, statutes).verify(
        VerificationRequest(output_text=text, claims=[], checks=[CheckClass.CITATION_EXISTENCE])
    )
    return v, {f.about_citation: f for f in v.findings if f.about_citation}


async def test_gate_without_an_index_is_unchanged(tmp_path):
    v, f = await _law(tmp_path, None, "Under 42 U.S.C. § 1983 and 28 U.S.C. § 1002(32).")
    for c in ("42 U.S.C. § 1983", "28 U.S.C. § 1002(32)"):
        assert f[c].determination is Determination.UNVERIFIED
        assert "case law only" in f[c].basis


async def test_gate_with_an_index(tmp_path, ix):
    v, f = await _law(tmp_path, ix,
                      "Under 42 U.S.C. § 1983, 28 U.S.C. § 1002(32) and Fed. R. Civ. P. 56.")
    ok = f["42 U.S.C. § 1983"]
    assert ok.determination is Determination.VERIFIED
    assert [a.retrieved_from for a in ok.checked_against] == ["uscode.house.gov PL 119-111"]
    assert not flag_grounds(f["28 U.S.C. § 1002(32)"])
    flag = f["28 U.S.C. § 1002(32)"]
    assert flag.determination is Determination.FLAGGED and flag.severity is Severity.WARNING
    assert "not found" not in flag.summary.lower() and "does not exist" not in flag.summary.lower()
    assert "never have existed" in flag.basis
    assert "case law only" in f["Fed. R. Civ. P. 56"].basis
    assert v.status is GateStatus.WARNING and not v.blocking


def _requested_payload(tmp_path):
    for line in (tmp_path / "audit.jsonl").read_text().splitlines():
        e = json.loads(line)
        if "statute_index" in json.dumps(e):
            return e["payload"]
    raise AssertionError("no event carries statute_index")


async def test_payload_records_the_loaded_index(tmp_path, ix):
    await _law(tmp_path, ix, "Under 42 U.S.C. § 1983.")
    rec = _requested_payload(tmp_path)["statute_index"]
    assert rec["loaded"] is True and rec["hashes"] == ix.hashes and len(rec["hashes"]) == 3


@pytest.mark.parametrize("kind", ["absent", "hash_mismatch"])
async def test_payload_tells_absent_from_hash_failed(tmp_path, kind):
    why = IndexUnavailable(f"reason for {kind}", kind)
    _, f = await _law(tmp_path, why, "Under 42 U.S.C. § 1983.")
    assert "case law only" in f["42 U.S.C. § 1983"].basis      # no index: case law only
    assert _requested_payload(tmp_path)["statute_index"] == {
        "loaded": False, "kind": kind, "reason": f"reason for {kind}"}


async def test_payload_without_statutes_says_not_configured(tmp_path):
    await _law(tmp_path, None, "Under 42 U.S.C. § 1983.")
    assert _requested_payload(tmp_path)["statute_index"]["kind"] == "not_configured"


async def test_unreadable_code_form_says_so_not_case_law_only(tmp_path, ix, monkeypatch):
    """No form the extractor emits reaches this branch today (0 of 95 unparseable
    in the acceptance inputs are U.S.C. or C.F.R.), so the parser's result is
    stubbed: the branch is a guard for a future extractor change."""
    from beacon.statutes import StatuteResult
    real = ix.check

    def check(c):
        if c.startswith("42 U.S.C."):
            return StatuteResult("UNVERIFIED", "unparseable", None,
                                 f'{c} was NOT CHECKED: section "x" not readable.', 'section "x" not readable')
        return real(c)

    monkeypatch.setattr(ix, "check", check)
    _, f = await _law(tmp_path, ix, "See 42 U.S.C. § 1983 and Fed. R. Civ. P. 56.")
    code = f["42 U.S.C. § 1983"]
    assert code.determination is Determination.UNVERIFIED
    assert "case law only" not in code.basis and "not readable" in code.basis
    assert "case law only" in f["Fed. R. Civ. P. 56"].basis    # the check does not read rules


def flag_grounds(finding):
    return [a for a in finding.checked_against if a.is_grounded]


async def test_gate_line_number_is_not_checked(tmp_path, ix):
    _, f = await _law(tmp_path, ix, "text 42 18 U.S.C. § 1983 more")
    (only,) = f.values()
    assert only.determination is Determination.UNVERIFIED
    assert LINE_NUMBER_BEFORE in only.basis
