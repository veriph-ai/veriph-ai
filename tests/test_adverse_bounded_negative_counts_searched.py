"""The bounded negative counts positions SEARCHED, not positions ATTEMPTED.

An earlier fix counted the positions where a search RAN and returned nothing
(`all_cited`, `no_candidates`). It left the two branches where NO SEARCH RAN AT
ALL — the contrary-authority query could not be derived, or the ground-truth
source was unavailable — and those still reached the roll-up inside
"Searched {jurisdiction} for authority contrary to N position(s)".

🔑 The milder half was closed first, so the sentence grew MORE confident on
exactly the positions nobody reached.

⚠️ Containment held throughout and still does: each unsearched position also
emits its own UNVERIFIED finding, and UNVERIFIED downgrades the gate to WARNING
(`schema.py`, `status_for`). The defect was never the gate outcome — it was the
finding's own text, which is what a reader quotes.
"""

from __future__ import annotations

from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.schema import Authority, Claim, Determination

CHECK = AdverseAuthorityOmissionCheck()


def _positions(n: int) -> list[Claim]:
    return [Claim(claim_id=f"c{i}", text=f"position {i}") for i in range(n)]


def _examined(n: int) -> list[Authority]:
    return [
        Authority(citation=f"{500 + i} U.S. {i}", retrieved_from="courtlistener")
        for i in range(n)
    ]


def test_the_count_excludes_positions_where_no_search_ran() -> None:
    f = CHECK._nothing_found_finding(
        _positions(5), _examined(2), "ca9", total_positions=5, not_searched=3
    )
    assert "contrary to 2 position(s)" in f.basis, f.basis
    assert "contrary to 5 position(s)" not in f.basis, (
        "the roll-up still reports ATTEMPTED positions as searched — this is the "
        "defect itself, not a wording preference"
    )


def test_the_unsearched_positions_are_disclosed_with_both_causes() -> None:
    f = CHECK._nothing_found_finding(
        _positions(5), _examined(2), "ca9", total_positions=5, not_searched=3
    )
    assert "NO SEARCH RAN on a further 3 position(s)" in f.basis, f.basis
    # Both causes named: "not searched" alone reads as a cap, which is a different
    # thing and is disclosed separately by `_unsearched_positions_finding`.
    assert "could not be derived" in f.basis and "unavailable" in f.basis, f.basis


def test_every_position_unsearched_is_unverified_not_a_bounded_negative() -> None:
    """🛑 Counting correctly is what exposes this state.

    With the attempted count, all-unsearched rendered as a completed search and
    fell through to the VERIFIED bounded negative — a clean-looking verdict over
    zero work. A bounded negative bounds a search that happened.
    """
    f = CHECK._nothing_found_finding(
        _positions(4), [], "ca9", total_positions=4, not_searched=4
    )
    assert f.determination is Determination.UNVERIFIED, (
        f"all four positions went unsearched and the finding came back "
        f"{f.determination} — a verdict over zero work"
    )
    assert not f.bounded_negative
    assert "No position was searched" in f.basis, f.basis


def test_the_number_does_not_move_when_nothing_failed() -> None:
    """The regression arm: a fix to a measuring instrument must not move the
    measurement on the inputs that were already correct."""
    f = CHECK._nothing_found_finding(
        _positions(5), _examined(2), "ca9", total_positions=5, not_searched=0
    )
    assert "contrary to 5 position(s)" in f.basis, f.basis
    assert "NO SEARCH RAN" not in f.basis
    assert f.determination is Determination.VERIFIED
    assert f.bounded_negative
