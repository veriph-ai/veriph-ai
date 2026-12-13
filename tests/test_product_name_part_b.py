"""Product name, part B (1.2): finding and coverage text says veriph.ai, and a confirmed
quotation prints "normalized" while the stored tier value stays "normalised".

Part B covers the text a finding or the coverage statement prints. The MCP contract is part C
(test_product_name_part_c.py); the record and summary headings and the names users type are
later parts, so their files are not listed here.
"""

from __future__ import annotations

import ast
import pathlib
import re

from beacon.checks.quote_integrity import MatchTier, match_quote, tier_label
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Determination
from test_bracketed_alteration import SOURCE, _run

ROOT = pathlib.Path(__file__).resolve().parents[1]
OLD_NAME = re.compile(r"\bBeacon\b")

#: The modules whose printed text part B renamed.
PART_B = (
    "src/beacon/bias_invariance.py",
    "src/beacon/checks/adverse_authority.py",
    "src/beacon/checks/citation_date.py",
    "src/beacon/checks/holding.py",
    "src/beacon/checks/quote_integrity.py",
    "src/beacon/coverage.py",
    "src/beacon/declared_sources.py",
    "src/beacon/gate.py",
    "src/beacon/groundtruth/courtlistener.py",
    "src/beacon/groundtruth/remote_lookup.py",
    "src/beacon/lookup_client.py",
    "src/beacon/reporter_universe.py",
    "src/beacon/verifier/base.py",
    "src/beacon/verifier/local.py",
    "src/beacon/verifier/openai_cloud.py",
    "src/beacon/verifier/typesafe.py",
)


def old_name_strings(source: str) -> list[tuple[int, str]]:
    """String constants that say the old name, leaving out docstrings, which are not printed."""
    tree = ast.parse(source)
    docs = {id(n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)
            and isinstance(n.value.value, str)}
    return [(n.lineno, n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in docs and OLD_NAME.search(n.value)]


def test_the_scan_finds_a_printed_name_and_skips_a_docstring():
    planted = 'def f():\n    """Beacon, in a docstring."""\n    return "Beacon could not confirm it."\n'
    assert old_name_strings(planted) == [(3, "Beacon could not confirm it.")]
    assert old_name_strings('X = "Beaconsfield and beacon"\n') == []


def test_no_printed_string_in_part_b_says_the_old_name():
    found = {}
    for rel in PART_B:
        hits = old_name_strings((ROOT / rel).read_text(encoding="utf-8"))
        if hits:
            found[rel] = hits
    assert found == {}


def test_the_label_prints_normalized_and_leaves_the_other_tiers():
    assert tier_label(MatchTier.NORMALISED) == "normalized"
    for t in MatchTier:
        if t is not MatchTier.NORMALISED:
            assert tier_label(t) == t.value


def test_the_stored_tier_value_is_kept():
    assert MatchTier.NORMALISED.value == "normalised"
    assert MatchTier("normalised") is MatchTier.NORMALISED


def test_a_confirmed_quotation_prints_normalized():
    quote = "[t]he statute bars recovery for purely economic loss"
    assert match_quote(quote, SOURCE)[0] is MatchTier.NORMALISED
    auth = Authority(citation="630 F.3d 952", case_name="Destfino v. Reiswig", retrieved_from="test")
    r = Resolution(found=True, full_text=SOURCE, opinion_type="010combined", authority=auth)
    [f] = _run(r, quote)
    assert f.determination is Determination.VERIFIED
    assert f.summary == "Quotation confirmed in 630 F.3d 952 (normalized)"
    assert "normalised" not in f.summary
