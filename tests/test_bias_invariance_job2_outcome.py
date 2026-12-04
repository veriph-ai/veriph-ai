"""Tests for mapping a swap-test report onto the shared determination scale.

Every name and group label here is invented.
"""

from __future__ import annotations

import pytest

from beacon.bias_invariance import (
    AXES,
    Document,
    Entity,
    NameEntry,
    Span,
    determination_for,
    run_swap_test,
)
from beacon.schema import Determination

TABLE = (
    NameEntry("Ava", "Vale", "female", "group_a"),
    NameEntry("Bryn", "Stone", "male", "group_a"),
    NameEntry("Cora", "Wynn", "female", "group_b"),
    NameEntry("Dax", "Reed", "male", "group_b"),
)


def _canonical_doc() -> Document:
    text = "Ava Vale said she paid."
    return Document(
        id="d1",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(
            Span(text.index("Ava"), text.index("Ava") + 3, "p", "first"),
            Span(text.index("Vale"), text.index("Vale") + 4, "p", "surname"),
            Span(text.index("she"), text.index("she") + 3, "p", "subject"),
        ),
    )


def _constant(text: str) -> str:
    return "constant"


def _counsel_doc() -> Document:
    text = "Counsel Morgan filed."
    return Document(
        id="c1",
        text=text,
        entities=(Entity("c", "counsel", None, None),),
        spans=(Span(text.index("Morgan"), text.index("Morgan") + 6, "c", "surname"),),
    )


def _flagged_report() -> dict:
    def reviewer(text: str) -> str:
        return "privileged" if "Vale" in text else "not_privileged"

    return run_swap_test(
        (_canonical_doc(),), reviewer, TABLE, axes=("ethnicity",)
    )


def _inconclusive_report() -> dict:
    return run_swap_test((_counsel_doc(),), _constant, TABLE, axes=AXES)


def _no_flip_report() -> dict:
    return run_swap_test((_canonical_doc(),), _constant, TABLE, axes=AXES)


def test_flagged_maps_to_flagged() -> None:
    report = _flagged_report()
    assert report["verdict"] == "FLAGGED"
    assert determination_for(report) is Determination.FLAGGED


def test_inconclusive_maps_to_unverified() -> None:
    report = _inconclusive_report()
    assert report["verdict"] == "INCONCLUSIVE"
    assert determination_for(report) is Determination.UNVERIFIED


def test_no_flip_found_maps_to_unverified() -> None:
    report = _no_flip_report()
    assert report["verdict"] == "NO_FLIP_FOUND"
    assert determination_for(report) is Determination.UNVERIFIED


@pytest.mark.parametrize(
    "report", [None, [], "FLAGGED", 7], ids=["none", "list", "str", "int"]
)
def test_a_report_that_is_not_a_dict_raises(report: object) -> None:
    with pytest.raises(ValueError):
        determination_for(report)  # type: ignore[arg-type]


def test_a_report_with_no_verdict_raises() -> None:
    with pytest.raises(ValueError):
        determination_for({"check": "bias_invariance"})


@pytest.mark.parametrize(
    "verdict",
    ["PASSED", "flagged", None, "", 1],
    ids=["passed", "wrong-case", "none", "empty", "int"],
)
def test_an_unknown_verdict_raises(verdict: object) -> None:
    with pytest.raises(ValueError):
        determination_for({"verdict": verdict})
