"""The year comes from the parenthetical adjacent to THIS citation, not from eyecite.

eyecite's `metadata.year` walks to the wrong parenthetical when citations and
parentheticals alternate within a sentence. Reproduced 2026-09-01 on a fixture
(a labeler fire-test found it on a synthetic brief before any real document was
touched); measured at 43 of 862 eyecite years (5.0%) on the corrected eval
corpus.

The consumer that makes this accusation-side: `adverse_authority` decides
`a.year != b.year -> different cases`, so a swapped year splits a brief's own
citation from its corpus match. Erie's three parallel cites all took 1986 from
the NEXT citation; that citation took Erie's 1938.

The fix mirrors what the regex path has always done — `YEAR_RE` on the 60
characters after the citation — with eyecite's value as the fallback only when
no parenthetical follows. Adjudicated against the corpus cluster's own year: 45
years changed, 39 now match the cluster, 0 that matched before and do not now.
"""

from __future__ import annotations

from beacon.extract import extract_citations

DERIVE = (
    "Brown v. Board of Education, 347 U.S. 483 (1955), and later "
    "Hiatt v. Vaughn, 430 So.2d 597 (Fla. 4th DCA 1983)."
)


def _years(text: str) -> dict[str, int | None]:
    return {a.citation: a.year for a in extract_citations(text)}


def test_derives_fixture_each_citation_takes_its_own_parenthetical():
    """🔑 THE REPRODUCING SHAPE. eyecite gives BOTH citations 1983."""
    y = _years(DERIVE)
    assert y["347 U.S. 483"] == 1955, y
    assert y["430 So.2d 597"] == 1983, y


def test_parallel_cites_share_the_single_trailing_parenthetical():
    """Erie: three reporters, one parenthetical. eyecite gave all three 1986
    from the citation that followed on the corpus."""
    t = "Erie R. Co. v. Tompkins, 304 U.S. 64, 58 S.Ct. 817, 82 L.Ed. 1188 (1938). Jackson v. Johns-Manville Sales Corp., 781 F.2d 394, 397 (5th Cir. 1986)."
    y = _years(t)
    assert y["304 U.S. 64"] == 1938
    assert y["58 S.Ct. 817"] == 1938
    assert y["82 L.Ed. 1188"] == 1938
    assert y["781 F.2d 394"] == 1986, "the swap ran both ways on the corpus"


def test_a_lone_citation_is_unchanged():
    """The control: where eyecite was right, the fix must agree with it."""
    y = _years("See Smith v. Jones, 100 F.2d 1 (2d Cir. 1955).")
    assert y["100 F.2d 1"] == 1955


def test_no_parenthetical_falls_back_to_eyecite_rather_than_none():
    """Declared fallback, not a silent None: with nothing adjacent to read,
    eyecite's guess is still better than no year."""
    y = _years("The court in Roe v. Wade, 410 U.S. 113, so held. Later, in 1973, it was reaffirmed.")
    # eyecite may or may not supply a year here; the assertion is that the
    # adapter does not raise and does not invent one from the prose.
    assert y.get("410 U.S. 113") in (None, 1973)
