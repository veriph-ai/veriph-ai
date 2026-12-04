"""The D lookup endpoint.

Unit-level criteria A2-A7 and the equivalence of a remote resolve to a local one
on a small store built here. A1 (the 20-brief dev draw) is run by
`evals/f2_lookup_equivalence.py`, not by the suite.

Two arms throughout, on ONE store:
  L  CourtListenerSource(local_store=store, local_authoritative=True), as shipped
  R  RemoteLookupSource -> LookupService (in process) -> the same store
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from dataclasses import fields
from pathlib import Path

import pytest

from beacon.groundtruth.courtlistener import CourtListenerSource
from beacon.groundtruth.local_store import LocalOpinionStore, canonical_key, snapshot_manifest
from beacon.groundtruth.remote_lookup import RemoteLookupSource
from beacon.lookup_client import D_QUOTE_SUMMARY, build_remote_gate
from beacon.lookup_service import (
    MAX_KEYS,
    LookupLog,
    LookupService,
    validate_keys,
    LookupRefused,
)
from beacon.gate import SubmissionGate, default_registry
from beacon.provenance import AuditLog
from beacon.schema import CheckClass, Determination, VerificationRequest
from beacon.verification_record import SnapshotId
from beacon.verifier.base import StubVerifier

#: Opinion bodies long enough that a 200-character window is a real test (A4).
BODY = {
    1: "BROWN v. BOARD OF EDUCATION.\nArgued December 9, 1952.\nDecided May 17, 1954.\n"
       + "Segregation of children in public schools solely on the basis of race deprives them. " * 30,
    20: "AYERS v. HILLIARD.\nDecided March 2, 1999.\n" + "The petition is denied for want of merit here. " * 30,
    21: "UNITED STATES v. QUINTERO.\nDecided March 3, 1999.\n" + "Affirmed on the record below without opinion. " * 30,
    30: "SMITH v. JONES.\nFiled: June 1, 2001.\n" + "The judgment of the district court is reversed. " * 30,
    40: "WESTLAW EIGHT v. DIGITS.\nDecided May 1, 2003.\n" + "The motion to dismiss is granted in part only. " * 30,
    42: "PEOPLE v. NEUTRAL.\nDecided June 2, 2015.\n" + "The appellate court affirms the circuit court. " * 30,
}
CLUSTERS = [
    (1, "Brown v. Board of Education", 1954, "Published", 100),
    (20, "Ayers v. Hilliard", 1999, "Published", 1),
    (21, "United States v. Quintero", 1999, "Published", 1),
    (22, "Ford v. Shaw", 1999, "Published", 1),
    (30, "Smithfield Holdings v. Jonesboro Industries", 2001, "Published", 3),
    (31, "Smithfield Holdings v. Jonesboro Industries", 2001, "Published", 3),
    (40, "Westlaw Eight v. Digits", 2003, "Unpublished", 1),
    (41, "Westlaw Ten v. Digits", 2009, "Unpublished", 1),
    (42, "People v. Neutral", 2015, "Published", 1),
]
MAP = [("347 us 483", 1), ("172 f3d 867", 21), ("250 f3d 10", 30), ("172 f3d 900", 22),
       # forms the first validator refused
       ("2003 wl 21219794", 40), ("2009 wl 1234567890", 41), ("2015 il app (4th) 130072", 42)]
CLAIMS = [("172 f3d 867", 20), ("172 f3d 867", 21), ("172 f3d 867", 22)]

#: (citation, asserted name) pairs covering each branch of the local path.
CASES = [
    ("347 U.S. 483", "Brown v. Board of Education"),   # plain hit, text, Decided line
    ("347 U.S. 483", None),                            # nameless
    ("347 U.S. 483", "Plessy v. Ferguson"),            # name mismatch: text withheld
    ("172 F.3d 867", "Ayers v. Hilliard"),             # caption switch among claimants
    ("172 F.3d 867", "Nobody v. Nothing"),             # no claimant agrees
    ("172 F.3d 867", None),                            # nameless, several decisions
    ("172 F.3d 900", "Ford v. Shaw"),                  # hit with no text
    ("250 F.3d 10", "Smithfield Holdings v. Jonesboro Industries"),                 # duplicate-name siblings
    ("172 F.3d 999", "Ghost v. Phantom"),              # miss, populated volume
    ("999 F.3d 1", "Ghost v. Phantom"),                # miss, empty volume
    ("2019 WL 123456", "Ghost v. Phantom"),            # Westlaw miss
    ("Id. at 5", None),                                # short form: no lookup at all
    # each was refused by the first validator, so R read unreachable
    ("2003 WL 21219794", "Westlaw Eight v. Digits"),   # 8-digit Westlaw page, resolved
    ("2009 WL 1234567890", "Westlaw Ten v. Digits"),   # 10-digit, the extractor's maximum
    ("2015 IL App (4th) 130072", "People v. Neutral"), # neutral cite with a parenthetical
]


def build_store(path: Path) -> LocalOpinionStore:
    s = LocalOpinionStore(path)
    s.ensure_claims_table()
    s.ensure_year_evidence_table()
    for row in CLUSTERS:
        s._db.execute("INSERT INTO clusters VALUES (?, ?, ?, ?, ?)", row)
    for cid, text in BODY.items():
        s._db.execute("INSERT INTO opinion_text VALUES (?, ?, ?, ?)", (cid, text, "010combined", 3))
        s._db.execute("INSERT INTO opinion_texts VALUES (?, ?, ?, ?, ?)", (cid, cid, text, "010combined", 3))
    for key, cid in MAP:
        s._db.execute("INSERT INTO citation_map VALUES (?, ?)", (key, cid))
    for key, cid in CLAIMS:
        s._db.execute("INSERT INTO citation_claims VALUES (?, ?)", (key, cid))
    s._db.execute("INSERT INTO cluster_year_evidence VALUES (?, ?)", (1, 1954))
    s._db.commit()
    s.close()
    snapshot_manifest(path, recompute=True)
    return LocalOpinionStore(path, read_only=True)


@pytest.fixture
def world(tmp_path):
    store = build_store(tmp_path / "s.sqlite")
    service = LookupService(store, log=LookupLog(tmp_path / "log"))
    bodies: list[dict] = []

    async def transport(keys):
        bodies.append({"keys": list(keys)})
        # A JSON round trip, so R reads exactly what a wire would carry.
        return json.loads(json.dumps(service.handle(json.loads(json.dumps(keys)), key_id="t")))

    yield store, service, transport, bodies, tmp_path
    store.close()


def _local(store):
    return CourtListenerSource(local_store=store, local_authoritative=True)


def _resolve(src, citation, name):
    async def go():
        return await src.resolve(citation, need_text=True, asserted_name=name)
    return asyncio.run(go())


_TEXT_FIELDS = {"full_text", "sub_opinions"}


# --- equivalence on every branch -----------------------------------------------

@pytest.mark.parametrize("citation,name", CASES)
def test_a_remote_resolve_equals_the_local_one_except_for_text(world, citation, name):
    store, _, transport, _, _ = world
    local = _resolve(_local(store), citation, name)
    remote = _resolve(RemoteLookupSource(transport), citation, name)
    for f in fields(local):
        if f.name in _TEXT_FIELDS:
            continue
        assert getattr(remote, f.name) == getattr(local, f.name), f.name
    assert remote.full_text is None and remote.sub_opinions == []


def test_positive_control_the_equivalence_test_can_fail(world):
    """Dropping claimants from the answer must change a resolve (mutant 4)."""
    store, service, _, _, _ = world

    async def no_claimants(keys):
        r = json.loads(json.dumps(service.handle(keys, key_id="t")))
        for a in r["answers"]:
            a["claimants"] = []
        return r

    local = _resolve(_local(store), "172 F.3d 867", "Ayers v. Hilliard")
    remote = _resolve(RemoteLookupSource(no_claimants), "172 F.3d 867", "Ayers v. Hilliard")
    assert local.cluster_id == 20 and remote.cluster_id == 21


def test_the_branches_are_actually_exercised(world):
    """Why the parametrised test passes: each case reaches the state it names."""
    store, *_ = world
    got = {(c, n): _resolve(_local(store), c, n) for c, n in CASES}
    assert got[("347 U.S. 483", "Brown v. Board of Education")].decided_year == 1954
    assert got[("347 U.S. 483", "Plessy v. Ferguson")].name_confirmed is False
    assert "withheld" in got[("347 U.S. 483", "Plessy v. Ferguson")].unavailable_reason
    assert got[("172 F.3d 867", "Ayers v. Hilliard")].cluster_id == 20
    assert got[("172 F.3d 867", None)].page_count == 3
    assert "not loaded" in got[("172 F.3d 900", "Ford v. Shaw")].unavailable_reason
    assert got[("250 F.3d 10", "Smithfield Holdings v. Jonesboro Industries")].sibling_clusters == [(31, "Smithfield Holdings v. Jonesboro Industries")]
    assert got[("172 F.3d 999", "Ghost v. Phantom")].neighbourhood == 2
    assert got[("999 F.3d 1", "Ghost v. Phantom")].neighbourhood == 0
    assert "Westlaw" in got[("2019 WL 123456", "Ghost v. Phantom")].unavailable_reason
    assert got[("Id. at 5", None)].not_applicable
    assert got[("2003 WL 21219794", "Westlaw Eight v. Digits")].cluster_id == 40
    assert got[("2009 WL 1234567890", "Westlaw Ten v. Digits")].cluster_id == 41
    assert got[("2015 IL App (4th) 130072", "People v. Neutral")].cluster_id == 42


# --- A2: quotations are NOT CHECKED in D ---------------------------------------

BRIEF = (
    'In Brown v. Board of Education, 347 U.S. 483, 495 (1954), the Court held that '
    '"separate educational facilities are inherently unequal." See also Ayers v. Hilliard, '
    "172 F.3d 867 (1999)."
)


def _verdict(gate):
    return asyncio.run(gate.verify(VerificationRequest(output_text=BRIEF, checks=None)))


def test_D_reports_quotations_not_checked_and_lists_the_check_not_run(world):
    store, _, transport, _, tmp = world
    with tempfile.TemporaryDirectory() as d:
        r = _verdict(build_remote_gate(RemoteLookupSource(transport), verifier=StubVerifier(),
                                       audit=AuditLog(Path(d) / "a.jsonl")))
        local = _verdict(SubmissionGate(registry=default_registry(), ground_truth=_local(store),
                                        verifier=StubVerifier(), audit=AuditLog(Path(d) / "b.jsonl")))
    rq = [f for f in r.findings if f.check is CheckClass.QUOTE_INTEGRITY]
    assert rq and all(f.summary == D_QUOTE_SUMMARY and f.determination is Determination.UNVERIFIED
                      for f in rq)
    assert CheckClass.QUOTE_INTEGRITY in r.checks_not_run
    # control: the local arm did compare the quotation (it is in Brown's text)
    lq = [f for f in local.findings if f.check is CheckClass.QUOTE_INTEGRITY]
    assert not any(f.summary == D_QUOTE_SUMMARY for f in lq)
    assert any(f.determination is not Determination.UNVERIFIED for f in lq) or lq


def test_existence_and_date_findings_agree_between_the_arms(world):
    store, _, transport, _, _ = world
    with tempfile.TemporaryDirectory() as d:
        r = _verdict(build_remote_gate(RemoteLookupSource(transport), verifier=StubVerifier(),
                                       audit=AuditLog(Path(d) / "a.jsonl")))
        local = _verdict(SubmissionGate(registry=default_registry(), ground_truth=_local(store),
                                        verifier=StubVerifier(), audit=AuditLog(Path(d) / "b.jsonl")))

    def rows(v):
        return sorted(
            (str(f.check), f.about_citation or "", str(f.determination), str(f.mode), f.summary, f.basis)
            for f in v.findings
            if f.check in (CheckClass.CITATION_EXISTENCE, CheckClass.CITATION_DATE)
        )
    assert rows(r) == rows(local)
    assert len(rows(local)) >= 2


# --- A3: only keys leave --------------------------------------------------------

def test_only_canonical_keys_are_sent(world):
    _, _, transport, bodies, _ = world
    src = RemoteLookupSource(transport)
    for c, n in CASES:
        _resolve(src, c, n)
    sent = [k for b in bodies for k in b["keys"]]
    assert sent and all(k == canonical_key(k) for k in sent)
    for c, n in CASES:
        if n:
            assert not any(n.lower() in k for k in sent)


def test_a_client_that_sends_a_name_is_refused_and_reads_unreachable(world):
    store, service, _, _, _ = world

    async def leaky(keys):
        return service.handle([k + " brown v board" for k in keys], key_id="t")

    r = _resolve(RemoteLookupSource(leaky), "347 U.S. 483", "Brown v. Board of Education")
    assert not r.found and "unreachable" in r.unavailable_reason


# --- A4: no text comes back -----------------------------------------------------

def test_no_200_character_window_of_any_opinion_comes_back(world):
    _, service, _, _, _ = world
    keys = sorted({canonical_key(c) for c, _ in CASES if c[0].isdigit()})
    wire = json.dumps(service.handle(keys, key_id="t"))
    for text in BODY.values():
        assert len(text) >= 400
        for i in range(0, len(text) - 200, 50):
            assert text[i:i + 200] not in wire


def _a1_harness():
    """The A1 harness module. Importing it installs a socket guard; undo that here."""
    import importlib.util  # noqa: PLC0415
    import socket  # noqa: PLC0415

    if not (Path(__file__).resolve().parents[1] / "evals").is_dir():
        pytest.skip("evals/ is not in this tree (a release)")
    connect, gai = socket.socket.connect, socket.getaddrinfo
    try:
        path = Path(__file__).resolve().parents[1] / "evals" / "f2_lookup_a1.py"
        spec = importlib.util.spec_from_file_location("f2_lookup_a1", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        socket.socket.connect, socket.getaddrinfo = connect, gai
    return mod


def test_the_whole_body_search_finds_a_window_split_across_two_strings(world):
    """A 200-character opinion window, split between two
    strings of a response, is missed by the per-string check and found here."""
    _, service, _, _, _ = world
    h = _a1_harness()
    clean = json.loads(json.dumps(service.handle(["347 us 483", "172 f3d 867"], key_id="t")))
    assert h.whole_body_hits([clean], list(BODY.values())) == 0
    planted = json.loads(json.dumps(clean))
    window = BODY[1][300:500]
    facts = planted["answers"][0]["clusters"]["1"]
    facts["caption_sides"] = [[window[:120], window[120:]]]   # two adjacent strings
    assert not any(len(x) >= 200 for x in h._strings(planted))
    assert h.whole_body_hits([planted], list(BODY.values())) == 1
    other = json.loads(json.dumps(clean))                      # and two adjacent values
    other["answers"][0]["hit"]["case_name"] = window[:120]
    other["answers"][0]["hit"]["year"] = window[120:]
    assert h.whole_body_hits([other], list(BODY.values())) == 1


def test_positive_control_the_window_test_finds_text_when_it_is_there(world):
    """Mutant 3: an answer carrying `opinion_text` is caught by the same test."""
    store, service, _, _, _ = world
    r = service.handle(["347 us 483"], key_id="t")
    r["answers"][0]["opinion_text"] = store.opinion_text(1)
    wire = json.dumps(r)
    assert any(BODY[1][i:i + 200] in wire for i in range(0, len(BODY[1]) - 200, 50))


# --- A5: refusals -----------------------------------------------------------------

@pytest.mark.parametrize("keys,why", [
    ("347 us 483", "keys must be a list"),
    (["Brown v. Board of Education, 347 U.S. 483"], "key 0"),
    (["347 us 483", "1" * 41], "key 1: longer than 40"),
    (["347 us 483", "347 üs 483"], "key 1: not ASCII"),
    (["347 zzqq 483"], "key 0: unknown reporter"),
    (["347 U.S. 483"], "key 0: not a canonical key"),
    (["347 brown us 483"], "key 0: unknown reporter"),
    (["347 us 483"] * (MAX_KEYS + 1), "at most 500"),
    ([347], "key 0: not a string"),
    # negative controls: the widened grammar still refuses these
    (["2015 il app (rebecca brunotte) 1"], "key 0"),   # a name past 12 characters
    (["2003 wl 12345678901"], "key 0"),                # 11 digits: the extractor stops at 10
])
def test_bad_requests_are_refused_whole_and_the_reason_echoes_nothing(world, keys, why):
    _, service, _, _, _ = world
    r = service.handle(keys, key_id="t")
    assert set(r) == {"refused"} and why in r["refused"]
    for k in keys if isinstance(keys, list) else [keys]:
        if isinstance(k, str) and len(k) > 3:
            assert k not in r["refused"]


def test_good_keys_pass_the_validator():
    assert validate_keys(["347 us 483", "172 f3d 867", "2019 wl 123456", "194 f app'x 12",
                          "2003 wl 21219794", "2015 il app (4th) 130072", "2007-nmca-1",
                          "2015 ohio 123456"])


# --- the grammar takes every key the client can build ---------------------------

def _sweep():
    import importlib.util  # noqa: PLC0415

    if not (Path(__file__).resolve().parents[1] / "evals").is_dir():
        pytest.skip("evals/ is not in this tree (a release)")
    path = Path(__file__).resolve().parents[1] / "evals" / "f2_key_grammar_sweep.py"
    spec = importlib.util.spec_from_file_location("f2_key_grammar_sweep", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_every_key_the_extractor_can_produce_is_in_the_grammar():
    out = _sweep().gate()
    assert out["keys"] > 1000 and out["refused"] == {}
    assert out["longest_key"] <= out["max_key_chars"]


def test_positive_control_the_sweep_finds_a_refusal_when_the_grammar_is_narrower(monkeypatch):
    """Why the sweep passes: it reaches the forms the first validator refused."""
    from beacon.groundtruth import lookup_keys  # noqa: PLC0415

    monkeypatch.setattr(lookup_keys, "_WL_KEY_RE", __import__("re").compile(r"^\d{4} wl \d{4,7}$"))
    out = _sweep().gate()
    assert sum(out["refused"].values()) == 3  # the 8-, 9- and 10-digit Westlaw pages


def test_the_sweep_refuses_suffixed_illinois_keys_without_the_illinois_branch(monkeypatch):
    """Why the NEUTRAL_CITE_RE re-pin holds: the sweep reaches the Illinois `-letter`
    keys, and only the grammar's Illinois branch admits them."""
    import re  # noqa: PLC0415

    from beacon.groundtruth import lookup_keys  # noqa: PLC0415

    states = "|".join(re.escape(s) for s in lookup_keys.neutral_states())
    court = r"(?: (?:ct ?app|civ app|app|cr))?(?: ?\([a-z0-9 ]{1,12}\))?"
    narrow = re.compile(rf"^\d{{4}} (?:{states}){court} \d{{1,6}}$")
    monkeypatch.setattr(lookup_keys, "_neutral_key_re", lambda: narrow)
    out = _sweep().gate()
    assert sum(out["refused"].values()) == 70


#: 🛑 The grammar is derived from these three patterns. If one changes, this fails
#: until `beacon.groundtruth.lookup_keys` has been reviewed against the new one and
#: the hash updated here.
#:
#: NEUTRAL_CITE_RE re-pinned 2026-10-23 for the Illinois `-letter` branch, after
#: review against `_neutral_key_re`'s matching `il ... -[a-z]` branch. The sweep
#: refuses no key with that branch and 70 without it
#: (test_the_sweep_refuses_suffixed_illinois_keys_without_the_illinois_branch).
EXTRACTOR_PATTERN_SHA256 = {
    "CITATION_RE": "e8f9eda2953a60db41daddfced70039b40504a72c1607f33d767eb2bcf114f7c",
    "NEUTRAL_CITE_RE": "2a6404907e721ecd11145aed3f5da28df2d6386dcdf255fc0541bbb7b7144f00",
    "WL_CITATION_RE": "26fd8948b56a23fb7df45a7b5214df1d40ed696253ebd2fd0008cdffd09387f5",
}


@pytest.mark.parametrize("name", sorted(EXTRACTOR_PATTERN_SHA256))
def test_the_extractor_patterns_the_grammar_follows_have_not_drifted(name):
    import hashlib  # noqa: PLC0415

    from beacon import extract  # noqa: PLC0415

    got = hashlib.sha256(getattr(extract, name).pattern.encode()).hexdigest()
    assert got == EXTRACTOR_PATTERN_SHA256[name], (
        f"extract.{name} changed: review lookup_keys against it, then update the pin"
    )


# --- one bad key never blanks a batch ----------------------------------------------

_MIXED = ["2020 IL App (a&b) 12", "347 U.S. 483", "172 F.3d 867", "2003 WL 21219794"]


def _prefetch_then_resolve(transport):
    src = RemoteLookupSource(transport)

    async def go():
        await src.prefetch(_MIXED)
        return [await src.resolve(c, need_text=True) for c in _MIXED]
    return src, asyncio.run(go())


def test_a_bad_key_reads_unreachable_alone_and_the_good_ones_resolve(world):
    _, _, transport, bodies, _ = world
    _, got = _prefetch_then_resolve(transport)
    assert not got[0].found and "outside the lookup grammar" in got[0].unavailable_reason
    assert [r.found for r in got[1:]] == [True, True, True]
    sent = [k for b in bodies for k in b["keys"]]
    assert len(bodies) == 1 and len(sent) == 3 and "(a&b)" not in " ".join(sent)


def test_positive_control_without_client_validation_the_batch_is_blanked(world, monkeypatch):
    """Why the test above passes: switch the client check off and the server's
    whole-request refusal takes all four keys with it."""
    from beacon.groundtruth import remote_lookup  # noqa: PLC0415

    _, _, transport, _, _ = world
    monkeypatch.setattr(remote_lookup, "key_problem", lambda key: None)
    _, got = _prefetch_then_resolve(transport)
    assert [r.found for r in got] == [False] * 4
    assert all("refused" in r.unavailable_reason for r in got)


def test_a_refused_request_is_unreachable_never_not_found(world):
    """Mutant 7: a refusal read as a miss would accuse a real citation."""
    async def refusing(keys):
        return {"refused": "key 0: unknown reporter"}

    r = _resolve(RemoteLookupSource(refusing), "347 U.S. 483", "Brown v. Board of Education")
    assert not r.found and not r.coverage_gap and "unreachable" in r.unavailable_reason


def test_the_lookup_tool_refuses_on_stdio():
    from beacon import mcp_server

    assert mcp_server._TRANSPORT != "streamable-http"
    r = asyncio.run(mcp_server.lookup_citations(["347 us 483"]))
    assert "refused" in r and "streamable-http" in r["refused"]


# --- A6: the record ---------------------------------------------------------------

def test_no_record_is_written_for_a_remote_lookup(world):
    _, _, transport, _, _ = world
    src = RemoteLookupSource(transport)
    _resolve(src, "347 U.S. 483", "Brown v. Board of Education")
    v = src.corpus_version()
    assert v["remote_snapshot_id"] and v["source"] == "remote lookup"
    with pytest.raises(ValueError, match="no snapshot_id"):
        SnapshotId.from_corpus_version(v)


def test_positive_control_the_local_arm_does_write_a_record(world):
    store, *_ = world
    assert SnapshotId.from_corpus_version(_local(store).corpus_version())


def test_a_response_with_no_snapshot_id_is_unreachable(world):
    """Mutant 5."""
    _, service, _, _, _ = world

    async def no_snapshot(keys):
        r = service.handle(keys, key_id="t")
        r.pop("snapshot_id")
        return r

    r = _resolve(RemoteLookupSource(no_snapshot), "347 U.S. 483", "Brown v. Board of Education")
    assert not r.found and "unreachable" in r.unavailable_reason


# --- A7: the log -------------------------------------------------------------------

def test_the_log_holds_counts_and_keys_and_no_bodies(world):
    _, service, _, _, tmp = world
    service.handle(["347 us 483", "999 f3d 1"], key_id="t")
    counts = (tmp / "log" / "lookup-counts.jsonl").read_text()
    keys = (tmp / "log" / "lookup-keys.jsonl").read_text()
    assert '"not_found": 1' in counts and "347 us 483" not in counts
    assert "347 us 483" in keys
    for blob in (counts, keys):
        assert "Brown" not in blob and "answers" not in blob and "claimants" not in blob


def test_keys_go_at_7_days_and_counts_at_30(tmp_path):
    """Mutant 8: with pruning off, the shifted clock leaves both files whole."""
    now = [1_800_000_000.0]
    log = LookupLog(tmp_path, clock=lambda: now[0])
    log.write(key_id="t", keys=["347 us 483"], not_found=0, snapshot_id="x")
    now[0] += 8 * 86400
    log.write(key_id="t", keys=["172 f3d 867"], not_found=0, snapshot_id="x")
    assert "347 us 483" not in log.keys_path.read_text()
    assert "172 f3d 867" in log.keys_path.read_text()
    assert len(log.counts_path.read_text().splitlines()) == 2
    now[0] += 23 * 86400
    log.write(key_id="t", keys=["250 f3d 10"], not_found=0, snapshot_id="x")
    assert len(log.counts_path.read_text().splitlines()) == 2


def test_the_daily_cap_refuses_the_request_that_would_pass_it(tmp_path):
    store = build_store(tmp_path / "s.sqlite")
    try:
        svc = LookupService(store, log=LookupLog(tmp_path / "log"), daily_key_cap=3)
        assert "answers" in svc.handle(["347 us 483", "172 f3d 867"], key_id="a")
        assert "quota" in svc.handle(["250 f3d 10", "999 f3d 1"], key_id="a")["refused"]
        assert "answers" in svc.handle(["250 f3d 10", "999 f3d 1"], key_id="b")
    finally:
        store.close()


# --- the printed caption travels as sides only ----------------------------------------

import test_printed_caption_rescue as _rpc  # noqa: E402

from beacon.checks.base import CheckContext  # noqa: E402
from beacon.checks.citation_existence import CitationExistenceCheck  # noqa: E402
from beacon.schema import Authority, Claim, MatterContext  # noqa: E402

AVILES, BRUNOTTE, NY = _rpc.AVILES, _rpc.BRUNOTTE, _rpc.NY


def _shipped_rpc_cases():
    """Every (case, cited, record) the shipped R-PC tests parametrise: rescues,
    standing flags and the court-line controls, so this file cannot pick easy
    ones. Plus one case that overrides the record name."""
    out = []
    for fn in vars(_rpc).values():
        for mark in getattr(fn, "pytestmark", []):
            if mark.name == "parametrize" and tuple(mark.args[0][:2]) == ("case", "cited"):
                out += [(p[0], p[1], (p[2:] or (None,))[0]) for p in mark.args[1]]
    out.append((NY, "New York v. Niagara-Wheatfield Central School District",
                "James v. Niagara-Wheatfield Central School District"))
    return out


RPC = _shipped_rpc_cases()


def _rpc_world(directory, cases):
    """A store holding one cluster per (case, record), each under its citation."""
    s = LocalOpinionStore(directory / "rpc.sqlite")
    s.ensure_claims_table()
    s.ensure_year_evidence_table()
    for cid, ((citation, record, head), override) in enumerate(cases, start=50):
        body = head + "\n\n" + "The court reasons through the record at length. " * 40
        s._db.execute("INSERT INTO clusters VALUES (?, ?, ?, ?, ?)",
                      (cid, override or record, 2013, "Published", 1))
        s._db.execute("INSERT INTO opinion_text VALUES (?, ?, ?, ?)", (cid, body, "010combined", 3))
        s._db.execute("INSERT INTO opinion_texts VALUES (?, ?, ?, ?, ?)", (cid, cid, body, "010combined", 3))
        s._db.execute("INSERT INTO citation_map VALUES (?, ?)", (canonical_key(citation), cid))
    s._db.commit()
    s.close()
    snapshot_manifest(directory / "rpc.sqlite", recompute=True)
    store = LocalOpinionStore(directory / "rpc.sqlite", read_only=True)
    service = LookupService(store, log=LookupLog(directory / "log"))

    async def transport(keys):
        return json.loads(json.dumps(service.handle(keys, key_id="t")))

    return store, service, transport


@pytest.fixture
def rpc_world(tmp_path):
    store, service, transport = _rpc_world(tmp_path, [(c, None) for c in (NY, AVILES, BRUNOTTE)])
    yield store, service, transport
    store.close()


class _V:
    class identity:
        @staticmethod
        def attest():
            return "none"

    def assert_independent(self):
        return None


class _A:
    def append(self, *a, **k):
        return "no-audit"


def _existence(source, citation, name):
    ctx = CheckContext(ground_truth=source, verifier=_V(), audit=_A(), correlation_id="t",
                       context=MatterContext(jurisdiction="federal"), content_digest="t")
    claim = Claim(claim_id="c1", text="x", cited_authorities=[Authority(citation=citation, case_name=name)])
    f = asyncio.run(CitationExistenceCheck().run([claim], ctx)).findings[0]
    return (str(f.determination), f.summary, f.basis, f.name_mismatch is None)


def test_the_shipped_rpc_cases_are_all_here():
    assert len(RPC) == 20


@pytest.mark.parametrize("case,cited,record", RPC)
def test_the_printed_caption_rule_decides_the_same_on_both_arms(tmp_path, case, cited, record):
    store, _, transport = _rpc_world(tmp_path, [(case, record)])
    try:
        local = _existence(_local(store), case[0], cited)
        remote = _existence(RemoteLookupSource(transport), case[0], cited)
    finally:
        store.close()
    assert remote == local


def test_positive_control_without_sides_a_rescue_is_lost(rpc_world):
    """Why the test above passes: the sides do the work. Strip them and the
    rescued name flag comes back on the remote arm only."""
    store, service, _ = rpc_world

    async def no_sides(keys):
        r = json.loads(json.dumps(service.handle(keys, key_id="t")))
        for a in r["answers"]:
            for facts in (a.get("clusters") or {}).values():
                facts["caption_sides"] = []
        return r

    case, cited = AVILES, "Aviles-Wynkoop v. Neal"
    local = _existence(_local(store), case[0], cited)
    remote = _existence(RemoteLookupSource(no_sides), case[0], cited)
    assert local[3] is True and remote[3] is False


def test_sides_are_capped_and_no_body_travels(rpc_world):
    _, service, _ = rpc_world
    wire = service.handle([canonical_key(c[0]) for c in (NY, AVILES, BRUNOTTE)], key_id="t")
    for a in wire["answers"]:
        for facts in a["clusters"].values():
            for pair in facts["caption_sides"]:
                assert pair is None or all(len(side) <= 199 for side in pair)
    assert "reasons through the record" not in json.dumps(wire)


def test_brunotte_squeeze_case_is_equivalent_in_its_own_right(tmp_path):
    """Side 2 is longer than the cap, so this case tests `_squeeze`."""
    from beacon.checks.citation_existence import _printed_sides  # noqa: PLC0415

    raw = _printed_sides(BRUNOTTE[2])
    assert raw is not None and len(raw[1]) > 199
    store, _, transport = _rpc_world(tmp_path, [(BRUNOTTE, None)])
    try:
        for cited in ("Brunotte v. Johnson", "Brunotte v. Kaplan"):
            local = _resolve(_local(store), BRUNOTTE[0], cited)
            remote = _resolve(RemoteLookupSource(transport), BRUNOTTE[0], cited)
            for f in fields(local):
                if f.name not in _TEXT_FIELDS:
                    assert getattr(remote, f.name) == getattr(local, f.name), (cited, f.name)
            assert _existence(_local(store), BRUNOTTE[0], cited) == _existence(
                RemoteLookupSource(transport), BRUNOTTE[0], cited)
    finally:
        store.close()


def test_the_rpc_cases_are_not_all_one_answer(tmp_path):
    """Why the equivalence above means something: on the local arm the 20 cases
    split into rescues, abstentions and standing flags, as the shipped tests say."""
    outcomes = []
    for i, (case, cited, record) in enumerate(RPC):
        d = tmp_path / str(i)
        d.mkdir()
        store, _, _ = _rpc_world(d, [(case, record)])
        try:
            outcomes.append(_existence(_local(store), case[0], cited)[0])
        finally:
            store.close()
    assert outcomes.count("verified_with_mismatch") == 13
    assert outcomes.count("verified") == 7


# --- over the wire: streamable-http on the loopback interface ---------------------

def _free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_main_binds_streamable_http_to_loopback(monkeypatch):
    import beacon.mcp_server as m

    # 🔴 SET BEFORE `main`, NOT AFTER. monkeypatch records the value it replaces
    # at set time; setting it after main() captured the value main() had just
    # written ("streamable-http"), so teardown restored that and every later
    # test ran in HTTP mode. Registering the restore first means teardown puts
    # back the value this test found, whatever it was.
    monkeypatch.setattr(m, "_TRANSPORT", None)
    for name in ("BEACON_AUTH_ISSUER", "BEACON_AUTH_RESOURCE", "BEACON_AUTH_JWKS",
                 "BEACON_AUTH_SCOPE", "BEACON_AUTH_LEEWAY"):
        monkeypatch.delenv(name, raising=False)
    # `main` now serves the app built by `http_app`, so the seam is the
    # serving call rather than `_mcp.run`. A default bind to 127.0.0.1 on the
    # requested port is asserted, and so is what the served app answers at
    # `/mcp`: the MCP initialize handshake, in process, no socket.
    served = []
    monkeypatch.setattr(
        m, "_serve_http", lambda app, host, port: served.append((app, host, port))
    )
    m.main("streamable-http", port=9191)
    assert [(host, port) for _, host, port in served] == [("127.0.0.1", 9191)]
    app = served[0][0]
    from starlette.testclient import TestClient

    with TestClient(app, base_url="http://127.0.0.1:9191") as client:
        response = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            },
            headers={"Accept": "application/json, text/event-stream"},
        )
    assert response.status_code == 200, response.text
    assert b"veriph.ai" in response.content


def test_the_tool_over_loopback_http_answers_what_the_service_answers(world, monkeypatch):
    """A real server process and a real MCP client, both on 127.0.0.1."""
    import os
    import subprocess
    import sys
    import time as _time

    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    store, service, _, _, tmp = world
    port = _free_port()
    # the served child guards itself, as the stdio and loopback children do:
    # it is a subprocess, so the conftest guard never sees its sockets. The
    # shared prelude (test_mcp_server_v2) installs the guard, records every
    # attempt to the netlog, and pins `shipped_source` to the in-memory stub.
    from test_mcp_server_v2 import CHILD_PREAMBLE

    netlog = tmp / "child-network-attempts.jsonl"
    netlog.touch()
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
           "BEACON_CONFTEST_PATH": str(Path(__file__).parent / "conftest.py"),
           "BEACON_NETLOG": str(netlog),
           "BEACON_LOOKUP_STORE": str(tmp / "s.sqlite"), "BEACON_LOOKUP_LOG": str(tmp / "srvlog"),
           "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
    code = CHILD_PREAMBLE + "import beacon.mcp_server as m\nm.main('streamable-http', port=%d)\n" % port
    proc = subprocess.Popen([sys.executable, "-B", "-c", code], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    keys = [canonical_key(c) for c, _ in CASES[:4]]
    try:
        import socket

        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                if proc.poll() is not None:
                    pytest.fail(proc.stderr.read().decode()[-2000:])
                _time.sleep(0.1)

        async def call():
            async with streamable_http_client(f"http://127.0.0.1:{port}/mcp") as (r, w):
                async with ClientSession(r, w) as session:
                    await session.initialize()
                    out = await session.call_tool("lookup_citations", {"keys": keys})
                    return out.structured_content

        got = asyncio.run(call())
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        proc.stderr.close()
    want = json.loads(json.dumps(service.handle(keys, key_id="t")))
    got = got.get("result", got)
    assert got == want and got["snapshot_id"]
    assert netlog.read_text().strip() == "", "the child reached the network"
    # The server logged keys and counts under the fixed loopback identity, no bodies.
    logged = (tmp / "srvlog" / "lookup-counts.jsonl").read_text()
    assert "loopback-unauthenticated" in logged and "claimants" not in logged


# --- the declared class "caption side truncated" --------------------------------------

#: Side 2 over the cap with the rescuing party past character 199: twenty docket
#: lines, which the printed-caption cleaner drops, stand before KEIA NEAL.
LONG_AVILES = (AVILES[0], AVILES[1],
               AVILES[2].replace(" KEIA NEAL et al.,", "No. 13-1240\n" * 20 + " KEIA NEAL et al.,"))


def _strip_sides(service):
    async def transport(keys):
        r = json.loads(json.dumps(service.handle(keys, key_id="t")))
        for a in r["answers"]:
            for facts in (a.get("clusters") or {}).values():
                facts["caption_sides"] = []
        return r
    return transport


def _classified(tmp_path, case, cited, r_transport=None, h=None):
    """Both arms on one claim, then the harness's own `classify_doc`."""
    from beacon.checks.citation_date import CitationDateCheck  # noqa: PLC0415

    h = h or _a1_harness()
    store, service, transport = _rpc_world(tmp_path, [(case, None)])
    claims = [Claim(claim_id="g0", text="x", cited_authorities=[Authority(citation=case[0], case_name=cited)])]
    rec = {"L": {}, "R": {}}

    async def go():
        arms = (("L", _local(store)), ("R", RemoteLookupSource(r_transport(service) if r_transport else transport)))
        for arm, src in arms:
            for chk in (CitationExistenceCheck(), CitationDateCheck()):
                for f in (await chk.run(claims, h._ctx(src))).findings:
                    rec[arm].setdefault(f"{f.check.value}|{f.claim_id}|{f.about_citation}", []).append(
                        f.model_dump(mode="json"))
        await h.classify_doc(claims, rec, store, str(tmp_path / "cf"), "", {})

    try:
        asyncio.run(go())
    finally:
        store.close()
    return rec


def test_a_cut_side_that_hides_the_rescue_classifies_declared(tmp_path):
    rec = _classified(tmp_path, LONG_AVILES, "Aviles-Wynkoop v. Neal")
    key = f"citation_existence|g0|{LONG_AVILES[0]}"
    assert rec["L"][key][0]["determination"] == "verified"
    assert rec["R"][key][0]["determination"] == "verified_with_mismatch"   # the difference is real
    assert rec["class"] == {key: "declared_caption_side_truncated"}
    assert rec["exposure"] == 1


def test_positive_control_the_unplanted_case_has_no_difference_and_no_exposure(tmp_path):
    rec = _classified(tmp_path, AVILES, "Aviles-Wynkoop v. Neal")
    assert rec["class"] == {} and rec["exposure"] == 0


def test_a_warning_on_a_short_side_is_undeclared(tmp_path):
    """(d): R warns where L verifies, but no side was cut."""
    rec = _classified(tmp_path, AVILES, "Aviles-Wynkoop v. Neal", r_transport=_strip_sides)
    assert list(rec["class"].values()) == ["d_no_cut_side"]


def test_a_cut_side_that_did_not_cause_the_warning_is_undeclared(tmp_path):
    """(e), negative 1: a side is cut, but R still differs with the cap lifted."""
    h = _a1_harness()
    real = h.uncapped_transport

    def stripped(store, logdir, mutant=""):
        inner = real(store, logdir, mutant)

        async def t(keys):
            r = await inner(keys)
            for a in r["answers"]:
                for facts in (a.get("clusters") or {}).values():
                    facts["caption_sides"] = []
            return r
        return t

    h.uncapped_transport = stripped
    rec = _classified(tmp_path, LONG_AVILES, "Aviles-Wynkoop v. Neal", r_transport=_strip_sides, h=h)
    assert list(rec["class"].values()) == ["e_uncapped_r_differs"]


def test_r_passing_where_l_warns_is_never_declared():
    """(b), negative 2: the unsafe direction. A plant on the classifier itself."""
    h = _a1_harness()
    warn = {"determination": "verified_with_mismatch", "severity": "warning", "name_mismatch": {"x": 1}}
    ok = {"determination": "verified", "severity": None, "name_mismatch": None}
    k = "citation_existence|g0|1 F.3d 1"
    assert h.classify(k, [warn], [ok], True, [warn]) == "b_not_verified_against_warning"
    assert h.classify(k, [ok], [warn], True, [ok]) == "declared_caption_side_truncated"


def test_a_date_difference_is_never_declared():
    """(a), negative 3."""
    h = _a1_harness()
    ok = {"determination": "verified", "severity": None, "name_mismatch": None}
    warn = {"determination": "verified_with_mismatch", "severity": "warning", "name_mismatch": None}
    assert h.classify("citation_date|g0|1 F.3d 1", [ok], [warn], True, [ok]) == "a_not_existence"


def test_a_difference_in_another_field_is_never_declared():
    """(c)."""
    h = _a1_harness()
    ok = {"determination": "verified", "severity": None, "name_mismatch": None, "not_in_corpus": False}
    warn = {"determination": "verified_with_mismatch", "severity": "warning", "name_mismatch": {"x": 1},
            "not_in_corpus": True}
    assert h.classify("citation_existence|g0|1 F.3d 1", [ok], [warn], True, [ok]) == "c_other_fields"
