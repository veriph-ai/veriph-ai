"""Every coverage claim is pinned to a test that actually exists. Offline.

🔑 THIS IS THE MECHANISM, not a test of it. `CoverageClaim.pinned_by` names a test
that fails when the claim stops holding — and this module asserts those pins
RESOLVE. Without it `pinned_by` is a string nobody checks, and the claim is prose
with a schema.

The failure it prevents is specific: a limitation gets fixed or a test gets
renamed, the claim keeps asserting a limitation that no longer holds or points at
a test that no longer exists, and the coverage statement drifts from the code
silently. That is the defect this whole module was built to remove, and it would
reappear one level up.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from beacon.coverage import COVERAGE, CoverageStatus, claims_for, render_statement

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def collected() -> set[str]:
    """Every test id pytest can actually collect.

    ⚠️ Collected, not grepped. Counting or locating tests by grep reimplements
    collection and gets it wrong — a `^`-anchored grep misses every test inside a
    class, which cost a wrong test count in this repo on 2026-08-31.
    """
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "tests/"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    return {line.strip() for line in out.stdout.splitlines() if "::" in line}


class TestEveryClaimIsPinned:
    @pytest.mark.parametrize("claim", COVERAGE, ids=lambda c: c.subject[:40])
    def test_the_pin_names_a_test_that_exists(self, claim, collected: set[str]) -> None:
        """A pin that resolves to nothing is worse than no pin: it reads as
        evidence and is not."""
        assert any(
            cid == claim.pinned_by or cid.startswith(claim.pinned_by)
            for cid in collected
        ), (
            f"{claim.subject!r} is pinned by {claim.pinned_by!r}, which pytest "
            "does not collect. Either the test was renamed or the pin is wrong — "
            "and an unresolvable pin makes the claim unverifiable."
        )

    @pytest.mark.parametrize("claim", COVERAGE, ids=lambda c: c.subject[:40])
    def test_the_pin_is_not_this_module(self, claim) -> None:
        """A claim pinned by its own registry test is circular — it would assert
        only that the claim is written down."""
        assert "test_coverage_claims" not in claim.pinned_by


class TestTheStatementCannotBeSoftened:
    def test_every_claim_appears_in_the_rendered_statement(self) -> None:
        """🛑 THE LOAD-BEARING TEST. The reader shapes structure and order; the
        reader never shapes WHICH exclusions appear. A statement made readable by
        dropping the awkward row is the softening this design exists to prevent,
        and it looks like an improvement when it happens."""
        rendered = render_statement()
        missing = [c.subject for c in COVERAGE if c.subject not in rendered]
        assert not missing, f"claims absent from the rendered statement: {missing}"

    def test_limitations_are_emitted_before_capabilities(self) -> None:
        """A limitation printed below a list of capabilities is read as a
        footnote. Rule 1: report what was not checked ABOVE the findings."""
        rendered = render_statement()
        assert rendered.index("did NOT check") < len(rendered)
        if "## What Beacon checked" in rendered:
            assert rendered.index("did NOT check") < rendered.index("## What Beacon checked")

    def test_filtering_cannot_omit_from_the_statement(self) -> None:
        """`claims_for` filters for rendering order. `render_statement` must not
        use it to drop rows — a caller rendering only CHECKED rows would produce
        a document silent on every limitation."""
        rendered = render_statement()
        for claim in claims_for(statuses=(CoverageStatus.NOT_CHECKED,)):
            assert claim.subject in rendered

    def test_a_partial_claim_states_what_it_does_not_reach(self) -> None:
        """A PARTIAL row that only says what it covers reads as complete."""
        for claim in claims_for(statuses=(CoverageStatus.PARTIAL,)):
            assert any(
                phrase in claim.statement.lower()
                for phrase in ("not reach", "does not", "not ", "only")
            ), f"{claim.subject!r} is PARTIAL but states no bound"


class TestTheClaimsThemselves:
    def test_a_dated_claim_carries_its_date(self) -> None:
        """A claim resting on a dated external source must say as-of when, or a
        reader cannot tell whether it still holds."""
        for claim in COVERAGE:
            if "as of" in claim.statement.lower():
                assert claim.as_of, f"{claim.subject!r} says 'as of' and carries no date"

    def test_the_three_name_mismatch_rows_give_DIFFERENT_reasons(self) -> None:
        """⭐ Subsequent history needs case-relationship data; alternate captions
        need a popular-name table; public-official substitution needs an
        officeholder-by-date record. Only the third has ground truth that is a
        RECORD rather than a usage, and a reader who knows Fed. R. Civ. P. 25(d)
        will notice if they are given the same reason."""
        rows = [c for c in COVERAGE if "Case-name mismatch" in c.subject]
        assert len(rows) == 3
        assert len({c.statement for c in rows}) == 3, "the three rows share a reason"
        joined = " ".join(c.statement for c in rows)
        assert "25(d)" in joined
        assert "popular-name table" in joined
        assert "case-relationship data" in joined
