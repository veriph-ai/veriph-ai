"""`beacon.checks.description_grounding` is a library, not a check — and the coverage statement says so.

The first enumeration of the shipped checks (2026-09-10) found a module in the
checks package that no registry registers and no coverage line named. That is
the QuoteIntegrityCheck shape (implemented, unregistered, undisclosed) — except
that this one is unregistered BY DESIGN: it is not a Check subclass, has no
CheckClass, and belongs to a privilege-log product the gate does not run. These
tests pin all three facts and the disclosure, so a change to any of them — the
module becoming a Check, a registry picking it up, the coverage line vanishing —
fails the suite and forces the statement to move in the same change.
"""

from __future__ import annotations

import inspect

import beacon.checks.description_grounding as module
from beacon.checks.base import Check
from beacon.coverage import COVERAGE, CoverageStatus, render_statement
from beacon.gate import default_registry
from beacon.schema import CheckClass


def test_the_module_is_not_a_check_and_is_registered_nowhere() -> None:
    subclasses = [n for n, o in inspect.getmembers(module, inspect.isclass) if issubclass(o, Check)]
    assert subclasses == [], f"a Check subclass appeared in description_grounding: {subclasses} — register it or disclose it"
    assert not any(c.name == "DESCRIPTION_GROUNDING" for c in CheckClass), "a CheckClass value exists for it — the coverage line is stale"
    registered = default_registry().all()
    assert all(type(c).__module__ != module.__name__ for c in registered), "the default registry now registers it — the coverage line is stale"


def test_positive_control_the_registry_does_register_the_five() -> None:
    """So the assertion above is not vacuous: the registry is non-empty and names the five."""
    names = sorted(type(c).__name__ for c in default_registry().all())
    assert names == sorted([
        "AdverseAuthorityOmissionCheck", "CitationDateCheck", "CitationExistenceCheck",
        "HoldingMisrepresentationCheck", "QuoteIntegrityCheck",
    ]), names


def test_the_coverage_statement_discloses_it_as_not_checked() -> None:
    claim = next(c for c in COVERAGE if "description grounding" in c.subject.lower())
    assert claim.status is CoverageStatus.NOT_CHECKED
    assert "DISCLOSED 2026-09-10" in claim.statement and "added 2026-08-28" in claim.statement
    assert "description grounding" in render_statement().lower()
