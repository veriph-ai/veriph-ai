"""Release hygiene: no path of the build machine is a default in code or a condition in a test.

Every setting here is required: unset, the code that needs it says which environment variable to
set, at the moment it is used — never at import.
"""
from __future__ import annotations

import asyncio
import importlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
DATA_ROOT_UNSET = "$BEACON_DATA_ROOT is not set; set it to the folder that holds veriph.ai's local data"
LEDGER_UNSET = ("$BEACON_CL_LEDGER is not set; set it to the one ledger file every user of this "
                "credential shares")
LEDGER_RELATIVE = ("$BEACON_CL_LEDGER is not an absolute path; set it to the one ledger file every "
                   "user of this credential shares")
NO_CREDENTIAL = ("no credential: COURTLISTENER_API_TOKEN is not set, and BEACON_ENV_FILE names no "
                 "file; nothing runs without one")


# ---------------------------------------------------------------- item 2: local search

def test_local_search_imports_with_the_variable_unset():
    """The module must import with $BEACON_DATA_ROOT unset: its defaults are resolved at use."""
    env = {k: v for k, v in os.environ.items() if k != "BEACON_DATA_ROOT"}
    env["PYTHONPATH"] = str(REPO / "src") + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    child = subprocess.run(
        [sys.executable, "-c",
         "import beacon.groundtruth.local_search\nprint('local-search-imported')"],
        capture_output=True, text=True, env=env)
    assert child.returncode == 0, child.stderr
    assert "local-search-imported" in child.stdout


def test_local_search_with_no_arguments_raises_the_unset_message(monkeypatch):
    from beacon.groundtruth import local_search as ls

    monkeypatch.delenv("BEACON_DATA_ROOT", raising=False)
    with pytest.raises(ValueError) as ex:
        ls.LocalSearchSource()
    assert str(ex.value) == DATA_ROOT_UNSET


def test_all_five_paths_never_call_data_root(monkeypatch, tmp_path):
    from beacon.groundtruth import local_search as ls

    monkeypatch.setenv("BEACON_DATA_ROOT", str(tmp_path))   # the real call would succeed

    def boom():
        raise AssertionError("data_root() was called although every path was passed")

    monkeypatch.setattr(ls, "data_root", boom)
    ls.LocalSearchSource(
        fts_path=str(tmp_path / "fts.sqlite"),
        store_path=str(tmp_path / "store.sqlite"),
        sidecar_path=str(tmp_path / "side.sqlite"),
        snapshot_sidecar=str(tmp_path / "snap.json"),
        court_map_record=str(tmp_path / "s0.json"),
    )


def test_the_court_map_default_carries_the_unset_reason(monkeypatch, tmp_path):
    """Only the court-map record wanted the folder: the source is built, and a court-scoped search
    is refused with $BEACON_DATA_ROOT's own message."""
    from beacon.groundtruth import local_search as ls

    fts = sqlite3.connect(tmp_path / "fts.sqlite")
    fts.execute("CREATE TABLE provenance (key TEXT, value TEXT)")
    fts.execute("INSERT INTO provenance VALUES ('source_snapshot_id', 'snap')")
    fts.commit()
    fts.close()
    sqlite3.connect(tmp_path / "store.sqlite").close()
    side = sqlite3.connect(tmp_path / "side.sqlite")
    side.execute("CREATE TABLE provenance (key TEXT, value TEXT)")
    side.execute("INSERT INTO provenance VALUES ('built', '2026-10-16')")
    side.execute("CREATE TABLE cluster_docket (cluster_id INTEGER, docket_id INTEGER)")
    side.execute("CREATE TABLE docket_court (docket_id INTEGER, court_id TEXT)")
    side.commit()
    side.close()
    (tmp_path / "snap.json").write_text(json.dumps({"snapshot_id": "snap"}))

    monkeypatch.delenv("BEACON_DATA_ROOT", raising=False)
    src = ls.LocalSearchSource(
        fts_path=str(tmp_path / "fts.sqlite"),
        store_path=str(tmp_path / "store.sqlite"),
        sidecar_path=str(tmp_path / "side.sqlite"),
        snapshot_sidecar=str(tmp_path / "snap.json"),
    )
    assert src.court_gate_reason == DATA_ROOT_UNSET
    with pytest.raises(ls.GroundTruthUnavailable) as ex:
        asyncio.run(src.search("negligence", jurisdiction="scotus"))
    assert str(ex.value) == f"local search cannot scope to a court: {DATA_ROOT_UNSET}"


# ---------------------------------------------------------------- item 4: the quota ledger

def _reload_quota(monkeypatch, **env):
    for key in ("BEACON_CL_LEDGER", "BEACON_ENV_FILE", "COURTLISTENER_API_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    import beacon.groundtruth.courtlistener_quota as q

    return importlib.reload(q)


def _cwd(tmp_path) -> Path:
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    return cwd


def test_the_ledger_unset_is_the_settings_folder_file_and_nothing_lands_in_the_working_folder(
        monkeypatch, tmp_path):
    """Unset, the ledger is courtlistener-ledger.json in the veriph-ai settings folder (ruled
    2026-12-07; before it, an unset ledger was refused). Never a path of the build machine, and
    never the working folder."""
    cwd = _cwd(tmp_path)
    monkeypatch.chdir(cwd)
    config = tmp_path / "user-config-here"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    monkeypatch.setenv("LOCALAPPDATA", str(config))  # the settings folder on Windows
    q = _reload_quota(monkeypatch)
    expected = config / "veriph-ai" / "courtlistener-ledger.json"
    assert q._ledger_path() == str(expected)
    assert q.ledger_setting() == (str(expected), "default")
    led = q._load()
    assert led["history"] == [] and not expected.exists()
    with q._ledger_lock():
        q._save(led)
    assert expected.exists() and Path(str(expected) + ".lock").exists()
    if os.name != "nt":
        assert expected.parent.stat().st_mode & 0o777 == 0o700
        assert expected.stat().st_mode & 0o777 == 0o600
    assert list(cwd.iterdir()) == []


def test_a_relative_ledger_is_refused_and_makes_no_file(monkeypatch, tmp_path):
    cwd = _cwd(tmp_path)
    monkeypatch.chdir(cwd)
    q = _reload_quota(monkeypatch, BEACON_CL_LEDGER="ledger.json")
    with pytest.raises(ValueError) as ex:
        q._load()
    assert str(ex.value) == LEDGER_RELATIVE
    with pytest.raises(ValueError) as ex:
        q._save({})
    assert str(ex.value) == LEDGER_RELATIVE
    with pytest.raises(ValueError) as ex:
        with q._ledger_lock():
            pass
    assert str(ex.value) == LEDGER_RELATIVE
    assert list(cwd.iterdir()) == []


def test_an_absolute_lock_path_set_with_an_unset_ledger_is_the_lock_used(monkeypatch, tmp_path):
    cwd = _cwd(tmp_path)
    monkeypatch.chdir(cwd)
    locks = tmp_path / "locks"
    locks.mkdir()
    q = _reload_quota(monkeypatch)
    q.LEDGER_LOCK = str(locks / "ledger.lock")
    with q._ledger_lock():
        pass
    assert (locks / "ledger.lock").exists()
    assert q._load()["history"] == []
    assert list(cwd.iterdir()) == []


@pytest.mark.parametrize("env_file", [None, ""])
def test_no_env_file_names_no_file_in_the_no_credential_message(monkeypatch, tmp_path, env_file):
    cwd = _cwd(tmp_path)
    monkeypatch.chdir(cwd)
    env = {} if env_file is None else {"BEACON_ENV_FILE": env_file}
    q = _reload_quota(monkeypatch, **env)
    with pytest.raises(q.QuotaStop) as ex:
        q._token()
    assert str(ex.value) == NO_CREDENTIAL
    assert list(cwd.iterdir()) == []
