"""Tool side: a record year the record cannot have.

Pre-registered from a measured table
(2026-09-05), before the
code: the date check's three-source corroboration lets a record whose sources
AGREE on an impossible year accuse a brief citing the true year. The rule is the
mirror of the brief-side test at the top of the check and of derive's labeler
rule: impeach every record source later than today BEFORE corroboration; if no
plausible source remains, abstain with the record named as the party at fault —
never FLAGGED. The bound is `date.today().year`, deliberately NOT the corpus
collection year the labeler uses; the two rightly diverge on 2027-01-01."""

from __future__ import annotations

from datetime import date

from test_citation_date_check import _resolution, _run

from beacon.schema import Determination

THIS_YEAR = date.today().year
FUTURE = THIS_YEAR + 2


def _grade(cited_year, **sources):
    f, _ = _run(cited_year, _resolution(**sources))
    return f


# --- controls, unchanged behaviour ------------------------------------------


def test_positive_control_every_source_agrees_with_the_brief():
    f = _grade(2020, D=2020, F=2020, K=2020)
    assert f.determination is Determination.VERIFIED


def test_negative_control_a_real_mismatch_is_still_flagged():
    f = _grade(2019, D=2020, F=2020, K=2020)
    assert f.determination is Determination.FLAGGED


def test_the_brief_side_impossible_year_keeps_precedence():
    """A brief citing a future year is flagged on the BRIEF side before the record
    is consulted, whatever the record says."""
    f = _grade(FUTURE, D=FUTURE, F=FUTURE, K=FUTURE)
    assert f.determination is Determination.FLAGGED
    assert "has not happened yet" in (f.basis or f.summary)


def test_a_record_year_equal_to_this_year_is_not_impeached():
    """The bound is today's year: a decision from the year the product runs in is
    plausible. (The labeler's bound is the corpus year — different by design.)"""
    f = _grade(THIS_YEAR, D=THIS_YEAR, F=THIS_YEAR, K=THIS_YEAR)
    assert f.determination is Determination.VERIFIED


# --- the hole ---------------------------------------------------------------


def test_a_record_whose_sources_agree_on_an_impossible_year_never_accuses():
    """THE HOLE: D=F=K in the future, brief cites a plausible year. Corroboration
    of two wrong sources must not read as evidence against the brief."""
    f = _grade(2020, D=FUTURE, F=FUTURE, K=FUTURE)
    assert f.determination is not Determination.FLAGGED
    assert f.determination is Determination.UNVERIFIED
    text = (f.basis or "") + " " + f.summary
    assert str(FUTURE) in text and "record" in text.lower()
    assert "impossible" in text.lower() or "cannot" in text.lower()


def test_impossible_date_filed_with_no_other_source_abstains_naming_the_record():
    f = _grade(2020, D=FUTURE, F=FUTURE, K=None)
    assert f.determination is Determination.UNVERIFIED


# --- the partial case, derive's yes -----------------------------------------


def test_one_impossible_source_is_impeached_and_the_plausible_ones_decide():
    """D in the future, F and K plausible and agreeing with the brief: VERIFIED on
    F/K with D named as dropped — the same decision the labeler makes on that
    shape (second fire-test case). Was 'the record disagrees with
    itself' → UNVERIFIED before this rule."""
    f = _grade(2020, D=FUTURE, F=2020, K=2020)
    assert f.determination is Determination.VERIFIED
    assert str(FUTURE) in (f.basis or ""), "the impeached source is named, not silently dropped"


def test_the_real_rows_shape_still_abstains():
    """D absent, F impossible, K plausible: F is impeached and K alone cannot
    corroborate anything — UNVERIFIED, never FLAGGED, with the record named."""
    f = _grade(2018, D=None, F=FUTURE, K=2018)
    assert f.determination is Determination.UNVERIFIED
    assert str(FUTURE) in (f.basis or "")
