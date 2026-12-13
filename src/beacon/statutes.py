"""Federal statute and regulation EXISTENCE check (U.S.C. and C.F.R.), offline.

A section absent from every held release point is
FLAGGED at severity WARNING, never BLOCKING, and the wording names the range searched
and the three explanations it cannot tell apart.

It answers ONE question: is the cited section present in the official text at a named
release point? It says nothing about whether the section supports the brief.

The index is built from whole public-domain bulk downloads (uscode.house.gov release
points, the govinfo eCFR bulk XML and the ecfr.gov versioner history) by the build
scripts beside it in `beacon-data/statutes/`. 🔴 NOTHING HERE MAKES A NETWORK CALL: a
per-brief query would send that brief's citations to a third party.

Rows: present | removed | absent_everywhere | impossible_title | ambiguous |
series_or_truncated | unparseable.

Interpretation disclosed: a U.S.C. section
the current release point lists as repealed / omitted / transferred / reserved is NOT
"present"; it takes the removed row, with the status named.

This module is a port of a standalone `statute_check.py`, and a test holds it
to that file's output on the E2 samples.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DIR_ENV = "BEACON_STATUTE_DIR"
FILES = ("usc_index.json", "ecfr_index.json", "ecfr_history.json")

DASHES = str.maketrans({"‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "−": "-"})
USC_RE = re.compile(
    r"^(?P<title>\d{1,2})\s+U\.?\s?S\.?\s?C\.?\s*(?P<sym>§+|Sec(?:tion)?\.?)?\s*(?P<rest>\d[\w()\-.]*)$"
)
CFR_RE = re.compile(
    r"^(?P<title>\d{1,2})\s+C\.?\s?F\.?\s?R\.?\s*(?P<sym>§+|Sec(?:tion)?\.?)?\s*(?P<rest>\d[\w()\-.]*)$"
)
#: a U.S.C. section id: 1983, 2000e, 1681a, 2000e-2, 300gg-11, 78j-1, 5000D
USC_SEC = re.compile(r"^(\d+[A-Za-z]*(?:-\d+[A-Za-z]*)?)")
USC_TITLES = {str(t) for t in range(1, 55)} - {"53"}


@dataclass(frozen=True)
class StatuteResult:
    determination: str  # "VERIFIED" | "FLAGGED" | "UNVERIFIED"
    row: str
    key: str | None
    wording: str
    reason: str | None = None
    source: str | None = None
    """What a VERIFIED result was read from, e.g. `uscode.house.gov PL 119-111`.
    Set only on VERIFIED: the gate grounds the finding on it, and the schema
    refuses a VERIFIED with no grounded authority."""

    @property
    def severity(self) -> str | None:
        """WARNING for every FLAGGED; never BLOCKING."""
        return "WARNING" if self.determination == "FLAGGED" else None


class IndexUnavailable(Exception):
    """The index is missing or does not match its recorded SHA-256.

    `kind` is `"absent"`, `"hash_mismatch"` (including an empty or malformed
    sidecar) or `"unreadable"` (an OS error reading either file). The two must not read alike: an
    index that fails its hash is a control that did not run, not a machine that
    never had one, and the verdict records which.
    """

    def __init__(self, reason: str, kind: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.kind = kind


#: `parse`'s reason for a citation that is not U.S.C. or C.F.R. (Fed. R., Stat.).
NOT_READ = "not a U.S.C. or C.F.R. citation this check reads"


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _seckey(s: str) -> list:
    """Ordering key for a section id within one title, for range membership."""
    out: list = []
    for n, a in re.findall(r"(\d+)([A-Za-z]*)", s):
        out += [int(n), a.lower()]
    return out


class StatuteIndex:
    """The three index files, verified against their `<name>.SHA256` sidecars on load.

    A file that is missing or whose hash does not match raises `IndexUnavailable`:
    the caller then reports statutory authority as NOT CHECKED, exactly as before
    this check existed, rather than checking against an index nobody can vouch for.
    """

    def __init__(self, directory: str | os.PathLike) -> None:
        d = Path(directory)
        data = {}
        self.hashes: dict[str, str] = {}
        for name in FILES:
            p = d / name
            side = d / (name.rsplit(".", 1)[0] + ".SHA256")
            if not p.exists() or not side.exists():
                raise IndexUnavailable(f"{p} or its .SHA256 is missing", "absent")
            try:
                fields = side.read_text(encoding="utf-8", errors="replace").split()
                got = _sha256(p)
                raw = p.read_text(encoding="utf-8")
            except OSError as e:
                raise IndexUnavailable(f"{p} or its .SHA256 cannot be read: {e}", "unreadable") from e
            # An empty or malformed sidecar vouches for nothing: it is a failed
            # check, not a missing index, and must not escape as an IndexError
            # that takes case-law checking down with it.
            want = fields[0].lower() if fields else ""
            if not re.fullmatch(r"[0-9a-f]{64}", want):
                raise IndexUnavailable(f"{side} holds no SHA-256", "hash_mismatch")
            if got != want:
                raise IndexUnavailable(f"{p} does not match {side.name}", "hash_mismatch")
            self.hashes[name] = got
            data[name] = json.loads(raw)
        self.usc = data["usc_index.json"]
        self.ecfr = data["ecfr_index.json"]
        self.hist = data["ecfr_history.json"]
        self._usc_ranges_t: dict[str, list] = {}
        for r in self.usc["ranges"]:
            self._usc_ranges_t.setdefault(r["title"], []).append(r)
        self._cfr_ranges_t: dict[str, list] = {}
        for r in self.ecfr["ranges"]:
            self._cfr_ranges_t.setdefault(r["title"], []).append(r)
        self._sorted = {
            "usc": sorted(self.usc["sections"]),
            "cfr": sorted(self.ecfr["sections"]),
        }

    # ---- U.S.C.

    def _usc_ranges(self, title: str, sec: str, point: int):
        k = _seckey(sec)
        for r in self._usc_ranges_t.get(title, ()):
            if r["point"] == point and _seckey(r["lo"]) <= k <= _seckey(r["hi"]):
                return r["status"]
        return None

    def usc_status(self, title: str, sec: str) -> dict[int, str]:
        """{point_index: status} for every held point that lists title/sec, directly or in a range."""
        st = dict((int(i), s) for i, s in self.usc["sections"].get(f"{title}/{sec}", {}).items())
        for i in range(len(self.usc["points"])):
            if i not in st:
                rs = self._usc_ranges(title, sec, i)
                if rs:
                    st[i] = rs
        return st

    def _usc_exists_any(self, title: str, sec: str) -> bool:
        return bool(self.usc_status(title, sec))

    # ---- C.F.R.

    def _cfr_current(self, title: str, sec: str):
        st = self.ecfr["sections"].get(f"{title}/{sec}")
        if st:
            return st
        k = _seckey(sec)
        part = sec.split(".")[0]
        for r in self._cfr_ranges_t.get(title, ()):
            if r["lo"].split(".")[0] == part and _seckey(r["lo"]) <= k <= _seckey(r["hi"]):
                return r["status"]
        return None

    def _extended(self, which: str, key: str, seps) -> str | None:
        """Held keys that extend `key` by one of `seps` (a series, or a truncated form)."""
        ks = self._sorted[which]
        for sep in seps:
            i = bisect.bisect_left(ks, key + sep)
            if i < len(ks) and ks[i].startswith(key + sep):
                return ks[i]
        return None

    # ---- the check

    def check(self, citation: str) -> StatuteResult:
        p = parse(citation)
        if not p.get("kind"):
            return StatuteResult("UNVERIFIED", "unparseable", None,
                                 f'{citation} was NOT CHECKED: {p["reason"]}.', p["reason"])
        if p["kind"] == "usc":
            return self._check_usc(citation, p)
        return self._check_cfr(citation, p)

    def _check_usc(self, citation: str, p: dict) -> StatuteResult:
        pts = self.usc["points"]
        cur = len(pts) - 1
        first, last = pts[0], pts[-1]
        held = f'{first["date"][:4]} (PL {first["rp"]}) to PL {last["rp"]}'
        t = p["title"]
        if "section" not in p:
            return StatuteResult("UNVERIFIED", "unparseable", None,
                                 f'{citation} was NOT CHECKED: {p["reason"]}.', p["reason"])
        sec = p["section"]
        key = f"{t} U.S.C. § {sec}"
        if t not in USC_TITLES:
            why = "Title 53 is reserved" if t == "53" else f"the U.S. Code has no Title {t}"
            return StatuteResult("FLAGGED", "impossible_title", key,
                                 f"{key} cannot exist: {why}. It may be a typographical error for another title.", why)
        st = self.usc_status(t, sec)
        if st.get(cur) == "current":
            return StatuteResult("VERIFIED", "present", key,
                                 f'{key} exists in the U.S. Code at PL {last["rp"]}. Its text was not compared with the brief.',
                                 source=f'uscode.house.gov PL {last["rp"]}')
        live = [i for i, s in st.items() if s == "current"]
        if not p.get("multi") and "-" in sec:
            a, b = sec.split("-", 1)
            if self._usc_exists_any(t, a) and self._usc_exists_any(t, b) and not live:
                return StatuteResult("UNVERIFIED", "ambiguous", key,
                                     f'{citation} was NOT CHECKED: "{sec}" reads either as one hyphenated section or as the '
                                     f'range §§ {a}-{b}; §§ {a} and {b} both exist and "{sec}" does not.', "ambiguous form")
        now = st.get(cur)
        if live or now:
            if live:
                lp = pts[max(live)]
                through = f'It was present through {lp["year"]} (PL {lp["rp"]}), so it was removed or transferred after that.'
            else:
                through = f"No held release point ({held}) lists it as in force."
            status = f" The current Code lists it as {now}." if now else ""
            return StatuteResult("FLAGGED", "removed", key,
                                 f'{key} is not in force in the current Code (PL {last["rp"]}).{status} {through} '
                                 f"The citation may have been valid when written.")
        ext = self._extended("usc", f"{t}/{sec}", [f"-{d}" for d in "0123456789"])
        if ext:
            return StatuteResult("UNVERIFIED", "series_or_truncated", key,
                                 f"{citation} was NOT CHECKED: § {sec} is not itself a section; held sections extend it "
                                 f'(e.g. § {ext.split("/", 1)[1]}), so it names a series or is cut short.',
                                 "series or truncated form")
        return StatuteResult("FLAGGED", "absent_everywhere", key,
                             f"{key} is not in any U.S. Code release point held ({held}). It may have been removed "
                             f'before {first["date"][:4]}, may never have existed, or may be a form this check does not read.')

    def _check_cfr(self, citation: str, p: dict) -> StatuteResult:
        t = p["title"]
        ix, h = self.ecfr, self.hist
        asof = max(f["up_to_date_as_of"] for f in ix["files"] if f.get("up_to_date_as_of"))
        since = h["coverage_from"] if h else None
        titles = {f["title"] for f in ix["files"]}
        if p.get("section") is None:
            key = f'{t} C.F.R. Part {p["part"]}'
            if t not in titles:
                why = f"the C.F.R. has no Title {t}" if not (1 <= int(t) <= 50) else f"Title {t} of the C.F.R. is reserved"
                return StatuteResult("FLAGGED", "impossible_title", key, f"{key} cannot exist: {why}.", why)
            st = ix["parts"].get(f'{t}/{p["part"]}')
            if st == "current":
                return StatuteResult("VERIFIED", "present", key,
                                     f"{key} exists in the eCFR as of {asof}. Its text was not compared with the brief.",
                                     source=f"ecfr.gov as of {asof}")
            hp = h and h["parts"].get(f'{t}/{p["part"]}')
            if hp:
                return StatuteResult("FLAGGED", "removed", key,
                                     f"{key} is not in the current eCFR ({asof}). The last change the eCFR records in it is dated {hp}; it was removed on or after that date. "
                                     f"The citation may have been valid when written.")
            return StatuteResult("FLAGGED", "absent_everywhere", key, _cfr_absent(key, asof, since))
        cands = _cfr_candidates(p["section"])
        key = f"{t} C.F.R. § {cands[-1] if len(cands) > 1 else cands[0]}"
        if t not in titles:
            why = f"the C.F.R. has no Title {t}" if not (1 <= int(t) <= 50) else f"Title {t} of the C.F.R. is reserved"
            return StatuteResult("FLAGGED", "impossible_title", key, f"{key} cannot exist: {why}.", why)
        for c in cands:
            if self._cfr_current(t, c) == "current":
                k = f"{t} C.F.R. § {c}"
                return StatuteResult("VERIFIED", "present", k,
                                     f"{k} exists in the eCFR as of {asof}. Its text was not compared with the brief.",
                                     source=f"ecfr.gov as of {asof}")
        sec = cands[-1]
        if not p.get("multi") and not p.get("range") and "-" in sec:
            a, b = sec.rsplit("-", 1)
            b2 = a.split(".")[0] + "." + b if "." not in b else b

            def seen(s):
                return self._cfr_current(t, s) or (h and f"{t}/{s}" in h["sections"])

            if re.fullmatch(r"\d+[A-Za-z]*", b) and seen(a) and seen(b2):
                return StatuteResult("UNVERIFIED", "ambiguous", key,
                                     f'{citation} was NOT CHECKED: "{sec}" reads either as one hyphenated section or as the '
                                     f'range §§ {a}-{b2}; both exist and "{sec}" does not.', "ambiguous form")
        for c in cands:
            now = self._cfr_current(t, c)
            hs = h and h["sections"].get(f"{t}/{c}")
            if now or hs:
                k = f"{t} C.F.R. § {c}"
                st = f" The current eCFR lists it as {now}." if now else ""
                until = (f" The last change the eCFR records for it is dated {hs}; it was removed or reserved on or after that date."
                         if hs else "")
                return StatuteResult("FLAGGED", "removed", k,
                                     f"{k} is not in force in the current eCFR ({asof}).{st}{until} The citation may have been valid when written.")
        ext = self._extended("cfr", f"{t}/{sec}", ["("])
        if ext:
            return StatuteResult("UNVERIFIED", "series_or_truncated", key,
                                 f"{citation} was NOT CHECKED: § {sec} is not itself a section; held sections extend it "
                                 f'(e.g. § {ext.split("/", 1)[1]}), so it is cut short or names a series.',
                                 "series or truncated form")
        return StatuteResult("FLAGGED", "absent_everywhere", key, _cfr_absent(key, asof, since))


def parse(citation: str) -> dict:
    c = " ".join(citation.translate(DASHES).split()).rstrip(".")
    m = USC_RE.match(c)
    kind = "usc" if m else None
    if not m:
        m = CFR_RE.match(c)
        kind = "cfr" if m else None
    if not m:
        return {"kind": None, "reason": NOT_READ}
    title, sym, rest = m["title"].lstrip("0") or "0", m["sym"] or "", m["rest"].rstrip(".")
    # an unbalanced trailing ")" is the surrounding sentence's, not the section's
    while rest.endswith(")") and rest.count(")") > rest.count("("):
        rest = rest[:-1].rstrip(".")
    multi = sym.startswith("§§")
    if kind == "usc":
        sm = USC_SEC.match(rest)
        if not sm:
            return {"kind": kind, "title": title, "reason": f'section "{rest}" not readable'}
        sec, tail = sm.group(1), rest[sm.end():]
        rng = None
        if multi and "-" in sec:  # §§ 1981-1983: test the first only
            lo, hi = sec.split("-", 1)
            sec, rng = lo, (lo, hi)
        elif multi and tail.startswith("-"):
            rng = (sec, tail[1:])
        return {"kind": kind, "title": title, "section": sec, "sub": tail, "range": rng, "multi": multi}
    # C.F.R.: part-level ("1910") or part.section ("1910.1200", "240.10b-5", "1.501(c)(3)-1")
    if "." not in rest.split("(")[0]:
        pm = re.match(r"^(\d+[A-Za-z]*)", rest)
        return {"kind": kind, "title": title, "part": pm.group(1), "section": None,
                "sub": rest[pm.end():], "multi": multi}
    rm = re.match(r"^(?P<lo>\d+[A-Za-z]*\.[0-9A-Za-z().-]+?)-(?P<hi>\d+[A-Za-z]*\.[0-9A-Za-z().-]+)$", rest)
    if rm and rm["lo"].split(".")[0] == rm["hi"].split(".")[0]:
        return {"kind": kind, "title": title, "section": rm["lo"], "range": (rm["lo"], rm["hi"]),
                "sub": "", "multi": multi, "part": rm["lo"].split(".")[0]}
    rng = None
    if multi and "-" in rest:
        lo, hi = rest.split("-", 1)
        # "§§ 1.1-1.5" handled above; "§§ 13.83-87" is lo plus a bare number
        if re.fullmatch(r"\d+[A-Za-z]*", hi):
            rest, rng = lo, (lo, lo.split(".")[0] + "." + hi)
    return {"kind": kind, "title": title, "section": rest, "range": rng, "sub": "", "multi": multi,
            "part": rest.split(".")[0]}


def _cfr_candidates(sec: str) -> list[str]:
    """Longest first: 1.501(c)(3)-1, then strip trailing (...) groups: 1910.1200(b)(1) -> 1910.1200."""
    out, s = [sec], sec
    while True:
        s2 = re.sub(r"\([^()]*\)$", "", s)
        if s2 == s:
            break
        s = s2
        out.append(s)
    base = re.sub(r"\(.*$", "", sec)
    if base not in out:
        out.append(base)
    return [x.rstrip(".") for x in out if x]


def _cfr_absent(key: str, asof: str, since: str | None) -> str:
    span = (f"the eCFR ({asof}) or its change history since {since}" if since
            else f"the current eCFR ({asof}); change history not loaded")
    return (f"{key} is not in {span}. It may have been removed before {since[:4] if since else 'then'}, "
            f"may never have existed, or may be a form this check does not read.")


@lru_cache(maxsize=1)
def load_default() -> StatuteIndex | IndexUnavailable:
    """The index at $BEACON_STATUTE_DIR (or the first of `default_dirs()` that
    holds one), or the reason it could not be loaded. Pass either to
    `SubmissionGate(statutes=...)`: the gate checks against an index and records
    why it had none.

    A set $BEACON_STATUTE_DIR is used as given and never falls through to the
    defaults: a configured path that is wrong must say so, not be replaced by
    an index the caller did not name."""
    configured = os.environ.get(DIR_ENV)
    held = [d for d in default_dirs() if (d / FILES[0]).exists()]
    if not configured and not held:
        looked = ", ".join(str(d) for d in default_dirs())
        return IndexUnavailable(f"no statute index at {looked}; set {DIR_ENV} to its directory", "absent")
    try:
        return StatuteIndex(configured or held[0])
    except IndexUnavailable as e:
        return e


def default_dirs() -> list[Path]:
    """Where the index is looked for when $BEACON_STATUTE_DIR is unset: the per-user
    data directory. No machine-specific path is built in; an index anywhere else is
    named with $BEACON_STATUTE_DIR. The veriph-ai folder comes first, then, through 1.2,
    the old beacon one (`legacy_names`)."""
    from beacon import legacy_names

    return legacy_names.statute_dirs()


def default_index() -> StatuteIndex | None:
    """`load_default()`, with the reason dropped. None means statutory authority
    stays NOT CHECKED. Prefer `load_default()` where the reason can be recorded."""
    r = load_default()
    return r if isinstance(r, StatuteIndex) else None


def provenance(statutes: StatuteIndex | IndexUnavailable | None) -> dict:
    """What the verdict payload records about the statute index."""
    if isinstance(statutes, StatuteIndex):
        return {"loaded": True, "hashes": dict(statutes.hashes)}
    if isinstance(statutes, IndexUnavailable):
        return {"loaded": False, "kind": statutes.kind, "reason": statutes.reason}
    return {"loaded": False, "kind": "not_configured",
            "reason": "no statute index was passed to the gate"}
