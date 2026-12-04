"""Entity identity, derived from the corpus. NOT case identity.

## The distinction that governs this module

    is this the same ENTITY   ← what this module answers
    is this the same CASE     ← `beacon.names`, which this NEVER replaces

They are not the same question and can have opposite answers on one input.
`Kathleen Sebelius` and `Michael Leavitt` are the SAME CASE under Fed. R. Civ. P.
25(d) — a successor is substituted automatically — and TWO DIFFERENT PEOPLE. An
entity layer that matched them would license substituting any official for any
successor.

    🔑 This is an INPUT to case comparison and never a substitute for it.
    Truncation and abbreviation are entity questions. Substitution and alternate
    captions are case questions. They share a string and nothing else.

`tests/test_entity_matching_spec.py` asserts this module exports nothing named to
suggest otherwise.

## Why the corpus first, and not a registry

Built corpus-first, on the worst-input principle applied to source ordering. A
registry supplies CANONICAL names; the corpus
supplies THE FORMS THOSE NAMES TAKE in captions, which is the harder half to
obtain and the form the truncation problem actually presents. A registry-only
matcher looks good on GLEIF's clean legal names and fails on
`"Cent. Hudson Gas & Elec. Corp."` — and fails AFTER being built, which is the
position three changes reached this week.

⭐ It also needs no license resolution, no access negotiation and no User-Agent.
10,071,539 captions, on disk, ours.

## What the corpus can and cannot decide

    ⚠️ IS THIS A REAL PARTY NAME    PARTLY. Frequency separates SOME fragments —
                                    `"Pty. Ltd."` and `"Envtl"` appear zero times.
                                    It does NOT separate others: `"Corp."` appears
                                    37 times, `"Inc."` 24, `"Ltd."` 15, because THE
                                    CORPUS CARRIES TRUNCATED CAPTIONS OF ITS OWN —
                                    `"Corp. v. Metro Gov't of Nashville"` is a real
                                    row. The index inherits the defect it was meant
                                    to detect.

                                    🔴 I claimed "`Corp.` never appears as a
                                    complete party" and reported it. It was drawn
                                    from a 4% sample where it read zero — the same
                                    sample that read zero for two REAL entities,
                                    which I correctly discounted as a sampling
                                    artifact while treating the fragment zeros as
                                    signal. Same evidence, opposite readings,
                                    chosen to fit.

    🔴 ARE THESE TWO NAMES ONE      NOT from the corpus alone. `IBM` and
       ENTITY                       `International Business Machines` are two real
                                    forms and nothing here links them. That needs a
                                    registry — Wikidata and GLEIF are verified CC0
                                    and come next; EDGAR's CIK list is historically
                                    cumulative and comes last, when a User-Agent
                                    exists.

⚠️ So this first stage is expected to satisfy the MUST_NOT_MATCH cases and
FAIL the MUST_MATCH cases. That is the design, not a shortfall: the case that
decides is built and measured before the case that flatters.

## Coverage is not identity

An entity absent from the corpus ABSTAINS. It never resolves to "not the same
entity" — asserting a difference from an incomplete index turns a coverage gap
into an accusation, which is the failure this codebase's whole discipline is
aimed at.

⚠️ FRESHNESS: staleness here is HARMLESS and PRUNING is the danger. A defunct
entity is still the correct party for a 1987 opinion. This is the OPPOSITE of
`reporter_universe`, which asserts a negative about the world and must expire.
Do not apply that module's policy here — see
`tests/test_entity_matching_spec.py::TestFreshnessSemanticsAreOPPOSITE`.
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from enum import StrEnum
from functools import lru_cache

#: Party strings must appear at least this often as a COMPLETE party to count as a
#: known entity form. 2 rather than 1 because a single occurrence is as likely to
#: be a caption typo or a parse artifact as an entity.
MIN_OCCURRENCES = 2

_V_RE = re.compile(r"\s+v\.?s?\.?\s+", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")


class EntityVerdict(StrEnum):
    """Three outcomes. There is deliberately no two-state form."""

    SAME = "same"
    """Both names are known party forms and denote one entity."""

    DISTINCT = "distinct"
    """Both are known party forms and denote different entities."""

    ABSTAIN = "abstain"
    """No claim. One or both names are not known party forms — which is a fact
    about the corpus, not about the world. Never an assertion of difference."""


def _norm(name: str) -> str:
    return _WS_RE.sub(" ", (name or "").strip().strip(",.").lower())


def _corpus_path() -> str | None:
    """The store the shipped path uses (`local_store.resolve_store_path`), or None.

    One resolver for the whole product (2026-10-02): this used to keep
    its own list, with the author's own path hardcoded and a set-but-missing
    $BEACON_LOCAL_STORE falling through silently. A bad store now raises StoreInvalid
    here too, rather than reading a corpus the caller did not name."""
    from beacon.groundtruth.local_store import resolve_store_path

    path = resolve_store_path()
    return str(path) if path is not None else None


@lru_cache(maxsize=1)
def _party_forms() -> Counter[str]:
    """Every string the corpus uses as a COMPLETE party, with its frequency.

    ⚠️ Built from the WHOLE corpus, not a sample. A 400,000-cluster sample (4%)
    reported ZERO occurrences for `Central Hudson Gas & Electric Corp.` and
    `Housing Authority of the City of Los Angeles` — both real, both present in
    the full 10,071,539. A frequency of zero from a sample is a property of the
    sample.
    """
    path = _corpus_path()
    counts: Counter[str] = Counter()
    if not path:
        return counts
    from beacon.groundtruth.local_store import read_only_uri

    # Read-only and creating nothing: a plain `mode=ro` open of a
    # WAL-mode store creates -wal and -shm beside it.
    con = sqlite3.connect(read_only_uri(path), uri=True)
    try:
        for (case_name,) in con.execute("select case_name from clusters"):
            if not case_name:
                continue
            for side in _V_RE.split(case_name, maxsplit=1):
                form = _norm(side)
                if form:
                    counts[form] += 1
    finally:
        con.close()
    return counts


def is_known_party_form(name: str) -> bool:
    """Does the corpus use this string as a complete party?

    ⚠️ A PARTIAL FRAGMENT TEST, and the bound is measured. It rejects `"Pty. Ltd."`
    and `"Envtl"` (0 occurrences) and ACCEPTS `"Corp."` (37), `"Inc."` (24),
    `"Ltd."` (15) and `"Hous."` (4) — because the corpus carries truncated captions
    of its own, e.g. `"Corp. v. Metro Gov't of Nashville"`.

    🔴 So the index inherits the defect it was built to detect, and a bare
    frequency threshold cannot separate them: `"Corp."` at 37 sits above real
    entities like `"Housing Authority of the City of Los Angeles"` at 13.
    Raising the threshold would exclude real entities before it excluded
    fragments.

    This is reported as a bound rather than fixed. A shape test would catch these
    and was withdrawn at 5 of 10; combining shape with frequency is a candidate
    and is NOT attempted here, because a partial suppressor is the shape that has
    failed three times this week.
    """
    return _party_forms().get(_norm(name), 0) >= MIN_OCCURRENCES


def entity_verdict(first: str, second: str) -> EntityVerdict:
    """Are these two strings the same entity?

    ABSTAIN whenever the corpus does not carry one of them as a party form. That
    is the coverage-is-not-identity rule: an entity we have never seen is not
    thereby a different entity.
    """
    a, b = _norm(first), _norm(second)
    if not a or not b:
        return EntityVerdict.ABSTAIN
    if not (is_known_party_form(a) and is_known_party_form(b)):
        return EntityVerdict.ABSTAIN
    if a == b:
        return EntityVerdict.SAME
    # ── the alias link the corpus cannot supply ──
    #
    # 🔑 Only a POSITIVE co-identity resolves. Two names in the registry under
    # different ids fall through to DISTINCT below; a name absent from the
    # registry changes nothing, because absence from a registry is not evidence.
    from beacon.entity_aliases import alias_index, alias_key

    # The query is keyed exactly as the index is (`alias_key`, which is `_norm`).
    index = alias_index()
    id_a, id_b = index.get(alias_key(a)), index.get(alias_key(b))
    if id_a and id_b and id_a == id_b:
        return EntityVerdict.SAME
    # 🔴 Two known forms that differ. The corpus alone cannot link aliases —
    # `ibm` and `international business machines` are both real and nothing here
    # relates them — so DISTINCT is what this stage can honestly say. A registry
    # stage will convert some of these to SAME; it must never convert a DISTINCT
    # into a SAME without evidence, which is what the MUST_NOT_MATCH pairs exist to
    # prevent.
    return EntityVerdict.DISTINCT


def entities_agree(first: str, second: str) -> bool:
    """True only on a positive SAME. ABSTAIN and DISTINCT are both False.

    ⚠️ Callers must not read False as "different entities" — use `entity_verdict`
    when the distinction matters. Collapsing ABSTAIN into DISTINCT is how a
    coverage gap becomes an accusation.
    """
    return entity_verdict(first, second) is EntityVerdict.SAME
