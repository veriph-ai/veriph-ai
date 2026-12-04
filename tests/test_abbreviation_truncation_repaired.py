"""Party names cut at a capitalised abbreviation — repaired, one fixture per shape.

Round two (2026-09-02) measured ~110 of the 277 appellate name false flags as
this family: eyecite's backward scan stops at `Hosp.` / `Env’t` / `Ltd.`, and the
sentence splitter cut `Burge v. Fid. Bond & Mortg. Co.` at `Fid.` so the next
fragment inherited `Burge v. Fid`. Each fixture below is a shape from that set,
with its negative: the same mechanism must NOT absorb the previous sentence,
page furniture, or a citation signal. Eval corpus: 24 of 782 names recovered,
0 lost, 0 over-run. The 277 round-two false flags: 84 now clear with the comparison untouched; 0 of 400 sampled correct-and-cleared pairs would newly flag.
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


# ------------------------------------------------------------- plaintiff read back


@pytest.mark.parametrize(
    "text, expected",
    [
        ("In West Virginia University Hosp. v. Casey, 499 U.S. 83 (1991), the Court held otherwise.", "West Virginia University Hosp. v. Casey"),
        ("see generally Tampa Elec. Co. v. Nashville Coal Co., 365 U.S. 320 (1961).", "Tampa Elec. Co. v. Nashville Coal Co."),
        ("See Competitive Enter. Inst. v. United States Dep’t of Transp., 863 F.3d 911 (D.C. Cir. 2017).", "Competitive Enter. Inst. v. United States Dep’t of Transp."),
        ("fair market value. See M.P.M. Enters. v.\nGilbert, 731 A.2d 790 (Del. 1999).", "M.P.M. Enters. v. Gilbert"),  # initialism before the abbreviation
        ("Pacito v. Trump, 169 F.4th 895 (2026); Alaska Cntr. for Env’t v.\nBrowner, 20 F.3d 981 (9th Cir. 1994).", "Alaska Cntr. for Env’t v. Browner"),  # `Cntr.` unknown to the table, vowel-less
    ],
)
def test_a_plaintiff_cut_to_its_abbreviation_is_read_back(text, expected):
    assert _name(text) == expected


def test_the_walk_stops_at_the_previous_sentence_and_at_page_furniture():
    # `Casey.` has vowels and is not an abbreviation: it ends the previous sentence.
    # (The `of` eyecite drops from the opening of its span is put back since the
    # widened repair, 2026-10-03: `Hosp. Corp. of Am.` as printed.)
    assert _name("As in Casey. Hosp. Corp. of Am. v. Smith, 100 F.3d 1 (1st Cir. 1996).") == "Hosp. Corp. of Am. v. Smith"
    # a table-of-authorities heading is never a party
    assert _name("TABLE OF AUTHORITIES\nCases\nAlaska Cntr. for the Env’t v. Browner, 20 F.3d 981 (9th Cir. 1994)").startswith("Alaska Cntr.")
    # a lowercase prose word stops it
    assert _name("the court held otherwise. Hosp. Corp. v. Smith, 100 F.3d 1 (1st Cir. 1996).") == "Hosp. Corp. v. Smith"


def test_a_leading_citation_signal_is_never_a_party():
    assert _name("Compare Thompson v. Metro. Multi-List, Inc., 934 F.2d 1566 (11th Cir. 1991).") == "Thompson v. Metro. Multi-List, Inc."
    assert _name("See, e.g., Sutton\nv. Metro. Gov’t of Nashville, 700 F.3d 865 (6th Cir. 2012).") == "Sutton v. Metro. Gov’t of Nashville"


# ------------------------------------------------------------- the splitter


def test_the_splitter_does_not_cut_at_a_capitalised_abbreviation_but_does_at_a_word():
    t = "See Burge v. Fid. Bond & Mortg. Co., 648 A.2d 414 (Del. 1994). The engine came to rest. It was found."
    assert split_sentences(t) == [
        "See Burge v. Fid. Bond & Mortg. Co., 648 A.2d 414 (Del. 1994).",
        "The engine came to rest.",
        "It was found.",
    ]


@pytest.mark.parametrize(
    "text, key, expected",
    [
        ("See Burge v. Fid. Bond & Mortg. Co., 648 A.2d 414, 419 (Del. 1994).", "648 A.2d 414", "Burge v. Fid. Bond & Mortg. Co."),
        ("Thompson v. Metro. Multi-List, Inc., 934 F.2d 1566, 1578 n.9 (11th Cir. 1991).", "934 F.2d 1566", "Thompson v. Metro. Multi-List, Inc."),
        ("Syverson v. Int’l Bus. Machs. Corp., 472 F.3d 1072 (9th Cir. 2007).", "472 F.3d 1072", "Syverson v. Int’l Bus. Machs. Corp."),
    ],
)
def test_a_defendant_is_no_longer_severed_at_its_abbreviation(text, key, expected):
    """Through the claim pipeline, which is where the severed fragment used to
    inherit `Burge v. Fid` from the previous sentence."""
    assert _claim_name(text, key) == expected


def test_a_name_without_the_shape_is_byte_identical():
    for t, expected in [
        ("As in Smith v. Jones, 542 U.S. 88 (2004), the Court considered it.", "Smith v. Jones"),
        ("See Nat'l Lime Ass'n v. EPA, 627 F.2d 416 (D.C. Cir. 1980).", "Nat'l Lime Ass'n v. EPA"),
    ]:
        assert _name(t) == expected
