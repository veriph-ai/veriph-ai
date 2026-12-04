"""Addendum W-WAL (native Windows landing): a store copied with its unmerged -wal and no
-shm, in a folder SQLite cannot write to, is refused with a sentence that says what to do.

Measured on macOS only. The read-only-folder case is skipped where a read-only folder cannot
be made with a mode (Windows, or running as root). The other cases run everywhere.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import stat
from pathlib import Path

import pytest

from beacon.groundtruth.local_store import StoreInvalid, validate_store

W1 = ("has unmerged changes in beacon.sqlite-wal and cannot be opened from this folder. Open it "
      "once from a folder you can write to, or close the program that wrote it and copy only "
      "beacon.sqlite.")
OLD = "not a readable SQLite store ("

can_make_read_only = pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="a read-only folder by mode needs POSIX and a non-root user",
)


def _copy_with_wal(dest: Path, *, shm: bool) -> Path:
    """A WAL-mode store with one mapped citation, copied while its writer holds unmerged pages."""
    src = dest.parent / (dest.name + "-writer")
    src.mkdir()
    db = sqlite3.connect(src / "beacon.sqlite")
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("CREATE TABLE citation_map (k TEXT)")
        db.execute("CREATE TABLE clusters (id INTEGER)")
        db.execute("CREATE TABLE opinion_texts (id INTEGER)")
        db.execute("INSERT INTO citation_map VALUES ('347 us 483')")
        db.commit()
        dest.mkdir()
        names = ["beacon.sqlite", "beacon.sqlite-wal"] + (["beacon.sqlite-shm"] if shm else [])
        for name in names:
            shutil.copyfile(src / name, dest / name)
    finally:
        db.close()
    assert (dest / "beacon.sqlite-wal").stat().st_size > 0, "the copy must hold unmerged pages"
    return dest / "beacon.sqlite"


def _listing(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


@pytest.fixture
def read_only(tmp_path):
    folders: list[Path] = []

    def make(folder: Path) -> Path:
        os.chmod(folder, stat.S_IRUSR | stat.S_IXUSR | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
        folders.append(folder)
        return folder

    yield make
    for folder in folders:
        os.chmod(folder, stat.S_IRWXU)


@can_make_read_only
def test_wal_without_shm_in_a_read_only_folder_is_refused_with_the_sentence(tmp_path, read_only):
    store = _copy_with_wal(tmp_path / "copy", shm=False)
    read_only(store.parent)
    before = _listing(store.parent)
    with pytest.raises(StoreInvalid) as ex:
        validate_store(store)
    assert ex.value.reason == W1
    assert getattr(ex.value.__cause__, "sqlite_errorname", None) == "SQLITE_CANTOPEN"
    assert _listing(store.parent) == before


@can_make_read_only
def test_control_a_merged_store_with_no_wal_opens_in_a_read_only_folder(tmp_path, read_only):
    src = tmp_path / "writer"
    src.mkdir()
    db = sqlite3.connect(src / "beacon.sqlite")
    db.execute("PRAGMA journal_mode=WAL")
    for table in ("citation_map (k TEXT)", "clusters (id INTEGER)", "opinion_texts (id INTEGER)"):
        db.execute(f"CREATE TABLE {table}")
    db.execute("INSERT INTO citation_map VALUES ('347 us 483')")
    db.commit()
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()
    dest = tmp_path / "copy"
    dest.mkdir()
    shutil.copyfile(src / "beacon.sqlite", dest / "beacon.sqlite")
    read_only(dest)
    before = _listing(dest)
    validate_store(dest / "beacon.sqlite")
    assert _listing(dest) == before


@can_make_read_only
def test_control_wal_and_shm_open_in_a_read_only_folder(tmp_path, read_only):
    store = _copy_with_wal(tmp_path / "copy", shm=True)
    read_only(store.parent)
    before = _listing(store.parent)
    validate_store(store)
    assert _listing(store.parent) == before


def test_control_wal_without_shm_in_a_writable_folder_opens(tmp_path):
    store = _copy_with_wal(tmp_path / "copy", shm=False)
    validate_store(store)
    after = set(_listing(store.parent)) - {"beacon.sqlite", "beacon.sqlite-wal"}
    assert after <= {"beacon.sqlite-shm"}, "only SQLite's own -shm may appear"


def _not_sqlite(folder: Path, sidecars: tuple[str, ...]) -> Path:
    store = folder / "beacon.sqlite"
    store.write_bytes(b"this is not a database, just bytes long enough to be read" * 20)
    for s in sidecars:
        (folder / ("beacon.sqlite" + s)).write_bytes(b"x" * 64)
    return store


def test_a_file_that_is_not_sqlite_with_wal_and_shm_keeps_the_old_reason(tmp_path):
    store = _not_sqlite(tmp_path, ("-wal", "-shm"))
    with pytest.raises(StoreInvalid) as ex:
        validate_store(store)
    assert ex.value.reason.startswith(OLD), ex.value.reason


def test_a_file_that_is_not_sqlite_with_no_sidecar_keeps_the_old_reason(tmp_path):
    store = _not_sqlite(tmp_path, ())
    with pytest.raises(StoreInvalid) as ex:
        validate_store(store)
    assert ex.value.reason.startswith(OLD), ex.value.reason


def test_a_file_that_is_not_sqlite_with_a_stray_wal_keeps_the_old_reason(tmp_path):
    """Not a database (SQLITE_NOTADB): the -wal is not the cause, so W1 would send the user
    after the wrong fix. The folder may gain only SQLite's own -shm."""
    store = _not_sqlite(tmp_path, ("-wal",))
    with pytest.raises(StoreInvalid) as ex:
        validate_store(store)
    assert ex.value.reason.startswith(OLD), ex.value.reason
    extra = set(_listing(tmp_path)) - {"beacon.sqlite", "beacon.sqlite-wal"}
    assert extra <= {"beacon.sqlite-shm"}, "only SQLite's own -shm may appear"


def test_the_files_are_read_before_the_open(tmp_path, monkeypatch):
    """A failed open that itself creates -shm still gives W1: the condition is read before
    the open. The open is faked: it creates -shm, then fails with SQLITE_CANTOPEN."""
    import beacon.groundtruth.local_store as L

    store = _copy_with_wal(tmp_path / "copy", shm=False)

    def failing_connect(*args, **kwargs):
        (store.parent / "beacon.sqlite-shm").write_bytes(b"")
        err = sqlite3.OperationalError("unable to open database file")
        err.sqlite_errorname = "SQLITE_CANTOPEN"
        raise err

    monkeypatch.setattr(L.sqlite3, "connect", failing_connect)
    with pytest.raises(StoreInvalid) as ex:
        validate_store(store)
    assert ex.value.reason == W1


def test_a_failed_open_with_wal_and_shm_keeps_the_old_reason(tmp_path, monkeypatch):
    """SQLITE_CANTOPEN with both -wal and -shm present is not the W1 case: old reason.
    The open is faked, because a real store with both files opens."""
    import beacon.groundtruth.local_store as L

    store = _copy_with_wal(tmp_path / "copy", shm=True)

    def failing_connect(*args, **kwargs):
        err = sqlite3.OperationalError("unable to open database file")
        err.sqlite_errorname = "SQLITE_CANTOPEN"
        raise err

    monkeypatch.setattr(L.sqlite3, "connect", failing_connect)
    with pytest.raises(StoreInvalid) as ex:
        validate_store(store)
    assert ex.value.reason.startswith(OLD), ex.value.reason
