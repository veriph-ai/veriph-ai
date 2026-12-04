"""`post()` on the shared quota client, and `citation_claims` in the snapshot fingerprint.

Both came from a measurement: the endpoint is `POST citation-lookup`
and the client was GET-only; and a WAL-resident write to `citation_claims`
moved nothing the snapshot id reads.
"""
from __future__ import annotations

import email.message
import inspect
import io
import json
import os
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import beacon.groundtruth.courtlistener_quota as q
from beacon.groundtruth import local_store as ls


@pytest.fixture(autouse=True)
def _beacon_network_on(monkeypatch):
    """This file drives the gated quota client; keep its behaviour as it was."""
    monkeypatch.setenv("BEACON_NETWORK", "on")


@pytest.fixture
def quota(tmp_path, monkeypatch):
    """Isolated ledger, zero spacing, fake token. Restores what was FOUND."""
    ledger = tmp_path / "ledger.json"
    saved = (q.LEDGER, q.LEDGER_LOCK, q.TIER1["spacing"])
    q.LEDGER, q.LEDGER_LOCK = str(ledger), str(ledger) + ".lock"
    q.TIER1["spacing"] = 0.0
    monkeypatch.setattr(q, "_token", lambda: "test-token")
    yield ledger
    q.LEDGER, q.LEDGER_LOCK, q.TIER1["spacing"] = saved


def _ok(payload):
    def fake(req, timeout=60):
        return io.BytesIO(json.dumps(payload).encode())
    return fake


def _429(retry_after: str | None):
    def fake(req, timeout=60):
        hdrs = email.message.Message()
        if retry_after is not None:
            hdrs["Retry-After"] = retry_after
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", hdrs, io.BytesIO(b""))
    return fake


# ------------------------------------------------------------------ post()

def test_post_takes_its_slot_before_the_request_exists(quota, monkeypatch):
    """Same property `get` has: accounting survives a crash between slot and call."""
    seen_at_call = {}
    def fake(req, timeout=60):
        seen_at_call["n"] = q.requests_last_24h()
        return io.BytesIO(b"[]")
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    before = q.requests_last_24h()
    q.post("https://example.test/api/rest/v4/citation-lookup/", {"text": "978 F.3d 842"})
    assert seen_at_call["n"] == before + 1, "the ledger must already hold the slot when the request goes out"


def test_post_sends_a_json_body_as_a_post(quota, monkeypatch):
    """Explicit `encoding="json"`. This test once exercised the DEFAULT, and the
    default was wrong: it silently returned `[]` from a form-reading endpoint for
    eight live requests. The default is now form; JSON is opt-in."""
    captured = {}
    def fake(req, timeout=60):
        captured["method"] = req.get_method()
        captured["body"] = json.loads(req.data.decode())
        captured["ctype"] = req.get_header("Content-type")
        captured["auth"] = req.get_header("Authorization")
        return io.BytesIO(b'[{"citation": "978 F.3d 842"}]')
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    out = q.post("https://example.test/x", {"text": "978 F.3d 842"}, encoding="json")
    assert captured == {"method": "POST", "body": {"text": "978 F.3d 842"},
                        "ctype": "application/json", "auth": "Token test-token"}
    assert out == [{"citation": "978 F.3d 842"}]


def test_get_and_post_share_one_429_path(quota, monkeypatch):
    """🔑 THE STRUCTURAL ASSERTION. Neither entry point carries its own 429
    branch; both raise the same QuotaStop from the same place. A copy of the
    block back into either function turns this red."""
    # By STRUCTURE, not by grepping source: a docstring that mentions 429 is
    # not a 429 branch, and the first form of this test fired on exactly that.
    import ast, textwrap
    def has_except(fn) -> bool:
        tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
        return any(isinstance(n, ast.ExceptHandler) for n in ast.walk(tree))
    for fn in (q.get, q.post):
        assert not has_except(fn), f"{fn.__name__} carries its own exception handling"
    assert has_except(q._accounted), "the shared path is where the 429 branch must live"

    monkeypatch.setattr(urllib.request, "urlopen", _429("2"))
    with pytest.raises(q.QuotaStop) as g:
        q.get("https://example.test/g")
    # ⚠️ Fresh ledger before the second call. The first version ran both against
    # one ledger: get's 429 wrote `server_window_opens_at`, and post was then
    # refused by `account()` BEFORE any request — "server Retry-After in force".
    # That is the ledger honouring the server's window, which is correct, and
    # it is not the branch under test.
    Path(quota).unlink()
    with pytest.raises(q.QuotaStop) as p:
        q.post("https://example.test/p", {"text": "x"})
    assert "boundary" in str(g.value) and "boundary" in str(p.value)


def test_a_429_records_the_ledgers_own_prediction_beside_retry_after(quota, monkeypatch):
    """If `citation-lookup` throttles on its own, the
    server's Retry-After will disagree with what the ledger expected, and that
    disagreement should be a recorded fact rather than a guess."""
    monkeypatch.setattr(urllib.request, "urlopen", _429("2"))
    with pytest.raises(q.QuotaStop):
        q.post("https://example.test/p", {"text": "x"})
    led = json.loads(Path(quota).read_text())
    last = led["last_429"]
    assert last["method"] == "POST" and last["retry_after"] == 2.0
    assert "ledger_seen_at_slot" in last and "hour" in last["ledger_seen_at_slot"]


# ------------------------------------------------------- the fingerprint

def _scratch(path: Path) -> None:
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")   # BEFORE any fingerprint: switching mode rewrites the header
    for t in ls._SNAPSHOT_TABLES:
        db.execute(f"CREATE TABLE {t} (id INTEGER PRIMARY KEY, v TEXT)")
    db.commit(); db.close()


def test_a_write_to_citation_claims_moves_the_fingerprint_and_the_old_instrument_missed_it(tmp_path):
    """Both halves in one test, because the second is what makes the first
    evidence. The fix is that the fingerprint moves. The positive control is
    that the fingerprint RESTRICTED TO THE FOUR PRE-FIX TABLES does not — which
    is exactly what a caller saw before today: an id reported current over a
    store that had changed."""
    db = tmp_path / "scratch.sqlite"
    _scratch(db)
    before = ls._corpus_fingerprint(db)
    assert "max_rowid_citation_claims" in before

    con = sqlite3.connect(db)
    con.execute("INSERT INTO citation_claims (v) VALUES ('978 f3d 842')")
    con.commit()
    # ⚠️ Hold the connection open across the second fingerprint. Closing the
    # LAST connection checkpoints and deletes the WAL, which moves the main
    # file's bytes and mtime — and then the pre-fix instrument WOULD see a
    # change, for the wrong reason, and the positive control would be vacuous.
    after = ls._corpus_fingerprint(db)
    con.close()

    assert after != before, "the fingerprint must move on a WAL-resident insert into citation_claims"
    assert after["max_rowid_citation_claims"] == 1 and before["max_rowid_citation_claims"] is None

    old_keys = {"bytes", "mtime_ns", "max_rowid_citation_map", "max_rowid_clusters",
                "max_rowid_opinion_text", "max_rowid_opinion_texts"}
    pre_fix = lambda fp: {k: v for k, v in fp.items() if k in old_keys}
    assert pre_fix(after) == pre_fix(before), \
        "positive control: the pre-fix instrument sees NO change — that is the defect this closes"


def test_the_tuple_carries_every_table_the_store_writes():
    assert "citation_claims" in ls._SNAPSHOT_TABLES


# ------------------------------------------------- the fingerprint SCHEMA

def _sidecar(db: Path, fp: dict, schema=None, snapshot_id="oldid0000000000") -> None:
    m = {"snapshot_id": snapshot_id, "stale": False, "fingerprint": fp, "counts": {}}
    if schema is not None:
        m["fingerprint_schema"] = schema
    (db.parent / ls.SNAPSHOT_SIDECAR).write_text(json.dumps(m))


def test_a_recomputed_manifest_carries_the_schema_version(tmp_path):
    db = tmp_path / "s.sqlite"; _scratch(db)
    m = ls.snapshot_manifest(db, recompute=True)
    assert m["fingerprint_schema"] == ls._FINGERPRINT_SCHEMA == 2
    assert m["snapshot_id"] and m["stale"] is False


def test_an_old_sidecar_is_reported_as_a_schema_change_not_a_store_change(tmp_path):
    """An id that moved because the FUNCTION changed must be
    distinguishable, from the artefact, from one that moved because the STORE did."""
    db = tmp_path / "s.sqlite"; _scratch(db)
    live = ls._corpus_fingerprint(db)
    old = {k: v for k, v in live.items() if k != "max_rowid_citation_claims"}   # the schema-1 shape
    _sidecar(db, old)                                                          # no schema field = 1
    m = ls.snapshot_manifest(db)
    assert m["snapshot_id"] is None and m["stale"] is True
    sc = m["schema_change"]
    assert sc == {"from_schema": 1, "to_schema": 2,
                  "keys_added": ["max_rowid_citation_claims"], "keys_removed": [],
                  "agree_on_all_shared_keys": True, "previous_snapshot_id": "oldid0000000000"}
    assert "SCHEMA changed, not the store" in m["reason"]


def test_a_real_store_change_is_NOT_labelled_a_schema_change(tmp_path):
    """🔑 THE DISCRIMINATING CONTROL. Same keys, one value moved: that is the
    store changing, and it must not be softened into a schema note."""
    db = tmp_path / "s.sqlite"; _scratch(db)
    live = ls._corpus_fingerprint(db)
    moved = dict(live); moved["max_rowid_clusters"] = 999                      # same keys, different value
    _sidecar(db, moved, schema=2)
    m = ls.snapshot_manifest(db)
    assert m["snapshot_id"] is None and "schema_change" not in m
    assert "SCHEMA changed" not in m["reason"]


# ------------------------------------------ form encoding, and the body 429

def test_post_sends_form_encoding_by_default_because_that_is_what_the_endpoint_reads(quota, monkeypatch):
    """🔴 Eight live requests returned `[]` — the documented response for text
    with NO citations — because a JSON body carries no `text` field to a
    form-reading view. The endpoint's example is `curl --data 'text=…'`."""
    captured = {}
    def fake(req, timeout=60):
        captured["ctype"] = req.get_header("Content-type")
        captured["body"] = req.data.decode()
        return io.BytesIO(b"[]")
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    q.post("https://example.test/citation-lookup/", {"text": "978 F.3d 842"})
    assert captured["ctype"] == "application/x-www-form-urlencoded"
    assert captured["body"] == "text=978+F.3d+842"


def test_post_json_is_still_available_for_an_endpoint_that_documents_it(quota, monkeypatch):
    captured = {}
    def fake(req, timeout=60):
        captured["ctype"] = req.get_header("Content-type"); captured["body"] = json.loads(req.data.decode())
        return io.BytesIO(b"{}")
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    q.post("https://example.test/x", {"a": 1}, encoding="json")
    assert captured == {"ctype": "application/json", "body": {"a": 1}}


def _429_body(body: bytes):
    def fake(req, timeout=60):
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", email.message.Message(), io.BytesIO(body))
    return fake


@pytest.mark.parametrize("key", ["wait_until", "wait_util"])
def test_a_429_with_wait_in_the_body_and_no_header_is_retryable(quota, monkeypatch, key):
    """The endpoint's own throttle: 429, no Retry-After header, an ISO-8601
    datetime in the body. Read only the header and this is 'no Retry-After',
    non-retryable, and a run that needed one minute is truncated. Both
    spellings, because the docs write `wait_util`."""
    from datetime import datetime, timedelta, timezone
    when = (datetime.now(timezone.utc) + timedelta(seconds=45)).isoformat()
    monkeypatch.setattr(urllib.request, "urlopen", _429_body(json.dumps({key: when}).encode()))
    with pytest.raises(q.QuotaStop) as e:
        q.post("https://example.test/citation-lookup/", {"text": "x"})
    assert e.value.retry_in is not None and 40 <= e.value.retry_in <= 50, e.value.retry_in
    assert "no Retry-After" not in str(e.value)
    led = json.loads(Path(quota).read_text())
    assert led["last_429"]["retry_after_source"] == f"body:{key}"


def test_a_429_with_neither_header_nor_body_still_reads_as_no_retry_after(quota, monkeypatch):
    """⭐ POSITIVE CONTROL for the branch above: the pre-existing 'no
    Retry-After' path must still exist, or the body parse has swallowed it."""
    monkeypatch.setattr(urllib.request, "urlopen", _429_body(b""))
    with pytest.raises(q.QuotaStop) as e:
        q.post("https://example.test/x", {"text": "x"})
    assert "no Retry-After" in str(e.value)
    assert json.loads(Path(quota).read_text())["last_429"]["retry_after_source"] is None
