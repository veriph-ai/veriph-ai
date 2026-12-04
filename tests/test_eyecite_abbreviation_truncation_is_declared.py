"""eyecite behaviours Beacon DECLARES rather than fixes — the list.

Each behaviour below is real in eyecite, was reproduced on a fixture, and is
pinned as an absence: the test asserts the behaviour HAPPENS, so an upstream
fix or a local patch fails the suite and forces the coverage statement to move
in the same change. One class per section; they fail independently and say
which behaviour changed.

  1. capitalised-abbreviation truncation      (this file's original subject)
  2. party bleed across a sentence boundary   (added 2026-09-01, from a
                                               labeler fire-test)
  3. the REGEX fallback's pattern cuts a party at a Unicode dash or a comma
                                              (added 2026-09-01, predicted from
                                               a labeler; reach ZERO BY
                                               CONSTRUCTION — eyecite finds all
                                               125 of the regex's own reporters)
  4. no check verifies a citation's DATE      (not an eyecite behaviour; a
                                               Beacon absence, pinned here so
                                               the coverage statement cannot
                                               go stale on it)

Not on the list because they are FIXED, not declared: apostrophe-tail and
connective drops, repaired by signature in `_repair_eyecite_party`; and
eyecite's `year` walking to the wrong parenthetical, replaced by adjacent-text
extraction (`tests/test_eyecite_year_from_adjacent_parenthetical.py`) once the
reproducing shape was supplied — two citations in one sentence joined
by a clause — which three earlier fixtures had lacked.

── 1. eyecite loses a leading party on CLEAN text, and the suite now says so.

The extractor's adapter carried a comment — "cannot lose a leading party" —
that no test checked. It was false. Measured 2026-09-01 on 390 briefs after the
corpus's italic markers were stripped: 11 first parties still arrive as a bare
suffix, and 7 of those are eyecite's `_is_capitalized_abbreviation` reading a
capitalised abbreviation of five or more letters ending in a period as a
sentence end.

    see generally Tampa Elec. Co. v. Nashville Coal Co., 365 U.S. 320
                        ^^^^^ "Elec." — 5 letters, capitalised, period:
                              eyecite stops here and the plaintiff is "Co."

This is a DECLARED ABSENCE, pinned in the form the rest of this repo uses: the
test asserts the truncation HAPPENS. If eyecite fixes its heuristic upstream,
or someone patches it here, the assertion fails — which is the signal to update
the coverage statement in the same change rather than let it go stale.

Recovery by backward extension was measured and declined the same day: a
structural stop rule recovers 9 of 11, and 3 of the 9 over-extend past a real
sentence boundary in a way token overlap masks. The rule cannot tell
`Amendment.` from `Const.`, which is the exact failure eyecite already has.
The name check treats the truncated side as unreadable and withholds the
accusation, so the case is SAFE today — it is not CONFIRMED.
"""

from __future__ import annotations

import pytest

from beacon.extract import extract_citations
from beacon.names import both_sides_readable, party_tokens

CLEAN = "see generally Tampa Elec. Co. v. Nashville Coal Co., 365 U.S. 320 (1961)."
# 🔑 FLIPPED 2026-09-02: the truncation this section pinned as PRESENT is now
# repaired (tests/test_abbreviation_truncation_repaired.py). What survives here
# is the consumer-side safety: a caption whose one side is unreadable cannot
# confirm an identity.


def test_the_truncated_side_is_safe_not_confirmed():
    """The consequence, asserted at the consumer: this caption cannot confirm
    an identity, so an accusation against it is withheld rather than made."""
    assert not both_sides_readable(
        "Co. v. Nashville Coal Co.", "Tampa Electric Co. v. Nashville Coal Co."
    )


# ── 2. THE PARTY BLEED ACROSS A SENTENCE BOUNDARY ───────────────────────────
#
# A bare citation with no name of its own inherits the PRECEDING citation's
# parties across a sentence boundary, and the adapter emits it:
#
#     See Roe v. Wade, 410 U.S. 113 (1973). Compare 505 U.S. 833 (1992).
#                                                    ^^^^^^^^^^^^^ eyecite: plaintiff='Roe',
#                                                                  defendant='Wade'
#
# Beacon then carries `Roe v. Wade` as the cited name for Casey's citation, and
# the name check would flag a mismatch against the corpus caption — a WARNING
# against a brief that cited correctly.
#
# ⚠️ The first draft of this section claimed it fires ONLY when the second
# citation carries no name. That was wrong, and a fixture said so within the
# hour: "…Glass Co., 311 U.S. 538 (1941). Gieg v. DRR, Inc., 407 F.3d 1038"
# gives the SECOND, fully-named citation plaintiff='' and defendant='Owens–
# Illinois Glass Co.' — the previous sentence's defendant. So the boundary of
# the behaviour is NOT "nameless second citation"; the corpus detector below
# (another citation in the gap AND a sentence boundary after it) covers both
# shapes, and it is that detector's zero that is relied on, not a rule about
# when the bleed happens.
#
# MEASURED 2026-09-01 on the corrected eval corpus: 0 of 799 eyecite-named
# citations. That zero is controlled — the detector (another citation inside
# this one's name gap AND a sentence boundary after it) fires on the fixture
# above and refuses a parallel cite, a parallel-plus-pin, an abbreviation-heavy
# single caption, and a semicolon continuation. Two earlier detectors were
# abandoned by adjudicating their hits: a bare sentence-boundary test flagged
# 44, almost all case-name abbreviations (`Cnty. Convention`); a bare
# other-citation-in-gap test flagged 36, almost all parallel citations
# (`304 U.S. 64, 58 S.Ct. 817`). Both would have rejected ~35 CORRECT names.
#
# So: DECLARED, not fixed. A fix with zero measured incidence is a change with
# no measured benefit and an unmeasured cost. If the corpus ever shows one, the
# detector above is the fix and it is list-free.

BLEED = "See Roe v. Wade, 410 U.S. 113 (1973). Compare 505 U.S. 833 (1992)."


def test_a_bare_citation_inherits_the_preceding_name_across_a_sentence():
    """🔑 THE PINNED ABSENCE. Passes today BECAUSE the bleed is present."""
    names = {a.citation: a.case_name for a in extract_citations(BLEED)}
    assert names.get("505 U.S. 833") == "Roe v. Wade", (
        f"got {names!r} — eyecite no longer bleeds the name across a sentence "
        "boundary. Update the CoverageClaim for party bleed in beacon.coverage "
        "in this same change"
    )


def test_the_bleed_fixture_is_not_vacuous():
    """Two citations, the first correctly named, the second carrying the FIRST's
    name — not merely any name, and not None."""
    auths = {a.citation: a.case_name for a in extract_citations(BLEED)}
    assert set(auths) == {"410 U.S. 113", "505 U.S. 833"}
    assert auths["410 U.S. 113"] == "Roe v. Wade"
    assert auths["505 U.S. 833"] == auths["410 U.S. 113"]


def test_a_partial_name_on_the_second_citation_yields_no_name_here():
    """ONE fixture where a partial name on the second citation does not bleed.
    ⚠️ Not a rule — a fully-named second citation CAN bleed (see the section
    comment). Kept because beacon requiring both parties is what makes this
    shape safe, and that requirement is worth pinning."""
    t = "Roe v. Wade, 410 U.S. 113 (1973). The court in Casey, 505 U.S. 833 (1992), reaffirmed."
    names = {a.citation: a.case_name for a in extract_citations(t)}
    assert names.get("505 U.S. 833") is None


def test_a_parallel_citation_sharing_the_name_is_NOT_a_bleed():
    """The shape the structural detector confused with a bleed on 36 corpus
    citations. Sharing the name here is correct."""
    t = "Erie R. Co. v. Tompkins, 304 U.S. 64, 58 S.Ct. 817 (1938)."
    names = {a.citation: a.case_name for a in extract_citations(t)}
    assert names.get("304 U.S. 64") == "Erie R. Co. v. Tompkins"
    assert names.get("58 S.Ct. 817") == "Erie R. Co. v. Tompkins"



# ── 3. THE REGEX FALLBACK CUTS AT A UNICODE DASH OR A COMMA ─────────────────
#
# CASE_NAME_RE's party character class has the ASCII hyphen and no U+2013, and
# has no comma, so on the fallback path 'Owens–Illinois Glass Co.' becomes
# 'Owens' and 'DRR, Inc.' becomes 'DRR'. Predicted from the analogous defence in
# a labeler; confirmed against the pattern directly.
#
# REACH, measured 2026-09-01 on the corrected eval corpus: 0 of 902 citations
# took their name from the regex path — eyecite named 782 and the rest were
# unnamed — so the exposure is real in the code and zero on this corpus. Both
# reproducing captions (records 240 and 271) extract correctly through
# eyecite, which skips commas and does not tokenise on the dash.
#
# Declared, not fixed: widening the class would be a leniency on a path that
# currently names nothing here, and a leniency is measured before it is wired.

def test_the_regex_fallback_pattern_cuts_at_an_en_dash():
    """🔑 Pinned absence on the PATTERN, since the path has no corpus reach."""
    from beacon.extract import CASE_NAME_RE
    m = list(CASE_NAME_RE.finditer("Vandembark v. Owens–Illinois Glass Co., 311 U.S. 538"))[-1]
    assert m.group(2) == "Owens", (
        f"got {m.group(2)!r} — the regex now handles U+2013; update the declared "
        "list and re-measure the fallback's reach"
    )


def test_the_regex_fallback_pattern_cuts_at_a_comma():
    from beacon.extract import CASE_NAME_RE
    m = list(CASE_NAME_RE.finditer("Gieg v. DRR, Inc., 407 F.3d 1038"))[-1]
    assert m.group(2) == "DRR"


def test_but_the_ascii_hyphen_is_fine():
    """The boundary of the behaviour: a real hyphen passes."""
    from beacon.extract import CASE_NAME_RE
    m = list(CASE_NAME_RE.finditer("Vandembark v. Owens-Illinois Glass Co., 311 U.S. 538"))[-1]
    assert m.group(2) == "Owens-Illinois Glass Co."


def test_eyecite_names_both_reproducing_captions_correctly():
    """The reason the exposure has zero reach: the primary path is unaffected.

    ⚠️ Two SEPARATE texts. The first draft put both captions in one two-
    sentence string and the second bled from the first — which is the section-2
    behaviour, not a dash or comma failure, and it is what corrected the
    over-claim about when the bleed fires."""
    a = {x.citation: x.case_name for x in extract_citations("Vandembark v. Owens–Illinois Glass Co., 311 U.S. 538 (1941).")}
    b = {x.citation: x.case_name for x in extract_citations("Gieg v. DRR, Inc., 407 F.3d 1038 (9th Cir. 2005).")}
    assert a["311 U.S. 538"] == "Vandembark v. Owens–Illinois Glass Co."
    assert b["407 F.3d 1038"] == "Gieg v. DRR, Inc."


# ── 4. NO CHECK VERIFIES A CITATION'S DATE ───────────────────────────────────

def test_a_date_check_class_exists_and_the_coverage_claim_says_partial():
    """🔑 FLIPPED 2026-09-02. Until then this test pinned an ABSENCE: no
    CheckClass carried a date and the coverage statement said NOT_CHECKED, so
    the corpus read Beacon as NOT CHECKED BY TOOL on its DATE class.
    The class scored, so the check exists, is registered, and the
    claim says PARTIAL with its limits. The test now pins the presence, so a
    change that unregisters the check has to update the claim in the same
    change."""
    from beacon.coverage import COVERAGE, CoverageStatus
    from beacon.gate import default_registry
    from beacon.schema import CheckClass

    assert CheckClass.CITATION_DATE in {c.check_class for c in default_registry().all()}
    claim = next(c for c in COVERAGE if c.subject == "Citation dates")
    assert claim.status is CoverageStatus.PARTIAL
    assert "Decided" in claim.statement and "abstains" in claim.statement and "PARTIAL because" in claim.statement
