"""MCP tidy 4b: one test group per rule, R1 to R7.

R1 the not-run notice, R2 a fractional `exp`, R3 `answered_by` per call, R4a the
text limit, R4b the audit tip and a damaged line, R5 the refusal words and the
module-state comments, R6 a Decided line that could not be read, R7 file modes.

No test here opens a socket, and each writes only under `tmp_path`.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import math
import os
import sqlite3
import stat

import pytest

import beacon.mcp_server as m
from beacon import private_files as pf
from beacon.call_log import CallLog
from beacon.groundtruth import courtlistener as cl
from beacon.groundtruth.courtlistener import Resolution, decided_from_texts
from beacon.lookup_service import LookupLog
from beacon.provenance import (
    UNREADABLE_LINE,
    UNREADABLE_PREDECESSOR,
    AuditLog,
    AuditLogUnreadable,
    EventType,
)
from beacon.schema import (
    CheckClass,
    Determination,
    Finding,
    GateStatus,
    VerificationVerdict,
)
from beacon.verifier.choose import (
    answered_counts,
    call_models,
    close_call,
    note_answer,
    open_call,
)

POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason="modes are set on macOS and Linux only")


@pytest.fixture(autouse=True)
def _apart(tmp_path, monkeypatch):
    """Module state restored, and every log under this test's own folder."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BEACON_CALL_LOG", str(tmp_path / "calls"))
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    for name in ("_gate", "_audit", "_lookup", "_AUTH"):
        monkeypatch.setattr(m, name, None)
    monkeypatch.setattr(m, "_TRANSPORT", "streamable-http")


def _verdict(not_run: list[CheckClass], event_id: str = "test") -> VerificationVerdict:
    return VerificationVerdict(
        status=GateStatus.WARNING,
        findings=[],
        conflict_log=[],
        checks_not_run=not_run,
        audit_event_id=event_id,
    )


# ------------------------------------------------------------ R1. not-run notice


def test_r1_the_notice_names_the_checks_in_the_served_words():
    not_run = [CheckClass.ADVERSE_AUTHORITY_OMISSION, CheckClass.CITATION_EXISTENCE]
    out = m._render(_verdict(not_run))
    labels = ", ".join(m.check_label(c) for c in not_run)
    assert out["not_run_notice"] == (
        "These checks did not run, in whole or in part. Nothing in the findings "
        "shows that they pass: " + labels + "."
    )
    assert out["checks_not_run"] == [c.value for c in not_run]


def test_r1_no_notice_when_every_check_ran():
    assert m._render(_verdict([]))["not_run_notice"] is None


# ------------------------------------------------------------ R2. fractional exp


def _auth_parts():
    from test_mcp_auth import (
        RSA_SIGNER, base_claims, make_config, token_for, verify, write_jwks,
    )

    return RSA_SIGNER, base_claims, make_config, token_for, verify, write_jwks


def test_r2_a_fractional_exp_is_rounded_up_on_the_access_token(tmp_path):
    signer, base_claims, make_config, token_for, verify, write_jwks = _auth_parts()
    config = make_config(write_jwks(tmp_path / "jwks.json", signer))
    claims = base_claims()
    claims["exp"] = claims["exp"] + 0.25
    info = verify(config, token_for(signer, payload=claims))
    assert info is not None
    assert info.expires_at == math.ceil(claims["exp"] + config.leeway)
    assert info.expires_at > claims["exp"] + config.leeway


def test_r2_an_integer_exp_is_exp_plus_leeway_as_before(tmp_path):
    signer, base_claims, make_config, token_for, verify, write_jwks = _auth_parts()
    config = make_config(write_jwks(tmp_path / "jwks.json", signer))
    claims = base_claims()
    info = verify(config, token_for(signer, payload=claims))
    assert info is not None
    assert info.expires_at == claims["exp"] + config.leeway
    assert isinstance(info.expires_at, int)


# ------------------------------------------------------------ R3. answered_by per call


class _CountingVerifier:
    def __init__(self) -> None:
        self.answered_models: dict[str, int] = {}


class _InterleavedGate:
    """Each call notes its own model, waits for the other call, then notes it again."""

    def __init__(self) -> None:
        self._verifier = _CountingVerifier()
        self.both_in = asyncio.Event()
        self.arrived = 0

    async def verify(self, request):
        model = request.output_text
        note_answer(self._verifier, model)
        self.arrived += 1
        if self.arrived == 2:
            self.both_in.set()
        await self.both_in.wait()
        # A task the call starts shares the call's set.
        await asyncio.create_task(self._note_later(model + "-task"))
        note_answer(self._verifier, model)
        return model

    async def _note_later(self, model: str) -> None:
        await asyncio.sleep(0)
        note_answer(self._verifier, model)


def _wire_interleaved(monkeypatch) -> _InterleavedGate:
    gate = _InterleavedGate()
    monkeypatch.setitem(m._SOURCES, "courtlistener", lambda: gate)
    monkeypatch.setattr(m, "_render", lambda verdict, audit=None: {"verdict": verdict})
    monkeypatch.setattr(m, "_get_audit", lambda: None)
    monkeypatch.setattr(m, "model_statement", lambda verifier: {})
    return gate


def test_r3_two_calls_at_once_through_one_gate_each_name_only_their_own(monkeypatch):
    gate = _wire_interleaved(monkeypatch)

    async def both():
        return await asyncio.gather(
            m._run("model-a", None, None, None), m._run("model-b", None, None, None)
        )

    a, b = asyncio.run(both())
    assert a["model"]["answered_by"] == ["model-a", "model-a-task"]
    assert b["model"]["answered_by"] == ["model-b", "model-b-task"]
    # The per-verifier counts still hold every answer, for the other callers.
    assert answered_counts(gate._verifier) == {
        "model-a": 2, "model-a-task": 1, "model-b": 2, "model-b-task": 1,
    }


def test_r3_a_call_closes_its_set_even_when_the_gate_raises(monkeypatch):
    from beacon.verifier import choose

    class _Raising:
        _verifier = _CountingVerifier()

        async def verify(self, request):
            note_answer(self._verifier, "model-x")
            raise RuntimeError("gate failed")

    monkeypatch.setitem(m._SOURCES, "courtlistener", lambda: _Raising())
    after = []

    async def go():
        with pytest.raises(RuntimeError):
            await m._run("t", None, None, None)
        after.append(choose._CALL_MODELS.get())

    asyncio.run(go())
    assert after == [None], "no call is open after the call ended"


def test_r3_outside_a_call_note_answer_only_counts():
    verifier = _CountingVerifier()
    note_answer(verifier, "m1")
    note_answer(verifier, "m1")
    assert verifier.answered_models == {"m1": 2}
    seen, token = open_call()
    try:
        note_answer(verifier, "m2")
        note_answer(verifier, "m2")
    finally:
        close_call(token)
    note_answer(verifier, "m3")
    assert call_models(seen) == ["m2"]
    assert verifier.answered_models == {"m1": 2, "m2": 2, "m3": 1}


@pytest.mark.parametrize("site", ["base", "local"])
def test_r3_both_update_sites_go_through_note_answer(site):
    from beacon import verifier

    module = getattr(__import__(verifier.__name__, fromlist=[site]), site)
    source = inspect.getsource(module)
    assert "note_answer(self," in source
    assert "self.answered_models[" not in source


# ------------------------------------------------------------ R4a. text limit

_VERIFY_TOOLS = {
    "verify_filing": {},
    "verify_citations": {},
    "verify_adverse_authority": {"jurisdiction": "scotus"},
}
_LONG = {"refused": True, "reason": "the text is longer than 5000000 characters"}


def _calls(tmp_path):
    path = tmp_path / "calls" / "calls.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _no_gate(*args, **kwargs):
    raise AssertionError("the gate was built for a text over the limit")


@pytest.mark.parametrize("tool", sorted(_VERIFY_TOOLS))
def test_r4a_a_text_over_the_limit_is_refused_before_anything_runs(
    tool, tmp_path, monkeypatch
):
    monkeypatch.setattr(m, "build_gate", _no_gate)
    text = "x" * (m.MAX_TEXT_CHARS + 1)
    fn = m._mcp._tool_manager.get_tool(tool).fn
    assert asyncio.run(fn(text=text, **_VERIFY_TOOLS[tool])) == _LONG
    asyncio.run(m._mcp.call_tool(tool, {"text": text, **_VERIFY_TOOLS[tool]}))
    # Both ways in write a call record; each says refused.
    records = _calls(tmp_path)
    assert [(r["tool"], r["outcome"]) for r in records] == [(tool, "refused")] * 2
    assert not (tmp_path / "audit.jsonl").exists(), "the audit file was not opened"
    assert m._gate is None and m._audit is None


@pytest.mark.parametrize("tool", sorted(_VERIFY_TOOLS))
def test_r4a_a_text_of_exactly_the_limit_is_not_refused(tool, monkeypatch):
    ran = []

    async def stub_run(text, *args, **kwargs):
        ran.append(len(text))
        return {"ran": True}

    monkeypatch.setattr(m, "_run", stub_run)
    fn = m._mcp._tool_manager.get_tool(tool).fn
    text = "x" * m.MAX_TEXT_CHARS
    assert asyncio.run(fn(text=text, **_VERIFY_TOOLS[tool])) == {"ran": True}
    assert ran == [5_000_000]


def test_r4a_the_limit_is_five_million():
    assert m.MAX_TEXT_CHARS == 5_000_000


# ------------------------------------------------------------ R4b. audit tip, damaged line

GARBAGE = "secret words, not a record"
NOT_A_RECORD = json.dumps({"secret": "words"})


def _three(tmp_path):
    """Three good records, and their lines."""
    path = tmp_path / "good.jsonl"
    log = AuditLog(path)
    recs = [log.append(EventType.CHECK_EXECUTED, "c1", {"n": i}) for i in range(3)]
    return recs, path.read_text(encoding="utf-8").splitlines()


def test_r4b_append_reads_only_the_last_line(tmp_path, monkeypatch):
    recs, lines = _three(tmp_path)
    path = tmp_path / "audit.jsonl"
    # A damaged line earlier in the file does not stop an append.
    path.write_text("\n".join([lines[0], GARBAGE, lines[1]]) + "\n", encoding="utf-8")
    import beacon.provenance as prov

    reads = []
    real = prov._read_record
    monkeypatch.setattr(prov, "_read_record", lambda line: reads.append(1) or real(line))
    new = AuditLog(path).append(EventType.CHECK_EXECUTED, "c2")
    assert len(reads) == 1, "only the last line was parsed"
    assert new.prev_hash == recs[1].record_hash


@pytest.mark.parametrize("last", [GARBAGE, NOT_A_RECORD])
def test_r4b_a_damaged_last_line_refuses_the_append_and_names_the_file(tmp_path, last):
    _, lines = _three(tmp_path)
    path = tmp_path / "audit.jsonl"
    path.write_text(lines[0] + "\n" + last + "\n\n", encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(AuditLogUnreadable) as raised:
        AuditLog(path).append(EventType.CHECK_EXECUTED, "c2")
    assert str(path) in str(raised.value)
    assert GARBAGE not in str(raised.value) and "secret" not in str(raised.value)
    assert path.read_bytes() == before, "nothing was written"


def test_r4b_a_long_last_line_is_read_whole(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    first = log.append(EventType.CHECK_EXECUTED, "c1", {"pad": "y" * 200_000})
    assert log.append(EventType.CHECK_EXECUTED, "c1").prev_hash == first.record_hash


def test_r4b_verify_chain_reports_a_damaged_line_and_the_link_after_it(tmp_path):
    recs, lines = _three(tmp_path)
    path = tmp_path / "audit.jsonl"
    path.write_text(
        "\n".join([lines[0], GARBAGE, "", lines[1], lines[2]]) + "\n", encoding="utf-8"
    )
    breaks = AuditLog(path).verify_chain()
    assert [(b.index, b.event_id) for b in breaks] == [(1, ""), (2, recs[1].event_id)]
    assert breaks[0].reason.startswith("line could not be read as a record")
    assert breaks[0].reason == UNREADABLE_LINE
    assert breaks[1].reason == UNREADABLE_PREDECESSOR
    assert breaks[1].reason == (
        "its predecessor could not be read, so its link is not checked"
    )


def test_r4b_a_file_with_no_damaged_line_verifies_as_before(tmp_path):
    _three(tmp_path)
    log = AuditLog(tmp_path / "good.jsonl")
    assert log.verify_chain() == []
    # Positive control: an edited record is still a break at its own index (its
    # successor links to the stored hash, which did not change).
    lines = log.path.read_text(encoding="utf-8").splitlines()
    lines[1] = lines[1].replace('"n":1', '"n":9')
    log.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert [b.index for b in log.verify_chain()] == [1]


def test_r4b_iterating_and_records_for_skip_a_damaged_line(tmp_path):
    recs, lines = _three(tmp_path)
    path = tmp_path / "audit.jsonl"
    path.write_text("\n".join([lines[0], NOT_A_RECORD, lines[1]]) + "\n", encoding="utf-8")
    log = AuditLog(path)
    assert [r.event_id for r in log] == [recs[0].event_id, recs[1].event_id]
    assert [r.event_id for r in log.records_for("c1")] == [
        recs[0].event_id, recs[1].event_id,
    ]


def test_r4b_a_tool_answer_says_the_chain_is_not_intact(tmp_path):
    recs, lines = _three(tmp_path)
    path = tmp_path / "audit.jsonl"
    path.write_text("\n".join([lines[0], GARBAGE, lines[1]]) + "\n", encoding="utf-8")
    block = m._chain_block(_verdict([], recs[0].event_id), AuditLog(path))
    assert block["available"] is True
    assert block["chain_intact"] is False
    assert block["chain_breaks"][0] == {"index": 1, "reason": UNREADABLE_LINE}
    # Control: the same records with no damaged line are intact.
    good = AuditLog(tmp_path / "good.jsonl")
    intact = m._chain_block(_verdict([], recs[0].event_id), good)
    assert intact["chain_intact"] is True


def test_r4b_the_docstring_says_where_for_an_unreadable_line():
    import beacon.provenance as prov

    doc = " ".join(prov.__doc__.split())
    assert "will say where, including for a line that cannot be read as a record" in doc


@pytest.mark.parametrize("damaged", [True, False])
def test_r4b_the_cli_still_refuses_a_log_with_a_row_that_cannot_be_read(tmp_path, damaged):
    from beacon import cli
    from beacon.record_log import RecordLogRefused

    _, lines = _three(tmp_path)
    path = tmp_path / "audit.jsonl"
    body = [lines[0], GARBAGE, lines[1]] if damaged else lines
    path.write_text("\n".join(body) + "\n", encoding="utf-8")
    audit = AuditLog(path)
    record = tmp_path / "r.md"
    if damaged:
        with pytest.raises(RecordLogRefused) as raised:
            cli._write_record(record, None, audit, None, {}, None)
        assert str(raised.value) == (
            f"the audit log {str(path)!r} holds a row that cannot be read"
        )
        assert GARBAGE not in str(raised.value)
    else:
        # Control: an intact log passes the refusal and fails later, on the
        # verdict this test does not supply.
        with pytest.raises(Exception) as raised:
            cli._write_record(record, None, audit, None, {}, None)
        assert not isinstance(raised.value, RecordLogRefused)
    assert not record.exists()


def test_r4b_the_cli_does_not_refuse_a_log_whose_only_break_is_a_readable_edit(tmp_path):
    # p2 SHOULD-2: the refusal above is for a row that cannot be read, not for
    # any break. A record edited after it was written still reads as a record;
    # its break is "tampered", and R4b does not refuse on it here.
    from beacon import cli
    from beacon.provenance import UNREADABLE_LINE
    from beacon.record_log import RecordLogRefused

    _, lines = _three(tmp_path)
    edited = json.loads(lines[1])
    edited["payload"] = {"n": 99}
    path = tmp_path / "audit.jsonl"
    path.write_text("\n".join([lines[0], json.dumps(edited), lines[2]]) + "\n", encoding="utf-8")
    audit = AuditLog(path)
    breaks = list(audit.verify_chain())
    # The input is what it claims to be: a break, and none of them unreadable.
    assert breaks and not any(b.reason.startswith(UNREADABLE_LINE) for b in breaks)
    record = tmp_path / "r.md"
    with pytest.raises(Exception) as raised:
        cli._write_record(record, None, audit, None, {}, None)
    assert not isinstance(raised.value, RecordLogRefused)
    assert not record.exists()


# ------------------------------------------------------------ R5. refusal words, state


def test_r5_lookup_with_auth_and_no_verified_identity_is_refused_in_new_words(
    monkeypatch,
):
    monkeypatch.setattr(m, "_AUTH", object())
    reached = []
    monkeypatch.setattr(m, "_get_lookup", lambda: reached.append(1))
    tool = m._mcp._tool_manager.get_tool("lookup_citations")
    assert asyncio.run(tool.fn(keys=["347 us 483"])) == {
        "refused": "authentication is configured and no verified caller identity is present"
    }
    assert reached == []


@pytest.mark.parametrize("name", ["_TRANSPORT", "_AUTH"])
def test_r5_the_module_state_comments_say_one_process_serves_one_app(name):
    lines = inspect.getsource(m).split("\n")
    (at,) = [i for i, line in enumerate(lines) if line.startswith(f"{name}:")]
    above = []
    for line in reversed(lines[:at]):
        if not line.startswith("#:"):
            break
        above.insert(0, line[2:].strip())
    comment = " ".join(above)
    assert "the last app built in this process" in comment
    assert "one process serves one app" in comment


# ------------------------------------------------------------ R6. Decided line unread


@pytest.fixture
def decided(monkeypatch):
    """Set what `decided_year_from_texts` does; it is read at call time."""
    import beacon.decided_line as dl

    def set_to(result):
        def fake(texts):
            if isinstance(result, BaseException):
                raise result
            return result

        monkeypatch.setattr(dl, "decided_year_from_texts", fake)

    return set_to


@pytest.mark.parametrize(
    "returns,sub_error,expected",
    [
        (1954, None, (1954, "read")),
        (1954, RuntimeError("x"), (1954, "read")),
        (None, None, (None, "none")),
        (None, sqlite3.OperationalError("no such table: opinion_texts"), (None, "none")),
        (None, sqlite3.OperationalError("disk I/O error"), (None, "unread")),
        # p3-F12: the phrase must BEGIN the message; one that only contains or
        # ends with it is another failure, so the line is unread.
        (None, sqlite3.OperationalError("cannot read: no such table"), (None, "unread")),
        (None, RuntimeError("no such table"), (None, "unread")),
        (ValueError("head"), None, (None, "unread")),
    ],
)
def test_r6_one_rule_gives_read_none_or_unread(decided, returns, sub_error, expected):
    decided(returns)
    assert decided_from_texts("text", [], sub_error) == expected


def test_r6_a_resolution_states_nothing_by_default():
    assert Resolution(found=False).decided_line is None


def _store(tmp_path):
    from beacon.groundtruth.local_store import LocalOpinionStore

    s = LocalOpinionStore(tmp_path / "d.sqlite")
    s._db.execute("INSERT INTO citation_map VALUES ('978 f3d 842', 4800525)")
    s._db.execute(
        "INSERT INTO clusters VALUES "
        "(4800525, 'Velasco Lopez v. Decker', 2021, 'Published', 1)"
    )
    s._db.execute(
        "INSERT INTO opinion_texts VALUES (1, 4800525, ?, '010combined', 3)",
        ("UNITED STATES COURT OF APPEALS\nDecided: October 27, 2020\n" + "Words. " * 60,),
    )
    s._db.commit()
    return s


def _resolve_local(store):
    src = cl.CourtListenerSource(api_token="stub-token", local_store=store,
                                 local_authoritative=True)
    return asyncio.run(src.resolve("978 F.3d 842", need_text=True))


def test_r6_the_local_path_reads_the_line(tmp_path):
    s = _store(tmp_path)
    r = _resolve_local(s)
    s.close()
    assert (r.decided_year, r.decided_line) == (2020, "read")


def test_r6_the_local_path_says_unread_when_the_sub_text_read_fails(tmp_path, monkeypatch):
    s = _store(tmp_path)

    def broken(cluster_id):
        raise sqlite3.DatabaseError("database disk image is malformed")

    monkeypatch.setattr(s, "opinion_texts", broken)
    monkeypatch.setattr(s, "opinion_text", lambda cluster_id: "no line here " * 60)
    r = _resolve_local(s)
    s.close()
    assert (r.decided_year, r.decided_line) == (None, "unread")


def test_r6_the_local_path_says_none_for_an_older_store(tmp_path, monkeypatch):
    s = _store(tmp_path)

    def older(cluster_id):
        raise sqlite3.OperationalError("no such table: opinion_texts")

    monkeypatch.setattr(s, "opinion_texts", older)
    monkeypatch.setattr(s, "opinion_text", lambda cluster_id: "no line here " * 60)
    r = _resolve_local(s)
    s.close()
    assert (r.decided_year, r.decided_line) == (None, "none")


def test_r6_the_lookup_answer_carries_the_state_and_the_remote_one_equals_it(
    tmp_path, monkeypatch
):
    from beacon.groundtruth.remote_lookup import RemoteLookupSource
    from beacon.lookup_service import LookupService, _cluster_facts
    from test_lookup_endpoint import build_store

    store = build_store(tmp_path / "s.sqlite")
    try:
        assert _cluster_facts(store, 1)["decided_line"] in {"read", "none"}

        def broken(cluster_id):
            raise sqlite3.DatabaseError("malformed")

        monkeypatch.setattr(store, "opinion_texts", broken)
        monkeypatch.setattr(store, "opinion_text", lambda cluster_id: "no line " * 60)
        facts = _cluster_facts(store, 1)
        assert (facts["decided_year"], facts["decided_line"]) == (None, "unread")

        service = LookupService(store, log=LookupLog(tmp_path / "log"))

        async def transport(keys):
            return json.loads(json.dumps(service.handle(list(keys), key_id="t")))

        async def both():
            remote = await RemoteLookupSource(transport).resolve(
                "347 U.S. 483", need_text=True
            )
            local = await cl.CourtListenerSource(
                local_store=store, local_authoritative=True
            ).resolve("347 U.S. 483", need_text=True)
            return remote, local

        remote, local = asyncio.run(both())
        assert remote.decided_line == local.decided_line == "unread"
        assert remote.decided_year == local.decided_year
    finally:
        store.close()


def _older(cluster_id):
    raise sqlite3.OperationalError("no such table: opinion_texts")


def _malformed(cluster_id):
    raise sqlite3.DatabaseError("database disk image is malformed")


@pytest.mark.parametrize(
    "sub_texts,expected",
    [(None, (2020, "read")), (_older, (None, "none")), (_malformed, (None, "unread"))],
    ids=["read", "none", "unread"],
)
def test_r6_the_lookup_facts_give_each_state_exactly_as_the_local_path(
    tmp_path, monkeypatch, sub_texts, expected
):
    # The lookup-facts path on its own, for each of the three states: the facts,
    # the remote answer built from them and the local path give the same pair.
    from beacon.groundtruth.remote_lookup import RemoteLookupSource
    from beacon.lookup_service import LookupService, _cluster_facts

    from beacon.groundtruth.local_store import snapshot_manifest

    store = _store(tmp_path)
    store.ensure_claims_table()
    store.ensure_year_evidence_table()
    store._db.commit()
    snapshot_manifest(tmp_path / "d.sqlite", recompute=True)
    try:
        if sub_texts is not None:
            monkeypatch.setattr(store, "opinion_texts", sub_texts)
            monkeypatch.setattr(store, "opinion_text", lambda cid: "no line here " * 60)
        facts = _cluster_facts(store, 4800525)
        assert (facts["decided_year"], facts["decided_line"]) == expected

        service = LookupService(store, log=LookupLog(tmp_path / "log"))

        async def transport(keys):
            return json.loads(json.dumps(service.handle(list(keys), key_id="t")))

        async def both():
            remote = await RemoteLookupSource(transport).resolve(
                "978 F.3d 842", need_text=True
            )
            local = await cl.CourtListenerSource(
                local_store=store, local_authoritative=True
            ).resolve("978 F.3d 842", need_text=True)
            return remote, local

        remote, local = asyncio.run(both())
        assert (remote.decided_year, remote.decided_line) == expected
        assert (local.decided_year, local.decided_line) == expected
    finally:
        store.close()


def _three_ways(tmp_path, store, key="978 F.3d 842", cluster_id=4800525):
    """The (year, state) pairs from the lookup facts, the remote answer, the local path."""
    from beacon.groundtruth.remote_lookup import RemoteLookupSource
    from beacon.lookup_service import LookupService, _cluster_facts

    facts = _cluster_facts(store, cluster_id)
    service = LookupService(store, log=LookupLog(tmp_path / "log"))

    async def transport(keys):
        return json.loads(json.dumps(service.handle(list(keys), key_id="t")))

    async def both():
        remote = await RemoteLookupSource(transport).resolve(key, need_text=True)
        local = await cl.CourtListenerSource(
            local_store=store, local_authoritative=True
        ).resolve(key, need_text=True)
        return remote, local

    remote, local = asyncio.run(both())
    return [
        (facts["decided_year"], facts["decided_line"]),
        (remote.decided_year, remote.decided_line),
        (local.decided_year, local.decided_line),
    ]


def _snapshot_store(tmp_path):
    from beacon.groundtruth.local_store import snapshot_manifest

    store = _store(tmp_path)
    store.ensure_claims_table()
    store.ensure_year_evidence_table()
    store._db.commit()
    snapshot_manifest(tmp_path / "d.sqlite", recompute=True)
    return store


def test_r6_the_lookup_facts_say_unread_when_the_head_cannot_be_read(
    tmp_path, monkeypatch, decided
):
    # The other way to unread: decided_year_from_texts raises, every read worked.
    store = _snapshot_store(tmp_path)
    try:
        decided(ValueError("a head that cannot be read"))
        assert _three_ways(tmp_path, store) == [(None, "unread")] * 3
    finally:
        store.close()


def test_r6_the_lookup_facts_say_read_when_the_main_text_gives_the_year(
    tmp_path, monkeypatch
):
    # A failed sub-text read with a year in the main text is read, not unread.
    store = _snapshot_store(tmp_path)
    try:
        monkeypatch.setattr(store, "opinion_texts", _malformed)
        monkeypatch.setattr(
            store,
            "opinion_text",
            lambda cid: "UNITED STATES COURT OF APPEALS\nDecided: October 27, 2020\n"
            + "Words. " * 60,
        )
        assert _three_ways(tmp_path, store) == [(2020, "read")] * 3
    finally:
        store.close()


def test_r6_the_lookup_description_ends_with_the_sentence():
    description = m._mcp._tool_manager.get_tool("lookup_citations").description
    assert description.endswith(
        "Each found answer's decided_line is read, none (no Decided line was found "
        "in the texts read) or unread (the line could not be read)."
    )


def _year_row(decided_line, *, D=None, F=2021, K=2021, cited=2021, found=True):
    from test_citation_date_check import _resolution, _run

    r = _resolution(D=D, F=F, K=K, found=found)
    r.decided_line = decided_line
    finding, _ = _run(cited, r)
    return finding


@pytest.mark.parametrize("cited", [2021, 2019])
def test_r6_an_unread_line_gives_no_determination_on_the_year(cited):
    from test_citation_date_check import CITE

    f = _year_row("unread", cited=cited)
    assert f.determination is Determination.UNVERIFIED
    assert f.basis == (
        f"{CITE}: the opinion's Decided line could not be read, so the year is not "
        "compared with it; no determination on the year "
        "(Decided line None, date_filed 2021, key year 2021)."
    )


def test_r6_an_unread_line_gives_its_reason_when_every_other_source_is_impeached():
    # p3-F3: the unread rule must run before the all-impeached return. The
    # verdict is UNVERIFIED either way; the reason given must be the unread one.
    from datetime import date

    from test_citation_date_check import CITE

    today = date.today().year
    late = today + 2
    f = _year_row("unread", F=late, K=late, cited=2021)
    assert f.determination is Determination.UNVERIFIED
    assert f.basis == (
        f"{CITE}: the opinion's Decided line could not be read, so the year is not "
        "compared with it; no determination on the year "
        f"(Decided line None, date_filed None, key year None; impeached as later than "
        f"{today}: date_filed {late}, key year {late})."
    )


@pytest.mark.parametrize("state", [None, "none"])
def test_r6_otherwise_the_year_row_is_as_before(state):
    # Control for the rule above: the same sources decide when nothing is unread.
    assert _year_row(state).determination is Determination.VERIFIED
    assert _year_row(state, cited=2019).determination is Determination.FLAGGED


def test_r6_a_line_in_hand_still_governs_and_earlier_checks_keep_their_place():
    assert _year_row("unread", D=2021, F=2020, K=2020).determination is (
        Determination.VERIFIED
    )
    missing = _year_row("unread", found=False)
    assert "could not be read" not in missing.basis


# ------------------------------------------------------------ R7. file modes


def _mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.fixture(params=[0o022, 0o000, 0o077, 0o277])
def umask(request):
    old = os.umask(request.param)
    try:
        yield request.param
    finally:
        os.umask(old)


@posix_only
def test_r7_new_folders_and_files_are_private_under_any_umask(tmp_path, umask):
    deep = tmp_path / "a" / "b" / "c"
    pf.make_dirs(deep)
    for folder in (tmp_path / "a", tmp_path / "a" / "b", deep):
        assert _mode(folder) == 0o700
    for i, mode in enumerate(["a", "w", "x", "ab", "wb", "xb"]):
        path = deep / f"f{i}"
        with pf.open_private(path, mode, encoding=None if "b" in mode else "utf-8") as fh:
            fh.write(b"z" if "b" in mode else "z")
        assert _mode(path) == 0o600, mode


@posix_only
def test_r7_what_exists_keeps_its_mode(tmp_path):
    folder = tmp_path / "kept"
    folder.mkdir()
    os.chmod(folder, 0o755)
    pf.make_dirs(folder / "new")
    assert _mode(folder) == 0o755 and _mode(folder / "new") == 0o700
    path = folder / "f"
    path.write_text("one\n")
    os.chmod(path, 0o644)
    with pf.open_private(path, "a", encoding="utf-8") as fh:
        fh.write("two\n")
    assert _mode(path) == 0o644 and path.read_text() == "one\ntwo\n"
    with pf.open_private(path, "w", encoding="utf-8") as fh:
        fh.write("three\n")
    assert _mode(path) == 0o644 and path.read_text() == "three\n"
    with pytest.raises(FileExistsError):
        pf.open_private(path, "x", encoding="utf-8")
    assert path.read_text() == "three\n"
    not_a_folder = tmp_path / "plain"
    not_a_folder.write_text("")
    with pytest.raises(FileExistsError):
        pf.make_dirs(not_a_folder)


@posix_only
def test_r7_a_replaced_file_keeps_its_mode_and_a_new_one_is_private(tmp_path):
    dest, tmp = tmp_path / "d", tmp_path / "d.tmp"
    for wanted in (0o644, 0o640):
        dest.write_text("old")
        os.chmod(dest, wanted)
        tmp.write_text("new")
        pf.keep_mode(tmp, dest)
        assert _mode(tmp) == wanted
    tmp.unlink()
    dest.unlink()
    tmp.write_text("new")
    os.chmod(tmp, 0o644)
    pf.keep_mode(tmp, dest)
    assert _mode(tmp) == 0o600


def test_r7_open_private_refuses_a_read_mode(tmp_path):
    with pytest.raises(ValueError):
        pf.open_private(tmp_path / "f", "r")


def test_r7_on_windows_nothing_sets_a_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(pf, "_posix", lambda: False)
    old = os.umask(0o022)
    try:
        pf.make_dirs(tmp_path / "w" / "x")
        with pf.open_private(tmp_path / "w" / "x" / "f", "w", encoding="utf-8") as fh:
            fh.write("z")
        tmp = tmp_path / "t"
        tmp.write_text("")
        os.chmod(tmp, 0o644)
        pf.keep_mode(tmp, tmp_path / "missing")
    finally:
        os.umask(old)
    if POSIX:
        # The plain calls under umask 022: what Beacon did before.
        assert _mode(tmp_path / "w" / "x") == 0o755
        assert _mode(tmp_path / "w" / "x" / "f") == 0o644
        assert _mode(tmp) == 0o644


@pytest.fixture(params=[0o022, 0o277], ids=["umask022", "umask277"])
def wide_umask(request):
    # 022 widens nothing a plain create asks for; 277 narrows the owner too, so a
    # writer that leaves the mode to the create call alone, with no chmod, fails.
    old = os.umask(request.param)
    try:
        yield
    finally:
        os.umask(old)


@posix_only
def test_r7_the_call_log_is_private_and_a_prune_keeps_its_mode(tmp_path, wide_umask):
    from datetime import UTC, datetime, timedelta

    from beacon.call_log import COUNT_LOG_DAYS

    now = datetime(2026, 11, 10, 12, tzinfo=UTC)
    log = CallLog(tmp_path / "calls" / "deep", clock=lambda: now.timestamp())
    log.write(at=now, key_id="k", tool="t", scopes=[], outcome="ok", duration_ms=1,
              counts={})
    assert _mode(tmp_path / "calls") == 0o700 and _mode(log.path.parent) == 0o700
    assert _mode(log.path) == 0o600
    assert _mode(log.path.parent / "calls.jsonl.lock") == 0o600
    os.chmod(log.path, 0o640)
    os.chmod(log.path.parent, 0o750)
    log.write(at=now, key_id="k", tool="t", scopes=[], outcome="ok", duration_ms=1,
              counts={})
    assert _mode(log.path) == 0o640, "an appended call log keeps its mode"
    assert _mode(log.path.parent) == 0o750, "an existing folder keeps its mode"
    old = (now - timedelta(days=COUNT_LOG_DAYS + 1)).isoformat()
    with log.path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": old, "tool": "expired"}) + "\n")
    log.prune()
    assert [r["tool"] for r in log.rows()] == ["t", "t"], "the prune did rewrite"
    assert _mode(log.path) == 0o640


@posix_only
def test_r7_the_lookup_logs_are_private_and_a_prune_keeps_their_mode(
    tmp_path, wide_umask
):
    from datetime import UTC, datetime, timedelta

    from beacon.lookup_service import COUNT_LOG_DAYS, KEY_LOG_DAYS

    now = datetime(2026, 11, 10, 12, tzinfo=UTC)
    log = LookupLog(tmp_path / "lookup" / "deep", clock=lambda: now.timestamp())
    log.write(key_id="k", keys=["347 us 483"], not_found=0, snapshot_id="s")
    assert _mode(tmp_path / "lookup") == 0o700
    for path in (log.counts_path, log.keys_path, log.counts_path.parent / "lookup.lock"):
        assert _mode(path) == 0o600, path.name
    os.chmod(log.keys_path, 0o640)
    old = (now - timedelta(days=max(KEY_LOG_DAYS, COUNT_LOG_DAYS) + 1)).isoformat()
    with log.keys_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": old, "key_id": "x", "keys": []}) + "\n")
    log.prune()
    assert all(r["key_id"] == "k" for r in log._rows(log.keys_path))
    assert _mode(log.keys_path) == 0o640


@posix_only
def test_r7_the_audit_file_and_its_folder_are_private(tmp_path, wide_umask):
    path = tmp_path / "audit" / "a.jsonl"
    AuditLog(path).append(EventType.CHECK_EXECUTED, "c1")
    assert _mode(path.parent) == 0o700 and _mode(path) == 0o600
    os.chmod(path, 0o644)
    os.chmod(path.parent, 0o750)
    AuditLog(path).append(EventType.CHECK_EXECUTED, "c1")
    assert _mode(path) == 0o644, "an appended file keeps its mode"
    assert _mode(path.parent) == 0o750, "an existing folder keeps its mode"
    second = tmp_path / "audit" / "new" / "b.jsonl"
    AuditLog(second).append(EventType.CHECK_EXECUTED, "c1")
    assert _mode(second.parent) == 0o700 and _mode(second) == 0o600


@posix_only
def test_r7_intake_writes_are_private(tmp_path, wide_umask):
    from beacon import intake

    out = tmp_path / "out" / "deep"
    intake.prepare_out(out)
    assert _mode(tmp_path / "out") == 0o700 and _mode(out) == 0o700
    intake.write_record(out, {"k": 1})
    assert _mode(out / intake.RECORD_NAME) == 0o600


@posix_only
def test_r7_the_cli_record_file_is_private(tmp_path, wide_umask):
    from beacon import cli

    source = inspect.getsource(cli._write_record)
    assert 'open_private(record, "x"' in source
    record = tmp_path / "r.md"
    with pf.open_private(record, "x", encoding="utf-8") as fh:
        fh.write("r\n")
    assert _mode(record) == 0o600


@posix_only
def test_r7_a_saved_snapshot_is_private(tmp_path, wide_umask):
    from beacon.groundtruth.documents import DocumentCorpusSource, SourceRef

    snaps = tmp_path / "snaps" / "deep"
    source = DocumentCorpusSource(snapshot_dir=snaps, allow_network=False)
    ref = SourceRef(raw="https://example.test/a", kind="url",
                    target="https://example.test/a")
    source.save_snapshot(ref, "the text", "a title")
    path = source._snapshot_path(ref)
    assert path.exists() and _mode(path) == 0o600
    folder = path.parent
    while folder != tmp_path:
        assert _mode(folder) == 0o700, folder.name
        folder = folder.parent


@posix_only
def test_r7_the_opinion_cache_is_private(tmp_path, wide_umask):
    class _Response:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"plain_text": "the opinion's words"}

    async def fake_request(*args, **kwargs):
        return _Response()

    cache = tmp_path / "cache" / "deep"
    src = cl.CourtListenerSource(api_token="stub-token", opinion_cache_dir=cache)
    src._request = fake_request
    assert asyncio.run(src._fetch_opinion_text(7)) == "the opinion's words"
    assert _mode(tmp_path / "cache") == 0o700 and _mode(cache) == 0o700
    assert _mode(cache / "7.txt") == 0o600


@posix_only
def test_r7_the_quota_ledger_and_lock_are_private(tmp_path, monkeypatch, wide_umask):
    from beacon.groundtruth import courtlistener_quota as q

    ledger = tmp_path / "ledger.json"
    monkeypatch.setattr(q, "LEDGER", str(ledger))
    monkeypatch.setattr(q, "LEDGER_LOCK", str(ledger) + ".lock")
    with q._ledger_lock():
        pass
    assert _mode(str(ledger) + ".lock") == 0o600
    q._save({"requests": 0})
    assert _mode(ledger) == 0o600
    os.chmod(ledger, 0o640)
    q._save({"requests": 1})
    assert _mode(ledger) == 0o640, "a replaced ledger keeps its mode"
