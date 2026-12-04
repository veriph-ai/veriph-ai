"""The entity rescue itself — `CitationExistenceCheck._entity_rescue`.

The worst-input arm (`test_entity_wire_worst_input.py`) constrains WHERE the
wire may go and what it must not widen. This file tests what it DOES.

Split deliberately: the arm was written before the wire and its value depends on
not having been edited to fit the implementation. Assertions about behaviour
belong beside the behaviour; assertions about the hazard stay where they were
pre-registered.
"""

from __future__ import annotations

import inspect
import os

import pytest

from beacon.checks.citation_existence import CitationExistenceCheck as C
from beacon.datapaths import data_root_if_set

_DATA_ROOT = data_root_if_set()
_CORPUS = str(_DATA_ROOT / "courtlistener/beacon.sqlite") if _DATA_ROOT is not None else None
needs_corpus = pytest.mark.skipif(
    _CORPUS is None or not os.path.exists(_CORPUS),
    reason=("$BEACON_DATA_ROOT is not set; entity verdicts all ABSTAIN without the corpus"
            if _CORPUS is None
            else "10M-caption corpus not mounted; entity verdicts all ABSTAIN without it"),
)


@needs_corpus
class TestTheRescueCanActuallyFire:
    """🔑 THE POSITIVE CONTROL, and it comes first for a reason.

    Every refusal test below passes trivially against a rescue that is dead
    code. Without this one, the file is a control that reports success while
    doing nothing — which is the exact failure this codebase catalogues.
    """

    def test_an_alias_pair_clears_when_the_other_side_agrees(self):
        assert C._names_agree(
            "IBM v. Smith",
            "International Business Machines Corporation v. Smith",
        ), (
            "side 0 fails both token overlap and the initialism rule (3 tokens "
            "vs 4), side 1 overlaps, and the alias store links the pair — so "
            "the rescue must clear it. If this fails, every refusal below is "
            "vacuous."
        )

    def test_the_unrescued_form_is_still_flagged(self):
        """The same shape with the alias link absent — proves the CLEARANCE
        above came from the entity layer and not from something incidental."""
        assert not C._names_agree(
            "Zzqxwv Holdings v. Smith",
            "Entirely Unrelated Trading Company v. Smith",
        )


@needs_corpus
class TestABSTAINAndDISTINCTAreBothRefusals:
    """Neither may clear, and they are refusals for DIFFERENT reasons.

    ABSTAIN is a fact about corpus coverage. DISTINCT is a fact about the
    world. Collapsing either into a clearance turns a coverage gap into a
    confirmation.
    """

    def test_distinct_entities_do_not_clear(self):
        assert not C._names_agree("Sebelius v. Smith", "Leavitt v. Smith"), (
            "two known officeholders are two entities. FRCP 25(d) substitution "
            "makes them the same CASE, which is a question for case comparison "
            "and must never be answered by the entity layer"
        )

    def test_unknown_forms_do_not_clear(self):
        assert not C._names_agree(
            "Zzqxwv Holdings v. Smith", "Nonexistent Entity Ltd v. Smith"
        ), "absence from the corpus is not evidence of identity"


class TestTheRescueNeverReachesTheResolvePath:
    """The polarity guard, asserted from the other side.

    The arm asserts `beacon.names` does not import the entity layer. This
    asserts the rescue is reachable only through the check's own classmethod —
    so a future caller cannot pick it up by importing the shared function.
    """

    def test_the_rescue_is_not_exported_from_beacon_names(self):
        from beacon import names as _names

        assert not hasattr(_names, "_entity_rescue")
        assert not hasattr(_names, "entity_rescue")

    def test_the_rescue_runs_only_after_the_shared_comparison_says_no(self):
        src = inspect.getsource(C._names_agree.__func__)
        agree_at = src.index("_names.names_agree")
        rescue_at = src.index("_entity_rescue")
        assert agree_at < rescue_at, (
            "the shared comparison must be consulted FIRST; the rescue may only "
            "ever see names it has already rejected, which is what bounds it to "
            "removing flags rather than changing them"
        )


class TestTheNoSeparatorPathIsDeclaredNotSilent:
    """A caption with no "v." gets NO rescue, and that is a decision.

    Measured at 0.0% of extracted cited names — the extractor only emits a case
    name from an "X v. Y" shape — so this costs nothing observable. It is
    asserted anyway: the alternative (comparing whole captions as though they
    were parties) is the kind of surface that gets added later by someone who
    reads the gap as an oversight rather than a choice.
    """

    def test_a_name_without_a_separator_is_never_rescued(self):
        assert not C._entity_rescue("IBM", "International Business Machines Corporation")
        assert not C._entity_rescue("IBM v. Smith", "International Business Machines")
