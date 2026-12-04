"""Store build: the CLI and MCP use the local store when one is present.

The plan for the store build was accepted with conditions S1-S3.

🔴 The defect these exist for: `LocalOpinionStore(path)` creates whatever it is handed
(mkdir, read-write connect, CREATE TABLE IF NOT EXISTS). A mistyped store path would
become an EMPTY store, and an empty authoritative store returns UNVERIFIED on every
citation, silently. So a store that is named but wrong must REFUSE, and must leave the
filesystem exactly as it found it.

Every test isolates all three candidates (env, XDG, legacy), so none can pass by
reading the author's real store.
"""

from __future__ import annotations

import sqlite3

import pytest

from beacon import cli, entities, mcp_server
from beacon.groundtruth import local_store
from beacon.groundtruth.courtlistener import shipped_source
from beacon.groundtruth.local_store import LocalOpinionStore, StoreInvalid

DOC = "This document cites nothing.\n"


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """No env store and an empty XDG home."""
    monkeypatch.delenv("BEACON_LOCAL_STORE", raising=False)
    monkeypatch.delenv("COURTLISTENER_API_TOKEN", raising=False)
    monkeypatch.delenv("BEACON_VERIFIER_API_KEY", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    entities._party_forms.cache_clear()
    yield tmp_path
    entities._party_forms.cache_clear()


def _valid_store(path) -> None:
    st = LocalOpinionStore(path)
    st._db.execute("INSERT INTO citation_map VALUES (?, ?)", ("1 u.s. 1", 1))
    st._db.commit()
    st.close()


def _empty_schema_store(path) -> None:
    st = LocalOpinionStore(path)
    st.close()


def _snapshot(path):
    """Everything a refusal must leave unchanged: existence, size, mtime, and the
    names in the parent directory (so a created -wal/-shm or new file shows)."""
    parent = path.parent
    return (
        path.exists(),
        path.stat().st_size if path.is_file() else None,
        path.stat().st_mtime_ns if path.exists() else None,
        sorted(p.name for p in parent.iterdir()) if parent.exists() else None,
    )


def _bad_store(kind: str, root):
    p = root / "bad" / "beacon.sqlite"
    if kind == "missing":
        p.parent.mkdir(parents=True)
    elif kind == "zero_bytes":
        p.parent.mkdir(parents=True)
        p.write_bytes(b"")
    elif kind == "schema_no_rows":
        p.parent.mkdir(parents=True)
        _empty_schema_store(p)
    elif kind == "directory":
        p.mkdir(parents=True)
    return p


BAD = ["missing", "zero_bytes", "schema_no_rows", "directory"]


# --- C3: fail closed (S1: a SET env never falls through) ---------------------


@pytest.mark.parametrize("kind", BAD)
def test_cli_refuses_a_bad_env_store_and_touches_nothing(kind, isolated, monkeypatch, capsys):
    bad = _bad_store(kind, isolated)
    # A valid store at the XDG default proves the env does not fall through to it.
    xdg = isolated / "xdg" / "beacon" / "courtlistener" / "beacon.sqlite"
    xdg.parent.mkdir(parents=True)
    _valid_store(xdg)
    monkeypatch.setenv("BEACON_LOCAL_STORE", str(bad))
    doc = isolated / "doc.txt"
    doc.write_text(DOC)
    before = _snapshot(bad)
    rc = cli.main(["check", str(doc)])
    err = capsys.readouterr().err
    assert rc == 2
    assert str(bad) in err
    assert _snapshot(bad) == before


@pytest.mark.parametrize("kind", BAD)
def test_mcp_build_gate_raises_on_a_bad_env_store(kind, isolated, monkeypatch):
    bad = _bad_store(kind, isolated)
    monkeypatch.setenv("BEACON_LOCAL_STORE", str(bad))
    before = _snapshot(bad)
    with pytest.raises(StoreInvalid) as e:
        mcp_server.build_gate(audit_path=str(isolated / "audit.jsonl"))
    assert str(bad) in str(e.value)
    assert _snapshot(bad) == before


@pytest.mark.parametrize("kind", ["zero_bytes", "schema_no_rows", "directory"])
def test_a_bad_store_at_a_default_location_refuses_too(kind, isolated):
    """Only an ABSENT default falls through. One that exists but fails is refused."""
    bad = _bad_store(kind, isolated)
    xdg = isolated / "xdg" / "beacon" / "courtlistener" / "beacon.sqlite"
    xdg.parent.mkdir(parents=True)
    bad.rename(xdg) if kind != "directory" else xdg.mkdir()
    with pytest.raises(StoreInvalid):
        local_store.resolve_store_path()


# --- C2: no store, no change --------------------------------------------------


def test_no_store_anywhere_is_today_s_api_path(isolated):
    source, grounding = shipped_source(api_token=None)
    assert source._local_store is None
    assert source._local_authoritative is False
    assert grounding["store"] is None
    assert grounding["mode"] == "api"


def test_cli_says_when_no_store_was_used(isolated, capsys):
    doc = isolated / "doc.txt"
    doc.write_text(DOC)
    cli.main(["check", str(doc)])
    out = capsys.readouterr().out
    assert "store: none" in out
    assert "quote notes not placed: 0" in out


# --- D1/D4: a present store is used, authoritative ----------------------------


def test_an_xdg_store_is_found_and_used_authoritatively(isolated):
    xdg = isolated / "xdg" / "beacon" / "courtlistener" / "beacon.sqlite"
    xdg.parent.mkdir(parents=True)
    _valid_store(xdg)
    source, grounding = shipped_source(api_token=None)
    assert source._local_store is not None
    assert source._local_authoritative is True
    assert grounding["store"] == str(xdg)
    assert grounding["mode"] == "authoritative"
    assert grounding["validated"] == "schema and non-empty; completeness not checked"
    source._local_store.close()


def test_the_env_store_wins_over_a_default(isolated, monkeypatch):
    env = isolated / "env" / "beacon.sqlite"
    env.parent.mkdir(parents=True)
    _valid_store(env)
    xdg = isolated / "xdg" / "beacon" / "courtlistener" / "beacon.sqlite"
    xdg.parent.mkdir(parents=True)
    _valid_store(xdg)
    monkeypatch.setenv("BEACON_LOCAL_STORE", str(env))
    assert local_store.resolve_store_path() == env


def test_cli_names_the_store_it_used(isolated, monkeypatch, capsys):
    env = isolated / "env" / "beacon.sqlite"
    env.parent.mkdir(parents=True)
    _valid_store(env)
    monkeypatch.setenv("BEACON_LOCAL_STORE", str(env))
    doc = isolated / "doc.txt"
    doc.write_text(DOC)
    cli.main(["check", str(doc)])
    out = capsys.readouterr().out
    assert f"store: {env}" in out
    assert "authoritative" in out
    assert "completeness not checked" in out


def test_mcp_render_carries_the_grounding_block(isolated, monkeypatch):
    env = isolated / "env" / "beacon.sqlite"
    env.parent.mkdir(parents=True)
    _valid_store(env)
    monkeypatch.setenv("BEACON_LOCAL_STORE", str(env))
    monkeypatch.setattr(mcp_server, "_gate", None)
    gate, _audit = mcp_server.build_gate(audit_path=str(isolated / "audit.jsonl"))
    assert mcp_server.grounding_of(gate)["store"] == str(env)


# --- C4: entities uses the same resolver --------------------------------------


def test_entities_uses_the_xdg_store(isolated):
    xdg = isolated / "xdg" / "beacon" / "courtlistener" / "beacon.sqlite"
    xdg.parent.mkdir(parents=True)
    _valid_store(xdg)
    assert entities._corpus_path() == str(xdg)


def test_entities_refuses_a_bad_env_store_instead_of_falling_through(isolated, monkeypatch):
    bad = _bad_store("missing", isolated)
    monkeypatch.setenv("BEACON_LOCAL_STORE", str(bad))
    with pytest.raises(StoreInvalid):
        entities._corpus_path()


def test_entities_with_no_store_has_no_corpus(isolated):
    assert entities._corpus_path() is None


def test_validation_is_read_only_on_a_valid_store(isolated):
    p = isolated / "v" / "beacon.sqlite"
    p.parent.mkdir(parents=True)
    _valid_store(p)
    with sqlite3.connect(p) as db:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before = _snapshot(p)
    local_store.validate_store(p)
    assert _snapshot(p)[:3] == before[:3]


# --- S2 follow-up, REVERSED 2026-10-12: a read-only store now WORKS --------------
# Earlier, a read-only store was refused with exit 2 (S2 option a), because the open
# was read-write. A shipped run now opens the store READ-ONLY. So the refusal is no
# longer needed, and these two tests now pin the opposite: the run uses the store and
# leaves it exactly as it found it.


@pytest.fixture
def read_only_store(isolated, monkeypatch):
    """A VALID store whose file and directory cannot be written."""
    d = isolated / "ro"
    d.mkdir()
    p = d / "beacon.sqlite"
    _valid_store(p)
    with sqlite3.connect(p) as db:
        db.execute("PRAGMA journal_mode=DELETE")  # no -wal/-shm left beside it
    p.chmod(0o444)
    d.chmod(0o555)
    monkeypatch.setenv("BEACON_LOCAL_STORE", str(p))
    yield p
    d.chmod(0o755)
    p.chmod(0o644)


def test_cli_uses_a_read_only_store_and_changes_nothing(read_only_store, isolated, capsys):
    doc = isolated / "doc.txt"
    doc.write_text(DOC)
    before = _snapshot(read_only_store)
    rc = cli.main(["check", str(doc)])
    out, err = capsys.readouterr()
    assert rc != 2, err
    assert f"store: {read_only_store}" in out
    assert _snapshot(read_only_store) == before


def test_mcp_build_gate_uses_a_read_only_store(read_only_store, isolated, monkeypatch):
    monkeypatch.setattr(mcp_server, "_gate", None)
    before = _snapshot(read_only_store)
    gate, _audit = mcp_server.build_gate(audit_path=str(isolated / "audit.jsonl"))
    assert mcp_server.grounding_of(gate)["store"] == str(read_only_store)
    assert _snapshot(read_only_store) == before
