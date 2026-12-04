"""Party names cut by the splitter at an unknown abbreviation (S), or by eyecite
at `&`, a connective, a period abbreviation or a digit (E) — and the shapes the
widened repair must NOT absorb.

Census 2026-10-03: of 80 truncated names reaching the printed-caption check, 19
were the splitter (`Air All. Houston` cut at `All.`) and 47 eyecite stops the
existing repair never saw, because it fires only when eyecite's plaintiff BEGINS
with an abbreviation (`Consumer Fin. Prot. Bureau` came back as `Bureau`). Each
positive is a shape from that census; each negative is the prose the wider
trigger could otherwise swallow.
"""

from __future__ import annotations

import pytest

from beacon.extract import extract_citations, extract_claims, split_sentences


def _name(text: str) -> str | None:
    """The name on the LAST named citation — fixtures put the shape under test last."""
    cites = [c for c in extract_citations(text) if c.case_name]
    return cites[-1].case_name if cites else None


def _claim_name(text: str, key_fragment: str) -> str | None:
    for c in extract_claims(text):
        for a in c.cited_authorities:
            if key_fragment in a.citation:
                return a.case_name
    return None


def _plaintiff(name: str | None) -> str | None:
    return name.split(" v. ")[0] if name else None


# ------------------------------------------------------------- S: the splitter


@pytest.mark.xfail(strict=True, reason="needs S (the splitter learns by-need abbreviations), not landed: E alone was chosen; remove this marker if S lands")
def test_s_a_capitalised_by_need_abbreviation_is_not_a_sentence_end():
    t = "See Air All. Houston v. EPA, 906 F.3d 1049 (D.C. Cir. 2018)."
    assert len(split_sentences(t)) == 1, split_sentences(t)


def test_s_the_same_word_lowercase_still_ends_its_sentence():
    t = "They were denied relief, as were all. Smith v. Jones, 1 F.3d 2 (1st Cir. 2000)."
    assert len(split_sentences(t)) == 2, split_sentences(t)
    assert _claim_name(t, "1 F.3d 2") == "Smith v. Jones"


@pytest.mark.xfail(strict=True, reason="needs S (the splitter learns by-need abbreviations), not landed: E alone was chosen; remove this marker if S lands")
@pytest.mark.parametrize(
    "text, key, expected",
    [
        ("See Air All. Houston v. EPA, 906 F.3d 1049 (D.C. Cir. 2018).", "906 F.3d 1049", "Air All. Houston v. EPA"),
        ("See Ctr. for Biological Diversity v. U.S. Dep’t of Health & Hum. Servs., 1 F.4th 2 (9th Cir. 2021).", "1 F.4th 2", "Ctr. for Biological Diversity v. U.S. Dep’t of Health & Hum. Servs."),
        ("Am. C.R. Union v. Phila. City Comm’rs, 872 F.3d 175 (3d Cir. 2017).", "872 F.3d 175", "Am. C.R. Union v. Phila. City Comm’rs"),
    ],
)
def test_se_a_name_cut_by_the_splitter_comes_back_whole(text, key, expected):
    assert _claim_name(text, key) == expected


# ------------------------------------------------------------- E: positives


@pytest.mark.parametrize(
    "text, expected_plaintiff",
    [
        # `&` between name-shaped tokens
        ("See Pharmacy Rsch. & Manufacturers of Am. v. McClain, 95 F.4th 1136 (8th Cir. 2024).", "Pharmacy Rsch. & Manufacturers of Am."),
        # a period abbreviation eyecite stopped after
        ("See Consumer Fin. Prot. Bureau v. Ocwen Fin. Corp., 1 F.4th 2 (11th Cir. 2021).", "Consumer Fin. Prot. Bureau"),
        # a state form the splitter knows but `_name_shaped` did not
        ("See Cal. Rest. Ass’n v. City of Berkeley, 89 F.4th 1094 (9th Cir. 2024).", "Cal. Rest. Ass’n"),
        # a lowercase connective
        ("See ACLU of Nevada v. City of Las Vegas, 466 F.3d 784 (9th Cir. 2006).", "ACLU of Nevada"),
        # `the` directly after a connective
        ("See People for the Ethical Treatment of Animals v. Doe, 1 F.3d 2 (1st Cir. 2000).", "People for the Ethical Treatment of Animals"),
        # `in` directly after a period abbreviation
        ("See Trs. of Columbia Univ. in City of New York v. Symantec Corp., 811 F.3d 1359 (Fed. Cir. 2016).", "Trs. of Columbia Univ. in City of New York"),
        # `ex rel.` is not part of the party
        ("United States ex rel. Bd. of Educ. of Memphis City Schs. v. City of Memphis, 1 F.3d 2 (6th Cir. 2000).", "Bd. of Educ. of Memphis City Schs."),
        # a comma before a corporate suffix does not stop the walk
        ("See Mullins Coal Co., Inc. of Virginia v. Dir., Office of Workers’ Comp. Programs, 484 U.S. 135 (1987).", "Mullins Coal Co., Inc. of Virginia"),
        # `&` before a comma inside eyecite's own span: the full title comes back
        ("Comm. on Ways & Means, U.S. House of Representatives v. U.S. Dep’t of the Treasury, 45 F.4th 324 (D.C. Cir. 2022).", "Comm. on Ways & Means, U.S. House of Representatives"),
        # a digit between name-shaped tokens (`Loc. 7 Zone 1`)
        ("See Trs. of Sheet Metal Workers Loc. 7 Zone 1 Pension Fund v. Pro Servs., Inc., 1 F.4th 2 (7th Cir. 2021).", "Trs. of Sheet Metal Workers Loc. 7 Zone 1 Pension Fund"),
    ],
)
def test_e_a_plaintiff_cut_by_eyecite_is_read_back(text, expected_plaintiff):
    assert _plaintiff(_name(text)) == expected_plaintiff


# ------------------------------------------------------------- E: negatives


@pytest.mark.parametrize(
    "text",
    [
        # a state form after a lowercase prose word is the end of a phrase, not a party
        "The motion was filed in Wash. Smith v. Jones, 1 F.3d 2 (1st Cir. 2000).",
        # a court name before `in`
        "As the Court of Appeals in Smith v. Jones, 1 F.3d 2 (1st Cir. 2000), explained.",
        # a sentence-initial `In`
        "In Smith v. Jones, 1 F.3d 2 (1st Cir. 2000), the court held.",
        # a sentence-initial prose word before a connective
        "Pursuant to Smith v. Jones, 1 F.3d 2 (1st Cir. 2000), the claim fails.",
        "According to Smith v. Jones, 1 F.3d 2 (1st Cir. 2000), the claim fails.",
        "Contrary to Smith v. Jones, 1 F.3d 2 (1st Cir. 2000), the claim fails.",
        "Due to Smith v. Jones, 1 F.3d 2 (1st Cir. 2000), the claim fails.",
        "Except for Smith v. Jones, 1 F.3d 2 (1st Cir. 2000), no court has held so.",
        "Reliance on Smith v. Jones, 1 F.3d 2 (1st Cir. 2000), is misplaced.",
        # the same words after a sentence end inside one text
        "The court disagreed. Pursuant to Smith v. Jones, 1 F.3d 2 (1st Cir. 2000), the claim fails.",
    ],
)
def test_e_prose_before_the_name_is_never_a_party(text):
    assert _name(text) == "Smith v. Jones"


@pytest.mark.xfail(strict=True, reason="pre-existing: eyecite's OWN plaintiff span takes the prose word; the widened walk never runs here")
@pytest.mark.parametrize(
    "text",
    [
        "Because of Smith v. Jones, 1 F.3d 2 (1st Cir. 2000), the claim fails.",
        "Instead of Smith v. Jones, 1 F.3d 2 (1st Cir. 2000), the court applied another rule.",
    ],
)
def test_eyecite_own_span_takes_a_sentence_initial_word_before_of(text):
    assert _name(text) == "Smith v. Jones"


def test_e_an_all_caps_word_is_not_trimmed_as_a_connective():
    """`LA` is a party word, not the Spanish `la` (census rows 67, 72)."""
    assert _plaintiff(_name("See LA All. for Hum. Rts. v. County of Los Angeles, 1 F.4th 2 (9th Cir. 2021).")) == "LA All. for Hum. Rts."


def test_e_a_reporter_volume_is_not_a_party_word():
    """`Anderson 407 U.S.` (census row 81): a number before a reporter is a citation volume."""
    name = _name("as held in Anderson 407 U.S. v. Liberty Lobby, Inc., 477 U.S. 242 (1986).")
    assert name is None or "407" not in name


def test_e_a_citation_signal_stops_the_walk():
    assert _name("See, e.g., Nye & Nissan v. United States, 336 U.S. 613 (1949).") == "Nye & Nissan v. United States"


def test_e_leaves_eyecites_own_leading_the_alone():
    """The walk drops a `The` it collects; a `The` inside eyecite's own span is not the repair's to change."""
    assert _name("See The Wilderness Soc. v. Norton, 434 F.3d 584 (D.C. Cir. 2006).") == "The Wilderness Soc. v. Norton"


@pytest.mark.xfail(strict=True, reason="pre-existing: base's walk crosses `Smith,`; E keeps base's run whole (containment), so this stays a base limitation")
def test_e_a_comma_before_a_non_suffix_stops_the_walk():
    """An earlier party ending in a comma is not absorbed into the next name."""
    assert _name("As held in Smith, Hosp. Corp. v. Jones, 100 F.3d 1 (1st Cir. 1996).") == "Hosp. Corp. v. Jones"


@pytest.mark.xfail(strict=True, reason="registered cost: a pleading line number between name-shaped tokens is kept, as `Loc. 7 Zone 1` needs")
def test_e_a_pleading_line_number_inside_a_name_is_not_removed():
    assert _name("quoting Branch 8 Ministries v. Rossotti, 211 F.3d 137 (D.C. Cir. 2000).") == "Branch Ministries v. Rossotti"


def test_a_name_without_the_shape_is_byte_identical():
    for t, expected in [
        ("As in Smith v. Jones, 542 U.S. 88 (2004), the Court considered it.", "Smith v. Jones"),
        ("See Nat'l Lime Ass'n v. EPA, 627 F.2d 416 (D.C. Cir. 1980).", "Nat'l Lime Ass'n v. EPA"),
        ("See Brown v. Board of Education, 347 U.S. 483 (1954).", "Brown v. Board of Education"),
    ]:
        assert _name(t) == expected


# ----------------------------------------- E never cuts what base's walk kept
#
# 2026-10-03: E shortened 57 names that base had whole. Two causes, one property.
# 38 crossed a comma-ended token (`Sears,`), and 19 stopped at `of`/`for` or dropped
# `Matter of`. In every one, eyecite's own plaintiff was the cut form (`Co.`, `Am.`,
# `Serv.`) and BASE's walk-back read the rest back. The property: whenever base's
# walk fires, E's run ends with base's run, so E can only add words in front of what
# base kept.


@pytest.mark.parametrize(
    "text, expected",
    [
        ("The court agreed. See Sears, Roebuck & Co. v. Commissioner, 972 F.2d 858, 860 (7th Cir. 1992).", "Sears, Roebuck & Co. v. Commissioner"),
        ("The court agreed. Goldman, Sachs & Co. v. City of Reno, 747 F.3d 733 (9th Cir. 2014).", "Goldman, Sachs & Co. v. City of Reno"),
        ("The court agreed. Blinder, Robinson & Co. v. SEC, 837 F.2d 1099 (D.C. Cir. 1988).", "Blinder, Robinson & Co. v. SEC"),
        ("The court agreed. Weinstock, Lubin & Co. v. Marks, 42 P. 142 (Cal. 1895).", "Weinstock, Lubin & Co. v. Marks"),
        ("The court agreed. Ben Ezra, Weinstein, & Co. v. Am. Online Inc., 206 F.3d 980 (10th Cir. 2000).", "Ben Ezra, Weinstein, & Co. v. Am. Online Inc."),
        ("The court agreed. Am. Fed’n of State, Cnty. & Mun. Emps., AFL-CIO v. Quinn, 680 F.3d 875 (7th Cir. 2012).", "Am. Fed’n of State, Cnty. & Mun. Emps., AFL-CIO v. Quinn"),
        ("The court agreed. Int’l Union, United Mine Workers of Am. v. Fed. Mine Safety & Health Admin., 920 F.2d 960 (D.C. Cir. 1990).", "Int’l Union, United Mine Workers of Am. v. Fed. Mine Safety & Health Admin."),
    ],
)
def test_e_a_comma_inside_a_name_base_read_back_is_kept(text, expected):
    assert _name(text) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("The court agreed. Dep’t of Agric. Rural Dev. Rural Hous. Serv. v. Kirtz, 601 U.S. 42 (2024).", "Dep’t of Agric. Rural Dev. Rural Hous. Serv. v. Kirtz"),
        ("The court agreed. Airlines for Am. v. Dep’t of Transp., 127 F.4th 563 (D.C. Cir. 2025).", "Airlines for Am. v. Dep’t of Transp."),
        ("The court agreed. Voting for Am., Inc. v. Steen, 732 F.3d 382 (5th Cir. 2013).", "Voting for Am., Inc. v. Steen"),
        ("The court agreed. Matter of Tall Trees Constr. Corp. v. Zoning Bd. of Appeals of Town of Huntington, 97 N.Y.2d 86 (2001).", "Matter of Tall Trees Constr. Corp. v. Zoning Bd. of Appeals of Town of Huntington"),
    ],
)
def test_e_of_or_for_inside_a_name_base_read_back_is_kept(text, expected):
    assert _name(text) == expected
