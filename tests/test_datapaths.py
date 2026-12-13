"""`beacon.datapaths`: the one setting that names Beacon's local data folder."""
from __future__ import annotations

from pathlib import Path

import pytest

from beacon import datapaths

UNSET = ("$BEACON_DATA_ROOT is not set; set it to the folder that holds veriph.ai's local data")
EMPTY = ("$BEACON_DATA_ROOT is set but empty; set it to the folder that holds veriph.ai's local data")


def test_unset_raises_naming_the_variable(monkeypatch):
    monkeypatch.delenv(datapaths.DATA_ROOT_ENV, raising=False)
    with pytest.raises(ValueError) as ex:
        datapaths.data_root()
    assert str(ex.value) == UNSET


def test_set_is_used_as_given(monkeypatch, tmp_path):
    monkeypatch.setenv(datapaths.DATA_ROOT_ENV, str(tmp_path))
    assert datapaths.data_root() == tmp_path


def test_set_but_empty_refuses_rather_than_falling_back(monkeypatch):
    monkeypatch.setenv(datapaths.DATA_ROOT_ENV, "")
    with pytest.raises(ValueError) as ex:
        datapaths.data_root()
    assert str(ex.value) == EMPTY


def test_data_root_if_set_is_none_when_unset(monkeypatch):
    monkeypatch.delenv(datapaths.DATA_ROOT_ENV, raising=False)
    assert datapaths.data_root_if_set() is None


def test_data_root_if_set_returns_the_setting(monkeypatch, tmp_path):
    monkeypatch.setenv(datapaths.DATA_ROOT_ENV, str(tmp_path))
    assert datapaths.data_root_if_set() == tmp_path


def test_data_root_if_set_refuses_an_empty_value(monkeypatch):
    monkeypatch.setenv(datapaths.DATA_ROOT_ENV, "")
    with pytest.raises(ValueError) as ex:
        datapaths.data_root_if_set()
    assert str(ex.value) == EMPTY


def test_no_tracked_code_names_a_volume_path():
    """The data root is one setting only while no code names a volume path. Dated records (reports,
    run results, preregs) keep the path they ran with and are not checked here."""
    repo = Path(__file__).resolve().parents[1]
    files = [p for d in ("src",) for p in (repo / d).rglob("*.py")]
    assert files
    prefix = "/" + "Volumes" + "/"
    hits = [p for p in files if prefix in p.read_text(encoding="utf-8")]
    assert hits == []
