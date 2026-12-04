"""`beacon-verify check --record` and `intake --record` write the portable record (Format v1).

The shipped CLI did not write the record required of it. `--record <path>` on `check`
writes it with the existing exporter; `intake` passes its two hashes through. Filing,
caption and forum are required with --record and never invented.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from beacon import cli, intake as I

import pdf_fixtures as F
from test_intake import POPPLER, QPDF, _pinned_available
from test_store_opens_read_only import wal_store  # noqa: F401  (fixture)
from test_store_build import _snapshot, isolated  # noqa: F401  (fixture)
from test_verification_record_export import _verify_chain_block

IDS = ["--filing", "Opening Brief", "--caption", "Doe v. Roe, No. 26-1", "--forum", "9th Cir."]
# No citation, so no lookup runs: nothing here can reach the network in API mode.
TEXT = "The district court granted summary judgment. We review de novo and affirm.\n"


@pytest.fixture
def snap_store(wal_store):  # noqa: F811
    """The WAL store with a snapshot sidecar, so corpus_version() names a corpus (as the real one does)."""
    from beacon.groundtruth.local_store import snapshot_manifest

    assert snapshot_manifest(wal_store, recompute=True)["snapshot_id"]
    for side in ("-wal", "-shm"):
        wal_store.with_name(wal_store.name + side).unlink(missing_ok=True)
    return wal_store


def _doc(tmp_path):
    p = tmp_path / "brief.txt"
    p.write_text(TEXT, encoding="utf-8")
    return p


def test_check_writes_a_verifiable_record(snap_store, tmp_path):
    before = _snapshot(snap_store)
    out = tmp_path / "record.md"
    rc = cli.main(["check", str(_doc(tmp_path)), "--record", str(out), *IDS])
    assert rc in cli.EXIT_CODES.values()
    rec = out.read_text(encoding="utf-8")
    assert "| Filing | Opening Brief |" in rec and "| Forum stated for binding-authority analysis | 9th Cir. |" in rec
    assert f"`sha256:{hashlib.sha256(TEXT.encode()).hexdigest()}`" in rec
    assert _verify_chain_block(rec) >= 2
    assert "Original file, as received" not in rec          # no intake, no intake rows
    assert _snapshot(snap_store) == before                 # the record run changes nothing either


def test_no_corpus_identity_means_no_record_and_exit_8(isolated, tmp_path):  # noqa: F811
    out = tmp_path / "record.md"
    rc = cli.main(["check", str(_doc(tmp_path)), "--record", str(out), *IDS])
    assert rc == cli.EXIT_RECORD_NOT_WRITTEN
    assert not out.exists()


def test_an_existing_record_is_never_overwritten(isolated, tmp_path):  # noqa: F811
    out = tmp_path / "record.md"
    out.write_text("keep")
    assert cli.main(["check", str(_doc(tmp_path)), "--record", str(out), *IDS]) == 2
    assert out.read_text() == "keep"
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize("drop", ["--filing", "--caption", "--forum"])
def test_record_identifiers_are_required_never_invented(isolated, tmp_path, drop):  # noqa: F811
    ids = list(IDS)
    i = ids.index(drop)
    del ids[i:i + 2]
    with pytest.raises(SystemExit) as e:
        cli.main(["check", str(_doc(tmp_path)), "--record", str(tmp_path / "r.md"), *ids])
    assert e.value.code == 2


def test_exit_8_is_distinct():
    assert cli.EXIT_RECORD_NOT_WRITTEN not in set(cli.EXIT_CODES.values()) | {2, I.EXIT_REFUSED, I.EXIT_NO_INTAKE}


@pytest.mark.skipif(_pinned_available() is not None, reason=str(_pinned_available()))
def test_intake_passes_both_hashes_into_the_record(snap_store, tmp_path, monkeypatch):
    monkeypatch.setenv("BEACON_POPPLER_BIN", POPPLER)
    monkeypatch.setenv("BEACON_QPDF_BIN", QPDF)
    pdf = tmp_path / "brief.pdf"
    pdf.write_bytes(F.with_hidden("H1", pages=3, on_page=2))
    out, rec_path = tmp_path / "out", tmp_path / "record.md"
    rc = cli.main(["intake", str(pdf), "--out", str(out), "--record", str(rec_path), *IDS])
    assert rc in cli.EXIT_CODES.values()
    intake = json.loads((out / I.RECORD_NAME).read_text())
    rec = rec_path.read_text(encoding="utf-8")
    assert f"| Document digest | `{intake['text']['content_digest']}` |" in rec
    assert f"`brief.pdf` sha256 `{hashlib.sha256(pdf.read_bytes()).hexdigest()}`" in rec
    assert intake["hidden_text_notice"]["text"] in rec
    assert _verify_chain_block(rec) >= 2


@pytest.mark.skipif(_pinned_available() is not None, reason=str(_pinned_available()))
def test_intake_puts_the_text_layer_label_in_the_record(snap_store, tmp_path, monkeypatch):
    from beacon import text_layer as L

    monkeypatch.setenv("BEACON_POPPLER_BIN", POPPLER)
    monkeypatch.setenv("BEACON_QPDF_BIN", QPDF)
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(F.scan_with_ocr_layer(3))
    out, rec_path = tmp_path / "out", tmp_path / "record.md"
    rc = cli.main(["intake", str(pdf), "--out", str(out), "--record", str(rec_path), *IDS])
    assert rc in cli.EXIT_CODES.values()
    assert f"| Text layer (PDF intake) | {L.LABEL_SCAN} |" in rec_path.read_text(encoding="utf-8")


@pytest.mark.skipif(_pinned_available() is not None, reason=str(_pinned_available()))
def test_a_refused_intake_writes_no_record(isolated, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("BEACON_POPPLER_BIN", POPPLER)
    monkeypatch.setenv("BEACON_QPDF_BIN", QPDF)
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(F.no_text(3))
    rec_path = tmp_path / "record.md"
    rc = cli.main(["intake", str(pdf), "--out", str(tmp_path / "out"), "--record", str(rec_path), *IDS])
    assert rc == I.EXIT_REFUSED
    assert not rec_path.exists()
