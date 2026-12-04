"""Every implemented check is actually wired into the shipping gate.

⚠️ **`QuoteIntegrityCheck` was implemented, documented, and registered NOWHERE.**
Found 2026-08-10, when the question asked was whether Beacon caught the
fabrications rather than whether the pipeline ran correctly.

The smoke test's headline "1 of 4 detected" came from instantiating the class
directly in a script. **Through `default_registry()` the same brief detected 0 of
4**, and the gate returned WARNING rather than BLOCKED on a filing the court
sanctioned. The capability existed; the product did not have it.

This is a distinct defect class from all earlier defects. Those were
wrong answers. This was a right answer that nothing asked for — no test referenced
the class, so nothing failed when it was left out. **A check that is not
registered is not a check**, exactly as a check that does not run is not a pass.
"""

from __future__ import annotations

import inspect

import pytest

from beacon.checks.base import Check
from beacon.gate import default_registry
from beacon.schema import CheckClass


def _registered() -> set[CheckClass]:
    return {c.check_class for c in default_registry()._checks.values()}


def _implemented() -> dict[CheckClass, type[Check]]:
    import importlib
    import pkgutil

    import beacon.checks

    found: dict[CheckClass, type[Check]] = {}
    for mod in pkgutil.iter_modules(beacon.checks.__path__):
        module = importlib.import_module(f"beacon.checks.{mod.name}")
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if (
                issubclass(obj, Check)
                and obj is not Check
                and getattr(obj, "check_class", None) is not None
                and obj.__module__ == module.__name__
            ):
                found[obj.check_class] = obj
    return found


class TestNoCheckIsImplementedButUnwired:
    def test_every_implemented_check_is_registered(self):
        missing = set(_implemented()) - _registered()
        assert not missing, (
            f"implemented but not in default_registry(): "
            f"{sorted(c.value for c in missing)} — the capability exists and the "
            "product does not have it"
        )

    def test_quote_integrity_specifically(self):
        """Named explicitly because it is the one that was missing.

        It catches a fabricated quotation attributed to a real, correctly-cited
        case — which existence checking passes clean by construction.
        """
        assert CheckClass.QUOTE_INTEGRITY in _registered()


class TestTheNoVerifierPathKeepsTheDeterministicChecks:
    """The path a first user runs is the one with no API key."""

    @pytest.mark.parametrize(
        "check_class", [CheckClass.CITATION_EXISTENCE, CheckClass.QUOTE_INTEGRITY]
    )
    def test_deterministic_checks_are_in_the_no_key_list(self, check_class):
        import beacon.cli

        source = inspect.getsource(beacon.cli.check)
        assert f"CheckClass.{check_class.name}" in source, (
            f"{check_class.value} needs no model but is excluded when the "
            "verifier key is unset, which is the first-run path"
        )

    def test_the_excluded_checks_really_do_need_a_model(self):
        """The control: the restriction is about models, not convenience.

        ⚠️ This asserted on `"verifier" in inspect.getsource(...)` — a control
        whose own validity rested on string matching, which a future
        deterministic check with a comment saying "no verifier needed" would
        defeat. The declared tier is the actual contract and is one attribute
        away.
        """
        from beacon.verifier.base import ModelTier

        implemented = _implemented()
        for cc in (
            CheckClass.HOLDING_MISREPRESENTATION,
            CheckClass.ADVERSE_AUTHORITY_OMISSION,
        ):
            assert implemented[cc].tier is ModelTier.REASONING, (
                f"{cc.value} is excluded from the no-key path but is not a "
                "REASONING-tier check — it may be excludable for no reason, as "
                "quote integrity was"
            )

    def test_every_deterministic_check_is_in_the_no_key_list(self):
        """The general form: tier decides, not the author's memory.

        Quote integrity is FIXED_FORM and needs no model, yet was omitted. This
        catches the next one without anybody noticing it is missing.
        """
        import beacon.cli
        from beacon.verifier.base import ModelTier

        source = inspect.getsource(beacon.cli.check)
        for cc, cls in _implemented().items():
            if cls.tier is ModelTier.FIXED_FORM and not getattr(
                cls, "requires_verifier", False
            ):
                assert f"CheckClass.{cc.name}" in source, (
                    f"{cc.value} is FIXED_FORM and needs no model, but the "
                    "no-key path does not run it"
                )
