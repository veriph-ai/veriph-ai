"""Positions are ranked by what they ARGUE, not by
the length of the sentence that carries them.

`has_proposition` is judged on the citation-stripped `proposition_text`, but the
ranking used the raw sentence. A 19-character proposition followed by a
300-character string cite outranked a 93-character argument, and with 13 such
sentences the argument fell off `max_positions` (12) and was never searched --
the exact outcome the ranking's docstring says it was fixed to prevent. Fail
closed (it was disclosed as unsearched), but the wrong position was spent.
"""
from __future__ import annotations

from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.schema import Authority, Claim

CHECK = AdverseAuthorityOmissionCheck()


def _a(c, n):
    return Authority(citation=c, case_name=n, retrieved_from="stub")


def _string_cite(i: int) -> Claim:
    auths = [_a(f"{100 + k} F.3d {k + 1}", f"Party{k} v. Other{k}") for k in range(6)]
    text = "Courts have so held. See " + "; ".join(
        f"{a.case_name}, {a.citation}, 5 (9th Cir. 1996)" for a in auths
    ) + "."
    return Claim(claim_id=f"s{i}", text=text, cited_authorities=auths)


ARGUMENT = Claim(
    claim_id="arg",
    text=(
        "A municipality is liable only where its own policy was the moving force "
        "behind the violation."
    ),
)


def test_a_real_argument_is_not_outranked_by_string_cites():
    claims = [_string_cite(i) for i in range(13)] + [ARGUMENT]
    ranked = [c.claim_id for c in CHECK._rank_positions(claims)]

    assert ranked.index("arg") < CHECK.max_positions, ranked
    assert ranked[0] == "arg", ranked


def test_longer_arguments_still_rank_first():
    """Negative control: with no citation apparatus, the order is unchanged."""
    short = Claim(claim_id="short", text="The statute of limitations bars this claim entirely.")
    ranked = [c.claim_id for c in CHECK._rank_positions([short, ARGUMENT])]
    assert ranked == ["arg", "short"], ranked
