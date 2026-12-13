"""Build a local opinion store from CourtListener's public bulk data.

    python -m beacon.store_build \\
        --citations citations-YYYY-MM-DD.csv.bz2 \\
        --clusters opinion-clusters-YYYY-MM-DD.csv.bz2 \\
        --opinions opinions-YYYY-MM-DD.csv.bz2 \\
        [--out PATH]

The three files come from CourtListener's bulk-data page; use files from the same
export date. ``--out`` defaults to the per-user location the checks look in
(``$XDG_DATA_HOME/veriph-ai/courtlistener/beacon.sqlite``). A store anywhere else is
named to the checks with ``$BEACON_LOCAL_STORE``.

What a full build costs, so nobody starts one blind: the opinions file is tens of
gigabytes compressed and the finished store is over 250 GB; the citation step
holds every citation claim in memory (about 10 GB for the full file); the opinion
step runs for hours. Progress is printed as it goes.

The build fails closed. A store that is named but wrong is worse than none: an
empty or partial store answers UNVERIFIED to every citation it lacks, silently. So:

* every input's header is checked before anything is written, so a swapped or
  wrong file is refused in seconds, not after hours;
* the store is built under ``<out>.partial`` and moved to ``<out>`` only after all
  three steps finish and none of them stored zero rows, so the path the checks
  read never holds a half-built store;
* an existing ``<out>`` or ``<out>.partial`` is refused, never overwritten or
  resumed. Delete it and run again.

Contested citation keys. About 1.1 million keys are claimed by more than one
cluster. The store resolves them by precedential status and otherwise keeps the
cluster its current map already points at. A new store has no current map, so the
build first loads the assignments of the store the checks were measured on
(``data/contested_key_assignments.tsv.gz``; what it is and how it was derived is in
the ``.json`` beside it). Among claimants of equal status those assignments are
historical, not principled. A key the file does not cover, or whose assigned
cluster is no longer a top claimant in the new export, is decided by status and
then a fixed tiebreak, and the build reports how many.

The store is left in rollback-journal mode with no ``-wal`` beside it, which is the
form the checks open read-only and unchanged.
"""

from __future__ import annotations

import argparse
import bz2
import csv
import gzip
import hashlib
import json
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from beacon.file_lock import replace_with_retry
from beacon.groundtruth.local_store import (
    LocalOpinionStore,
    StoreInvalid,
    default_store_paths,
    snapshot_manifest,
    validate_store,
)
from beacon.textutil import to_plain_text

#: Columns each loader reads. A file without them would load zero rows, or the
#: wrong rows, without an error, so their absence refuses the build.
REQUIRED_COLUMNS: dict[str, tuple[str, ...]] = {
    "citations": ("volume", "reporter", "page", "cluster_id"),
    "clusters": ("id", "case_name", "date_filed", "precedential_status"),
    "opinions": ("id", "cluster_id", "type", "plain_text"),
}

_DATA = Path(__file__).resolve().parent / "data"
#: The measured store's choice for every contested citation key, and its manifest.
ASSIGNMENTS = _DATA / "contested_key_assignments.tsv.gz"
ASSIGNMENTS_MANIFEST = _DATA / "contested_key_assignments.json"
_ASSIGNMENTS_HEADER = b"norm_cite\tcluster_id\n"

#: How often the long steps print progress. Hours of silence look like a hang.
REPORT_EVERY = 100_000


class BuildRefused(Exception):
    """The build did not start, or stopped, and ``out`` was not written."""


@dataclass
class BuildResult:
    out: Path
    clusters_loaded: int = 0
    citation_report: dict = field(default_factory=dict)
    opinion_rows_read: int = 0
    opinions_stored: int = 0
    assignments_loaded: int = 0
    snapshot_id: str | None = None
    elapsed_s: float = 0.0


def check_header(path: Path, kind: str) -> None:
    """Refuse unless ``path`` exists and its header carries the columns ``kind`` needs.

    Reads only the header line, with the same CSV settings the loaders use."""
    if not path.is_file():
        raise BuildRefused(f"{kind} file not found: {path}")
    opener = bz2.open if path.suffix == ".bz2" else open
    try:
        with opener(path, "rt", encoding="utf-8", newline="") as handle:
            header = next(csv.reader(handle, escapechar="\\"), [])
    except (OSError, EOFError, UnicodeDecodeError, ValueError) as e:
        raise BuildRefused(f"{kind} file {path} could not be read: {e}") from e
    missing = [c for c in REQUIRED_COLUMNS[kind] if c not in header]
    if missing:
        raise BuildRefused(
            f"{kind} file {path} lacks column(s) {', '.join(missing)}; "
            f"is it the {kind} export?"
        )


def read_assignments(path: Path, manifest: Path) -> list[tuple[str, int]]:
    """The contested-key assignments, refused unless they match their manifest.

    A changed or truncated file would silently send its keys to the tiebreak, so
    the bytes are checked against the manifest's sha256 and row count."""
    try:
        data = Path(path).read_bytes()
        man = json.loads(Path(manifest).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise BuildRefused(f"contested-key assignments unreadable: {e}") from e
    if hashlib.sha256(data).hexdigest() != man.get("sha256"):
        raise BuildRefused(f"{path} does not match the sha256 in {manifest}")
    try:
        text = gzip.decompress(data)
    except (OSError, EOFError) as e:
        raise BuildRefused(f"{path} is not a readable gzip file: {e}") from e
    if not text.startswith(_ASSIGNMENTS_HEADER):
        raise BuildRefused(f"{path} lacks its header line")
    rows = []
    for line in text[len(_ASSIGNMENTS_HEADER):].decode("utf-8").splitlines():
        key, cid = line.split("\t")
        rows.append((key, int(cid)))
    if len(rows) != man.get("rows"):
        raise BuildRefused(f"{path} has {len(rows)} rows; its manifest says {man.get('rows')}")
    return rows


def _say(msg: str) -> None:
    print(msg, flush=True)


def build(
    citations: Path,
    clusters: Path,
    opinions: Path,
    out: Path,
    *,
    report=_say,
    assignments: Path = ASSIGNMENTS,
    assignments_manifest: Path = ASSIGNMENTS_MANIFEST,
) -> BuildResult:
    """Build the store at ``out``. Raises BuildRefused and leaves ``out`` absent on
    any failure; a failure after the build started leaves ``<out>.partial``."""
    out = Path(out)
    partial = out.with_name(out.name + ".partial")
    for p in (out, partial):
        if p.exists() or p.with_name(p.name + "-wal").exists():
            raise BuildRefused(f"{p} already exists; delete it and run again")
    inputs = {"citations": Path(citations), "clusters": Path(clusters), "opinions": Path(opinions)}
    for kind, path in inputs.items():
        check_header(path, kind)
    current = read_assignments(assignments, assignments_manifest)

    started = time.monotonic()
    result = BuildResult(out=out)
    store = LocalOpinionStore(partial)
    try:
        report(f"building {partial}")

        report(f"1/3 clusters: {inputs['clusters']}")
        result.clusters_loaded = store.load_clusters(
            inputs["clusters"], on_progress=_every(report, "clusters")
        )
        _require(result.clusters_loaded, "clusters")

        # The measured store's contested-key choices become the current map, so
        # the keep-current rule has something to keep (see the module docstring).
        store._db.executemany(
            "INSERT OR REPLACE INTO citation_map(norm_cite, cluster_id) VALUES (?, ?)", current
        )
        store._db.commit()
        result.assignments_loaded = len(current)
        report(f"    {len(current):,} contested-key assignments loaded")

        # Citations go after clusters: the key-admission rules read cluster years.
        report(f"2/3 citations: {inputs['citations']}")
        cite_report = store.rebuild_citation_map(
            inputs["citations"], on_progress=_every(report, "citation rows"),
            preference="status",
        )
        result.citation_report = cite_report.summary()
        _require(cite_report.keys_written, "citation keys")

        report(f"3/3 opinions: {inputs['opinions']}")
        seen, stored = store.load_opinions(
            inputs["opinions"],
            on_progress=_every2(report),
            text_cleaner=to_plain_text,
        )
        result.opinion_rows_read, result.opinions_stored = seen, stored
        _require(stored, "opinions")

        store._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        store._db.execute("PRAGMA journal_mode=DELETE")
    except (sqlite3.Error, OSError, MemoryError) as e:
        raise BuildRefused(f"build stopped ({e}); {partial} is incomplete — delete it") from e
    finally:
        store.close()

    if partial.with_name(partial.name + "-wal").exists():
        raise BuildRefused(f"{partial} still has a -wal after checkpoint; not moved to {out}")
    shm = partial.with_name(partial.name + "-shm")
    if shm.exists():
        shm.unlink()
    # Validated before the move, so a store that fails never sits at the path the
    # checks read.
    try:
        validate_store(partial)
    except StoreInvalid as e:
        raise BuildRefused(f"built store failed validation: {e.reason}; not moved to {out}") from e
    replace_with_retry(partial, out)
    result.snapshot_id = snapshot_manifest(out, recompute=True).get("snapshot_id")
    result.elapsed_s = time.monotonic() - started
    return result


def _require(n: int, what: str) -> None:
    if not n:
        raise BuildRefused(f"0 {what} stored; the input is empty or not what it claims to be")


def _every(report, label: str):
    last = [0]

    def on_progress(n: int) -> None:
        if n - last[0] >= REPORT_EVERY:
            last[0] = n
            report(f"    {n:>12,} {label}")

    return on_progress


def _every2(report):
    last = [0]

    def on_progress(seen: int, stored: int) -> None:
        if seen - last[0] >= REPORT_EVERY:
            last[0] = seen
            report(f"    {seen:>12,} rows read · {stored:>12,} stored")

    return on_progress


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m beacon.store_build",
        description="Build a local opinion store from CourtListener bulk data.",
    )
    parser.add_argument("--citations", type=Path, required=True)
    parser.add_argument("--clusters", type=Path, required=True)
    parser.add_argument("--opinions", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=default_store_paths()[0])
    args = parser.parse_args(argv)
    try:
        r = build(args.citations, args.clusters, args.opinions, args.out)
    except BuildRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    c = r.citation_report
    print(
        f"done: {r.out}\n"
        f"  clusters {r.clusters_loaded:,}\n"
        f"  citation keys {c.get('keys_written', 0):,} "
        f"({c.get('keys_refused', 0):,} refused by the key-admission rules)\n"
        f"  contested keys {c.get('contested_keys', 0):,}: "
        + ", ".join(f"{n:,} {why}" for why, n in sorted(c.get("preference_reasons", {}).items()))
        + f" ({r.assignments_loaded:,} assignments loaded)\n"
        f"  opinions {r.opinions_stored:,} of {r.opinion_rows_read:,} rows\n"
        f"  snapshot {r.snapshot_id}\n"
        f"  {r.elapsed_s:,.0f} s"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
