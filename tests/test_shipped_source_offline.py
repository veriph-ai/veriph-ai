"""Which source the shipped `shipped_source()` builds, in each network/index case.

The local search index is the default adverse search when it is
usable; with no usable index and the network off, every search is refused with
a reason that names `BEACON_NETWORK` and whether the index was unconfigured or
unusable, and no client is built.

The usable index is built in `tmp_path` by the helpers in
`tests/test_local_search_wiring.py` (`files()` and `s0()`), copied into the
layout `BEACON_DATA_ROOT` names, and left otherwise untouched.
"""

from __future__ import annotations

import asyncio
import shutil

import pytest

import conftest
from beacon import netpolicy
from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.checks.base import CheckContext
from beacon.groundtruth.courtlistener import (
    CourtListenerSource,
    GroundTruthUnavailable,
    _UnsearchedSource,
    shipped_source,
)
from beacon.groundtruth.local_search import LocalSearchSource, SplitSource
from beacon.provenance import AuditLog
from beacon.schema import Authority, Claim, MatterContext
from beacon.verifier.base import StubVerifier
from test_local_search_wiring import files as wiring_files
from test_local_search_wiring import s0 as wiring_s0


def _build_data_root(tmp_path):
    """The default layout under a BEACON_DATA_ROOT, from the wiring test's files.

    Reused helpers: `files()` writes the FTS index, the store, the sidecar and
    the snapshot; `s0()` writes a passing court-map record for the sidecar id.
    """
    built = tmp_path / "built"
    built.mkdir()
    paths = wiring_files(built)

    root = tmp_path / "data"

    def place(rel, source):
        destination = root / rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)

    place("courtlistener/beacon-fts.sqlite", paths["fts_path"])
    place("courtlistener/beacon.sqlite", paths["store_path"])
    place(
        "adverse-local-search-2026-10-16/sidecar/adverse-sidecar.sqlite",
        paths["sidecar_path"],
    )
    place("courtlistener/beacon.snapshot.json", paths["snapshot_sidecar"])

    local = LocalSearchSource(**paths, court_map_record=None)
    assert local.init_error is None
    record = wiring_s0(tmp_path, local.sidecar_id)
    place("adverse-local-search-2026-10-16/wiring/s0/s0.json", record)
    return root


def _no_store(monkeypatch, tmp_path):
    monkeypatch.delenv("BEACON_LOCAL_STORE", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))


def _claim():
    return Claim(
        claim_id="c1",
        text="The statute requires a written waiver before enforcement.",
        cited_authorities=[Authority(citation="999 F.3d 1234")],
    )


def _adverse_bases(source, tmp_path):
    ctx = CheckContext(
        ground_truth=source,
        verifier=StubVerifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"),
        correlation_id="offline",
        context=MatterContext(jurisdiction="ca2"),
        content_digest="offline",
    )
    result = asyncio.run(AdverseAuthorityOmissionCheck().run([_claim()], ctx))
    return [f.basis or "" for f in result.findings]


# --- case 1: a usable local index ---------------------------------------------


def test_case_1_a_usable_index_is_the_search_source_and_makes_no_attempt(monkeypatch, tmp_path):
    root = _build_data_root(tmp_path)
    monkeypatch.setenv("BEACON_DATA_ROOT", str(root))
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "off")
    _no_store(monkeypatch, tmp_path)
    before = len(conftest.ATTEMPTS)

    source, statement = shipped_source(None)

    assert isinstance(source, SplitSource)
    assert statement["search"] == "local index"
    results = asyncio.run(source.search("alpha bravo", limit=10))
    assert results and all(a.source_uri.startswith("local-cluster:") for a in results)
    assert len(conftest.ATTEMPTS) == before


# --- case 2: no usable index, network on --------------------------------------


def test_case_2_with_the_network_on_search_goes_to_the_api(monkeypatch, tmp_path):
    monkeypatch.delenv("BEACON_DATA_ROOT", raising=False)
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "on")
    _no_store(monkeypatch, tmp_path)

    source, statement = shipped_source(None)

    assert type(source) is CourtListenerSource
    assert statement["search"] == "CourtListener API"


# --- case 3a: no index configured, network off --------------------------------


def test_case_3a_no_index_configured_off_refuses_with_the_constant(monkeypatch, tmp_path):
    monkeypatch.delenv("BEACON_DATA_ROOT", raising=False)
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "off")
    _no_store(monkeypatch, tmp_path)
    before = len(conftest.ATTEMPTS)

    source, statement = shipped_source(None)

    assert isinstance(source, _UnsearchedSource)
    assert statement["search"] == "not searched"
    with pytest.raises(GroundTruthUnavailable) as excinfo:
        asyncio.run(source.search("alpha"))
    assert str(excinfo.value) == netpolicy.SEARCH_NOT_CONFIGURED
    assert len(conftest.ATTEMPTS) == before


def test_case_3a_the_adverse_check_reports_the_not_searched_reason(monkeypatch, tmp_path):
    monkeypatch.delenv("BEACON_DATA_ROOT", raising=False)
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "off")
    _no_store(monkeypatch, tmp_path)
    source, _ = shipped_source(None)

    bases = _adverse_bases(source, tmp_path)

    assert bases
    assert any(netpolicy.SEARCH_NOT_CONFIGURED in basis for basis in bases)


# --- case 3b: an unusable index, network off ----------------------------------


def test_case_3b_an_unusable_index_off_refuses_with_its_error(monkeypatch, tmp_path):
    root = tmp_path / "empty-data-root"
    root.mkdir()
    monkeypatch.setenv("BEACON_DATA_ROOT", str(root))
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "off")
    _no_store(monkeypatch, tmp_path)
    before = len(conftest.ATTEMPTS)

    source, statement = shipped_source(None)

    assert isinstance(source, _UnsearchedSource)
    assert statement["search"] == "not searched"
    head, tail = netpolicy.SEARCH_NOT_USABLE.split("{error}")
    assert source.reason.startswith(head)
    assert source.reason.endswith(tail)
    with pytest.raises(GroundTruthUnavailable) as excinfo:
        asyncio.run(source.search("alpha"))
    assert str(excinfo.value) == source.reason
    assert len(conftest.ATTEMPTS) == before


def test_case_3b_the_adverse_check_reports_the_unusable_index_reason(monkeypatch, tmp_path):
    root = tmp_path / "empty-data-root"
    root.mkdir()
    monkeypatch.setenv("BEACON_DATA_ROOT", str(root))
    monkeypatch.setenv(netpolicy.NETWORK_ENV, "off")
    _no_store(monkeypatch, tmp_path)
    source, _ = shipped_source(None)
    head, tail = netpolicy.SEARCH_NOT_USABLE.split("{error}")

    bases = _adverse_bases(source, tmp_path)

    assert bases
    assert any(head in basis and tail in basis for basis in bases)
