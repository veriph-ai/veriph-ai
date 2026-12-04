"""The impossible-reporter-series check, and its two-tier monitor. Offline.

The monitor runs under three expiry conditions.

⭐ TIER 1 OF THE MONITOR LIVES HERE. `test_the_asserted_impossible_are_still_absent`
is not a unit test — it is the release monitor. Upgrade `reporters_db`, have a new
series appear, and it fails. That tests the failure condition directly rather than
a proxy for it.

Per rule 2 every test proves the failure mode fires: the assertions are about the
wrong answer being ABSENT, and the staleness tests drive the clock rather than
asserting a flag is set.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from beacon.reporter_universe import (
    ASSERTED_IMPOSSIBLE,
    MAX_PIN_AGE,
    PINNED_AT,
    PINNED_VERSION,
    SeriesVerdict,
    classify_series,
    coverage_note,
    pin_is_stale,
)

FRESH = PINNED_AT + timedelta(days=1)
STALE = PINNED_AT + MAX_PIN_AGE + timedelta(days=1)

#: Real series that MUST classify as KNOWN. Without this the whole module could
#: return NOT_IN_ENUMERATION for everything and every impossible-series test would
#: still pass. The first version of the lookup did exactly that.
REAL = [
    "F.", "F.2d", "F.3d", "F.4th", "F. Supp.", "F. Supp. 2d", "F. Supp. 3d",
    "U.S.", "S. Ct.", "N.E.2d", "N.E.3d", "N.W.2d", "S.E.2d", "S.W.3d",
    "P.2d", "P.3d", "A.2d", "A.3d", "So. 2d", "So. 3d", "Ind. App.", "Or.",
]


class TestThePositiveControl:
    """The instrument works before any absence is trusted."""

    @pytest.mark.parametrize("reporter", REAL)
    def test_real_series_are_known(self, reporter: str) -> None:
        assert classify_series(reporter, today=FRESH) is SeriesVerdict.KNOWN

    def test_the_enumeration_is_not_trivially_empty(self) -> None:
        """A control that cannot fail carries no information: if the enumeration
        loaded empty, every real series above would also come back absent."""
        knowns = sum(
            classify_series(r, today=FRESH) is SeriesVerdict.KNOWN for r in REAL
        )
        assert knowns == len(REAL), f"only {knowns}/{len(REAL)} real series known"


class TestImpossibleSeries:
    @pytest.mark.parametrize("reporter", sorted(ASSERTED_IMPOSSIBLE))
    def test_asserted_impossible_are_absent(self, reporter: str) -> None:
        assert classify_series(reporter, today=FRESH) is SeriesVerdict.NOT_IN_ENUMERATION

    def test_an_impossible_series_is_not_reported_as_known(self) -> None:
        """Stated as the absence of the wrong answer, not the presence of the
        right one — those are different claims."""
        for reporter in ASSERTED_IMPOSSIBLE:
            assert classify_series(reporter, today=FRESH) is not SeriesVerdict.KNOWN


class TestTierOneMonitor:
    """⭐ THE RELEASE MONITOR. Not a unit test — a watch on the enumeration."""

    def test_the_asserted_impossible_are_still_absent(self) -> None:
        """If this fails, a reporter series we assert cannot exist NOW EXISTS.

        That is not a broken test. It is the monitor firing, and it means:
        remove that series from ASSERTED_IMPOSSIBLE, re-verify the rest, and move
        PINNED_VERSION and PINNED_AT together. Do NOT silence it.
        """
        became_real = [
            r
            for r in sorted(ASSERTED_IMPOSSIBLE)
            if classify_series(r, today=FRESH) is SeriesVerdict.KNOWN
        ]
        assert not became_real, (
            f"reporter series now EXIST that this module asserts cannot: {became_real}. "
            "Update ASSERTED_IMPOSSIBLE, PINNED_VERSION and PINNED_AT together."
        )


class TestTierTwoDeadMansSwitch:
    """The backstop, for when tier 1 stops being run at all."""

    def test_a_fresh_pin_is_not_stale(self) -> None:
        assert not pin_is_stale(FRESH)

    def test_the_pin_goes_stale_after_the_window(self) -> None:
        assert pin_is_stale(STALE)

    def test_a_stale_pin_DEGRADES_TO_SILENCE_not_to_accusation(self) -> None:
        """🔑 The whole point. A stale control must lose its power to accuse.

        Same input, same enumeration — only the clock moves. If this ever returns
        NOT_IN_ENUMERATION the check keeps accusing on an unmaintained list.
        """
        for reporter in sorted(ASSERTED_IMPOSSIBLE):
            fresh = classify_series(reporter, today=FRESH)
            stale = classify_series(reporter, today=STALE)
            assert fresh is SeriesVerdict.NOT_IN_ENUMERATION
            assert stale is SeriesVerdict.UNDETERMINED, (
                f"{reporter}: a stale pin still accused ({stale})"
            )

    def test_a_stale_pin_also_withholds_the_KNOWN_answer(self) -> None:
        """Not only accusations. An unmaintained list should not clear either."""
        assert classify_series("F.3d", today=STALE) is SeriesVerdict.UNDETERMINED


class TestRefusals:
    @pytest.mark.parametrize("bad", [None, "", "   "])
    def test_no_reporter_yields_no_claim(self, bad) -> None:
        assert classify_series(bad, today=FRESH) is SeriesVerdict.UNDETERMINED


class TestTheCoverageNoteIsDerivedNotDecorative:
    """The note must track the module's actual behavior, not describe it."""

    def test_it_names_the_version_and_date(self) -> None:
        note = coverage_note(today=FRESH)
        assert PINNED_VERSION in note and PINNED_AT.isoformat() in note

    def test_it_says_AS_OF_rather_than_asserting_nonexistence(self) -> None:
        note = coverage_note(today=FRESH).lower()
        assert "as of" in note
        assert "does not exist" not in note

    def test_a_stale_pin_CHANGES_the_note_to_say_the_check_did_not_run(self) -> None:
        """🔴 A coverage statement that reads the same whether or not the check
        ran is the defect this project exists to catch."""
        fresh, stale = coverage_note(today=FRESH), coverage_note(today=STALE)
        assert fresh != stale
        assert "INACTIVE" in stale
        assert "no absence below is evidence" in stale.lower()

    def test_it_discloses_the_third_party_dependency(self) -> None:
        """A filer relying on this relies on Free Law Project's maintenance."""
        assert "free law project" in coverage_note(today=FRESH).lower()
