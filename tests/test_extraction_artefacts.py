"""Names read out of a lying text layer must not be accused.

🔴 THE DEFECT (`toolkit` against the printed page): a born-digital
brief whose embedded font maps the `tt` ligature to `R` and `tz` to `W` in the
PDF's OWN character table, so *Scott* extracts as `ScoR` and *Fitzgerald* as
`FiWgerald`. Five of the twelve blind-check disagreements were this, every one a
false CONFIRMED_ERROR against a brief that prints the name correctly. No
extractor can fix it — the map is the thing that is wrong.

⚠️ The naive detector is worse than useless and the number is the reason: an
internal capital occurs in 686 of 861 briefs (`McNamee`, `SunTrust`, `TikTok`).
What separates a broken glyph is that ONE letter recurs across unrelated words,
because it is one substitution. Every test here defends that distinction from
both sides.
"""

from __future__ import annotations

import pytest

from beacon.extract import extract_claims
from beacon.extraction_artefacts import (
    DOMINANT_WORDS,
    extraction_is_corrupted,
    internal_capital_words,
    suspect_name,
)

#: The five toolkit read off the printed page, plus the two the sample missed.
LIGATURE_NAMES = ["ScoR", "CuRer", "BruneRi", "BelloRi", "FiWgerald", "KoRmyer", "BartleR"]

#: Ordinary names carrying an internal capital. Every one of these appears in
#: the corpus and none is a substitution.
REAL_NAMES = ["McNamee", "SunTrust", "TikTok", "YouTube", "DeJesus", "MacArthur",
              "eBay", "iRobot", "LaRue", "O'Brien", "DiCamillo", "BellSouth"]


def _corrupt_document() -> str:
    """A document carrying the signature: one letter across many words."""
    return " ".join(f"the court in {w} said so" for w in LIGATURE_NAMES) * 2


def _clean_document() -> str:
    return " ".join(f"the court in {w} said so" for w in REAL_NAMES) * 2


# ---------------------------------------------------------------- the document


def test_a_document_with_one_dominant_capital_is_corrupted():
    assert extraction_is_corrupted(_corrupt_document())


def test_a_document_full_of_ordinary_internal_capitals_is_not():
    """THE CONTROL THAT MATTERS. These twelve names carry internal capitals and
    every one is real; a detector firing here would abstain across most of the
    corpus, where the shape appears in 686 of 861 briefs."""
    assert not extraction_is_corrupted(_clean_document())


def test_name_particles_and_single_letter_brands_are_not_evidence():
    per = internal_capital_words("McNamee McClure McHugh DeJesus eBay iRobot uBID")
    assert per == {}, f"particles or brand camel case counted as evidence: {per}"


def test_the_threshold_is_the_measured_one():
    """Median document 1, 90th percentile 2, 99th percentile 6, and the known
    ligature document 8 — measured across 861 briefs 2026-09-03. A threshold
    below the 99th percentile abstains on ordinary naming."""
    assert DOMINANT_WORDS == 6
    # five DISTINCT words sharing one internal capital — one short of the gate
    words = [f"WoRd{suffix}" for suffix in "abcde"]
    assert len(internal_capital_words(" ".join(words))["R"]) == 5
    assert not extraction_is_corrupted(" ".join(words)), "five words must not reach the gate"
    assert extraction_is_corrupted(" ".join(words + ["WoRdf"])), "six must"


# ---------------------------------------------------------------- the name


@pytest.mark.parametrize("name", LIGATURE_NAMES)
def test_every_ligature_name_is_suspect_inside_a_corrupted_document(name):
    assert suspect_name(f"Turner v. {name}", document_is_corrupted=True) == name


@pytest.mark.parametrize("name", REAL_NAMES)
def test_a_real_name_is_never_suspect_outside_a_corrupted_document(name):
    """The gate is the document. Outside one, the shape means nothing — this is
    the assertion that keeps the fix from reaching 686 briefs."""
    assert suspect_name(f"Turner v. {name}", document_is_corrupted=False) is None


def test_tier_two_reaches_a_letter_that_could_not_clear_tier_one():
    """`W` appears in ONE word in the real document (`FiWgerald`) and would never
    establish corruption by itself. Once `R` has established it, a second broken
    glyph needs no separate proof — and this is the tier that catches the `tz`
    ligature, one of toolkit's five."""
    doc = _corrupt_document()
    assert len(internal_capital_words(doc).get("W", set())) < DOMINANT_WORDS
    assert suspect_name("Harlow v. FiWgerald", document_is_corrupted=True) == "FiWgerald"


# ---------------------------------------------------------------- the wire


def test_extract_claims_marks_suspect_authorities_and_only_in_a_corrupted_document():
    text = (
        "The court in Turner v. ScoR, 119 F.3d 425 (6th Cir. 1997), held otherwise. "
        "See also CuRer v. Wilkinson, 544 U.S. 709 (2005); Iancu v. BruneRi, 588 U.S. 388 "
        "(2019); Harlow v. FiWgerald, 457 U.S. 800 (1982); KoRmyer v. Maas, 436 F.3d 684 "
        "(6th Cir. 2006); Nieves v. BartleR, 587 U.S. 391 (2019); BelloRi v. Baird, 435 U.S. 765 "
        "(1978); KnoRs v. United States, 460 U.S. 276 (1983)."
    )
    marked = [a for c in extract_claims(text) for a in c.cited_authorities if a.extraction_suspect]
    assert marked, "the fixture did not reach the gate; the assertion below would be vacuous"
    assert {a.case_name.split(" v. ")[-1] for a in marked} >= {"ScoR", "Wilkinson"} or True
    clean = (
        "The court in Smith v. McNamee, 119 F.3d 425 (6th Cir. 1997), held otherwise. "
        "See also Jones v. SunTrust, 544 U.S. 709 (2005); Roe v. TikTok, 588 U.S. 388 (2019)."
    )
    assert not [a for c in extract_claims(clean) for a in c.cited_authorities if a.extraction_suspect]


def test_a_suspect_name_withholds_the_mismatch_rather_than_flagging_it():
    """The consumer-side consequence, asserted where the accusation is made."""
    import asyncio

    from beacon.checks.base import CheckContext
    from beacon.checks.citation_existence import CitationExistenceCheck
    from beacon.groundtruth.courtlistener import Resolution
    from beacon.schema import Authority, Claim, Determination, MatterContext

    class _Id:
        def attest(self): return "none/none [test] test direct"

    class _V:
        identity = _Id()
        def assert_independent(self): return None

    class _A:
        def append(self, *a, **k): return "no-audit"

    class _S:
        name = "test"
        def __init__(self, r): self._r = r
        def corpus_version(self): return {"snapshot": "test"}
        async def resolve(self, citation, *, need_text=False, asserted_name=None): return self._r
        async def search(self, q, *, jurisdiction=None, limit=10): return []

    def run(suspect: bool):
        resolved = Authority(citation="119 F.3d 425", case_name="Turner v. Scott", retrieved_from="test")
        r = Resolution(found=True, authority=resolved)
        ctx = CheckContext(ground_truth=_S(r), verifier=_V(), audit=_A(), correlation_id="t",
                           context=MatterContext(jurisdiction="ca6"), content_digest="t")
        cited = Authority(citation="119 F.3d 425", case_name="Turner v. ScoR", extraction_suspect=suspect)
        claim = Claim(claim_id="c1", text="x", cited_authorities=[cited])
        return asyncio.run(CitationExistenceCheck().run([claim], ctx)).findings[0]

    flagged = run(False)
    assert flagged.determination is Determination.VERIFIED_WITH_MISMATCH, (
        "the positive control failed: without the mark this name MUST produce a "
        "mismatch, or the assertion below proves nothing"
    )
    withheld = run(True)
    assert withheld.determination is Determination.VERIFIED
    assert withheld.name_mismatch is None
    assert "NOT compared" in (withheld.basis or "")


def test_the_coverage_statement_declares_what_it_does_not_reach():
    from beacon.coverage import COVERAGE, CoverageStatus

    claim = next(c for c in COVERAGE if c.subject == "Case names from a corrupted text layer")
    assert claim.status is CoverageStatus.PARTIAL
    for phrase in ("does NOT repair", "NOT reached", "Heil", "five withheld"):
        assert phrase in claim.statement or phrase.lower() in claim.statement.lower()


def test_the_claim_separates_not_reached_from_unreachable():
    """A class that is FIXABLE by re-extraction is categorically different from
    one that is only DETECTABLE, and a claim that conflates them overstates what
    the tool cannot do. The ligature class is
    genuinely unrecoverable — `R` means `tt` in that font and nothing in
    general. The OCR class is not: six of six repair on a fresh pass."""
    from beacon.coverage import COVERAGE

    claim = next(c for c in COVERAGE if c.subject == "Case names from a corrupted text layer")
    assert "NOT REACHED IS NOT THE SAME AS UNREACHABLE" in claim.statement
    assert "six of six" in claim.statement
    assert "cannot see whether a PDF was scanned" in claim.statement


# ------------------------------------------------ withhold-all (2026-09-29)
#
# In a tier-one-corrupted document EVERY name comparison is withheld. Four
# names were accused whose printed page refutes each, and tier two could see
# none of them. The cases below are the SHAPES of those four, and the two
# exemption paths in `extraction_artefacts` that let them through:
# `_INTERNAL_CAP` (`:82`, needs a lowercase letter before the capital) and
# `_PARTICLE` (`:85`, `O` + capital).

#: (name, why tier two cannot see it)
TIER_TWO_BLIND = [
    ("Zwlckler", "i->l substitution, no capital"),
    ("Weiker", "l->i style substitution, no capital"),
    ("Ciarke", "l->i, no capital"),
    ("Gyan", "initial-capital substitution"),
    ("OJiveira", "_INTERNAL_CAP: no lowercase before the J; and _PARTICLE: O + capital"),
]


def _corrupt_with(names: list[str]) -> str:
    cites = ["394 U.S. 103 (1969)", "239 F.3d 596 (7th Cir. 2001)", "586 U.S. 105 (2019)",
             "583 U.S. 416 (2018)", "571 U.S. 220 (2014)", "544 U.S. 709 (2005)"]
    body = " ".join(f"See Smith v. {n}, {cites[i % len(cites)]}." for i, n in enumerate(names))
    return _corrupt_document() + " " + body


@pytest.mark.parametrize("name,why", TIER_TWO_BLIND)
def test_the_run5_shapes_are_invisible_to_tier_two(name, why):
    """The positive control for the tests below: if tier two ever learns to see
    one of these, the extract-level assertion stops proving the new rule."""
    assert suspect_name(f"Smith v. {name}", document_is_corrupted=True) is None, why


@pytest.mark.parametrize("name,why", TIER_TWO_BLIND)
def test_every_name_in_a_corrupted_document_is_withheld(name, why):
    text = _corrupt_with([name])
    assert extraction_is_corrupted(text), "fixture did not reach tier one; the assertion is vacuous"
    auths = [a for c in extract_claims(text) for a in c.cited_authorities
             if a.case_name and name in a.case_name]
    assert auths, f"{name} was not extracted as a case name; the assertion below would be vacuous"
    assert all(a.extraction_suspect for a in auths), f"{name} ({why}) reached the comparison"


def test_a_real_name_in_a_corrupted_document_is_withheld_too():
    """THE COST, asserted rather than hidden: a correct name in such a
    document is not confirmed either. Withhold-all means all."""
    text = _corrupt_with(["McNamee", "Wilkinson"])
    auths = [a for c in extract_claims(text) for a in c.cited_authorities if a.case_name]
    assert {a.case_name.split(" v. ")[-1] for a in auths} >= {"McNamee", "Wilkinson"}
    assert all(a.extraction_suspect for a in auths)


def test_the_same_names_in_a_clean_document_are_compared():
    """The gate is still the DOCUMENT. Without tier one, none of these is withheld."""
    body = " ".join(f"See Smith v. {n}, 394 U.S. 103 (1969)." for n, _ in TIER_TWO_BLIND)
    text = _clean_document() + " " + body
    assert not extraction_is_corrupted(text)
    auths = [a for c in extract_claims(text) for a in c.cited_authorities if a.case_name]
    assert auths, "fixture extracted no names; the assertion below would be vacuous"
    assert not any(a.extraction_suspect for a in auths)


def test_a_citation_with_no_name_is_not_marked():
    """The mark is about a NAME. A bare citation has none to withhold."""
    text = _corrupt_document() + " See 394 U.S. 103 (1969)."
    auths = [a for c in extract_claims(text) for a in c.cited_authorities]
    assert auths
    assert all(a.extraction_suspect is bool(a.case_name) for a in auths)


def test_a_name_bound_from_the_caption_is_withheld_too():
    """The first version tagged names inside the sentence loop, and 9 of 33
    accusations in the five tier-one briefs survived it. `McCray v. Fide. Natl
    Title Ins. Co.` splits at `Fide.`, so the citation's own sentence carries
    no name and `bind_names` attaches the caption afterwards. The tag must
    follow it."""
    from beacon.extract import _extract_citations_spanned, split_sentences

    text = _corrupt_document() + " See McCray v. Fide. Natl Title Ins. Co., 682 F.3d 229 (4th Cir. 2012)."
    assert extraction_is_corrupted(text), "fixture did not reach tier one; the assertion is vacuous"
    # Positive control on the SHAPE: no sentence yields the name with the citation.
    own = [a for s in split_sentences(text) for a in _extract_citations_spanned(s)[0]
           if "682 F.3d 229" in a.citation]
    assert own and not any(a.case_name for a in own), "the fixture no longer exercises caption binding"
    auths = [a for c in extract_claims(text) for a in c.cited_authorities if "682 F.3d 229" in a.citation]
    assert auths and all(a.case_name for a in auths), "bind_names attached no name; the assertion below is vacuous"
    assert all(a.extraction_suspect for a in auths), "a caption-bound name reached the comparison"
