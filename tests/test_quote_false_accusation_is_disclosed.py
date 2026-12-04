"""The quotation check's measured false-accusation rate is PUBLISHED, not only recorded.

🔴 Measured 2026-09-10 on 799 real briefs: 18,835 of 25,399 unaltered quotations FLAGGED, and an
independent blind adjudication against printed-reporter scans found at least 87% of a 50-row sample
to be the check's own error, with ONE genuine misquotation in fifty.

Rule 5: publish what the control does not cover, in the place a reader looking for
limits will actually find it. A finding of this severity living only in a pre-registration is a limit
disclosed to the people who already know it. These tests pin it into `render_statement()`, so the
disclosure cannot be dropped without failing the suite, and so the numbers cannot drift from the
measurement that produced them.
"""

from __future__ import annotations

from beacon.coverage import COVERAGE, CoverageStatus, render_statement


def _claim():
    return next(c for c in COVERAGE if "false-accusation rate" in c.subject)


def test_the_measured_rate_is_published() -> None:
    claim = _claim()
    assert claim.status is CoverageStatus.PARTIAL
    for figure in ("18,835", "25,399", "799", "87%"):
        assert figure in claim.statement, f"the measurement lost {figure}"
    assert "false-accusation rate" in render_statement(), "the claim is not reaching the rendered statement"


def test_it_names_the_class_no_code_change_can_close() -> None:
    """The 22% is a property of the corpus. A reader must not infer that a fix is pending for it."""
    s = _claim().statement
    assert "no change to the matching logic closes it" in s
    assert "property of the corpus" in s


def test_it_forbids_the_misreading_it_exists_to_prevent() -> None:
    s = _claim().statement
    assert "NOT evidence that a brief misquoted anything" in s


def test_it_says_the_figures_were_measured_with_accusations_on() -> None:
    """The figures describe the check with accusations ON, which this release does not ship.

    Until 2026-10-12 this test pinned "the abstention policy is NOT yet implemented", which
    had been false since 2026-09-21 and stayed green because it pinned a sentence,
    not the code. The launch-scope content pins are in
    tests/test_quote_coverage_matches_launch_scope.py.
    """
    s = _claim().statement
    assert "with accusations switched on" in s
    assert "before the abstention policy" in s


def test_the_corpus_class_is_deferred_with_a_trigger_and_a_date() -> None:
    """Rule 5: an exception without a reason is an oversight, and one without a date
    is never revisited.

    🔑 And the sharper reason this needs a trigger rather than a note: once the
    abstention policy ships, nothing about this class will be WRONG any more, so nothing will surface
    it again on its own. A correct abstention generates no pressure. That is the
    remedy-became-a-better-hiding-place shape.
    """
    s = _claim().statement
    assert "DEFERRED, not accepted" in s
    assert "re-measure it on any change to the opinion store" in s
    assert "2026-12-01" in s, "the backstop date is what stops this being revisited never"
    assert "MOVES when the text improves" in s, "22% is a corpus-quality measurement, not a fixed limit"
