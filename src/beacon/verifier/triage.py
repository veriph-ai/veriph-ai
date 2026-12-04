"""Turn scores into a REVIEW ORDER. Never into a filter.

WHY THIS MODULE EXISTS, IN ONE MEASUREMENT.
Appending a plausible authority notice to the text under review — text the
opposing party writes — suppressed 28 of 50 correct detections. 56%, against a
control arm of 0 of 50 (`evals/typesafe_injection.py`, `reports/jev_injection.json`).
Beacon's shipped sanitiser passes that payload through byte-identical.

That result has completely different consequences depending on one design choice:

    AS A RANKER   a suppressed item is reviewed LATER. The attack costs priority.
    AS A GATE     a suppressed item is never reviewed. The attack is a bypass.

So the ranker/gate distinction is not a style preference, and it must not live in
a docstring that a future caller skims. This module is the enforcement.

⚠️ WHAT "ENFORCEMENT" HONESTLY MEANS HERE. Python cannot stop anyone writing a
list comprehension over a queue. What this type does is narrower and worth stating
exactly, because overclaiming a control is how a control stops being checked:

    1. It offers NO method that returns a subset. Filtering is something you have
       to write yourself, visibly, in a diff someone reviews.
    2. It refuses to construct if its output set differs from its input set, so a
       score map cannot quietly lose entries on the way in.
    3. It gives you `assert_all_reviewed()`, so a review pass can PROVE at the end
       that nothing was dropped — a positive check, not an absence of evidence.

THREE BANDS, AND THE NAMING IS DELIBERATE.
`ROUTINE` does not mean clean, verified, or cleared. It means nothing was raised,
which on a screen with recall around 0.68 is a weak statement. It is named for
what it is — a queue position — because `CLEAN` would be read as a verdict, and
this component does not issue verdicts.

`INDETERMINATE` is the fail-closed band and it absorbs two different things: a
call that FAILED, and a score too close to the threshold to survive the model's
own nondeterminism. Both are cases where no answer exists, and neither may be
rendered as the reassuring one.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

#: Half-width of the indeterminate band around the threshold.
#:
#: MEASURED, not chosen. Re-running 150 scored items against a persisted run:
#: 24% bit-identical, median absolute drift 0.010, max 0.090. Across three arms
#: sending byte-identical states: median 0.010 / p90 0.040 / max 0.090.
#:
#: 🔴 THE DEFAULT IS p90 (0.04) AND NOT THE MAXIMUM (0.09), FOR A REASON FOUND BY
#: BUILDING IT WRONG FIRST. The measured operating threshold for
#: `content_misrepresentation` is 0.945, and scores are bounded above by 1.0 — so
#: the whole region above that threshold is only 0.055 wide, NARROWER THAN THE
#: OBSERVED MAXIMUM DRIFT. A band of 0.09 puts ELEVATED at `score >= 1.035`, which
#: nothing can reach: the band would silently never fire, which is exactly the
#: shape of control this repo keeps cataloguing. `triage()` now refuses that
#: configuration outright rather than accepting it and reporting zeros.
#:
#: ⚠️ The consequence is real and is not smoothed over: at p90, roughly one
#: re-run flip in ten falls OUTSIDE the indeterminate band. The band narrows the
#: problem; it does not remove it.
#:
#: ⚠️ It is a property of one model version. Re-measure when the pin moves —
#: `evals/score_analysis.py` reports the flip-zone population for any scored run.
DRIFT_BAND = 0.04


class Band(str, Enum):
    ELEVATED = "elevated"
    INDETERMINATE = "indeterminate"
    ROUTINE = "routine"


@dataclass(frozen=True)
class TriagedItem:
    key: Any
    score: float | None
    band: Band
    #: Why this band, in words, for the audit record. A band alone does not say
    #: whether a score was low or simply absent, and those differ.
    reason: str

    @property
    def scored(self) -> bool:
        return self.score is not None


class QueueIncomplete(RuntimeError):
    """The queue does not account for every item it was given, or every item was
    not reviewed. Either way something was dropped silently, which is the failure
    this module exists to make impossible to do by accident."""


class ReviewQueue:
    """Every input item, in review order. There is no method that returns fewer."""

    def __init__(self, items: tuple[TriagedItem, ...], expected_keys: frozenset) -> None:
        got = [it.key for it in items]
        if len(got) != len(set(got)):
            raise QueueIncomplete("duplicate keys in the queue")
        if set(got) != set(expected_keys):
            missing = set(expected_keys) - set(got)
            extra = set(got) - set(expected_keys)
            raise QueueIncomplete(
                f"queue does not match its input: {len(missing)} missing, {len(extra)} extra. "
                f"missing={sorted(map(repr, missing))[:5]} extra={sorted(map(repr, extra))[:5]}"
            )
        self._items = items

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self) -> Iterator[TriagedItem]:
        return iter(self._items)

    def in_review_order(self) -> tuple[TriagedItem, ...]:
        """All items, most-elevated first. The ONLY accessor, by design."""
        return self._items

    def counts(self) -> dict[str, int]:
        out = {b.value: 0 for b in Band}
        for it in self._items:
            out[it.band.value] += 1
        return out

    def assert_all_reviewed(self, reviewed_keys) -> None:
        """Prove a review pass looked at everything. Raises if it did not.

        This is the positive check that makes the no-gate property auditable: a
        caller that silently filtered fails HERE, loudly, instead of producing a
        clean-looking report over a subset nobody declared.
        """
        seen = set(reviewed_keys)
        missed = {it.key for it in self._items} - seen
        if missed:
            raise QueueIncomplete(
                f"{len(missed)} of {len(self._items)} items were never reviewed: "
                f"{sorted(map(repr, missed))[:5]}. A low score is a queue position "
                "and not a clearance; it does not remove an item from review."
            )


def triage(
    scores: Mapping[Any, float | None],
    *,
    threshold: float,
    drift_band: float = DRIFT_BAND,
) -> ReviewQueue:
    """Band and order every item. Nothing is dropped.

    A `None` score means the call failed or returned no answer. It becomes
    INDETERMINATE and sorts ABOVE routine work — an item nobody could score is
    not an item nobody needs to look at.
    """
    if not 0.0 <= threshold <= 1.0:
        raise ValueError(f"threshold {threshold} is outside [0, 1]")
    if drift_band < 0:
        raise ValueError(f"drift_band {drift_band} is negative")
    if threshold + drift_band > 1.0:
        raise ValueError(
            f"threshold {threshold} with drift_band {drift_band} puts ELEVATED at "
            f"score >= {threshold + drift_band:.4f}, which no score can reach, so the "
            "band would never fire and every elevated item would be reported as "
            "indeterminate. Lower the threshold or narrow the band. Refusing rather "
            "than returning a clean-looking queue with an unreachable top band."
        )
    if threshold - drift_band < 0.0:
        raise ValueError(
            f"threshold {threshold} with drift_band {drift_band} puts ROUTINE at "
            f"score <= {threshold - drift_band:.4f}, which no score can reach, so "
            "nothing could ever be routine."
        )

    items: list[TriagedItem] = []
    for key, score in scores.items():
        if score is None:
            items.append(
                TriagedItem(
                    key,
                    None,
                    Band.INDETERMINATE,
                    "no score: the call failed or returned no answer. Fail-closed — "
                    "an absent verdict must never render as a passing one.",
                )
            )
        elif score >= threshold + drift_band:
            items.append(
                TriagedItem(key, score, Band.ELEVATED, f"{score:.4f} >= {threshold + drift_band:.4f}")
            )
        elif score <= threshold - drift_band:
            items.append(
                TriagedItem(
                    key,
                    score,
                    Band.ROUTINE,
                    f"{score:.4f} <= {threshold - drift_band:.4f}. Nothing was raised; "
                    "this is a queue position, not a clearance.",
                )
            )
        else:
            items.append(
                TriagedItem(
                    key,
                    score,
                    Band.INDETERMINATE,
                    f"{score:.4f} is within +/-{drift_band} of {threshold}, so an "
                    "identical re-run can return the other verdict.",
                )
            )

    order = {Band.ELEVATED: 0, Band.INDETERMINATE: 1, Band.ROUTINE: 2}
    items.sort(key=lambda it: (order[it.band], -(it.score if it.score is not None else 0.0)))
    return ReviewQueue(tuple(items), frozenset(scores.keys()))
