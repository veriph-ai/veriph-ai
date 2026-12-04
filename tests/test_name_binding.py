"""Binding a name to a history or parallel citation the extractor left unnamed (N-D′).

11% of reporter citations reached the existence check with no name.
N-D′ survived two pre-registered rounds, scoring 70 of 70 CORRECT on unread briefs.
These tests pin it in both directions, and the earlier WRONG that a later round fixed.
"""

from __future__ import annotations

import pytest

import beacon.name_binding as NB
from beacon.extract import extract_claims


def _name(text: str, citation: str, rules: frozenset[str] | None = None) -> str | None:
    old = NB.NAME_BINDING
    if rules is not None:
        NB.NAME_BINDING = rules
    try:
        names = {a.citation: a.case_name for c in extract_claims(text) for a in c.cited_authorities}
    finally:
        NB.NAME_BINDING = old
    return names[citation]


def test_d_is_the_rule_in_force():
    assert NB.NAME_BINDING == frozenset({"D"})


def test_an_empty_rule_set_binds_nothing():
    text = ("The court relied on Yashenko v. Harrah’s NC Casino Co., LLC, 325 F. Supp. 2d 574, 578 "
            "(W.D.N.C. 2004), aff’d 446 F.3d 541 (4th Cir. 2006).")
    assert _name(text, "446 F.3d 541", frozenset()) is None


def test_d_inherits_across_affirmance():
    text = ("The court relied on Yashenko v. Harrah’s NC Casino Co., LLC, 325 F. Supp. 2d 574, 578 "
            "(W.D.N.C. 2004), aff’d 446 F.3d 541 (4th Cir. 2006).")
    assert _name(text, "446 F.3d 541") == "Yashenko v. Harrah’s NC Casino Co., LLC"


def test_d_inherits_a_parallel_cite():
    text = "See Brown v. Board of Education, 347 U.S. 483, 74 S. Ct. 686 (1954)."
    assert _name(text, "74 S. Ct. 686") == "Brown v. Board of Education"


def test_d_does_not_bind_an_unrelated_next_citation():
    text = "See Brady v. United States, 397 U.S. 742 (1970), United States v. Nuckols, 606 F.2d 566."
    assert _name(text, "606 F.2d 566") is None


@pytest.mark.parametrize("phrase", ["abrogated on other grounds by", "overruled by"])
def test_d_never_inherits_across_a_phrase_that_names_a_different_case(phrase):
    """🔴 A held-out WRONG: `abrogated … by 172 F.4th 361` took the abrogated
    case's name. The case after "by" is a different one."""
    text = f"Am. Fed’n of Tchrs. v. Bessent, 152 F.4th 33 (4th Cir. 2025), {phrase} 172 F.4th 361."
    assert _name(text, "172 F.4th 361") is None


def test_d_never_inherits_across_a_reversal():
    """🔴 Held-out row 56: `Beaver v. Clingman`, rev'd, 544 U.S. 581 is captioned *Clingman
    v. Beaver*, and the inherited name read as a different case."""
    text = "Beaver v. Clingman, 363 F.3d 1048, 1051 (10th Cir. 2004), rev’d, 544 U.S. 581 (2005)."
    assert _name(text, "544 U.S. 581") is None


def test_d_never_inherits_across_reversing():
    """The same flip read from above: *Clingman v. Beaver*, rev'g, is `Beaver v. Clingman` below."""
    text = "Clingman v. Beaver, 544 U.S. 581, 586 (2005), rev’g 363 F.3d 1048 (10th Cir. 2004)."
    assert _name(text, "363 F.3d 1048") is None


def test_d_never_inherits_across_cert_denied():
    """🔴 Path 3, row 126: a cert page holds many cases and captions the petitioner
    first. The name was right and the check accused it."""
    text = ("Matthews v. United States, 569 F.2d 941 (5th Cir. 1978), cert. denied, 439 U.S. 1046 "
            "(1979).")
    assert _name(text, "439 U.S. 1046") is None


def test_d_never_inherits_a_parallel_chained_after_cert_denied():
    """The parallel cite follows an UNNAMED citation once cert. denied binds nothing."""
    text = ("See Sempier v. Johnson & Higgins, 45 F.3d 724 (3d Cir. 1995), cert. denied, 515 U.S. 1159, "
            "115 S. Ct. 2611 (1995).")
    assert _name(text, "515 U.S. 1159") is None
    assert _name(text, "115 S. Ct. 2611") is None


def test_d_never_inherits_across_sub_nom():
    """Two guards block this, the `sub nom` check and the history phrase's `$` anchor; the
    test fails only with both removed (mutation, 2026-09-24)."""
    text = "See Odom v. Microsoft Corp., 486 F.3d 541 (9th Cir. 2007), aff'd sub nom. 552 U.S. 985."
    assert _name(text, "552 U.S. 985") is None


def test_d_never_inherits_across_prose_after_a_history_word():
    text = ("See Odom v. Microsoft Corp., 486 F.3d 541 (9th Cir. 2007), vacated, and the district "
            "court on remand relied on 552 F. Supp. 2d 985.")
    assert _name(text, "552 F. Supp. 2d 985") is None


@pytest.mark.parametrize("inherited, cleaned", [
    ("See Roth v. Roth", "Roth v. Roth"),
    ("Microsoft Corp. v. Motorola, Inc., No. C10-1823", "Microsoft Corp. v. Motorola, Inc."),
    ("Levy Case 4:07-cv-00381-FJG Document 22 Filed 09/18/07 Page 1 of 4 v. Ohl", "Levy v. Ohl"),
])
def test_d_cleans_what_it_inherits(inherited, cleaned):
    """Both of the inherited NOISE names came from the prior cite's name: a signal
    (held-out) and a docket number (dev). The name on the prior cite itself is untouched."""
    assert NB._clean_inherited(inherited) == cleaned


def test_d_inherits_nothing_it_cannot_clean():
    assert NB._clean_inherited("Smith Document 12 v. Jones") is None


def test_no_rule_replaces_a_name():
    text = "See Brady v. United States, 397 U.S. 742 (1970), aff'd, 400 U.S. 1."
    assert _name(text, "397 U.S. 742") == "Brady v. United States"
