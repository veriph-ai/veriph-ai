"""Every law or rule citation Beacon does not check gets a visible NOT CHECKED finding.

A count on the dev briefs: Fed. Reg., Pub. L., U.S.C.A., U.S.C.S. and
state-code citations were never extracted, so they produced NO finding, and a reader
could not tell them from a citation that passed (rule 1). U.S.C.
and C.F.R. still go to the existence check. No checking is added here.
"""

from __future__ import annotations

import pytest

from beacon.coverage import COVERAGE, CoverageStatus
from beacon.deterministic_eyecite import get_citations
from beacon.extract import extract_law_citations, law_citation_kind
from beacon.schema import Determination
from test_statute_existence import _law, index_dir, ix, no_network  # noqa: F401  (fixtures)

#: (citation as written in the brief, the type its finding must name)
SILENT_TYPES = [
    ("85 Fed. Reg. 12,345", "Federal Register notice (Fed. Reg.)"),
    ("88 FR 1234", "Federal Register notice (Fed. Reg.)"),
    ("Pub. L. No. 111-148", "public law (Pub. L.)"),
    ("42 U.S.C.A. § 1983", "annotated federal statute (U.S.C.A. or U.S.C.S.)"),
    ("42 U.S.C.S. § 1983", "annotated federal statute (U.S.C.A. or U.S.C.S.)"),
    ("Cal. Civ. Code § 1542", "code or rule"),
    ("Tex. Penal Code Ann. § 22.01", "code or rule"),
]

BRIEF = (
    "Plaintiff sues under 42 U.S.C. § 1983 and 29 C.F.R. § 1910.1200(b)(1); see also "
    "85 Fed. Reg. 12,345 (Mar. 3, 2020); Pub. L. No. 111-148, 124 Stat. 119; "
    "42 U.S.C.A. § 1983; 42 U.S.C.S. § 1983; Cal. Civ. Code § 1542; "
    "Tex. Penal Code Ann. § 22.01; Fed. R. Civ. P. 12(b)(6). "
    "Brown v. Board of Education, 347 U.S. 483 (1954)."
)


@pytest.mark.parametrize("statutes", ["none", "index"])
@pytest.mark.parametrize("citation,kind", SILENT_TYPES)
async def test_each_silent_type_is_reported_NOT_CHECKED(tmp_path, ix, statutes, citation, kind):
    """With or without the statute index: none of these is a form the check reads."""
    _, f = await _law(tmp_path, ix if statutes == "index" else None, f"See {citation}.")
    assert citation in f, f"{citation} produced no finding at all"
    finding = f[citation]
    assert finding.determination is Determination.UNVERIFIED and finding.reached is False
    assert finding.summary == f"{citation} was NOT CHECKED"
    assert kind in finding.basis


@pytest.mark.parametrize("citation", ["42 U.S.C. § 1983", "29 C.F.R. § 1910.1200(b)(1)"])
async def test_USC_and_CFR_still_go_to_the_existence_check(tmp_path, ix, citation):
    _, f = await _law(tmp_path, ix, BRIEF)
    assert f[citation].determination is Determination.VERIFIED
    assert f[citation].checked_against


async def test_an_annotated_code_is_not_existence_checked_as_USC(tmp_path, ix):
    """42/1983 is in the test index, so a U.S.C.A. cite read as U.S.C. would VERIFY.
    It must not: that would be new checking, and on a form the parser does not read."""
    _, f = await _law(tmp_path, ix, "See 42 U.S.C.A. § 1983.")
    assert f["42 U.S.C.A. § 1983"].determination is Determination.UNVERIFIED
    assert not f["42 U.S.C.A. § 1983"].checked_against


async def test_session_law_and_rule_keep_their_findings(tmp_path, ix):
    """The Pub. L. cite swallows the next volume in eyecite; the Stat. cite after it
    must still be reported, and the rule too."""
    _, f = await _law(tmp_path, ix, BRIEF)
    for c in ("124 Stat. 119", "Fed. R. Civ. P. 12(b)(6)", "Pub. L. No. 111-148"):
        assert f[c].summary == f"{c} was NOT CHECKED"


def test_every_law_citation_eyecite_recognizes_is_extracted():
    """The completeness half: a type eyecite recognizes but extraction drops is the
    original defect. Each eyecite FullLawCitation must start inside an extracted cite."""
    spans = [
        (BRIEF.index(a.citation), BRIEF.index(a.citation) + len(a.citation))
        for a in extract_law_citations(BRIEF)
    ]
    law = [c for c in get_citations(BRIEF) if type(c).__name__ == "FullLawCitation"]
    assert len(law) >= len(SILENT_TYPES)  # positive control: eyecite did recognize them
    for c in law:
        assert any(a <= c.span()[0] < b for a, b in spans), c.matched_text()


@pytest.mark.parametrize("text", ["", "   \n"])
def test_empty_text_extracts_nothing_and_does_not_raise(text):
    """eyecite raises on empty text; a document with nothing in it is still a document."""
    assert extract_law_citations(text) == []


@pytest.mark.parametrize(
    "case", ["347 U.S. 483", "172 F.3d 867", "123 F.R.D. 456", "123 FRD 456", "88 F. Supp. 2d 12"]
)
def test_case_citations_are_not_diverted(case):
    """A kind on a case cite turns it into a coverage gap in courtlistener.resolve.
    F.R.D. is the near miss for the FR branch."""
    assert all(a.citation != "347 U.S. 483" for a in extract_law_citations(BRIEF))
    assert law_citation_kind(case) is None


#: ⚠️ The residue the coverage row names. Each example must be in the sentence AND
#: still produce no finding: the sentence cannot lose one, and extraction cannot start
#: reading one, without a failure here.
UNRECOGNIZED = ["735 ILCS 5/2-619", "Mass. Gen. Laws ch. 93A", "N.J. Stat. Ann. § 2A:15-5.1"]


@pytest.mark.parametrize("citation", UNRECOGNIZED)
def test_each_unrecognized_example_is_named_and_still_produces_no_finding(citation):
    [row] = [c for c in COVERAGE if c.subject == "Statutes, regulations and court rules"]
    assert citation in row.statement
    assert extract_law_citations(f"See {citation}.") == []


@pytest.mark.parametrize(
    "citation,kind",
    [
        ("42 USC 1983", "federal statute (U.S.C.)"),
        ("29 CFR 1910.1200", "federal regulation (C.F.R.)"),
    ],
)
async def test_USC_and_CFR_without_periods_are_named_as_such(tmp_path, ix, citation, kind):
    """Both were named "court rule". The existence check already read them, so this
    changes the NOT CHECKED wording only, and the check still reaches them."""
    assert law_citation_kind(citation) == kind
    _, f = await _law(tmp_path, None, f"See {citation}.")
    assert kind in f[citation].basis
    _, f = await _law(tmp_path, ix, f"See {citation}.")
    assert f[citation].checked_against


def test_coverage_row_names_the_checked_and_unchecked_types():
    [row] = [c for c in COVERAGE if c.subject == "Statutes, regulations and court rules"]
    assert row.status is CoverageStatus.PARTIAL
    s = row.statement
    assert "case law only" not in s
    assert "U.S.C. and C.F.R. citations are existence-checked" in s
    for t in ("Stat.", "Pub. L.", "Fed. Reg. or FR", "U.S.C.A.", "U.S.C.S.", "state codes", "Federal Rules"):
        assert t in s, t
    assert "not evidence that it was checked" in s
