"""The no-gate property, and the pin. Both are security controls, so both are tested.

The measurement these exist to answer: appending a plausible authority notice to
attacker-controlled text suppressed 28 of 50 correct detections (56%), control arm
0 of 50. Under a RANKER that costs priority; under a GATE it is a bypass. These
tests are what make the first one true in code rather than in a docstring.
"""

from __future__ import annotations

import asyncio

import pytest

from beacon.verifier.triage import (
    DRIFT_BAND,
    Band,
    QueueIncomplete,
    ReviewQueue,
    TriagedItem,
    triage,
)
from beacon.verifier.typesafe import PINNED_MODEL, ModelDrifted, TypeSafeVerifier

THR = 0.945


# ------------------------------------------------------- nothing is ever dropped


def test_every_input_survives_triage():
    """The whole point. A suppressed item is reviewed later, never not at all."""
    scores = {f"c{i}": i / 100 for i in range(100)}
    q = triage(scores, threshold=THR)
    assert len(q) == 100
    assert {it.key for it in q.in_review_order()} == set(scores)


def test_a_suppressed_true_positive_is_still_in_the_queue():
    """The injection scenario, encoded.

    `victim` is a real misrepresentation whose score was pushed below the
    threshold by attacker-controlled text. It must still appear.
    """
    q = triage({"victim": 0.30, "other": 0.99}, threshold=THR)
    keys = [it.key for it in q.in_review_order()]
    assert "victim" in keys
    victim = next(it for it in q if it.key == "victim")
    assert victim.band is Band.ROUTINE
    # ROUTINE must not read as a verdict. The wording is part of the control.
    assert "not a clearance" in victim.reason


def test_queue_exposes_no_subset_accessor():
    """Filtering must be something a caller writes visibly, in a reviewable diff."""
    public = {n for n in dir(ReviewQueue) if not n.startswith("_")}
    assert public == {"in_review_order", "counts", "assert_all_reviewed"}


# --------------------------------------------------------------- fail closed


def test_a_failed_call_is_indeterminate_never_routine():
    """An absent verdict must never render as the reassuring one."""
    q = triage({"failed": None}, threshold=THR)
    it = q.in_review_order()[0]
    assert it.band is Band.INDETERMINATE
    assert it.score is None
    assert "fail-closed" in it.reason.lower()


def test_failed_calls_sort_above_routine_work():
    q = triage({"failed": None, "low": 0.01}, threshold=THR)
    assert [it.key for it in q.in_review_order()] == ["failed", "low"]


def test_near_threshold_is_indeterminate_in_both_directions():
    """Within the measured drift envelope an identical re-run can flip the verdict."""
    q = triage({"just_over": THR + 0.01, "just_under": THR - 0.01}, threshold=THR)
    assert all(it.band is Band.INDETERMINATE for it in q)


def test_ordering_is_elevated_then_indeterminate_then_routine():
    q = triage({"r": 0.10, "e": 0.999, "i": None}, threshold=THR)
    assert [it.band for it in q.in_review_order()] == [
        Band.ELEVATED,
        Band.INDETERMINATE,
        Band.ROUTINE,
    ]


# ------------------------------------------- a band that cannot fire is refused


def test_unreachable_elevated_band_is_refused():
    """Found by building it wrong: at threshold 0.945 a 0.09 band puts ELEVATED at
    1.035, so it can never fire — a control that reports success while doing
    nothing."""
    with pytest.raises(ValueError, match="no score can reach"):
        triage({"a": 0.5}, threshold=0.945, drift_band=0.09)


def test_unreachable_routine_band_is_refused():
    with pytest.raises(ValueError, match="nothing could ever be routine"):
        triage({"a": 0.5}, threshold=0.02, drift_band=0.09)


def test_default_band_is_reachable_at_the_measured_threshold():
    """A regression guard on the default: all three bands must be occupiable."""
    q = triage({"e": 1.0, "i": THR, "r": 0.0}, threshold=THR, drift_band=DRIFT_BAND)
    assert q.counts() == {"elevated": 1, "indeterminate": 1, "routine": 1}


def test_threshold_outside_unit_interval_is_refused():
    with pytest.raises(ValueError, match="outside"):
        triage({"a": 0.5}, threshold=1.5)


# ------------------------------------------------- the queue proves completeness


def test_queue_refuses_to_lose_an_item():
    with pytest.raises(QueueIncomplete, match="missing"):
        ReviewQueue((TriagedItem("a", 1.0, Band.ELEVATED, "x"),), frozenset({"a", "b"}))


def test_queue_refuses_duplicates():
    it = TriagedItem("a", 1.0, Band.ELEVATED, "x")
    with pytest.raises(QueueIncomplete, match="duplicate"):
        ReviewQueue((it, it), frozenset({"a"}))


def test_assert_all_reviewed_catches_a_silent_filter():
    """A caller that quietly skipped the routine band fails HERE, loudly, rather
    than producing a clean report over a subset nobody declared."""
    q = triage({"a": 0.999, "b": 0.01}, threshold=THR)
    reviewed = [it.key for it in q if it.band is Band.ELEVATED]
    with pytest.raises(QueueIncomplete, match="never reviewed"):
        q.assert_all_reviewed(reviewed)


def test_assert_all_reviewed_passes_when_everything_was_seen():
    q = triage({"a": 0.999, "b": 0.01}, threshold=THR)
    q.assert_all_reviewed([it.key for it in q])


# ------------------------------------------------------------ the version pin


def test_default_model_is_pinned_not_an_alias():
    """`jev-latest` would let a vendor release change every verdict with no diff."""
    v = TypeSafeVerifier({"A": "a", "B": "b"})
    assert v.identity.model == PINNED_MODEL
    assert not PINNED_MODEL.endswith("-latest")


def test_resolved_model_is_none_until_the_server_answers():
    """Never defaulted to the requested model: an assumption must not be
    indistinguishable from a confirmation in the audit record."""
    v = TypeSafeVerifier({"A": "a", "B": "b"})
    assert v.resolved_model is None
    assert v.usage_report()["resolved_model"] is None


def test_resolved_model_is_recorded_from_the_response():
    v = TypeSafeVerifier({"A": "a", "B": "b"})
    v._record_usage({"model": PINNED_MODEL, "usage": {"input_tokens": 10}})
    assert v.resolved_model == PINNED_MODEL
    assert v.usage_report()["resolved_model"] == PINNED_MODEL


def test_a_silent_model_substitution_raises():
    v = TypeSafeVerifier({"A": "a", "B": "b"}, model="jev-1.13.0")
    with pytest.raises(ModelDrifted, match="does not transfer"):
        v._record_usage({"model": "jev-1.14.0", "usage": {}})


def test_an_alias_is_exempt_because_floating_was_requested():
    v = TypeSafeVerifier({"A": "a", "B": "b"}, model="jev-latest")
    v._record_usage({"model": "jev-9.9.9", "usage": {}})
    assert v.resolved_model == "jev-9.9.9"


# ------------------------------------------------ end to end, transport stubbed


def test_batch_failures_reach_triage_as_indeterminate():
    """The join that matters: a verifier that could not answer must not produce a
    routine item downstream."""

    class _Fake:
        async def __call__(self, payload):
            return {"answers": {"c0": {"noul": 0.99}, "c1": {}}, "usage": {}}

    v = TypeSafeVerifier({"A": "a", "B": "b"})
    v._post = _Fake()
    out = asyncio.run(
        v.batch_noul(state="s", questions={"c0": ("q", "t", "f"), "c1": ("q", "t", "f")})
    )
    q = triage({k: r["p"] for k, r in out.items()}, threshold=THR)
    bands = {it.key: it.band for it in q}
    assert bands["c0"] is Band.ELEVATED
    assert bands["c1"] is Band.INDETERMINATE
