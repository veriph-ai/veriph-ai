"""What an install carries, and where it looks for what it does not.

The alias file ships inside the package, so a wheel carries it, and a missing file
is a broken install that raises rather than matching nothing. The store and the
statute index have no machine-specific default: a copy anywhere but the per-user
data directory is named by its environment variable."""

from pathlib import Path

import pytest

import beacon
from beacon import entity_aliases, statutes
from beacon.groundtruth import local_store


def test_the_alias_file_is_inside_the_package_and_present():
    pkg = Path(beacon.__file__).resolve().parent
    assert entity_aliases.STORE_PATH.is_relative_to(pkg)
    assert entity_aliases.STORE_PATH.is_file()
    assert entity_aliases.load_store()


def test_a_missing_alias_file_raises_and_names_it(tmp_path, monkeypatch):
    monkeypatch.setattr(entity_aliases, "STORE_PATH", tmp_path / "wikidata_aliases.json")
    with pytest.raises(FileNotFoundError, match="wikidata_aliases.json"):
        entity_aliases.load_store()
    with pytest.raises(FileNotFoundError):
        entity_aliases.alias_index()


def test_no_machine_specific_default_store(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert not hasattr(local_store, "LEGACY_STORE")
    # The veriph-ai folder first; through 1.2 the old beacon folder is still looked in.
    assert local_store.default_store_paths() == [tmp_path / "xdg" / name / "courtlistener" / "beacon.sqlite"
                                                 for name in ("veriph-ai", "beacon")]


def test_no_machine_specific_default_statute_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert not hasattr(statutes, "LEGACY_DIR")
    assert statutes.default_dirs() == [tmp_path / "xdg" / name / "statutes" for name in ("veriph-ai", "beacon")]
