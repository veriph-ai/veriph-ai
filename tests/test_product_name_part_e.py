"""Product name, part E (1.2): default folders and the logs written in the working folder are
named veriph-ai, and the old beacon names are still read through 1.2. Also the hyphenated
form of the old name in printed text (beacon-provisioned).

Each case runs in a temporary home and data folder. Nothing here moves, copies or creates a
user's folder; each test also checks that the code did not.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from beacon import legacy_names, statutes
from beacon.groundtruth import local_store
from beacon.verifier.base import ModelTier, VerifierIdentity
from test_product_name_part_b import PART_B, ROOT


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))  # "~" on Windows; it ignores HOME
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    for env in ("BEACON_LOCAL_STORE", "BEACON_STATUTE_DIR", "BEACON_OPINION_CACHE",
                "BEACON_SNAPSHOT_DIR", "BEACON_AUDIT_LOG", "BEACON_CALL_LOG", "BEACON_LOOKUP_LOG"):
        monkeypatch.delenv(env, raising=False)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    (tmp_path / "home").mkdir()
    return tmp_path


def _files(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def test_nothing_old_means_the_new_names_and_no_note(home):
    before = _files(home)
    assert legacy_names.opinion_cache() == home / "home/.cache/veriph-ai/opinions"
    assert legacy_names.snapshot_dir() == home / "home/.cache/veriph-ai/snapshots"
    assert legacy_names.audit_log() == "./veriph-ai-audit.jsonl"
    assert legacy_names.call_log() == "./veriph-ai-call-log"
    assert legacy_names.lookup_log() == "./veriph-ai-lookup-log"
    assert local_store.default_store_paths()[0] == home / "data/veriph-ai/courtlistener/beacon.sqlite"
    assert statutes.default_dirs()[0] == home / "data/veriph-ai/statutes"
    assert legacy_names.fallbacks() == []
    assert _files(home) == before


def test_an_old_folder_alone_is_read_and_doctor_says_so(home):
    old_cache = home / "home/.cache/beacon/opinions"
    old_cache.mkdir(parents=True)
    (home / "work/beacon-audit.jsonl").write_text("", encoding="utf-8")
    before = _files(home)
    assert legacy_names.opinion_cache() == old_cache
    assert legacy_names.audit_log() == "./beacon-audit.jsonl"
    notes = legacy_names.fallbacks()
    assert len(notes) == 2, notes
    assert any("opinion cache: reading the old name" in n and str(old_cache) in n
               and str(home / "home/.cache/veriph-ai/opinions") in n  # native separators on Windows
               and "through 1.2" in n for n in notes)
    assert any(n.startswith("audit log: reading the old name") for n in notes)
    assert _files(home) == before, "a fallback must not move, copy or create anything"


def test_the_new_name_wins_when_both_exist(home):
    for name in ("beacon", "veriph-ai"):
        (home / f"home/.cache/{name}/snapshots").mkdir(parents=True)
        (home / f"work/{name}-audit.jsonl").write_text("", encoding="utf-8")
    assert legacy_names.snapshot_dir() == home / "home/.cache/veriph-ai/snapshots"
    assert legacy_names.audit_log() == "./veriph-ai-audit.jsonl"
    assert legacy_names.fallbacks() == []


def test_a_store_in_the_old_folder_is_found(home, monkeypatch):
    checked: list[Path] = []
    monkeypatch.setattr(local_store, "validate_store", checked.append)
    old = home / "data/beacon/courtlistener/beacon.sqlite"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"")
    assert local_store.resolve_store_path() == old
    assert checked == [old]
    assert [n.split(":")[0] for n in legacy_names.fallbacks()] == ["local store"]
    new = home / "data/veriph-ai/courtlistener/beacon.sqlite"
    assert not new.exists()
    new.parent.mkdir(parents=True)
    new.write_bytes(b"")
    assert local_store.resolve_store_path() == new


def test_a_path_named_in_the_environment_never_falls_back(home, monkeypatch):
    (home / "home/.cache/beacon/opinions").mkdir(parents=True)
    monkeypatch.setenv("BEACON_OPINION_CACHE", str(home / "elsewhere"))
    assert legacy_names.fallbacks() == []


def test_old_call_and_lookup_logs_are_still_used_and_named(home):
    for name in ("beacon-call-log", "beacon-lookup-log"):
        (home / "work" / name).write_text("", encoding="utf-8")
    before = _files(home)
    assert legacy_names.call_log() == "./beacon-call-log"
    assert legacy_names.lookup_log() == "./beacon-lookup-log"
    assert sorted(n.split(":")[0] for n in legacy_names.fallbacks()) == ["MCP call log", "lookup log"]
    assert _files(home) == before
    for name in ("veriph-ai-call-log", "veriph-ai-lookup-log"):
        (home / "work" / name).write_text("", encoding="utf-8")
    assert (legacy_names.call_log(), legacy_names.lookup_log()) == ("./veriph-ai-call-log", "./veriph-ai-lookup-log")
    assert legacy_names.fallbacks() == []


HYPHENATED = re.compile(r"\b[Bb]eacon-")


def _hyphenated(source: str) -> list[str]:
    tree = ast.parse(source)
    docs = {id(n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    return [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in docs and HYPHENATED.search(n.value)]


def test_the_hyphenated_scan_finds_a_planted_token():
    assert _hyphenated('X = "ran beacon-provisioned direct"\n') == ["ran beacon-provisioned direct"]
    assert _hyphenated('X = "a beacons-day"\n') == []


def test_no_printed_string_in_part_b_has_the_hyphenated_old_name():
    found = {rel: hits for rel in PART_B
             if (hits := _hyphenated((ROOT / rel).read_text(encoding="utf-8")))}
    assert found == {}


def test_the_identity_line_says_veriph_ai_provisioned():
    ident = VerifierIdentity(provider="p", model="m", tier=ModelTier.REASONING)
    line = ident.attest()
    assert "veriph-ai-provisioned" in line and "beacon" not in line.lower()
