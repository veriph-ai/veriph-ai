"""A store copied to a disk that keeps whole-second times is still identified.

1.0.0 identified a store only when the sidecar's fingerprint equalled the
current one, and the fingerprint holds the file's mtime in nanoseconds. A copy
onto a disk that keeps whole seconds (the VMware shared folder on 2026-12-03)
lost the nanoseconds, so the snapshot id was None and the run said the corpus
was not identified. Its message named `load_corpus.py`, which the package does
not ship.

1.0.2 (ruling R3): a fingerprint whose keys all agree, with mtimes equal
to the whole second where one side has zero nanoseconds, identifies the store.
`veriph-ai store refresh` rewrites the sidecar, and it is the only command that
writes in the store folder.
"""

from __future__ import annotations

import json
import os
import sqlite3

import pytest

from beacon import cli
from beacon.groundtruth.local_store import SNAPSHOT_SIDECAR, LocalOpinionStore, snapshot_manifest


def _store(path) -> None:
    st = LocalOpinionStore(path)
    st._db.execute("INSERT INTO citation_map VALUES (?, ?)", ("1 u.s. 1", 1))
    st._db.commit()
    st.close()


def _set_mtime_ns(path, ns: int) -> None:
    os.utime(path, ns=(ns, ns))


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "beacon.sqlite"
    _store(path)
    # A native-disk time with nanoseconds, as on the machine that built it.
    _set_mtime_ns(path, 1_788_532_717_598_724_649)
    manifest = snapshot_manifest(path, recompute=True)
    assert manifest["snapshot_id"]
    return path, manifest["snapshot_id"]


def test_a_whole_second_copy_is_identified(store):
    path, snapshot_id = store
    # The copy keeps the second and loses the nanoseconds.
    _set_mtime_ns(path, 1_788_532_717_000_000_000)
    again = snapshot_manifest(path)
    assert again["snapshot_id"] == snapshot_id, again.get("reason")


def test_a_different_second_is_still_stale(store):
    """Control: the whole-second rule does not hide a real change of time."""
    path, _ = store
    _set_mtime_ns(path, 1_788_532_718_000_000_000)
    assert snapshot_manifest(path)["snapshot_id"] is None


def test_sub_second_change_on_a_native_disk_is_still_stale(store):
    """Control: both sides with sub-second times must match exactly, at the disk's own
    resolution, as in 1.0.0.

    The change is 1 ms, not 1 ns: NTFS keeps mtimes in 100 ns steps, so a 1 ns change
    stored the same time and the store was rightly identified (windows.yml on the 1.0.2
    snapshot, 2026-12-04). The precondition makes a disk too coarse for this control
    fail as a setup error, not as a product failure."""
    path, _ = store
    before = path.stat().st_mtime_ns
    _set_mtime_ns(path, 1_788_532_717_599_724_649)
    after = path.stat().st_mtime_ns
    assert after != before, "the disk did not record a 1 ms change; this control cannot run here"
    assert before % 1_000_000_000 and after % 1_000_000_000, (before, after)
    assert snapshot_manifest(path)["snapshot_id"] is None


def test_an_insert_is_still_stale_after_a_copy(store):
    """Control: another key changing is never excused by the time rule."""
    path, _ = store
    db = sqlite3.connect(path)
    db.execute("INSERT INTO citation_map VALUES (?, ?)", ("2 u.s. 2", 2))
    db.commit()
    db.close()
    _set_mtime_ns(path, 1_788_532_717_000_000_000)
    assert snapshot_manifest(path)["snapshot_id"] is None


def test_the_stale_reason_names_a_command_the_cli_has(store):
    path, _ = store
    _set_mtime_ns(path, 1_788_532_718_000_000_000)
    reason = snapshot_manifest(path)["reason"]
    assert "load_corpus.py" not in reason
    assert "veriph-ai store refresh" in reason


def test_store_refresh_rewrites_only_the_sidecar(store, monkeypatch, capsys):
    path, old_id = store
    _set_mtime_ns(path, 1_788_532_718_000_000_000)
    assert snapshot_manifest(path)["snapshot_id"] is None
    monkeypatch.setenv("BEACON_LOCAL_STORE", str(path))
    before = sorted(p.name for p in path.parent.iterdir())
    size, mtime = path.stat().st_size, path.stat().st_mtime_ns
    rc = cli.main(["store", "refresh"])
    assert rc == 0, capsys.readouterr()
    after = sorted(p.name for p in path.parent.iterdir())
    assert after == before, (before, after)
    assert (path.stat().st_size, path.stat().st_mtime_ns) == (size, mtime)
    sidecar = json.loads((path.parent / SNAPSHOT_SIDECAR).read_text(encoding="utf-8"))
    assert sidecar["snapshot_id"] and sidecar["snapshot_id"] == snapshot_manifest(path)["snapshot_id"]
    assert sidecar["snapshot_id"] in capsys.readouterr().out


def test_store_refresh_with_no_store_refuses(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("BEACON_LOCAL_STORE", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    rc = cli.main(["store", "refresh"])
    assert rc != 0
    assert "no local store" in capsys.readouterr().err.lower()
