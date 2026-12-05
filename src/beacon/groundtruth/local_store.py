"""Local opinion store — CourtListener bulk data, on disk, offline.

The API is metered: ~100/hour and 250/day on opinion text, and sustained use hits
limits across every endpoint. That is survivable for a single filing and fatal
for a corpus. It is also the wrong dependency for the product Beacon is trying to
be — a verifier that phones a rate-limited third party on every citation cannot
run on-premises, cannot promise a firm's IT department a closed loop, and cannot
serve volume.

CourtListener publishes its whole corpus as bulk data under a public, unmetered
S3 bucket. Loaded locally, it makes the entire ground-truth layer offline and
unlimited. Published opinions are public law — immutable, freely redistributable,
identical for every user — so holding them locally raises none of the
shadow-store concern that *client* material would.

The store bridges three bulk files into the one chain the checks need:

    citations      volume, reporter, page -> cluster_id
    clusters       cluster_id -> case name, year, precedential status
    opinions       cluster_id -> opinion text

A citation resolves to a cluster; a cluster carries the metadata and the text.

The store is optional. A CourtListenerSource with no store behaves exactly as
before — API only — so nothing here changes the existing tested paths. When a
store is present, it is consulted first, and the API becomes the fallback for
what the local corpus does not have.
"""

from __future__ import annotations

import bz2
import csv
import os
import re
import sqlite3
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from beacon.deterministic_eyecite import get_citations

# Opinion bodies routinely exceed the default 128 KB CSV field cap.
csv.field_size_limit(min(sys.maxsize, 2**31 - 1))


def normalise_key(citation: str) -> str:
    """Flatten a citation string to a comparison key.

    Lowercase, no periods, single-spaced: '347 U.S. 483' and '347 US 483' both
    become '347 us 483'. This handles punctuation, but NOT reporter-abbreviation
    variance — see canonical_key.
    """
    return " ".join(citation.split()).lower().replace(".", "")


@lru_cache(maxsize=16384)
def canonical_reporter(reporter: str) -> str:
    """Map a reporter abbreviation to its canonical form.

    Probed through eyecite with a synthetic volume and page, then cached — the
    corpus has millions of citations but only a few thousand distinct reporters.
    """
    try:
        citations = get_citations(f"1 {reporter} 1")
    except Exception:
        return reporter
    for citation in citations:
        corrected = getattr(citation, "corrected_citation", None)
        if corrected is None:
            continue
        match = re.match(r"^1\s+(.*?)\s+1$", corrected())
        if match:
            return match.group(1)
    return reporter


def canonical_key(citation: str) -> str:
    """The lookup key, with reporter abbreviations canonicalised.

    Plain string normalization is not enough, and assuming otherwise produced the
    worst class of bug this system can have. A brief writes 'Fed. Appx.'; the
    CourtListener corpus stores "F. App'x"; the bulk file is even internally
    inconsistent, carrying both 'F.3d' and 'F. 3d'. Flattened naively these are
    three different keys for one reporter, every lookup misses, and — in
    local-authoritative mode — each miss becomes an accusation that a real,
    correctly-cited case was fabricated.

    eyecite is Free Law Project's own citation parser and is what CourtListener
    uses internally, so canonicalising through it makes both sides of the lookup
    agree by construction. It also strips pincites, courts and years, so
    '853 F. Supp. 2d 86, 97 (D.D.C. 2012)' keys the same as '853 F. Supp. 2d 86'.
    """
    try:
        citations = get_citations(citation)
    except Exception:
        citations = []
    for parsed in citations:
        groups = getattr(parsed, "groups", None) or {}
        volume, reporter, page = (
            groups.get("volume"),
            groups.get("reporter"),
            groups.get("page"),
        )
        if volume and reporter and page:
            return normalise_key(f"{volume} {canonical_reporter(reporter)} {page}")
    return normalise_key(citation)


#: A New Mexico key whose number has one or two digits: "2007-nmca-1" as
#: `canonical_key` leaves it (eyecite does not parse it), or spaced.
_NM_SHORT_KEY_RE = re.compile(r"^(\d{4})([- ])(nmsc|nmca)\2(\d{1,2})$")


def nm_candidate_keys(key: str) -> tuple[str, ...]:
    """The store keys a written citation may mean: (short, padded) for an NM key of
    1-2 digits, else `(key,)`.

    New Mexico pads its numbers to three digits, and the corpus files most NM keys
    padded, but it also holds 835 short keys, and 431 of those sit on a DIFFERENT
    decision from their padded sibling. So an unpadded cite is not padded and
    looked up: both keys are, and the caller decides (`_resolve_local`).
    """
    m = _NM_SHORT_KEY_RE.match(key)
    if m is None:
        return (key,)
    year, _, court, number = m.groups()
    return (f"{year} {court} {number}", f"{year} {court} {number.zfill(3)}")


#: R-PC reads an opinion's printed caption from this many leading characters.
PRINTED_CAPTION_CHARS = 4000

#: The text length a hit reports. `opinion_texts` first; then `opinion_text`,
#: which the four-column flush path fills alone, so text that exists but was
#: never measured is measured here; then 0, because a store that holds neither
#: KNOWS it has no text for this cluster. A caption with no body cannot
#: corroborate itself any better than a 62-character stub can: "no text" is a
#: KNOWN store absence.
_TEXT_CHARS_SQL = """COALESCE(
                       (SELECT max(length(t2.plain_text)) FROM opinion_texts t2
                              WHERE t2.cluster_id = c.cluster_id),
                       (SELECT length(t1.plain_text) FROM opinion_text t1
                              WHERE t1.cluster_id = c.cluster_id),
                       0)"""


# --------------------------------------------------------------------------
# Which store a shipped run uses
# --------------------------------------------------------------------------

STORE_ENV = "BEACON_LOCAL_STORE"
#: What `validate_store` requires. Shape only, never completeness: a truncated or
#: partly built store with these tables and one mapped citation passes.
STORE_REQUIRED_TABLES = ("citation_map", "clusters", "opinion_texts")
STORE_VALIDATED = "schema and non-empty; completeness not checked"


class StoreInvalid(Exception):
    """A store was named, or found at a default location, and is not usable. Refused
    rather than created: `LocalOpinionStore(path)` makes whatever it is handed, and an
    EMPTY authoritative store answers UNVERIFIED to every citation, silently."""

    def __init__(self, path: str | Path, reason: str) -> None:
        self.path = str(path)
        self.reason = reason
        super().__init__(f"local store {self.path}: {reason}")


def default_store_paths() -> list[Path]:
    """Where a store is looked for when $BEACON_LOCAL_STORE is unset: the per-user
    data directory. No machine-specific path is built in; a store anywhere else is
    named with $BEACON_LOCAL_STORE."""
    data_home = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return [Path(data_home) / "beacon" / "courtlistener" / "beacon.sqlite"]


def read_only_uri(path: str | Path) -> str:
    """The one way a shipped run opens the store: read-only, and creating nothing.

    With no -wal beside it, the main file holds the whole database, so `immutable=1`
    is exact and creates nothing. A plain `mode=ro` open of a WAL-mode file CREATES
    -wal and -shm (the test for this caught it). With a -wal present, open `mode=ro`
    so its contents are read; SQLite may then create a -shm.

    ⚠️ `immutable=1` tells SQLite nobody else writes the file. True of a snapshot
    store; a loader writing the same file at the same time would be read stale. The
    loader opens read-write through `LocalOpinionStore(path)` and is not a shipped run.
    """
    p = Path(path)
    wal = p.with_name(p.name + "-wal")
    return f"file:{p}?mode=ro" + ("" if wal.exists() else "&immutable=1")


def validate_store(path: str | Path) -> None:
    """Raise StoreInvalid unless `path` is a store with the required tables and at least
    one mapped citation. READ-ONLY: opened `mode=ro`, so a wrong path is never created
    and a right one is never written. Checks SHAPE, not completeness (STORE_VALIDATED)."""
    p = Path(path)
    if not p.exists():
        raise StoreInvalid(p, "does not exist")
    if not p.is_file():
        raise StoreInvalid(p, "is not a file")
    # Read BEFORE the open: a failed open in a writable folder can itself create -shm,
    # so a check after the failure would miss the case it is for.
    unmerged = _sidecar(p, "-wal").exists() and not _sidecar(p, "-shm").exists()
    try:
        db = sqlite3.connect(read_only_uri(p), uri=True)
        try:
            have = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            missing = [t for t in STORE_REQUIRED_TABLES if t not in have]
            if missing:
                raise StoreInvalid(p, f"missing table(s) {', '.join(missing)}")
            if db.execute("SELECT 1 FROM citation_map LIMIT 1").fetchone() is None:
                raise StoreInvalid(p, "citation_map is empty")
        finally:
            db.close()
    except sqlite3.Error as e:
        # A store copied with its unmerged -wal and without its -shm cannot be opened
        # from a folder SQLite cannot write to (measured on macOS; addendum W-WAL). The
        # files are named, not the folder's permissions: this explains a failure that
        # happened, it does not predict one. Only a failure to OPEN (SQLITE_CANTOPEN):
        # a file that is not a database (SQLITE_NOTADB) keeps the old reason, whatever
        # lies beside it. `sqlite_errorname` is set by Python 3.11 and later.
        if unmerged and getattr(e, "sqlite_errorname", None) == "SQLITE_CANTOPEN":
            raise StoreInvalid(p, _UNMERGED_WAL_REASON.format(name=p.name)) from e
        raise StoreInvalid(p, f"not a readable SQLite store ({e})") from e


#: The refusal for a store that failed to open with a -wal and no -shm beside it
#: (addendum W-WAL, W1; the wording is verbatim).
_UNMERGED_WAL_REASON = (
    "has unmerged changes in {name}-wal and cannot be opened from this folder. Open it "
    "once from a folder you can write to, or close the program that wrote it and copy "
    "only {name}."
)


def _sidecar(p: Path, suffix: str) -> Path:
    return p.with_name(p.name + suffix)


def resolve_store_path() -> Path | None:
    """The store a shipped run uses, or None when there is none.

    A SET $BEACON_LOCAL_STORE is used as given and never falls through to the
    defaults, even when the path is missing: a configured path that is wrong must say
    so, not be replaced by a store the caller did not name.
    A default location falls through only when nothing is there; one that exists but
    fails validation is refused."""
    configured = os.environ.get(STORE_ENV)
    if configured:
        validate_store(configured)
        return Path(configured)
    for candidate in default_store_paths():
        if candidate.exists():
            validate_store(candidate)
            return candidate
    return None


@dataclass(slots=True)
class LocalHit:
    cluster_id: int
    case_name: str | None
    year: int | None
    precedential: str | None
    citation_count: int | None
    has_text: bool

    caption_text_chars: int | None = None
    """Length of the longest opinion body this store holds for the cluster:
    0 when it holds NO text for it, and None only when no store supplied the
    hit at all (the API path), which is "unknown", never "short".

    🔑 It is here for ONE purpose: a caption too short to be corroborated by its
    own opinion cannot support an ACCUSATION about a case name. `294 U.S. 330`
    resolves to 62 characters — "Mr. Chief Justice Hughes delivered the opinion
    of the Court." — captioned `Perey v. United States` where the case is *Perry*
    and the brief printed *Perry* correctly. See `checks/citation_existence`.
    """


class LocalOpinionStore:
    """SQLite-backed local mirror of the CourtListener corpus."""

    def __init__(self, db_path: str | Path, *, read_only: bool = False) -> None:
        self._path = Path(db_path)
        self.read_only = read_only
        if read_only:
            # 🔑 A shipped run opens the store READ-ONLY. No mkdir, no
            # journal-mode change, no CREATE, no migration: the store is used as it
            # is, and any write raises "attempt to write a readonly database" rather
            # than changing a 254 GB snapshot under a run. A missing file is not
            # created; SQLite refuses to open it.
            self._db = sqlite3.connect(read_only_uri(self._path), uri=True)
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self._path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._create_schema()

    def _create_schema(self) -> None:
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS citation_map (
                norm_cite  TEXT PRIMARY KEY,
                cluster_id INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS clusters (
                cluster_id     INTEGER PRIMARY KEY,
                case_name      TEXT,
                year           INTEGER,
                precedential   TEXT,
                citation_count INTEGER
            );
            CREATE TABLE IF NOT EXISTS opinion_text (
                cluster_id   INTEGER PRIMARY KEY,
                plain_text   TEXT NOT NULL,
                opinion_type TEXT,
                type_rank    INTEGER
            );
            -- EVERY sub-opinion, keyed by CourtListener's own opinion id.
            -- `opinion_text` keeps one row per cluster for readers that want
            -- the opinion of the court; this table keeps all of them.
            CREATE TABLE IF NOT EXISTS opinion_texts (
                opinion_id   INTEGER PRIMARY KEY,
                cluster_id   INTEGER NOT NULL,
                plain_text   TEXT NOT NULL,
                opinion_type TEXT,
                type_rank    INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_opinion_texts_cluster
                ON opinion_texts(cluster_id);
            """
        )
        self._migrate()
        self._db.commit()

    def _migrate(self) -> None:
        """Add columns an older corpus predates, without rebuilding it.

        The type columns arrived on 2026-07-28. A corpus loaded before then holds
        whichever sub-opinion was longest, with no record of which that was, and
        rebuilding 10M opinions to learn that is not a reasonable precondition
        for the fix. Adding the columns is instant; existing rows report an
        unknown type, which the checks surface rather than paper over, and each
        re-load upgrades the rows it touches.
        """
        existing = {
            row[1] for row in self._db.execute("PRAGMA table_info(opinion_text)")
        }
        for column, decl in (("opinion_type", "TEXT"), ("type_rank", "INTEGER")):
            if column not in existing:
                self._db.execute(
                    f"ALTER TABLE opinion_text ADD COLUMN {column} {decl}"
                )

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> LocalOpinionStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # --- lookups ---

    def resolve(self, citation: str) -> LocalHit | None:
        """Resolve a citation against the local corpus, or None if absent."""
        row = self._db.execute(
            """
            SELECT c.cluster_id, cl.case_name, cl.year, cl.precedential,
                   cl.citation_count,
                   EXISTS(SELECT 1 FROM opinion_text t
                          WHERE t.cluster_id = c.cluster_id),
                   """ + _TEXT_CHARS_SQL + """
            FROM citation_map c
            LEFT JOIN clusters cl ON cl.cluster_id = c.cluster_id
            WHERE c.norm_cite = ?
            """,
            (canonical_key(citation),),
        ).fetchone()
        if row is None:
            return None
        return LocalHit(
            cluster_id=row[0],
            case_name=row[1],
            year=row[2],
            precedential=row[3],
            citation_count=row[4],
            has_text=bool(row[5]),
            caption_text_chars=row[6],
        )

    def opinion_type(self, cluster_id: int) -> str | None:
        """Which sub-opinion the stored text is, when the corpus recorded it.

        None means the row predates type-aware loading — the text may be any
        sub-opinion. Callers must surface that rather than assume the majority.
        """
        row = self._db.execute(
            "SELECT opinion_type FROM opinion_text WHERE cluster_id = ?",
            (cluster_id,),
        ).fetchone()
        return row[0] if row and row[0] else None

    #: A case name shared by more clusters than this is not a usable identity.
    #:
    #: ⚠️ **`case_name` is non-unique for HALF the corpus** — 5,025,081 of
    #: 10,071,539 clusters share theirs with at least one other (measured
    #: 2026-08-21). The pathological strings are the visible end
    #: ("Untitled Texas Attorney General Opinion" 18,612, "Opinion No." 17,661),
    #: but the ordinary end is what makes the rule necessary: **"Williams v.
    #: State" is 6,952 clusters and "Smith v. State" is 6,909.**
    #:
    #: 🔴 And 50,463 clusters have a NULL case_name, which under naive equality
    #: would join to every other NULL — the worst false-clear surface available.
    SIBLING_NAME_LIMIT = 4

    #: Below this a name is boilerplate rather than a case caption.
    SIBLING_NAME_MIN_CHARS = 24

    def sibling_clusters(self, cluster_id: int) -> list[tuple[int, str]]:
        """Other clusters that are plausibly the SAME case, as (cluster_id, name).

        ⚠️ **For disclosure only. Never resolve a quotation against these.**

        A case commonly exists at more than one citation — *Thai v. Ashcroft* is
        366 F.3d 790 (original) and 389 F.3d 967 (amended), two clusters. A
        quotation from the amended opinion, checked against the original, is
        absent for an innocent reason.

        🛑 **But `case_name` is the only join this corpus offers and it is not an
        identity.** Returning siblings for a generic caption would let a quotation
        "found" in one of 18,612 unrelated documents clear a fabricated quote —
        **a false CLEAR, which is worse than the false FLAG it would prevent.**
        So the join is refused unless the name is distinctive: shared by at most
        `SIBLING_NAME_LIMIT` clusters and long enough to be a caption.

        Empty means "no usable sibling information", never "this case has one
        citation".
        """
        row = self._db.execute(
            "SELECT case_name FROM clusters WHERE cluster_id = ?", (cluster_id,)
        ).fetchone()
        if not row or not row[0] or len(row[0]) < self.SIBLING_NAME_MIN_CHARS:
            return []
        name = row[0]
        rows = self._db.execute(
            "SELECT cluster_id, case_name FROM clusters WHERE case_name = ? LIMIT ?",
            (name, self.SIBLING_NAME_LIMIT + 1),
        ).fetchall()
        if len(rows) > self.SIBLING_NAME_LIMIT:
            return []  # not distinctive enough to be an identity
        return [(cid, cn) for cid, cn in rows if cid != cluster_id]

    def neighbourhood_count(self, citation: str) -> int | None:
        """How many citations the corpus holds in this reporter+volume.

        🔑 **The discriminator between two abstentions that look identical.**

        A miss in a **populated** neighborhood — the corpus holds 342 citations
        in `194 F. App'x` and not this one — is evidence about the citation. A
        miss in an **empty** neighborhood — the corpus holds nothing in
        `748 F. App'x` at all — is evidence about the corpus.

        ⚠️ **The product could not tell these apart.** Measured 2026-08-21: the
        `NONEXISTENT` stratum (14 fabricated citations) and the coverage-hole
        stratum (13 real citations withheld from the snapshot) both returned
        **ABSTAIN on every item**. Same output, opposite ground truth — and a
        practitioner reading ABSTAIN cannot tell whether to strike the citation or
        go check Westlaw. *Those are different actions.*

        Built for ground-truth construction on 2026-08-20, where it fired five
        times in the first fifty items and stopped five real citations entering
        ground truth as verified fabrications. **It was never considered for the
        product**, where it answers the question the product's own output could
        not.

        Returns None when the citation does not parse — unknown, not zero.
        """
        key = canonical_key(citation)
        if not key or " " not in key:
            return None
        prefix = key.rsplit(" ", 1)[0]
        if not prefix:
            return None
        row = self._db.execute(
            "SELECT count(*) FROM citation_map WHERE norm_cite LIKE ?",
            (prefix + " %",),
        ).fetchone()
        return row[0] if row else None

    def opinion_texts(self, cluster_id: int) -> list[tuple[str, str | None]]:
        """Every sub-opinion for a cluster as (text, opinion_type), best first.

        Empty when the corpus predates `opinion_texts` — callers must treat that
        as "unknown", never as "the cluster has one opinion". A quotation absence
        claim needs to know it consulted the whole case, and a corpus that cannot
        say so has not established it.
        """
        return [
            (row[0], row[1])
            for row in self._db.execute(
                """SELECT plain_text, opinion_type FROM opinion_texts
                   WHERE cluster_id = ? ORDER BY type_rank, length(plain_text) DESC""",
                (cluster_id,),
            )
        ]

    def printed_caption_heads(self, cluster_id: int, k: int = PRINTED_CAPTION_CHARS) -> list[str]:
        """The first `k` characters of every sub-opinion for a cluster, best first.

        Read by the name check's printed-caption rule (R-PC) only, and only after
        every other name rule has said no: it is the caption AS THE OPINION
        PRINTS IT, which can name a party the `clusters` caption no longer does
        (a successor in office, or the officer suing for the sovereign). Empty
        when the store holds no `opinion_texts` row, so R-PC cannot fire.
        """
        return [
            row[0]
            for row in self._db.execute(
                """SELECT substr(plain_text, 1, ?) FROM opinion_texts
                   WHERE cluster_id = ? ORDER BY type_rank, opinion_id""",
                (k, cluster_id),
            )
            if row[0]
        ]

    def opinion_text(self, cluster_id: int) -> str | None:
        row = self._db.execute(
            "SELECT plain_text FROM opinion_text WHERE cluster_id = ?",
            (cluster_id,),
        ).fetchone()
        return row[0] if row else None

    def stats(self) -> dict[str, int]:
        def count(table: str) -> int:
            return self._db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

        return {
            "citations": count("citation_map"),
            "clusters": count("clusters"),
            "opinions": count("opinion_text"),
        }

    # --- loaders (streaming; safe to re-run) ---

    def load_citations(
        self, path: str | Path, on_progress: Callable[[int], None] | None = None
    ) -> int:
        """Load volume/reporter/page -> cluster_id. Since 2026-09-02 this is a
        REBUILD under the key-admission rules in ``citation_keys``, not a
        streaming upsert: file order settled contested keys before, and file
        order is not a rule. Run AFTER ``load_clusters`` — the rules read the
        cluster year and precedential status, and without them every contested
        key falls to the last tiebreak.
        """
        return self.rebuild_citation_map(path, on_progress=on_progress).keys_written

    def ensure_claims_table(self) -> None:
        """Create `citation_claims` — EVERY cluster a citation key was claimed by.

        🔑 `citation_map` holds the ONE cluster a key resolves to, which is the
        right shape for a key naming one decision and the wrong shape for a
        reporter page carrying several. Measured 2026-09-02 over the 7,967 keys
        in the labelled evaluation set: 1,093 are claimed by more than one
        cluster, of which 725 are duplicate clusters for a single case and
        **152 are genuinely different decisions on one page** — a page of 24 and
        a page of 42 among them.

        ⚠️ NOT in `_create_schema`: opening a store must never write. Created by
        the rebuild that fills it, exactly like `cluster_year_evidence`, after
        the 2026-09-02 incident where an open created a table on the live
        corpus and moved its fingerprint.
        """
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS citation_claims (
                   norm_cite  TEXT NOT NULL,
                   cluster_id INTEGER NOT NULL,
                   PRIMARY KEY (norm_cite, cluster_id)
               )"""
        )

    def claimants(self, citation: str) -> list[LocalHit]:
        """Every cluster that claims this citation, best-known first.

        Empty when the corpus predates `citation_claims` — a caller must treat
        that as "unknown", never as "this key names one decision", which is the
        assumption the table exists to remove.
        """
        try:
            rows = self._db.execute(
                """SELECT c.cluster_id, cl.case_name, cl.year, cl.precedential,
                          cl.citation_count,
                          EXISTS(SELECT 1 FROM opinion_text t WHERE t.cluster_id = c.cluster_id),
                          """ + _TEXT_CHARS_SQL + """
                   FROM citation_claims c
                   LEFT JOIN clusters cl ON cl.cluster_id = c.cluster_id
                   WHERE c.norm_cite = ?
                   ORDER BY c.cluster_id""",
                (canonical_key(citation),),
            ).fetchall()
        except sqlite3.Error:
            return []
        return [
            LocalHit(cluster_id=r[0], case_name=r[1], year=r[2], precedential=r[3],
                     citation_count=r[4], has_text=bool(r[5]), caption_text_chars=r[6])
            for r in rows
        ]

    def ensure_year_evidence_table(self) -> None:
        """Create `cluster_year_evidence` — the decision year a cluster's OWN
        Westlaw / Lexis keys carry. ⚠️ NOT in `_create_schema`, deliberately:
        on 2026-09-02 the open path created this table on the LIVE shared
        store when the test suite opened it, which moved the corpus
        fingerprint and invalidated a snapshot binding. Opening a store
        must never write. Only the rebuild (and a caller that means it) creates
        this table; `year_evidence()` reads None when it is absent."""
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS cluster_year_evidence (
                   cluster_id INTEGER PRIMARY KEY,
                   key_year   INTEGER NOT NULL
               )"""
        )

    def year_evidence(self, cluster_id: int) -> int | None:
        """The decision year the cluster's own Westlaw / Lexis keys carry, or None."""
        try:
            row = self._db.execute(
                "SELECT key_year FROM cluster_year_evidence WHERE cluster_id = ?",
                (cluster_id,),
            ).fetchone()
        except sqlite3.Error:
            return None
        return row[0] if row else None

    def same_page_pair_count(self) -> int:
        """How many clusters carry the same volume+page in two series of one
        reporter — the same-page pair detector, streamed over the whole map."""
        from beacon.groundtruth.citation_keys import same_page_pairs

        count, current, keys = 0, None, []
        for cid, key in self._db.execute(
            "SELECT cluster_id, norm_cite FROM citation_map ORDER BY cluster_id"
        ):
            if cid != current:
                count += bool(same_page_pairs(keys))
                current, keys = cid, []
            keys.append(key)
        count += bool(same_page_pairs(keys))
        return count

    def rebuild_citation_map(
        self,
        path: str | Path,
        on_progress: Callable[[int], None] | None = None,
        *,
        control_clusters: tuple[int, ...] = (),
        preference: str = "none",
    ):
        """Rebuild ``citation_map`` from the bulk citations file under the
        admission rules, and report every refusal and re-point.

        Planning is ``citation_keys.plan_citation_map`` — pure, read-only, and
        runnable against a read-only connection as a DRY RUN that produces the
        same report without writing. This method plans, then swaps the table in
        one transaction and records the year evidence.
        """
        from beacon.groundtruth.citation_keys import plan_citation_map, same_page_pairs

        final, report, by_cluster_final = plan_citation_map(
            self._db, path, on_progress=on_progress, control_clusters=control_clusters,
            preference=preference,
        )
        self._db.execute("DROP TABLE IF EXISTS citation_map_new")
        self._db.execute(
            "CREATE TABLE citation_map_new (norm_cite TEXT PRIMARY KEY, cluster_id INTEGER NOT NULL)"
        )
        self._db.executemany(
            "INSERT INTO citation_map_new(norm_cite, cluster_id) VALUES (?, ?)", final.items()
        )
        # EVERY claim, not the winner — the table that lets a caption choose
        # among the decisions on one page. Populated from the same in-memory
        # claim set the admission rules were computed from, so it cannot drift
        # from `citation_map`.
        self.ensure_claims_table()
        self._db.execute("DELETE FROM citation_claims")
        self._db.executemany(
            "INSERT OR IGNORE INTO citation_claims(norm_cite, cluster_id) VALUES (?, ?)",
            ((key, cid) for key, cids in report.all_claims.items() for cid in cids),
        )
        self.ensure_year_evidence_table()
        self._db.execute("DELETE FROM cluster_year_evidence")
        self._db.executemany("INSERT INTO cluster_year_evidence VALUES (?, ?)", report.year_evidence)
        self._db.execute("DROP TABLE citation_map")
        self._db.execute("ALTER TABLE citation_map_new RENAME TO citation_map")
        self._db.commit()
        report.keys_written = len(final)
        report.year_evidence_rows = len(report.year_evidence)
        for cid in control_clusters:
            report.controls[f"after:{cid}:pair_detected"] = bool(
                same_page_pairs(by_cluster_final.get(cid, []))
            )
        report.controls["after:same_page_pair_count"] = self.same_page_pair_count()
        return report

    def _flush_citations(self, batch: list[tuple[str, int]]) -> int:
        if not batch:
            return 0
        self._db.executemany(
            "INSERT OR REPLACE INTO citation_map(norm_cite, cluster_id) VALUES (?, ?)",
            batch,
        )
        self._db.commit()
        return len(batch)

    def load_clusters(
        self, path: str | Path, on_progress: Callable[[int], None] | None = None
    ) -> int:
        loaded = 0
        batch: list[tuple[int, str | None, int | None, str | None, int | None]] = []
        for row in _stream_csv(path):
            cluster_id = row.get("id")
            if not cluster_id:
                continue
            try:
                cid = int(cluster_id)
            except ValueError:
                continue
            if cid <= 0:  # mis-parsed row; see load_citations note
                continue
            date_filed = row.get("date_filed") or ""
            year = int(date_filed[:4]) if date_filed[:4].isdigit() else None
            citation_count = row.get("citation_count")
            batch.append(
                (
                    cid,
                    row.get("case_name") or row.get("case_name_short") or None,
                    year,
                    row.get("precedential_status") or None,
                    int(citation_count) if (citation_count or "").isdigit() else None,
                )
            )
            if len(batch) >= 10_000:
                loaded += self._flush_clusters(batch)
                batch.clear()
                if on_progress:
                    on_progress(loaded)
        loaded += self._flush_clusters(batch)
        if on_progress:
            on_progress(loaded)
        return loaded

    def _flush_clusters(self, batch: list) -> int:
        if not batch:
            return 0
        self._db.executemany(
            """INSERT OR REPLACE INTO clusters
               (cluster_id, case_name, year, precedential, citation_count)
               VALUES (?, ?, ?, ?, ?)""",
            batch,
        )
        self._db.commit()
        return len(batch)

    def load_opinions(
        self,
        path: str | Path,
        on_progress: Callable[[int, int], None] | None = None,
        text_cleaner: Callable[[str], str] | None = None,
    ) -> tuple[int, int]:
        """Load cluster_id -> opinion text, keeping the *opinion of the court*.

        A cluster holds several sub-opinions. This kept the longest one, on the
        stated assumption that "the majority is normally the longest and the one
        a brief characterizes." That is false often enough to matter: a
        discursive concurrence or a long dissent outruns a terse majority, and a
        holding check adjudicating against a dissent returns a confident wrong
        verdict from correctly-retrieved text — worse than a retrieval failure,
        because nothing in the output signals it. Observed on Graham v. Connor,
        where the check read Blackmun's concurrence.

        Selection is now by opinion type, with length only as a tie-break within
        a type. Returns (rows_seen, opinions_stored).
        """
        seen = 0
        stored = 0
        batch: list[tuple[int, str, str, int, int | None]] = []
        for row in _stream_csv(path):
            seen += 1
            cluster_id = row.get("cluster_id")
            if not cluster_id:
                continue
            text = _best_text(row)
            if not text:
                continue
            if text_cleaner:
                text = text_cleaner(text)
            opinion_type = (row.get("type") or "").strip()
            try:
                opinion_id = row.get("id")
                batch.append(
                    (
                        int(cluster_id),
                        text,
                        opinion_type,
                        opinion_rank(opinion_type),
                        int(opinion_id) if opinion_id else None,
                    )
                )
            except ValueError:
                continue
            if len(batch) >= 2_000:
                stored += self._flush_opinions(batch)
                batch.clear()
                if on_progress:
                    on_progress(seen, stored)
        stored += self._flush_opinions(batch)
        if on_progress:
            on_progress(seen, stored)
        return seen, stored

    def _flush_opinions(self, batch: list[tuple]) -> int:
        """Accepts (cluster, text, type, rank) or (…, opinion_id).

        The 4-tuple form predates `opinion_texts` and is still used by callers
        that only care about the opinion of the court. Such a row carries no
        opinion id, so it populates `opinion_text` alone — which is correct: a
        row that cannot identify WHICH opinion it is must not join a set whose
        whole purpose is completeness.
        """
        if not batch:
            return 0
        batch = [row if len(row) == 5 else (*row, None) for row in batch]
        # Better opinion type wins; length breaks ties only within a type. The
        # COALESCE lets a typed row replace one loaded before types were stored,
        # so an existing corpus improves as it is re-loaded rather than having to
        # be rebuilt first.
        self._db.executemany(
            """INSERT INTO opinion_text(cluster_id, plain_text, opinion_type, type_rank)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(cluster_id) DO UPDATE SET
                   plain_text=excluded.plain_text,
                   opinion_type=excluded.opinion_type,
                   type_rank=excluded.type_rank
               WHERE excluded.type_rank < COALESCE(opinion_text.type_rank, ?)
                  OR (excluded.type_rank = COALESCE(opinion_text.type_rank, ?)
                      AND length(excluded.plain_text) > length(opinion_text.plain_text))""",
            [
                (c, t, ot, r, UNKNOWN_OPINION_RANK, UNKNOWN_OPINION_RANK)
                for c, t, ot, r, _ in batch
            ],
        )
        # And every sub-opinion, so an absence claim can consult the whole case.
        # Rows without an opinion id are skipped rather than given a synthetic
        # one: a fabricated key would make the set look complete when it is not.
        self._db.executemany(
            """INSERT INTO opinion_texts(
                   opinion_id, cluster_id, plain_text, opinion_type, type_rank)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(opinion_id) DO UPDATE SET
                   plain_text=excluded.plain_text,
                   opinion_type=excluded.opinion_type,
                   type_rank=excluded.type_rank""",
            [(oid, c, t, ot, r) for c, t, ot, r, oid in batch if oid is not None],
        )
        self._db.commit()
        return len(batch)



#: CourtListener opinion types, ranked by how well the text answers "what did
#: this court hold". Lower is better.
#:
#: The distinction is not stylistic. A concurrence and a dissent are not the
#: holding, and a representational check adjudicating a brief against one is
#: confidently wrong on correctly-retrieved text — the failure mode with no
#: signal in the output. `combined` is CourtListener's undifferentiated blob:
#: it contains the majority along with everything else, so it is usable but
#: imprecise, and it ranks below the opinions that are cleanly the court's.
_OPINION_TYPE_RANK: dict[str, int] = {
    "015unamimous": 0,  # CourtListener's spelling, not a typo here
    "020lead": 1,
    "025plurality": 2,
    "010combined": 3,
    "080onthemerits": 4,
    "100trialcourt": 4,
    "050addendum": 6,
    "060remittitur": 6,
    "070rehearing": 6,
    "090onmotiontostrike": 6,
    "035concurrenceinpart": 7,
    "030concurrence": 8,
    "040dissent": 9,
}

#: Where an unrecognised or absent type sorts: worse than anything identified as
#: the court's own opinion, better than a known dissent. An unknown type is a
#: gap in knowledge, not evidence that the text is a dissent.
UNKNOWN_OPINION_RANK = 5


#: Sidecar holding the row counts a snapshot id is derived from, beside the db.
SNAPSHOT_SIDECAR = "beacon.snapshot.json"

#: Tables whose row counts identify a corpus snapshot.
#: Every table whose change must move the snapshot id. 🔴 `citation_claims`
#: was added 2026-09-04: it was written on that date and not listed here, so a
#: WAL-resident insert into it changed
#: NOTHING the fingerprint reads — the main file's bytes and mtime are untouched
#: until a checkpoint, and max(rowid) was only read for the four tables below.
#: The id would have reported "current" through the exact tool meant to catch
#: it. ⚠️ Adding a table here changes the fingerprint's KEYS, so the next call
#: returns None and the recompute mints a NEW id with the content unchanged —
#: every binding to the old id must be re-made once. Deliberate, and announced.
_SNAPSHOT_TABLES = ("citation_map", "citation_claims", "clusters", "opinion_text", "opinion_texts")

#: Version of the fingerprint's SHAPE. Bumped when `_SNAPSHOT_TABLES` or the
#: fingerprint's keys change — so an id that moved because the FUNCTION changed
#: is distinguishable, from the artifact alone, from one that moved because the
#: STORE did.  1 = the four-table form; 2 = + `citation_claims`.
_FINGERPRINT_SCHEMA = 2


def _corpus_fingerprint(path: Path) -> dict:
    """Cheap values that change whenever the corpus does.

    ⚠️ **Size and mtime alone are not enough, and the test for this caught it.**
    SQLite in WAL mode can commit without the main file's size changing, and
    `st_mtime` has one-second granularity — so a write can land inside the same
    fingerprint and a stale id would be served as valid. *The staleness check had
    the exact weakness it exists to detect.*

    `max(rowid)` per table is O(1) in SQLite and moves on insert, so it closes
    that gap without scanning. Combined with nanosecond mtime, a change that
    leaves all of these identical is not a change this corpus can make through
    its loader — PROVIDED the table is in `_SNAPSHOT_TABLES`; one that is not is
    invisible here until a checkpoint moves the main file.

    ⚠️ This docstring used to say the WAL file's own size was part of the
    fingerprint. It is not, and had not been for some time — see the comment in
    the body for why it had to come out. A docstring describing a control that
    was removed is a control that reports success while doing nothing, and it
    was corrected 2026-09-04.
    """
    stat = path.stat()
    fp: dict[str, object] = {"bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    # ⚠️ The WAL file's size was in here and had to come out: opening the
    # database to probe CREATES `-wal`, so the first call changed the value the
    # second call read and no two fingerprints ever matched. The measurement
    # perturbed the thing measured. `max(rowid)` catches inserts without it.
    try:
        # Read-only and creating nothing: this runs on every shipped run, through
        # corpus_version(), and a plain `mode=ro` open of a WAL-mode store CREATES
        # -wal and -shm beside it.
        db = sqlite3.connect(read_only_uri(path), uri=True)
        for table in _SNAPSHOT_TABLES:
            try:
                fp[f"max_rowid_{table}"] = db.execute(
                    f"SELECT max(rowid) FROM {table}"
                ).fetchone()[0]
            except sqlite3.Error:
                fp[f"max_rowid_{table}"] = None
        db.close()
    except sqlite3.Error:
        fp["probe"] = "unreadable"
    return fp


_NS_PER_SECOND = 1_000_000_000


def _fingerprints_match(cached: object, current: dict) -> str | None:
    """How the sidecar's fingerprint matches the current one: "exact",
    "whole-second mtime", or None.

    🔴 1.0.2 (ruling R3, 2026-12-04). A store copied onto a disk that keeps whole
    seconds (the VMware shared folder) loses the nanoseconds of its mtime, so 1.0.0
    found no exact match and returned `snapshot_id: None` for a store whose content
    had not changed. The second rule accepts that copy and nothing wider: every key
    other than `mtime_ns` is equal, the key sets are equal, one of the two mtimes has
    zero nanoseconds, and both fall in the same second. Two native times that differ
    by a nanosecond are still a mismatch.
    """
    if not isinstance(cached, dict):
        return None
    if cached == current:
        return "exact"
    if set(cached) != set(current) or "mtime_ns" not in current:
        return None
    if any(cached[k] != current[k] for k in current if k != "mtime_ns"):
        return None
    a, b = cached["mtime_ns"], current["mtime_ns"]
    if not (isinstance(a, int) and isinstance(b, int)):
        return None
    if (a % _NS_PER_SECOND == 0 or b % _NS_PER_SECOND == 0) and (
        a // _NS_PER_SECOND == b // _NS_PER_SECOND
    ):
        return "whole-second mtime"
    return None


def snapshot_manifest(db_path: str | Path, *, recompute: bool = False) -> dict:
    """Identify the corpus snapshot. Returns a manifest with a `snapshot_id`.

    A corpus snapshot hash belongs beside every canary result, because the
    canary separates model drift from code drift and **corpus drift is invisible
    to both** — a reload moves ground truth under a static commit and a static
    model.

    ⚠️ **The design says "hash" and this is a hash OF THE MANIFEST, not of the
    file.** The corpus is 252 GB; content-hashing it on every run is not
    affordable, and a scheme nobody runs is not a control. Row counts plus size
    and mtime identify a snapshot for this purpose: any reload changes them.
    **Stated rather than glossed, because a reader who thinks this is a content
    hash would trust it against tampering, which it does not detect.**

    🛑 **A stale sidecar returns `snapshot_id: None`, never a wrong id.** Counting
    10M rows takes minutes, so counts are cached — and a cache that does not know
    the file changed underneath it is the exact failure this project keeps
    finding. `beacon.stats.json` was stale for precisely that reason: it recorded
    pre-reload opinion counts and had never heard of `opinion_texts`.
    """
    import hashlib
    import json as _json

    path = Path(db_path)
    fingerprint = _corpus_fingerprint(path)
    sidecar = path.parent / SNAPSHOT_SIDECAR

    cached = None
    if sidecar.exists() and not recompute:
        try:
            cached = _json.loads(sidecar.read_text(encoding="utf-8"))
        except ValueError:
            cached = None

    if cached:
        how = _fingerprints_match(cached.get("fingerprint"), fingerprint)
        if how == "exact":
            return cached
        if how is not None:
            return {**cached, "fingerprint_match": how}

    if not recompute:
        # Rule 1: a snapshot we cannot identify must not read as one we can.
        out = {
            "snapshot_id": None,
            "stale": True,
            "fingerprint": fingerprint,
            "fingerprint_schema": _FINGERPRINT_SCHEMA,
            "reason": (
                "no snapshot sidecar matches the current database fingerprint; "
                "run `veriph-ai store refresh` to rebuild it. The "
                "corpus is NOT identified and no canary comparison is valid."
            ),
        }
        # ⭐ Say WHICH kind of mismatch, from the artifact rather than in prose:
        # if every key the two fingerprints SHARE agrees and only the key SET
        # differs, the function changed and the store did not. That is the
        # measured form a re-bind record should quote: old and new agree on
        # every original key and differ only by the added one.
        if cached and isinstance(cached.get("fingerprint"), dict):
            old_fp = cached["fingerprint"]
            shared = sorted(set(old_fp) & set(fingerprint))
            added = sorted(set(fingerprint) - set(old_fp))
            removed = sorted(set(old_fp) - set(fingerprint))
            agree = all(old_fp[k] == fingerprint[k] for k in shared)
            if (added or removed) and agree:
                out["schema_change"] = {
                    "from_schema": cached.get("fingerprint_schema", 1),
                    "to_schema": _FINGERPRINT_SCHEMA,
                    "keys_added": added, "keys_removed": removed,
                    "agree_on_all_shared_keys": True,
                    "previous_snapshot_id": cached.get("snapshot_id"),
                }
                out["reason"] = (
                    "the fingerprint SCHEMA changed, not the store: old and new "
                    f"agree on every shared key and differ only by {added or removed}. "
                    "Recompute to mint the new id and re-make every binding to "
                    f"{cached.get('snapshot_id')} once."
                )
        return out

    db = sqlite3.connect(read_only_uri(path), uri=True)
    counts: dict[str, int | None] = {}
    for table in _SNAPSHOT_TABLES:
        try:
            counts[table] = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        except sqlite3.Error:
            counts[table] = None  # table absent in an older corpus
    db.close()

    payload = {"fingerprint": fingerprint, "counts": counts,
               "fingerprint_schema": _FINGERPRINT_SCHEMA}
    digest = hashlib.sha256(
        _json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:16]
    manifest = {"snapshot_id": digest, "stale": False, **payload}
    sidecar.write_text(_json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8", newline="\n")
    return manifest


def opinion_rank(opinion_type: str | None) -> int:
    """Rank a CourtListener opinion type; unknown types sort at UNKNOWN_OPINION_RANK."""
    if not opinion_type:
        return UNKNOWN_OPINION_RANK
    return _OPINION_TYPE_RANK.get(opinion_type.strip().lower(), UNKNOWN_OPINION_RANK)


#: Types that carry the court's own disposition, as opposed to a separate
#: writing (concurrence, dissent) or an ancillary order (rehearing, addendum).
#: Kept as an explicit set rather than a rank threshold: "is this the court
#: speaking" and "how good is this text for a holding question" are different
#: questions, and deriving the first from the second silently misclassified
#: `100trialcourt` — 13,290 rows in a 250k-row sample — as a separate writing.
_COURT_OPINION_TYPES = frozenset(
    ["015unamimous", "020lead", "025plurality", "010combined", "080onthemerits",
     "100trialcourt"]
)


def is_court_opinion(opinion_type: str | None) -> bool:
    """True when the text is the court's own opinion rather than a separate writing.

    False for an unknown type. Unknown means unknown — a check must not report
    that it read the holding when the corpus never recorded what it read.
    """
    if not opinion_type:
        return False
    return opinion_type.strip().lower() in _COURT_OPINION_TYPES


_TEXT_COLUMNS = (
    "plain_text",
    "html_with_citations",
    "html",
    "html_lawbox",
    "html_columbia",
    "xml_harvard",
)


def _best_text(row: dict[str, str]) -> str | None:
    for column in _TEXT_COLUMNS:
        value = row.get(column)
        if value and value.strip():
            return value
    return None


def _stream_csv(path: str | Path) -> Iterator[dict[str, str]]:
    """Stream rows from a possibly-bzip2-compressed CSV without materializing it.

    CourtListener exports with PostgreSQL COPY conventions, which escape embedded
    quotes with a backslash rather than by doubling them. Python's csv module
    defaults to doubled quotes, so without escapechar it treats the markup inside
    an opinion body as new records: a sample of 5,000 rows yields 3 usable ones
    instead of 5,000, and the load silently produces almost nothing rather than
    failing. Opinions are the only file large enough for that to be expensive, but
    the setting is correct for all of them.
    """
    path = Path(path)
    opener = bz2.open if path.suffix == ".bz2" else open
    with opener(path, "rt", encoding="utf-8", newline="") as handle:
        yield from csv.DictReader(handle, escapechar="\\")
