"""Extraction must not depend on the interpreter's hash seed.

🔴 THE DEFECT (found on the corpus, 2026-09-02): eyecite's
`get_extractors` returns a SET, `extract_tokens` iterates it, `tokenize` sorts
stably by `(start, -end)` — so two extractors matching the same span tie and the
winner is the set's iteration order, which is `hash(repr(extractor))`, a string
hash Python randomises per process. Two runs of Beacon over one brief could
produce different citations, and a verification record that cannot be re-derived
from its own inputs is worth much less than one that can.

These tests run REAL SUBPROCESSES at different seeds, because the hash seed is
fixed when the interpreter starts and cannot be changed from inside a running
one — an in-process test of this would be vacuous.

⚠️ Every test here carries its own positive control: a probe that returns
nothing and a probe that found no difference look identical (a zero-labels
incident the same day), so each asserts the harness CAN see a
difference before trusting one.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from beacon.deterministic_eyecite import tokenizer_is_deterministic

SRC = str(Path(__file__).resolve().parents[1] / "src")

#: Spaced and abbreviated reporter forms, the shapes where two extractors can
#: match one span.
FIXTURE = (
    "See Burge v. Fid. Bond & Mortg. Co., 648 A.2d 414, 419 (Del. 1994); "
    "Alaska Cntr. for Env't v. Browner, 20 F.3d 981 (9th Cir. 1994); "
    "Touchette Corp. v. Merchants Mut. Ins. Co., 429 N. Y. S. 2d 952 (App. Div. 1980); "
    "West Virginia University Hosp. v. Casey, 499 U.S. 83 (1991); "
    "Thompson v. Metro. Multi-List, Inc., 934 F.2d 1566 (11th Cir. 1991)."
)

_PROBE = """
import json, os, sys
sys.path.insert(0, {src!r})
out = {{"seed": os.environ.get("PYTHONHASHSEED"), "control": list({{f"p-{{i}}" for i in range(24)}})}}
mode = sys.argv[1]
if mode == "order":
    from beacon.deterministic_eyecite import deterministic_tokenizer
    out["value"] = [repr(e)[:80] for e in deterministic_tokenizer().get_extractors({text!r})]
elif mode == "raw_order":
    from eyecite.tokenizers import default_tokenizer
    out["value"] = [repr(e)[:80] for e in default_tokenizer.get_extractors({text!r})]
elif mode == "extract":
    from beacon.extract import extract_claims
    out["value"] = [[a.citation, a.case_name, a.year]
                    for c in extract_claims({text!r}) for a in c.cited_authorities]
elif mode == "key":
    from beacon.groundtruth.local_store import canonical_key
    out["value"] = [canonical_key(c) for c in
                    ("429 N. Y. S. 2d 952", "648 A.2d 414", "20 F.3d 981", "499 U.S. 83")]
json.dump(out, sys.stdout)
"""


def _run(mode: str, seed: str) -> dict:
    env = dict(os.environ)
    env["PYTHONHASHSEED"] = seed
    proc = subprocess.run(
        [sys.executable, "-c", _PROBE.format(src=SRC, text=FIXTURE), mode],
        capture_output=True, text=True, env=env, timeout=300,
    )
    assert proc.returncode == 0, f"probe failed at seed {seed}: {proc.stderr[-1500:]}"
    payload = [line for line in proc.stdout.splitlines() if line.startswith("{")]
    assert payload, f"probe produced no JSON at seed {seed}: {proc.stdout[-300:]!r}"
    return json.loads(payload[-1])


@pytest.fixture(scope="module")
def seeds() -> tuple[str, str]:
    return "0", "12345"


def test_the_harness_can_see_a_seed_difference(seeds):
    """POSITIVE CONTROL for every test below. If two different seeds produce the
    same set ordering here, the subprocesses are not actually differently
    seeded and every 'identical' result in this file is worthless."""
    a, b = (_run("order", s) for s in seeds)
    assert a["seed"] != b["seed"]
    assert a["control"] != b["control"], (
        "two seeds produced the same set ordering — the harness is not exercising "
        "hash randomisation, so nothing else in this file is evidence"
    )


def test_eyecites_own_tokenizer_is_the_thing_that_moves(seeds):
    """The defect, pinned where it lives. This asserts the PRESENCE of the
    upstream behaviour: if a future eyecite makes its own order stable, this
    test fails and `beacon.deterministic_eyecite` can be reconsidered."""
    a, b = (_run("raw_order", s) for s in seeds)
    assert a["value"] != b["value"], (
        "eyecite's default tokenizer no longer varies with the hash seed — "
        "re-read beacon.deterministic_eyecite and the coverage claim before "
        "keeping the wrapper"
    )


def test_the_wrapped_tokenizer_orders_identically_under_different_seeds(seeds):
    a, b = (_run("order", s) for s in seeds)
    assert a["value"] == b["value"]


def test_extraction_is_identical_under_different_seeds(seeds):
    """End to end, through the pipeline the checker actually runs."""
    a, b = (_run("extract", s) for s in seeds)
    assert a["value"], "the fixture extracted nothing — the assertion below would be vacuous"
    assert a["value"] == b["value"]


def test_the_store_lookup_key_is_identical_under_different_seeds(seeds):
    """`canonical_key` decides WHICH CLUSTER a citation resolves to, so a
    seed-dependent reporter reading would send the same brief to different
    ground truth."""
    a, b = (_run("key", s) for s in seeds)
    assert a["value"] == b["value"]
    assert a["value"] == ["429 nys2d 952", "648 a2d 414", "20 f3d 981", "499 us 83"]


def test_the_deterministic_tokenizer_was_actually_built():
    """The wrapper falls back to eyecite's own tokenizer if its internals move.
    A silent fallback would leave the pipeline seed-dependent while every test
    above still passed on the fallback's own consistency, so assert the class."""
    assert tokenizer_is_deterministic()


def test_the_record_states_its_own_reproducibility():
    """The record must SAY whether it can be re-derived, and say the true thing:
    the line is computed from the tokenizer actually in use, not asserted."""
    from beacon.verification_record import _reproducibility_line

    from beacon.verification_record import (
        SKELETON_REDERIVATION_SEED_DEPENDENT,
        SKELETON_REDERIVATION_STABLE,
    )

    line = _reproducibility_line()
    assert line == SKELETON_REDERIVATION_STABLE
    assert line != SKELETON_REDERIVATION_SEED_DEPENDENT
    # the renderer SELECTS a fixed sentence; it must never compose one, or the
    # formatter-not-author guard fires (it did, on the first attempt)
    assert "PYTHONHASHSEED" not in line


def test_the_coverage_statement_declares_the_upstream_dependence():
    from beacon.coverage import COVERAGE, CoverageStatus

    claim = next(c for c in COVERAGE if c.subject == "Reproducibility of citation extraction")
    assert claim.status is CoverageStatus.PARTIAL
    assert "hash seed" in claim.statement and "PARTIAL because" in claim.statement


def test_passing_a_tokenizer_is_refused_with_a_reason():
    """Promised when this module was adopted: eyecite's own message
    for the collision is 'got multiple values for keyword argument', which says
    nothing about why a caller should not do it."""
    import pytest as _pytest

    from beacon.deterministic_eyecite import get_citations
    from eyecite.tokenizers import default_tokenizer

    with _pytest.raises(TypeError, match="defeats the content-ordering"):
        get_citations("See 100 F.3d 1 (1st Cir. 1996).", tokenizer=default_tokenizer)
