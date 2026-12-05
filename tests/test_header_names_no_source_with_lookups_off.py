"""With lookups off and no local store, the header names no lookup source.

1.0.0 printed "store: none — citations resolved through the CourtListener API"
on every run without a store, including runs with lookups off, where nothing was
sent to CourtListener. The `doctor` command said the same. The header must name
the API only when lookups are on.
"""

from __future__ import annotations

import pytest

from beacon import cli
from beacon.groundtruth.courtlistener import shipped_source

DOC = "See Smith v. Jones, 100 F.2d 1 (2d Cir. 1955).\n"


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.delenv("BEACON_LOCAL_STORE", raising=False)
    monkeypatch.delenv("BEACON_DATA_ROOT", raising=False)
    monkeypatch.delenv("COURTLISTENER_API_TOKEN", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    yield tmp_path


def test_lookups_off_no_store_header_names_no_api(isolated, monkeypatch):
    monkeypatch.setenv("BEACON_NETWORK", "off")
    _, grounding = shipped_source(api_token=None)
    assert grounding["store"] is None
    assert "CourtListener API" not in grounding["statement"], grounding["statement"]
    assert "no lookup source was used" in grounding["statement"]
    assert grounding["statement"].startswith("store: none")


def test_lookups_on_no_store_header_still_names_the_api(isolated, monkeypatch):
    """The control: with lookups on, the API is the source, and the header says so."""
    monkeypatch.setenv("BEACON_NETWORK", "on")
    _, grounding = shipped_source(api_token=None)
    assert "citations resolved through the CourtListener API" in grounding["statement"]


def test_check_output_with_lookups_off_names_no_api_in_the_header(isolated, monkeypatch, capsys):
    monkeypatch.setenv("BEACON_NETWORK", "off")
    doc = isolated / "doc.txt"
    doc.write_text(DOC)
    cli.main(["check", str(doc)])
    out = capsys.readouterr().out
    header = [line for line in out.splitlines() if line.strip().startswith("store: none")]
    assert header, out
    assert all("CourtListener API" not in line for line in header), header


def test_doctor_with_lookups_off_names_no_api_on_the_store_line(isolated, monkeypatch, capsys):
    monkeypatch.setenv("BEACON_NETWORK", "off")
    cli.main(["doctor"])
    out = capsys.readouterr().out
    store_lines = [line for line in out.splitlines() if "local store: none found" in line]
    assert store_lines, out
    assert all("resolves citations through the CourtListener API" not in line for line in store_lines)
