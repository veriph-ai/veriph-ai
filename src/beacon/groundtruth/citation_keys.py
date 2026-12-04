"""Key admission for the citation map — which cluster a citation key may point at.

`citation_map.norm_cite` is a PRIMARY KEY, so a key belongs to exactly one cluster.
The bulk citations file makes MORE claims than that: the same key claimed by two
clusters, and one cluster claiming the same volume and page in two series of one
reporter. Until 2026-09-02 `INSERT OR REPLACE` settled both by file order — the
last claim won — which is not a rule, and it produced two measured shapes
(``beacon/01_design/FINDING-88-percent-blocked-…-2026-09-02.md``):

* **The Seeright shape.** *978 F.2d 842* (1992) also carried the key *978 F.3d 842*,
  page for page across volume 978 — 145 keys from one upstream batch, 928 such
  same-page pairs corpus-wide. The genuine 978 F.3d 842 (2020) lost its key to
  file order, so a brief citing it resolved to a 1992 case and was accused of
  naming it wrong.
* **The Boumediene shape.** CourtListener assigns the merits citations *553 U.S.
  723* to both the opinion (cluster 145795, Published, 282 KB) and a
  "Relating-to" order (145944, 2.6 KB). File order gave the key to the order.

Two rules, both deterministic, neither needing upstream data:

1. **Series compatibility, within a same-page pair.** When one cluster claims the
   same volume and page in two series of one family, the cluster's year names the
   wrong one: a 1992 opinion cannot be in F.3d. In a transition year, where both
   series were publishing, the volume decides — the older series' last volume is
   known, and the newer series had not reached volume 286 in its first year.
2. **Claimant preference, within a key.** When two clusters claim one key, the
   opinion of the court beats an order about it: precedential status first, then
   the longer opinion text, then citation count, then the lower cluster id so the
   result never depends on file order.

⚠️ Rule 1 is applied ONLY inside a same-page pair. A broad rule — refuse any key
whose series was not publishing in the cluster's year — would refuse 1,418 of
3.71 M keys in these families (measured 2026-09-02, ±1 year), most of them on
clusters whose YEAR is the wrong field. That rule is sized and not enacted.

⚠️ Publication ranges come from ``reporters_db`` where it is right and are
corrected where the corpus showed it wrong: reporters-db dates *F. Supp.* to
1988 and *F. Supp. 2d* from 1988; volume 1 of F. Supp. 2d is 1998 and the corpus
puts the 99.9th percentile of F. Supp. at 1998. Every range below carries its
source. Last volumes are the well-known series ends, checked against the corpus
maximum where the corpus is clean (F.3d, F. Supp., F. Supp. 2d, S.W.2d, N.E.2d,
N.W.2d, N.Y.S.2d, Cal. Rptr. all show exactly their last volume as the maximum).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import lru_cache

from beacon.groundtruth.local_store import canonical_reporter, normalise_key

#: (edition, first year, last year or None if still publishing, last volume or None).
#: Ordered oldest first within a family. Source per family in the trailing comment.
_FAMILIES: dict[str, tuple[tuple[str, int, int | None, int | None], ...]] = {
    "F.": (("F.", 1880, 1924, 300), ("F.2d", 1924, 1993, 999), ("F.3d", 1993, 2021, 999), ("F.4th", 2021, None, None)),  # reporters-db
    "P.": (("P.", 1883, 1931, 300), ("P.2d", 1931, 2000, 999), ("P.3d", 2000, None, None)),  # reporters-db
    "Cal. Rptr.": (("Cal. Rptr.", 1959, 1991, 286), ("Cal. Rptr. 2d", 1991, 2003, 135), ("Cal. Rptr. 3d", 2003, None, None)),  # reporters-db; 2d start 1991 per corpus p0.1
    "F. Supp.": (("F. Supp.", 1932, 1998, 999), ("F. Supp. 2d", 1998, 2014, 999), ("F. Supp. 3d", 2014, None, None)),  # CORRECTED: reporters-db says 1988; vol 1 F. Supp. 2d is 1998
    "S.W.": (("S.W.", 1886, 1928, 300), ("S.W.2d", 1928, 1999, 999), ("S.W.3d", 1999, None, None)),  # reporters-db
    "So.": (("So.", 1886, 1941, 200), ("So. 2d", 1941, 2008, 999), ("So. 3d", 2008, None, None)),  # reporters-db
    "N.E.": (("N.E.", 1884, 1936, 200), ("N.E.2d", 1936, 2013, 999), ("N.E.3d", 2013, None, None)),  # reporters-db
    "A.": (("A.", 1885, 1938, 200), ("A.2d", 1938, 2010, 999), ("A.3d", 2010, None, None)),  # reporters-db
    "N.W.": (("N.W.", 1880, 1942, 300), ("N.W.2d", 1942, 2023, 999), ("N.W.3d", 2024, None, None)),  # reporters-db
    "S.E.": (("S.E.", 1887, 1939, 200), ("S.E.2d", 1939, None, None)),  # reporters-db
    "N.Y.S.": (("N.Y.S.", 1888, 1938, 300), ("N.Y.S.2d", 1938, 2015, 999), ("N.Y.S.3d", 2013, None, None)),  # corpus: reporters-db dates 3d from 1938, which is wrong
}

#: Year slack on a publication range. The store's year field disagrees with the
#: cluster's own Westlaw year in 0.66% of clusters, 80% of those by one year.
YEAR_SLACK = 1

#: A newer series in its first year has not reached this volume. Below it a
#: transition-year pair is ambiguous and neither key is refused.
FIRST_YEAR_VOLUME_CAP = 60

_CITE_RE = re.compile(r"^(\d+)\s+(.+?)\s+(\d+)$")
_YEAR_KEY_RE = re.compile(r"^(1[89]\d\d|20\d\d)\s+(wl|[a-z. ]*lexis)\b")


@dataclass(frozen=True, slots=True)
class Edition:
    family: str
    name: str
    token: str
    first_year: int
    last_year: int | None
    last_volume: int | None
    order: int

    def fits(self, year: int) -> bool:
        if year < self.first_year - YEAR_SLACK:
            return False
        return self.last_year is None or year <= self.last_year + YEAR_SLACK


@lru_cache(maxsize=1)
def editions_by_token() -> dict[str, Edition]:
    """The store's own norm token for every edition, via the builder's canonicaliser.

    Typed tokens were an empty query once already: the population scan of
    2026-09-02 looked for ``so2d`` and the store spells it ``so 2d``.
    """
    out: dict[str, Edition] = {}
    for family, eds in _FAMILIES.items():
        for order, (name, first, last, last_vol) in enumerate(eds):
            token = normalise_key(f"1 {canonical_reporter(name)} 1")[2:-2]
            out[token] = Edition(family, name, token, first, last, last_vol, order)
    return out


def split_key(norm_cite: str) -> tuple[int, str, str] | None:
    """``'978 f3d 842'`` -> ``(978, 'f3d', '842')``, or None for a non-reporter key."""
    m = _CITE_RE.match(norm_cite)
    return (int(m.group(1)), m.group(2), m.group(3)) if m else None


@dataclass(frozen=True, slots=True)
class Refusal:
    key: str
    cluster_id: int
    reason: str
    kept_key: str | None = None


def same_page_pairs(keys: Iterable[str]) -> list[tuple[str, str]]:
    """Keys on ONE cluster that share family, volume and page across two editions.

    Returned as (older-edition key, newer-edition key). This is the detector the
    population scan used; ``rebuild_citation_map`` asserts it against the known
    Seeright cluster before and after.
    """
    eds = editions_by_token()
    seen: dict[tuple[str, int, str], list[tuple[Edition, str]]] = {}
    for key in keys:
        parts = split_key(key)
        if not parts:
            continue
        vol, token, page = parts
        ed = eds.get(token)
        if ed is None:
            continue
        seen.setdefault((ed.family, vol, page), []).append((ed, key))
    pairs: list[tuple[str, str]] = []
    for group in seen.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda t: t[0].order)
        for i in range(len(group) - 1):
            if group[i][0].token != group[i + 1][0].token:
                pairs.append((group[i][1], group[i + 1][1]))
    return pairs


def adjudicate_pair(older_key: str, newer_key: str, year: int | None) -> Refusal | None:
    """Name the wrong key in a same-page pair, or None when it cannot be named.

    Every path is stated so the report can count them:
    year fits one edition only -> refuse the other;
    year fits both (transition) -> the volume decides, or it is ambiguous;
    year fits neither, or no year -> refuse neither (the year is the suspect field).
    """
    eds = editions_by_token()
    o_parts, n_parts = split_key(older_key), split_key(newer_key)
    if not o_parts or not n_parts:
        return None
    vol = o_parts[0]
    older, newer = eds[o_parts[1]], eds[n_parts[1]]
    if year is None:
        return None
    fits_o, fits_n = older.fits(year), newer.fits(year)
    if fits_o and not fits_n:
        return Refusal(newer_key, -1, f"year {year} outside {newer.name} ({newer.first_year}–{newer.last_year or 'present'})", older_key)
    if fits_n and not fits_o:
        return Refusal(older_key, -1, f"year {year} outside {older.name} ({older.first_year}–{older.last_year})", newer_key)
    if fits_o and fits_n:
        if older.last_volume is not None and vol > older.last_volume:
            return Refusal(older_key, -1, f"volume {vol} beyond {older.name}'s last volume {older.last_volume}", newer_key)
        if vol > FIRST_YEAR_VOLUME_CAP:
            return Refusal(newer_key, -1, f"transition year {year}: {newer.name} had not reached volume {vol} in its first year", older_key)
        return None  # ambiguous, deliberately
    return None  # fits neither: the cluster year is the wrong field, not the key


#: Precedential rank for claimant preference. Lower is preferred. Anything not
#: listed — including the CSV mis-parse garbage the column carries — ranks as
#: unknown, between a real status and an order ABOUT an opinion.
_PRECEDENTIAL_RANK = {
    "Published": 0,
    "Unpublished": 1,
    "Unknown": 2,
    "Separate": 3,
    "Errata": 3,
    "In-chambers": 3,
    "Relating-to": 3,
}


@dataclass(slots=True)
class Claimant:
    cluster_id: int
    precedential: str | None
    citation_count: int | None
    text_length: int | None = None


def prefer_claimant(claimants: list[Claimant]) -> tuple[Claimant, str]:
    """Pick the cluster a contested key points at, and say why.

    Order: precedential rank, longer opinion text, higher citation count, lower
    cluster id. The last tiebreak exists so the answer never depends on the
    order claims arrived in — which is the defect this replaces.
    """
    def rank(c: Claimant) -> tuple[int, int, int, int]:
        return (
            _PRECEDENTIAL_RANK.get(c.precedential or "", 2),
            -(c.text_length or 0),
            -(c.citation_count or 0),
            c.cluster_id,
        )

    ordered = sorted(claimants, key=rank)
    winner, runner = ordered[0], ordered[1]
    r_w, r_r = rank(winner), rank(runner)
    if r_w[0] != r_r[0]:
        why = f"precedential {winner.precedential!r} over {runner.precedential!r}"
    elif r_w[1] != r_r[1]:
        why = f"opinion text {winner.text_length} chars over {runner.text_length}"
    elif r_w[2] != r_r[2]:
        why = f"citation count {winner.citation_count} over {runner.citation_count}"
    else:
        why = "lower cluster id (no other discriminator)"
    return winner, why


def year_evidence(keys: Iterable[str]) -> int | None:
    """The decision year the cluster's own Westlaw / Lexis keys carry, if they agree."""
    years = {int(m.group(1)) for k in keys if (m := _YEAR_KEY_RE.match(k))}
    return years.pop() if len(years) == 1 else None


@dataclass(slots=True)
class RebuildReport:
    claims_read: int = 0
    keys_claimed: int = 0
    clusters_claiming: int = 0
    same_page_pairs_before: int = 0
    refused: list[Refusal] = field(default_factory=list)
    refusal_reasons: Counter = field(default_factory=Counter)
    pairs_ambiguous: int = 0
    pairs_year_unusable: int = 0
    contested_keys: int = 0
    preference_reasons: Counter = field(default_factory=Counter)
    repointed: list[tuple[str, int, int, str]] = field(default_factory=list)
    unreachable: list[tuple[str, int]] = field(default_factory=list)
    keys_written: int = 0
    year_evidence_rows: int = 0
    controls: dict[str, object] = field(default_factory=dict)
    year_evidence: list[tuple[int, int]] = field(default_factory=list)
    all_claims: dict = field(default_factory=dict)
    """Every (key -> [cluster_id]) claim in the bulk file, not just the winner.
    The `citation_claims` table is built from this, so the two cannot drift."""

    def summary(self) -> dict[str, object]:
        return {
            "claims_read": self.claims_read,
            "keys_claimed": self.keys_claimed,
            "clusters_claiming": self.clusters_claiming,
            "same_page_pairs_before": self.same_page_pairs_before,
            "keys_refused": len(self.refused),
            "refusal_reasons": dict(self.refusal_reasons),
            "pairs_ambiguous_kept_both": self.pairs_ambiguous,
            "pairs_year_unusable_kept_both": self.pairs_year_unusable,
            "contested_keys": self.contested_keys,
            "preference_reasons": dict(self.preference_reasons),
            "keys_repointed": len(self.repointed),
            "keys_unreachable_after_refusal": len(self.unreachable),
            "keys_written": self.keys_written,
            "year_evidence_rows": self.year_evidence_rows,
            "controls": self.controls,
        }


def plan_citation_map(
    db,
    path,
    *,
    on_progress: Callable[[int], None] | None = None,
    control_clusters: tuple[int, ...] = (),
    preference: str = "none",
):
    """Compute the citation map the admission rules produce, WITHOUT writing.

    Reads the bulk file and the store's ``clusters`` / ``opinion_texts`` /
    ``citation_map`` tables through ``db`` — which may be a read-only
    connection, so a dry run against the live store is a read. Returns
    ``(final_map, report, keys_by_cluster)``.

    The whole claim set is held in memory (15 M claims, ~10 GB) so that both
    rules see ALL claims before any key is decided; a streaming upsert cannot
    adjudicate a pair whose halves arrive a million rows apart — that is how
    the population scan's windowed pass missed the known pair.

    ``control_clusters`` must show a same-page pair in the claims BEFORE the
    rules run, or this raises: a rebuild whose control does not fire would be
    reporting a clean result from an instrument never shown to work.

    ``preference`` decides a contested key (more than one live claimant):

    * ``"status"`` — **the rule the store is built under** (decided 2026-09-02,
      together with the refusal rule): precedential rank first; among the
      claimants equal at the top, the cluster the CURRENT map points at if it is
      one of them, otherwise the deterministic tiebreak. The store builder uses it.
    * ``"none"`` (the parameter default): the key keeps the cluster the CURRENT
      map points at if that is still a live claimant; otherwise it falls to the
      deterministic tiebreak and the report says so. On a store built under
      ``"status"`` it re-points nothing.

    ⚠️ Both keep-current rules need a current map. A store with an empty
    ``citation_map`` sends EVERY contested key to the tiebreak below, which is
    the full ``"rank"`` order. ``beacon.store_build`` therefore loads the
    measured store's contested-key assignments as the current map first.

    * ``"rank"``: the full tiebreak (status, text length, citation count, lower
      id). Measured and rejected: it re-points 741,669 keys, and in a 300-key
      sample 236 moved to a DIFFERENT case — pages carrying several short
      decisions, where one key belongs to several cases and no single winner
      is right. That is a claims table and caption disambiguation at resolve
      time, a design item for a later round, not a tiebreak.
    """
    from collections import defaultdict

    from beacon.groundtruth.local_store import _stream_csv

    report = RebuildReport()
    claims: dict[str, list[int]] = defaultdict(list)
    per_cluster: dict[int, list[str]] = defaultdict(list)
    for row in _stream_csv(path):
        volume, reporter, page = row.get("volume"), row.get("reporter"), row.get("page")
        cluster_id = row.get("cluster_id")
        if not (volume and reporter and page and cluster_id):
            continue
        try:
            cid = int(cluster_id)
        except ValueError:
            continue
        if cid <= 0:  # mis-parsed row; see the 2026-07-24 audit note in local_store
            continue
        key = normalise_key(f"{volume} {canonical_reporter(reporter)} {page}")
        report.claims_read += 1
        if cid not in claims[key]:
            claims[key].append(cid)
            per_cluster[cid].append(key)
        if on_progress and report.claims_read % 1_000_000 == 0:
            on_progress(report.claims_read)
    report.keys_claimed, report.clusters_claiming = len(claims), len(per_cluster)

    for cid in control_clusters:
        fired = bool(same_page_pairs(per_cluster.get(cid, [])))
        report.controls[f"before:{cid}:pair_detected"] = fired
        if not fired:
            raise RuntimeError(
                f"control cluster {cid} shows no same-page pair in the claims; the "
                "detector was not shown to work, so the rebuild will not report a "
                "result from it"
            )

    meta: dict[int, tuple[int | None, str | None, int | None]] = {
        cid: (year, prec, cc)
        for cid, year, prec, cc in db.execute(
            "SELECT cluster_id, year, precedential, citation_count FROM clusters"
        )
    }

    # rule 1: series compatibility inside a same-page pair
    refused: set[tuple[str, int]] = set()
    for cid, keys in per_cluster.items():
        pairs = same_page_pairs(keys)
        if not pairs:
            continue
        report.same_page_pairs_before += 1
        year = meta.get(cid, (None, None, None))[0]
        for older, newer in pairs:
            verdict = adjudicate_pair(older, newer, year)
            if verdict is None:
                if year is None:
                    report.pairs_year_unusable += 1
                else:
                    report.pairs_ambiguous += 1
                continue
            refused.add((verdict.key, cid))
            report.refused.append(Refusal(verdict.key, cid, verdict.reason, verdict.kept_key))
            report.refusal_reasons[_reason_class(verdict.reason)] += 1

    # rule 2: claimant preference on contested keys
    old = dict(db.execute("SELECT norm_cite, cluster_id FROM citation_map"))

    def text_length(cid: int) -> int:
        row = db.execute(
            "SELECT max(length(plain_text)) FROM opinion_texts WHERE cluster_id = ?", (cid,)
        ).fetchone()
        return row[0] or 0

    final: dict[str, int] = {}
    for key, cids in claims.items():
        live = [c for c in cids if (key, c) not in refused]
        if not live:
            report.unreachable.append((key, cids[0]))
            continue
        if len(live) == 1:
            winner = live[0]
        else:
            report.contested_keys += 1
            if preference == "none":
                top = list(live)
            else:
                ranks = {c: _PRECEDENTIAL_RANK.get(meta.get(c, (None, None, None))[1] or "", 2) for c in live}
                best = min(ranks.values())
                top = [c for c in live if ranks[c] == best]
            if len(top) == 1:
                winner = top[0]
                report.preference_reasons["precedential"] += 1
            elif preference != "rank" and key in old and old[key] in top:
                winner = old[key]
                report.preference_reasons["kept current"] += 1
            else:
                cands = [
                    Claimant(c, meta.get(c, (None, None, None))[1], meta.get(c, (None, None, None))[2], text_length(c))
                    for c in top
                ]
                chosen, why = prefer_claimant(cands) if len(cands) > 1 else (cands[0], "single")
                winner = chosen.cluster_id
                report.preference_reasons["tie fallback: " + why.split(" ")[0]] += 1
        final[key] = winner
        if key in old and old[key] != winner:
            report.repointed.append(
                (key, old[key], winner, "refused" if (key, old[key]) in refused else "preference")
            )

    report.all_claims = {key: list(cids) for key, cids in claims.items()}
    by_cluster_final: dict[int, list[str]] = defaultdict(list)
    for key, cid in final.items():
        by_cluster_final[cid].append(key)
    for cid, keys in by_cluster_final.items():
        y = year_evidence(keys)
        if y is not None:
            report.year_evidence.append((cid, y))
    report.keys_written = len(final)
    report.year_evidence_rows = len(report.year_evidence)
    return final, report, by_cluster_final


def _reason_class(reason: str) -> str:
    if reason.startswith("year "):
        return "year outside the series"
    if reason.startswith("volume "):
        return "volume beyond the older series' last"
    if reason.startswith("transition year"):
        return "transition year, volume names the newer key"
    return reason
