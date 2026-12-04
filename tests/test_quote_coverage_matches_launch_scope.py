"""The quotation coverage rows say what the shipped quote check DOES — pinned by content.

Launch scope: before landing, the coverage text is rewritten to the launch scope, with
the named limit.

🔴 WHY THIS FILE EXISTS. The quote check accuses nothing, but two coverage
rows still said it did ("the quotation check ACCUSES only when three conditions all
hold"; the abstention policy "is NOT yet implemented"). The suite stayed green because
`pinned_by` checks that a row's test EXISTS, and the old tests pinned the row by NAME and
by figures that stayed true. Nothing asked whether the row described the code. So these
tests tie the row text to the code's own switch, `QUOTE_ACCUSATIONS_THIS_RELEASE`: flip
the switch without rewriting the rows, and this file fails.

🔴 WHAT THE SCOPE GIVES UP, and the rows must keep saying so: no quotation is called a
misquotation; 484 of 684 dev briefs move BLOCKED to WARNING; all 5 labelled true
accusations at base are given up (n = 6). THE LOSS ON REAL FABRICATED QUOTATIONS IS NOT
MEASURED. Dev, in-sample, model-reader labels, no attorney review; none is a launch
acceptance figure. Part (1) is met BY SCOPE, never "passed".

Before the rewrite every content pin below failed.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_quote_abstention_policy as AP  # noqa: E402

import beacon.checks.quote_integrity as Q  # noqa: E402
from beacon.coverage import COVERAGE, render_statement  # noqa: E402
from beacon.schema import Determination  # noqa: E402


def _row(fragment: str):
    rows = [c for c in COVERAGE if fragment in c.subject]
    assert len(rows) == 1, f"expected one coverage row with {fragment!r} in its subject, got {len(rows)}"
    return rows[0]


def _launch_row():
    return _row("false-accusation rate")


def _abstention_row():
    return _row("what the abstention policy withholds")


def _cluster_row():
    return _row("MULTIPLE CLUSTERS")


def _default_findings(quote: str):
    """The shipped default — `QuoteIntegrityCheck()` with no argument — on one claim."""
    ctx = Q.CheckContext(
        ground_truth=AP._Source({"111 F.3d 1": AP.OPINION_A}),
        verifier=AP._Verifier(),
        audit=AP._Audit(),
        correlation_id="t",
        context=AP.MatterContext(jurisdiction="ca9"),
        content_digest="t",
    )
    claim = AP._claim("c1", quote, ["111 F.3d 1"])
    return asyncio.run(Q.QuoteIntegrityCheck().run([claim], ctx)).findings


def test_the_row_states_the_launch_scope_the_code_ships() -> None:
    """The row and the switch must agree. If accusations come back, this row must change."""
    assert Q.QUOTE_ACCUSATIONS_THIS_RELEASE is False, (
        "quote accusations are switched back on: rewrite the quotation coverage rows, then this test"
    )
    assert Q.QuoteIntegrityCheck().accuse is False
    s = _launch_row().statement
    assert "does not call any quotation a misquotation" in s
    assert "one fixed NOT VERIFIED row" in s
    assert "holds the run at WARNING at best" in s


def test_the_shipped_default_matches_what_the_row_says() -> None:
    """Behaviour, not only the constant: a fabricated quotation is NOT accused by default.

    Positive control in the same shape: with accuse=True the same input IS accused, so the
    first assertion is not passing because the input never reached an absence path.
    """
    dets = {f.determination for f in _default_findings(AP.FABRICATED)}
    assert Determination.FLAGGED not in dets, "the shipped default accused a quotation"
    assert Determination.UNVERIFIED in dets
    basis = " ".join(f.basis for f in _default_findings(AP.FABRICATED))
    assert Q.NOT_ACCUSED_BASIS in basis
    assert Determination.FLAGGED in AP._dets(
        AP._run([AP._claim("c1", AP.FABRICATED, ["111 F.3d 1"])], {"111 F.3d 1": AP.OPINION_A})
    ), "positive control: with accuse=True this input must be accused"


def test_the_row_carries_the_ruled_limits() -> None:
    """The unmeasured fabricated loss stays a named limit."""
    s = _launch_row().statement
    for must in (
        "THE LOSS ON REAL FABRICATED QUOTATIONS IS NOT MEASURED",
        "never as zero",
        "484 of 684",
        "all 5 labeled genuine misquotations",
        "6 labeled genuine",
        "could read BLOCKED before",
        "no attorney review",
        "not a launch acceptance figure",
        "zero by construction, and that is not a measurement",
        "adjudicated by a model reader in a blind read, with no attorney review",
    ):
        assert must in s, f"the launch-scope row lost {must!r}"


def test_the_rendered_statement_carries_it() -> None:
    r = render_statement()
    assert "does not call any quotation a misquotation" in r
    assert "THE LOSS ON REAL FABRICATED QUOTATIONS IS NOT MEASURED" in r


def test_the_abstention_row_says_its_conditions_decide_nothing_this_release() -> None:
    s = _abstention_row().statement
    assert s.startswith("IN THIS RELEASE NONE OF THIS DECIDES WHAT A READER SEES.")
    assert "accuse=True, not the shipped default" in s
    assert "corpus limit below still governs every NOT VERIFIED row" in s


def test_the_cluster_row_says_it_reads_not_verified_this_release() -> None:
    s = _cluster_row().statement
    assert "IN THIS RELEASE the quotation check accuses nothing" in s


def test_no_quotation_row_still_says_the_check_accuses_today() -> None:
    """The two sentences that made the old rows false, and must not come back."""
    quote_rows = [c for c in COVERAGE if "uotation" in c.subject]
    assert len(quote_rows) >= 3, "positive control: the quotation rows were not found"
    for c in quote_rows:
        for stale in (
            "Since 2026-09-14 the quotation check ACCUSES only when",
            "is NOT yet implemented",
            "describes the code as it stands",
        ):
            assert stale not in c.statement, f"{c.subject!r} still says {stale!r}"
