"""How likely is it that two captions denote the SAME CASE? A 1–5 grade.

Mismatches are graded on a scale of likelihood-of-match rather than
reported as a binary.

## 🛑 THE GRADE DOES NOT GATE ANYTHING, AND THAT IS DELIBERATE

    safety comes from a STRUCTURAL FACT      `names.both_sides_readable`
    resolution comes from the GRADE          this module

A graded number is a knob. A knob that gates safety can be turned under scoring
pressure, and `citation_existence._mismatch_reason` already carries a
pre-registration against exactly that — "the bar for FLAGGED is not to be
lowered under scoring pressure". Had the grade become the gate, that guard would
have been routed around by a change that never mentions it.

    ⭐ So: the ACCUSATION is withheld on `both_sides_readable() is False`, which
    is untunable. The GRADE says how much confidence to express. Turning the
    grade up cannot open the gate, because the grade is not wired to it.

## The scale

    5  both sides compared, both by direct token overlap
    4  both sides compared, at least one via a weaker equivalence
       (initialism — `EEOC` / `Equal Employment Opportunity Commission`)
    3  one side agrees and DISCRIMINATES, other side untestable
       — or — one side disagrees by a near-identical string with the other
         side agreeing (a misspelling shape: `Plyer` / `Plyler`)
    2  one side agrees but is COMMON, other untestable
       — or — one side disagrees outright while tokens are shared elsewhere
         (subsequent history, or FRCP 25(d) substitution)
    1  confirms nothing: the only agreeing party is ubiquitous, or both sides
       disagree, or nothing was comparable at all

## ⚠️ BAND PROVENANCE — disclosed, because I saw the data first

The discriminating-power bands are **powers of ten**: <100, 100–9,999, ≥10,000.

They are NOT fitted, and the reason to trust that is not my word — it is that
log10 buckets are the obvious choice for a quantity spanning 1 to 762,569, and
they were not adjusted afterwards to move any particular case. **But I had
already measured the distribution when I chose them**, so they are not
pre-registered in the strong sense and must not be described as such. A future
tuning of these numbers should be treated as the score-pressure change the
`_mismatch_reason` guard warns about, and justified in the same terms.

Measured on the eval corpus, 2026-09-01: the parties deciding a one-sided clear
ranged from 1 to 762,569 corpus captions — `United States` 762,569, `Doe`
11,277, `Tompkins` 1,089, `Nashville Coal Co.` 7, `U. S. Home Corporation` 2.
"""

from __future__ import annotations

import difflib
from collections.abc import Callable
from dataclasses import dataclass
from enum import IntEnum, StrEnum

from beacon.names import _V_RE, initialism_matches, party_tokens

#: A party this common cannot confirm a case on its own.
UBIQUITOUS_AT = 10_000
#: Below this, matching the party genuinely narrows the candidate set.
DISCRIMINATING_BELOW = 100
#: Two forms this similar are a plausible misspelling of one name. ⚠️ This
#: RAISES A GRADE and never clears a flag — `smith`/`smyth` sits at 0.80 and is
#: a pre-registered MUST_NOT_MATCH case, so no rescue may depend on this.
NEAR_IDENTICAL_AT = 0.90


class MatchLikelihood(IntEnum):
    """Higher means more likely the two captions are the same case."""

    CONFIRMS_NOTHING = 1
    WEAK = 2
    MODERATE = 3
    STRONG = 4
    DIRECT = 5


class GradeBasis(StrEnum):
    """The enumerated rule that produced the grade. Auditable by construction:
    a grade without a basis is a number nobody can check."""

    BOTH_SIDES_DIRECT = "both_sides_direct"
    BOTH_SIDES_EQUIVALENCE = "both_sides_equivalence"
    ONE_SIDE_DISCRIMINATING = "one_side_discriminating"
    ONE_SIDE_COMMON = "one_side_common"
    ONE_SIDE_UBIQUITOUS = "one_side_ubiquitous"
    ONE_SIDE_UNMEASURED = "one_side_unmeasured"
    NEAR_IDENTICAL_PARTY = "near_identical_party"
    SOLE_PARTY_DIFFERS = "sole_party_differs"
    BOTH_PARTIES_DIFFER = "both_parties_differ"
    NOTHING_COMPARABLE = "nothing_comparable"
    NO_SEPARATOR = "no_separator"


class _SideOutcome(StrEnum):
    DIRECT = "direct"
    EQUIVALENCE = "equivalence"
    DISAGREE = "disagree"
    UNTESTABLE = "untestable"


@dataclass(frozen=True)
class CaptionGrade:
    likelihood: MatchLikelihood
    basis: GradeBasis
    sides_compared: int
    sides_disagreeing: int
    corpus_consulted: bool
    """⚠️ False means discriminating power was NOT measured, so a one-sided
    result is capped at WEAK rather than silently graded as if it had been.
    A grade that changes with the environment without saying so is the kind of
    number this codebase spends its time catching."""

    def caveat(self) -> str:
        """The sentence a reader needs. Never asserts more than the grade."""
        if self.likelihood >= MatchLikelihood.STRONG:
            return ""
        if self.sides_compared < 2:
            return (
                "Only one party could be compared; the case identity is not "
                "confirmed. A quotation FOUND here is still evidence the "
                "language appears at this citation; a quotation NOT found is "
                "not evidence of anything and is not reported."
            )
        return (
            "The captions differ. Whether this is the same case under another "
            "caption or a different case at a many-to-one citation key is not "
            "settled by this check."
        )


def _similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def grade_captions(
    cited: str,
    resolved: str,
    *,
    party_frequency: Callable[[str], int] | None = None,
) -> CaptionGrade:
    """Grade the likelihood that `cited` and `resolved` name the same case.

    `party_frequency` maps a normalized party string to how many corpus
    captions use it. Omitted, the corpus is not consulted and one-sided results
    are capped — see `CaptionGrade.corpus_consulted`.
    """
    a_parts = _V_RE.split(cited or "", maxsplit=1)
    b_parts = _V_RE.split(resolved or "", maxsplit=1)
    if len(a_parts) != 2 or len(b_parts) != 2:
        return CaptionGrade(
            MatchLikelihood.CONFIRMS_NOTHING, GradeBasis.NO_SEPARATOR, 0, 0, False
        )

    outcomes: list[_SideOutcome] = []
    agreeing: list[str] = []
    disagreeing: list[tuple[str, str]] = []
    for x, y in zip(a_parts, b_parts, strict=True):
        ta, tb = party_tokens(x), party_tokens(y)
        if not ta or not tb:
            outcomes.append(_SideOutcome.UNTESTABLE)
        elif ta & tb:
            outcomes.append(_SideOutcome.DIRECT)
            agreeing.append(y)
        elif initialism_matches(ta, tb):
            outcomes.append(_SideOutcome.EQUIVALENCE)
            agreeing.append(y)
        else:
            outcomes.append(_SideOutcome.DISAGREE)
            disagreeing.append((" ".join(sorted(ta)), " ".join(sorted(tb))))

    compared = sum(o is not _SideOutcome.UNTESTABLE for o in outcomes)
    differ = len(disagreeing)

    def g(l: MatchLikelihood, b: GradeBasis, consulted: bool = False) -> CaptionGrade:
        return CaptionGrade(l, b, compared, differ, consulted)

    # ── both sides disagree: nothing links them ──
    if differ == 2:
        return g(MatchLikelihood.CONFIRMS_NOTHING, GradeBasis.BOTH_PARTIES_DIFFER)

    # ── exactly one side disagrees ──
    if differ == 1:
        x, y = disagreeing[0]
        if _similar(x, y) >= NEAR_IDENTICAL_AT:
            return g(MatchLikelihood.MODERATE, GradeBasis.NEAR_IDENTICAL_PARTY)
        if agreeing:
            # the other side matched, so the dispute is plausibly continuous:
            # subsequent history, or an FRCP 25(d) official substitution
            return g(MatchLikelihood.WEAK, GradeBasis.SOLE_PARTY_DIFFERS)
        return g(MatchLikelihood.CONFIRMS_NOTHING, GradeBasis.SOLE_PARTY_DIFFERS)

    # ── nothing disagrees ──
    if compared == 2:
        if all(o is _SideOutcome.DIRECT for o in outcomes):
            return g(MatchLikelihood.DIRECT, GradeBasis.BOTH_SIDES_DIRECT)
        return g(MatchLikelihood.STRONG, GradeBasis.BOTH_SIDES_EQUIVALENCE)

    if compared == 0:
        return g(MatchLikelihood.CONFIRMS_NOTHING, GradeBasis.NOTHING_COMPARABLE)

    # ── exactly one side agreed and the other could not be read ──
    if party_frequency is None:
        return g(MatchLikelihood.WEAK, GradeBasis.ONE_SIDE_UNMEASURED)
    n = party_frequency(agreeing[0])
    if n >= UBIQUITOUS_AT:
        return g(MatchLikelihood.CONFIRMS_NOTHING, GradeBasis.ONE_SIDE_UBIQUITOUS, True)
    if n >= DISCRIMINATING_BELOW:
        return g(MatchLikelihood.WEAK, GradeBasis.ONE_SIDE_COMMON, True)
    return g(MatchLikelihood.MODERATE, GradeBasis.ONE_SIDE_DISCRIMINATING, True)
