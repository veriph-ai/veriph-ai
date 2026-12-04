"""The quotation check reaches one cluster, and that limit is PUBLISHED.

🔴 A handoff asked for "one corpus limitation to record": the limitation was
established by measurement before the work was built, and it was never written
into `beacon.coverage`.

⭐ The shape that found it is worth keeping: a handoff can request an OUTCOME or a GUARD, and a
closure sweep reading current state cannot tell them apart. The outcome here was long delivered;
the guard was never written.

🔑 The limit is one axis out from something already fixed. `QuoteIntegrityCheck` iterates
`resolution.sub_opinions`, so a quotation found in a dissent clears — sub-opinions WITHIN a
cluster are handled. Multiple CLUSTERS for one case are not.

⚠️ And the direction matters: a passage that survives only in the companion cluster reads as
NOT FOUND, so this makes the check MORE likely to accuse. It compounds the false-accusation rate
the neighboring claim publishes rather than offsetting it.
"""

from __future__ import annotations

from beacon.coverage import COVERAGE, CoverageStatus, render_statement


def _claim():
    return next(c for c in COVERAGE if "MULTIPLE CLUSTERS" in c.subject)


def test_the_limit_is_published() -> None:
    claim = _claim()
    assert claim.status is CoverageStatus.PARTIAL
    assert "MULTIPLE CLUSTERS" in claim.subject
    assert "MULTIPLE CLUSTERS" in render_statement(), "the claim does not reach the statement"


def test_it_carries_the_MEASURED_instance_not_an_assertion() -> None:
    """A named instance with its cluster ids is checkable; "cases can span clusters" is not."""
    s = _claim().statement
    for figure in ("786015", "788428", "366 F.3d 790", "389 F.3d 967"):
        assert figure in s, f"the measured instance lost {figure}"


def test_it_says_WHY_the_obvious_remedy_was_rejected() -> None:
    """🔑 Without this a later reader re-proposes the name join, which is the whole point of
    recording a rejected remedy rather than only the gap."""
    s = _claim().statement
    assert "49.4%" in s and "10,071,539" in s
    assert "UNSOUND" in s


def test_it_refuses_to_let_its_own_number_be_misread() -> None:
    """⚠️ 49.4% measures NAME COLLISION, not cases split across clusters. A number whose SHAPE
    fits the argument is the dangerous kind — the shape gets checked and the referent does not."""
    s = _claim().statement
    assert "NOT 'half our cases are split'" in s
    assert "Williams v. State" in s, "the counter-example that shows what the figure counts"


def test_it_names_the_DIRECTION_of_the_error() -> None:
    s = _claim().statement
    assert "MORE likely to accuse" in s
    assert "compounds" in s


def test_it_says_what_IS_reached_not_only_what_is_not() -> None:
    """A limit stated alone reads as broader than it is: sub-opinions within a cluster DO clear."""
    s = _claim().statement
    assert "sub-opinion" in s
    assert "one cluster plus its sub-opinions" in s
