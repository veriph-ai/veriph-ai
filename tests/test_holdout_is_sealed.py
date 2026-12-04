"""The holdout must be unreachable by construction, not by discipline.

🔴 The 2026-08-21 holdout was voided within a day: 15 items designated, 13
exposed, because construction requires inspection and inspection is exposure.
A project session's ruling was that the remedy is SEQUENCING, not rigour — so this test
exists to make the sequencing mechanical.

⚠️ The test reads the sealed file. That is not exposure: an automated set
comparison shows no human or model the contents. What would void the holdout is
a person or a model READING the propositions, which is why nothing here prints
one, even on failure.
"""

import json
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[1] / "evals" / "citation_eval" / "harness"
SEALED = HARNESS / "holdout_sealed.jsonl"
POOL = HARNESS / "build_pool.jsonl"
FIXTURES = HARNESS / "fixtures_v2"


def _citations(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {json.loads(l)["citation"] for l in path.read_text().splitlines() if l.strip()}


@pytest.mark.skipif(not SEALED.exists(), reason="no holdout drawn yet")
def test_no_sealed_item_reaches_the_build_pool():
    overlap = _citations(SEALED) & _citations(POOL)
    assert not overlap, (
        f"{len(overlap)} sealed citations are in the build pool — the holdout "
        "is already contaminated and must be redrawn from material mined after "
        "this point"
    )


@pytest.mark.skipif(not SEALED.exists(), reason="no holdout drawn yet")
def test_no_sealed_item_appears_in_a_fixture():
    manifest = FIXTURES / "fixtures-v2-manifest.json"
    if not manifest.exists():
        pytest.skip("no fixtures built")
    used = {m["citation_string"] for m in json.loads(manifest.read_text())["items"]}
    used |= {m.get("source_citation") for m in json.loads(manifest.read_text())["items"]}
    overlap = _citations(SEALED) & {u for u in used if u}
    # Deliberately does NOT print the overlapping citations: naming them here
    # would expose exactly what the holdout exists to keep unseen.
    assert not overlap, (
        f"{len(overlap)} sealed items reached the fixture corpus. The holdout is "
        "void. Redraw from propositions mined after this failure."
    )


@pytest.mark.skipif(not SEALED.exists(), reason="no holdout drawn yet")
def test_the_holdout_is_large_enough_to_say_anything():
    """A holdout of two proves nothing. At n=20 one item is 5 points, which is
    the first size at which a stratum result is readable at all."""
    n = len(_citations(SEALED))
    assert n >= 15, f"holdout is {n} items; one item is {100/max(n,1):.0f} points"
