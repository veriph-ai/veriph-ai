"""A shipped run opens the store READ-ONLY and leaves it exactly as it found it.

The read-write open (`courtlistener.py:1702`, `local_store.py:240`) is fixed to read-only,
with a test, before any beta run.

🔴 THE DEFECT. `shipped_source` built `LocalOpinionStore(path)`, which connects
read-write, sets `journal_mode=WAL`, runs CREATE TABLE IF NOT EXISTS and the column
migration. Then `corpus_version()` fingerprinted it with a plain `mode=ro` open, which on
a WAL-mode file CREATES -wal and -shm beside it. So every shipped run could write to a
254 GB snapshot store. (The -wal beside the real store vanished during a suite run on
2026-10-12; that cause is NOT attributed to this path, only consistent with it.)

These tests use a WAL-mode store with no -wal beside it, because that is the real
store's state and the one in which a plain `mode=ro` open creates files. The positive
control at the end shows that the read-write open DOES change the same snapshot, so a
pass here is not a snapshot that cannot see a change.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from beacon.groundtruth import local_store
from beacon.groundtruth.courtlistener import shipped_source
from beacon.groundtruth.local_store import LocalOpinionStore, StoreInvalid, read_only_uri

from test_store_build import _snapshot, _valid_store, isolated  # noqa: F401  (fixture)


@pytest.fixture
def wal_store(isolated, monkeypatch):
    """A valid WAL-mode store with no -wal or -shm beside it: the real store's shape."""
    p = isolated / "s" / "beacon.sqlite"
    p.parent.mkdir()
    _valid_store(p)
    # closing(): `with sqlite3.connect()` commits but does not close, and Windows refuses
    # to delete a -wal that an open connection holds (WinError 32).
    with closing(sqlite3.connect(p)) as db:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    for side in ("-wal", "-shm"):
        p.with_name(p.name + side).unlink(missing_ok=True)
    with open(p, "rb") as f:
        assert f.read(20)[18:20] == b"\x02\x02", "precondition: the file is WAL mode"
    monkeypatch.setenv("BEACON_LOCAL_STORE", str(p))
    return p


def test_shipped_source_and_corpus_version_change_nothing(wal_store):
    before = _snapshot(wal_store)
    source, grounding = shipped_source(api_token=None)
    assert source._local_store.read_only is True
    assert grounding["store"] == str(wal_store)
    source.corpus_version()
    source._local_store.close()
    assert _snapshot(wal_store) == before


def test_the_store_reads_through_the_read_only_open(wal_store):
    st = LocalOpinionStore(wal_store, read_only=True)
    n = st._db.execute("SELECT COUNT(*) FROM citation_map").fetchone()[0]
    st.close()
    assert n == 1


def test_a_write_through_the_read_only_open_raises(wal_store):
    before = _snapshot(wal_store)
    st = LocalOpinionStore(wal_store, read_only=True)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        st._db.execute("INSERT INTO citation_map VALUES (?, ?)", ("2 u.s. 2", 2))
    st.close()
    assert _snapshot(wal_store) == before


def test_a_missing_path_is_not_created(isolated):
    p = isolated / "nowhere" / "beacon.sqlite"
    with pytest.raises(sqlite3.OperationalError):
        LocalOpinionStore(p, read_only=True)
    assert not p.parent.exists()


def test_the_uri_rule(isolated):
    p = isolated / "u.sqlite"
    assert read_only_uri(p).endswith("?mode=ro&immutable=1")
    p.with_name(p.name + "-wal").write_bytes(b"")
    assert read_only_uri(p).endswith("?mode=ro")


def test_a_failed_open_still_refuses_with_the_path(isolated, monkeypatch):
    """An unopenable store is still StoreInvalid naming the path, not a traceback."""
    p = isolated / "s" / "beacon.sqlite"
    p.parent.mkdir()
    _valid_store(p)
    monkeypatch.setenv("BEACON_LOCAL_STORE", str(p))

    def boom(*a, **k):
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr("beacon.groundtruth.courtlistener.LocalOpinionStore", boom)
    with pytest.raises(StoreInvalid) as e:
        shipped_source(api_token=None)
    assert str(p) in str(e.value)
    assert "read-only" in str(e.value)


def test_positive_control_the_read_write_open_does_change_the_snapshot(wal_store):
    """Without this, an unchanged snapshot could mean the snapshot cannot see a change."""
    before = _snapshot(wal_store)
    st = LocalOpinionStore(wal_store)  # the loader's read-write open
    st.close()
    after_rw = _snapshot(wal_store)
    plain = sqlite3.connect(f"file:{wal_store}?mode=ro", uri=True)
    plain.execute("SELECT COUNT(*) FROM citation_map").fetchone()
    side_files = sorted(x.name for x in wal_store.parent.iterdir())
    plain.close()
    assert after_rw != before or any(n.endswith(("-wal", "-shm")) for n in side_files), (
        "positive control: neither the read-write open nor a plain mode=ro open changed "
        "anything, so the snapshot may be blind"
    )


def test_a_full_cli_check_leaves_a_wal_store_unchanged(wal_store, isolated, capsys):
    """End to end, with a citation the store resolves. This run left a
    beacon.sqlite-wal beside the store (failed, measured 2026-10-12)."""
    from beacon import cli, entities

    entities._party_forms.cache_clear()
    doc = isolated / "doc.txt"
    doc.write_text("See Smith v. Jones, 1 U.S. 1 (1990), which held that X.\n")
    before = _snapshot(wal_store)
    rc = cli.main(["check", str(doc)])
    out, err = capsys.readouterr()
    assert rc != 2, err
    assert f"store: {wal_store}" in out
    assert _snapshot(wal_store) == before


# --- the follow-up sites (a separate commit)


def test_entities_party_forms_leaves_a_wal_store_unchanged(wal_store):
    """`_party_forms` scans every cluster through its own open (entities.py)."""
    from beacon import entities

    entities._party_forms.cache_clear()
    before = _snapshot(wal_store)
    entities._party_forms()
    entities._party_forms.cache_clear()
    assert _snapshot(wal_store) == before


def test_treatment_scan_leaves_a_wal_store_unchanged(wal_store):
    """Not on the shipped path (gate.py says do not wire it), but it opens the store."""
    from beacon.groundtruth.treatment import negative_treatment

    before = _snapshot(wal_store)
    negative_treatment(str(wal_store), "1 U.S. 1")
    assert _snapshot(wal_store) == before
