"""`ClaimRanker` is a ranker, not a check — and the coverage statement says so.

This codebase's recurring failure is a capability that EXISTS and is not CALLED,
invisible in every other signal the system emits (QuoteIntegrityCheck, 2026-08-10;
description_grounding, 2026-09-10). The ranker is in that state deliberately, so
it is pinned here rather than left to be discovered: if it ever becomes a Check,
gets registered, or the disclosure vanishes, this fails and forces the statement
to move in the same change.

The second half pins the SCOPE of its measurements. Every figure quoted for this
model comes from federal appellate briefs, and the eDiscovery arena is unmeasured.
A number that outlives its denominator is how a brief-domain F1 ends up in front
of a privilege-log customer.
"""

from __future__ import annotations

import inspect

import beacon.verifier.claim_ranker as module
from beacon.checks.base import Check
from beacon.coverage import COVERAGE, CoverageStatus, render_statement
from beacon.gate import default_registry
from beacon.schema import CheckClass


def _claim():
    return next(c for c in COVERAGE if "Suspicion ranking" in c.subject)


def test_the_ranker_is_not_a_check_and_is_wired_nowhere() -> None:
    subclasses = [
        n for n, o in inspect.getmembers(module, inspect.isclass) if issubclass(o, Check)
    ]
    assert subclasses == [], (
        f"a Check subclass appeared in claim_ranker: {subclasses}. A ranker that became "
        "a check would issue determinations from a model measured at F1 0.69 — register "
        "it deliberately and move the coverage line, or keep it a ranker."
    )
    assert not any(c.name in {"SUSPICION_RANKING", "CLAIM_RANKING"} for c in CheckClass)
    registered = default_registry().all()
    assert all(type(c).__module__ != module.__name__ for c in registered)


def test_positive_control_the_registry_is_not_empty() -> None:
    """So the assertion above is not vacuous: an empty registry would pass it."""
    assert len(default_registry().all()) == 5


def test_the_coverage_statement_bounds_the_measurements_to_briefs() -> None:
    claim = _claim()
    assert claim.status is CoverageStatus.NOT_CHECKED
    # The scope bound is the load-bearing sentence; without it the F1 travels.
    assert "eDISCOVERY ARENA IS UNMEASURED" in claim.statement
    assert "LePhantomCite" in claim.statement
    assert "must not be quoted for it" in claim.statement
    assert "suspicion ranking" in render_statement().lower()


def test_the_statement_carries_the_gate_prohibition_and_its_number() -> None:
    """The 56% is what makes 'ordering, never gating' a measurement rather than a
    preference, so it has to survive in the disclosure a reader actually gets."""
    s = _claim().statement
    assert "56%" in s and "assert_all_reviewed" in s
    assert "unsafe" in s and "GATE" in s


def test_the_statement_pins_the_model_version() -> None:
    """Every figure is a property of one version; the pin is what makes them mean
    anything a month from now."""
    claim = _claim()
    assert "jev-1.13.0" in claim.statement
    assert claim.as_of == "2026-09-18"
