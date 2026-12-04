"""The minimal store builder: builds a store the checks accept, and fails closed.

A store that is named but wrong answers UNVERIFIED to every citation it lacks,
silently, so most cases here are refusals: each must leave ``out`` absent.
All inputs are synthetic, in CourtListener's bulk-export column layout.
"""

from __future__ import annotations

import bz2
import gzip
import hashlib
import json
from pathlib import Path

import pytest

from beacon import store_build
from beacon.groundtruth.local_store import (
    LocalOpinionStore,
    StoreInvalid,
    read_only_uri,
    validate_store,
)
from beacon.store_build import BuildRefused, build

CITATIONS = (
    "id,volume,reporter,page,type,cluster_id,date_created,date_modified\n"
    "1,1,U.S.,1,1,10,x,x\n"
    "2,2,F.3d,5,1,20,x,x\n"
    "3,3,U.S.,7,1,10,x,x\n"
    "4,3,U.S.,7,1,20,x,x\n"
)
CLUSTERS = (
    "id,date_created,date_modified,date_filed,case_name_short,case_name,"
    "citation_count,precedential_status\n"
    "10,x,x,1990-01-02,Smith,Smith v. Jones,3,Published\n"
    "20,x,x,2001-05-06,Roe,Roe v. Doe,0,Published\n"
)
OPINIONS = (
    "id,type,plain_text,html,cluster_id\n"
    '100,040dissent,"A long dissent that runs on and on and on and on.",,10\n'
    '101,020lead,"The court holds \\"this\\".",,10\n'
    '200,010combined,"Opinion of the court.",,20\n'
)


def _assignments(directory, rows, *, rows_claimed=None, sha=None):
    data = gzip.compress(
        b"norm_cite\tcluster_id\n" + "".join(f"{k}\t{c}\n" for k, c in rows).encode(), mtime=0
    )
    tsv, man = directory / "assign.tsv.gz", directory / "assign.json"
    tsv.write_bytes(data)
    man.write_text(json.dumps({
        "rows": len(rows) if rows_claimed is None else rows_claimed,
        "sha256": sha or hashlib.sha256(data).hexdigest(),
    }))
    return tsv, man


def _write(path, text):
    with bz2.open(path, "wt", encoding="utf-8", newline="") as f:
        f.write(text)
    return path


@pytest.fixture
def inputs(tmp_path):
    src = tmp_path / "bulk"
    src.mkdir()
    tsv, man = _assignments(src, [("3 us 7", 20)])
    return {
        "citations": _write(src / "citations.csv.bz2", CITATIONS),
        "clusters": _write(src / "opinion-clusters.csv.bz2", CLUSTERS),
        "opinions": _write(src / "opinions.csv.bz2", OPINIONS),
        "assignments": tsv,
        "assignments_manifest": man,
    }


def _build(inputs, out, **over):
    args = {**inputs, **over}
    return build(
        args["citations"], args["clusters"], args["opinions"], out, report=lambda m: None,
        assignments=args["assignments"], assignments_manifest=args["assignments_manifest"],
    )


def test_builds_a_store_the_checks_accept(inputs, tmp_path):
    out = tmp_path / "store" / "beacon.sqlite"
    r = _build(inputs, out)
    validate_store(out)
    assert r.clusters_loaded == 2 and r.opinions_stored == 3 and r.snapshot_id
    assert r.citation_report["keys_written"] == 3 and r.assignments_loaded == 1
    # Left in the form a shipped run opens read-only without creating anything.
    assert sorted(p.name for p in out.parent.iterdir()) == ["beacon.snapshot.json", "beacon.sqlite"]
    assert read_only_uri(out).endswith("immutable=1")
    # Rollback-journal mode in the file header (bytes 18-19 are 2,2 for WAL), so even a
    # plain read-only open by another tool creates no -wal or -shm. Read without opening.
    assert out.read_bytes()[18:20] == b"\x01\x01"
    with LocalOpinionStore(out, read_only=True) as st:
        hit = st.resolve("1 U.S. 1")
        assert (hit.cluster_id, hit.case_name, hit.year, hit.has_text) == (10, "Smith v. Jones", 1990, True)
        # The opinion of the court is kept over a longer dissent; the escaped quote survives.
        assert st.opinion_text(10) == 'The court holds "this".'
        assert len(st.opinion_texts(10)) == 2


@pytest.mark.parametrize("existing", ["beacon.sqlite", "beacon.sqlite.partial", "beacon.sqlite-wal"])
def test_refuses_an_existing_target_and_leaves_it_alone(inputs, tmp_path, existing):
    out = tmp_path / "beacon.sqlite"
    (tmp_path / existing).write_bytes(b"keep me")
    with pytest.raises(BuildRefused, match="already exists"):
        _build(inputs, out)
    assert (tmp_path / existing).read_bytes() == b"keep me"
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(["bulk", existing])


def test_a_swapped_file_is_refused_before_anything_is_written(inputs, tmp_path):
    out = tmp_path / "beacon.sqlite"
    with pytest.raises(BuildRefused, match="lacks column"):
        _build(inputs, out, clusters=inputs["opinions"])
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bulk"]


def test_a_contested_key_keeps_its_assigned_cluster(inputs, tmp_path):
    # "3 U.S. 7" is claimed by clusters 10 and 20, both Published. With no current
    # map the tiebreak picks 10 (higher citation count); the assignment says 20.
    out = tmp_path / "with" / "beacon.sqlite"
    r = _build(inputs, out)
    assert r.citation_report["contested_keys"] == 1
    assert r.citation_report["preference_reasons"] == {"kept current": 1}
    with LocalOpinionStore(out, read_only=True) as st:
        assert st.resolve("3 U.S. 7").cluster_id == 20
    tsv, man = _assignments(tmp_path, [])
    out2 = tmp_path / "without" / "beacon.sqlite"
    r2 = _build(inputs, out2, assignments=tsv, assignments_manifest=man)
    assert r2.citation_report["preference_reasons"] == {"tie fallback: citation": 1}
    with LocalOpinionStore(out2, read_only=True) as st:
        assert st.resolve("3 U.S. 7").cluster_id == 10


def test_status_outranks_an_assignment_to_a_lower_status_claimant(inputs, tmp_path):
    # Cluster 20 is Unpublished, so it is not among the top claimants of "3 us 7":
    # the ruled rule ("status") gives the key to 10 despite the assignment to 20.
    clusters = _write(tmp_path / "bulk" / "c2.csv.bz2", CLUSTERS.replace("0,Published", "0,Unpublished"))
    out = tmp_path / "beacon.sqlite"
    r = _build(inputs, out, clusters=clusters)
    assert r.citation_report["preference_reasons"] == {"precedential": 1}
    with LocalOpinionStore(out, read_only=True) as st:
        assert st.resolve("3 U.S. 7").cluster_id == 10


@pytest.mark.parametrize("fault", ["sha", "rows"])
def test_assignments_that_do_not_match_their_manifest_are_refused(inputs, tmp_path, fault):
    out = tmp_path / "beacon.sqlite"
    over = {"sha": {"sha": "0" * 64}, "rows": {"rows_claimed": 5}}[fault]
    tsv, man = _assignments(tmp_path, [("3 us 7", 20)], **over)
    with pytest.raises(BuildRefused, match="sha256|rows"):
        _build(inputs, out, assignments=tsv, assignments_manifest=man)
    assert not out.exists() and not (tmp_path / "beacon.sqlite.partial").exists()


def test_the_packaged_assignments_match_their_manifest():
    rows = store_build.read_assignments(store_build.ASSIGNMENTS, store_build.ASSIGNMENTS_MANIFEST)
    man = json.loads(store_build.ASSIGNMENTS_MANIFEST.read_text())
    assert len(rows) == man["rows"] > 1_000_000
    assert len({k for k, _ in rows}) == len(rows)


def test_a_missing_file_is_refused(inputs, tmp_path):
    out = tmp_path / "beacon.sqlite"
    with pytest.raises(BuildRefused, match="not found"):
        _build(inputs, out, opinions=tmp_path / "nope.csv.bz2")
    assert not out.exists()


def test_an_empty_opinions_file_is_refused_and_out_never_appears(inputs, tmp_path):
    out = tmp_path / "beacon.sqlite"
    empty = _write(tmp_path / "bulk" / "empty.csv.bz2", OPINIONS.splitlines()[0] + "\n")
    with pytest.raises(BuildRefused, match="0 opinions"):
        _build(inputs, out, opinions=empty)
    assert not out.exists()
    assert (tmp_path / "beacon.sqlite.partial").exists()


def test_a_failure_mid_build_leaves_out_absent(inputs, tmp_path, monkeypatch):
    out = tmp_path / "beacon.sqlite"

    def boom(self, *a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(LocalOpinionStore, "load_opinions", boom)
    with pytest.raises(BuildRefused, match="disk full"):
        _build(inputs, out)
    assert not out.exists()


def test_a_validation_failure_leaves_out_absent(inputs, tmp_path, monkeypatch):
    out = tmp_path / "beacon.sqlite"
    seen = []

    def reject(path):
        seen.append(Path(path).name)
        raise StoreInvalid(Path(path), "planted failure")

    monkeypatch.setattr(store_build, "validate_store", reject)
    with pytest.raises(BuildRefused, match="planted failure"):
        _build(inputs, out)
    assert seen == ["beacon.sqlite.partial"]
    assert not out.exists()
    assert (tmp_path / "beacon.sqlite.partial").exists()


def test_cli_reports_a_refusal_with_exit_2(inputs, tmp_path, capsys):
    out = tmp_path / "beacon.sqlite"
    out.write_bytes(b"x")
    rc = store_build.main([
        "--citations", str(inputs["citations"]), "--clusters", str(inputs["clusters"]),
        "--opinions", str(inputs["opinions"]), "--out", str(out),
    ])
    assert rc == 2 and "refused" in capsys.readouterr().err
