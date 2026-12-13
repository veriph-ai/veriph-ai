"""Is this reporter series one that EXISTS, or one that cannot?

A fabricated citation in LePhantomCite looks like `982 N.E.4th 701` or `475 F.6th
972` — an ordinal extension past a series that ended. `N.E.` has three series and
there is no fourth; `F.` has four and there is no fifth. Measured 2026-08-28:
21 of 31 fabricated citations in the eval split use a series that does not exist,
with zero false hits on 196 other full-form citations.

WHY THIS IS DIFFERENT FROM "WE COULD NOT FIND IT". Beacon's standing rule is that
absence of a match is a property of our INDEX, not of the world — a corpus miss
can never support an accusation. That rule is why every other absence here
abstains.

    🔑 This one is different, and only because the universe is ENUMERATED.
    `reporters_db` (Free Law Project, the same organization as CourtListener) is a
    curated list of every American reporter series. "F.6th is not in it" is a fact
    about the world, not about our retrieval.

⚠️ AND THE UNIVERSE IS APPEND-ONLY, WHICH IS THE WHOLE DIFFICULTY. It is closed at
a point in time and open going forward. `F.3d` began in 1993; `F.4th` in 2021;
`F.5th` WILL exist. A check asserting it cannot will false-accuse on the day that
series launches, against real authority — the direction this codebase's
normalization defects already run four times.

    So the assertion this module makes is never "does not exist". It is
    "not in the enumeration as of PINNED_AT", and it REFUSES TO ASSERT ANYTHING
    once that date is stale.

## The two-tier monitor

    tier 1, precise    `tests/test_reporter_universe.py` asserts every series in
                       ASSERTED_IMPOSSIBLE is still absent from the installed
                       `reporters_db`. Upgrade the library, a new series appears,
                       the test fails. That tests the failure condition directly.

    tier 2, backstop   `PINNED_AT` + `MAX_PIN_AGE`. The diff monitor can fail
                       silently — nobody runs it, CI drops it, the release feed
                       changes — so if nobody has re-pinned within twelve months
                       this module stops answering at all.

⭐ A control that degrades toward SILENCE when its own monitor dies, rather than
toward confidence. The ordinary failure is the opposite: a stale control keeps
asserting at full strength, which is how a premise expires while the reasoning
still looks sound.

## ⚠️ DO NOT GENERALIZE THIS FRESHNESS POLICY TO OTHER LISTS

This module's staleness discipline is correct HERE and destructive elsewhere, and
the difference is not a matter of degree:

    reporter series   staleness is DANGEROUS, pruning is fine — a new series
                      appearing invalidates an "impossible" claim
    entity list       staleness is HARMLESS, PRUNING is the danger — a defunct
                      entity is still the right answer for a 1987 citation

🔑 Freshness discipline derives from what a list ASSERTS, not from its age. This
list asserts a NEGATIVE about the world, and negatives expire. An entity list
asserts a name EXISTED, and that never stops being true.

A single "keep the lists fresh" policy would be right for this module and would
delete exactly the historical entities a case-law corpus needs. See
`tests/test_entity_matching_spec.py::TestFreshnessSemanticsAreOPPOSITE`.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, timedelta
from enum import StrEnum
from functools import lru_cache

#: The `reporters_db` release this module's claims were verified against, and the
#: date a human confirmed them. ⚠️ It is a record of that verification, NOT the list a
#: run reads: `_enumeration` reads the `reporters_db` installed at run time, whatever
#: the install resolved (3.2.69 with constraints.txt). `installed_version` names that
#: one in every message. ⚠️ BOTH must be updated together, and updating the
#: date without re-running `tests/test_reporter_universe.py` defeats tier 1.
PINNED_VERSION = "3.2.66"
PINNED_AT = date(2026, 8, 31)

#: After this, the module refuses rather than answers. Twelve months is
#: conservative against a low-frequency event — reporter series launch rarely
#: (F.3d 1993, F.4th 2021) — and it costs almost nothing. Pre-registered before
#: any score existed; recorded because a threshold set after seeing a result is
#: not a threshold.
MAX_PIN_AGE = timedelta(days=365)

#: Series this module asserts do not exist, as of PINNED_AT. Tier 1 of the monitor
#: watches exactly this set: if any becomes real, the test fails loudly.
ASSERTED_IMPOSSIBLE: frozenset[str] = frozenset(
    {"F.5th", "F.6th", "N.E.4th", "N.W.4th", "N.Y.S.4th", "P.4th", "S.E.4th", "S.W.4th"}
)


class SeriesVerdict(StrEnum):
    """Three outcomes, because a bool cannot carry "I decline to say"."""

    KNOWN = "known"
    """The series is in the enumeration. Says nothing about this volume or page."""

    NOT_IN_ENUMERATION = "not_in_enumeration"
    """Absent from a curated, closed-at-a-date list of American reporters."""

    UNDETERMINED = "undetermined"
    """No claim. The pin is stale, or the library is unavailable, or the citation
    does not yield a reporter to test. Never an accusation."""


def _norm(reporter: str) -> str:
    return re.sub(r"[^a-z0-9]", "", reporter.lower())


@lru_cache(maxsize=1)
def _enumeration() -> frozenset[str] | None:
    """Every reporter edition and variation, normalized. None if unavailable.

    ⚠️ Series live under `editions` and `variations`, NOT as top-level keys. The
    first version of this lookup used top-level keys and reported that `N.E.2d`
    does not exist — a reporter list that denies N.E.2d is a broken instrument,
    not a discovery, and only a positive control caught it.
    """
    try:
        from reporters_db import REPORTERS
    except ImportError:
        return None
    out: set[str] = set()
    for entries in REPORTERS.values():
        for entry in entries:
            out.update(_norm(e) for e in entry.get("editions", {}))
            out.update(_norm(v) for v in entry.get("variations", {}))
    return frozenset(out) or None


def installed_version() -> str:
    """The installed `reporters_db` version as a phrase, never a blank or a guess."""
    try:
        from importlib.metadata import version

        found = (version("reporters-db") or "").strip()
    except Exception:
        found = None
    return f"reporters_db {found}" if found else "reporters_db (its installed version could not be read)"


#: The date one verification run started with, set by `one_run_date` for the run.
_RUN_DATE: ContextVar[date | None] = ContextVar("reporter_run_date", default=None)


def run_date() -> date:
    """The date of the current run, or today's date outside a run.

    Every reader in one run gets the same date, so a run that crosses midnight on the
    list's last day gives one answer: the gate's lane, a citation source's `_precheck`
    and the ordinal check alike."""
    started = _RUN_DATE.get()
    return started if started is not None else date.today()


@contextmanager
def one_run_date() -> Iterator[date]:
    """Read the date once for the run inside; a nested run keeps the outer date."""
    if _RUN_DATE.get() is not None:
        yield _RUN_DATE.get()
        return
    token = _RUN_DATE.set(date.today())
    try:
        yield _RUN_DATE.get()
    finally:
        _RUN_DATE.reset(token)


def list_available() -> bool:
    """Could the reporter list be loaded on this machine?"""
    return _enumeration() is not None


def pin_is_stale(today: date | None = None) -> bool:
    """Has nobody re-verified the enumeration within MAX_PIN_AGE?"""
    return ((today or run_date()) - PINNED_AT) > MAX_PIN_AGE


def classify_series(reporter: str | None, *, today: date | None = None) -> SeriesVerdict:
    """Classify a reporter series against the enumeration.

    Returns UNDETERMINED — never NOT_IN_ENUMERATION — when the pin is stale or the
    library is missing. A stale control must lose its power to accuse, not keep it.
    """
    if not reporter or not reporter.strip():
        return SeriesVerdict.UNDETERMINED
    if pin_is_stale(today):
        return SeriesVerdict.UNDETERMINED
    known = _enumeration()
    if known is None:
        return SeriesVerdict.UNDETERMINED
    return (
        SeriesVerdict.KNOWN
        if _norm(reporter) in known
        else SeriesVerdict.NOT_IN_ENUMERATION
    )


def coverage_note(*, today: date | None = None) -> str:
    """What a reader must be told about this check, including when it is inert.

    🔑 The dependency is disclosed because a filer relying on this is relying on
    Free Law Project's maintenance, and should be told so rather than discover it.
    """
    if pin_is_stale(today):
        return (
            "REPORTER-SERIES CHECK INACTIVE. veriph.ai's reporter enumeration was "
            f"last verified against reporters_db {PINNED_VERSION} on "
            f"{PINNED_AT.isoformat()}, more than {MAX_PIN_AGE.days} days ago. "
            "No citation was assessed for an impossible reporter series, and no "
            "absence below is evidence about any citation."
        )
    if not list_available():
        return (
            "REPORTER-SERIES CHECK NOT RUN. The reporter list (reporters_db) could "
            "not be loaded on this machine, so no citation was assessed for an "
            "impossible reporter series, and no absence below is evidence about any "
            "citation."
        )
    return (
        f"Reporter series were checked against the installed {installed_version()}, "
        "a curated enumeration of American reporters maintained by Free Law "
        "Project. The series this check treats as impossible were last verified "
        f"on {PINNED_AT.isoformat()} against reporters_db {PINNED_VERSION}. A "
        "series absent from that enumeration is reported as not in it as of "
        "that date. New reporter series are created from time to time; a "
        "citation to a series published after that date would be reported "
        "incorrectly, which is why the check disables itself when the "
        "enumeration is not re-verified."
    )


# ═══════════════════════════════════════════════════════════════════════════
# 🔴🔴 REACHABILITY: THIS CHECK IS CORRECT AND PRODUCTION CANNOT REACH IT
# ═══════════════════════════════════════════════════════════════════════════
#
# Measured 2026-08-31, immediately after wiring the check in. On the benchmark
# `non_existent_citation` recall stayed at 0.0% — unchanged — while 44 unit tests
# passed and `classify_series` returned NOT_IN_ENUMERATION for every fabricated
# series when handed one directly.
#
#     extract_citations("... 982 N.E.4th 701 ... 475 F.6th 972 ...")  ->  []
#
# BOTH extractors recognize only reporters that EXIST:
#
#     CITATION_RE   built from extract.REPORTERS, 125 curated entries
#     eyecite       built on reporters_db, the same enumeration this module uses
#
# 🔑 So a fabricated reporter series is invisible to extraction BY CONSTRUCTION.
# You cannot detect an impossible series with an extractor that only extracts
# possible ones. The check is sound, its tests are sound, and nothing in
# production can hand it the input it was built for.
#
# ⚠️ This is the shape this codebase exists to catch, in a feature built to catch
# it: a control that reports success while doing nothing. The 44 passing tests are
# not wrong — they exercise the classifier, which works. They say nothing about
# reachability, because a unit test supplies the input that production cannot.
#
# WHAT WOULD CLOSE IT: extraction needs a citation-SHAPED pattern that does not
# depend on a reporter whitelist — volume, an unrecognised token, page — so
# impossible series are extracted and then classified here. That carries a real
# precision cost (a bare `\d+ \w+ \d+` matches ordinary prose) and is a change to
# extraction, not to this module. NOT attempted here: it is the third time today a
# permissive matcher has been proposed, and the previous two were withdrawn after
# measurement.
