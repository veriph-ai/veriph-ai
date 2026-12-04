"""An incorrect pincite is NOT detected, and the coverage statement says so.

🔑 THIS IS THE PIN for the wrong-pincite coverage claim. It fails if a pincite
ever survives normalization — at which point the claim has stopped being true and
must be re-stated rather than left standing.

⚠️ WHY THE PIN IS AT NORMALIZATION AND NOT AT THE GATE. An end-to-end arm needs a
resolving corpus, and a pin that SKIPS when the corpus is absent pins nothing —
`test_coverage_hole.py` skips exactly that way, correctly, because its subject is
the corpus. This claim's subject is not the corpus, so it must not inherit that
skip. Normalization is sufficient for the claim: if the pincite never reaches a
check, no check can act on it.

📌 The gate-level measurement is recorded in the claim's own statement and is
deliberately NOT a test here, because making it deterministic would mean a stub
ground truth, and a stub that resolves without opinion text is how this repo's
holding suite once passed 100% while adjudicating a 34-character string.
"""

from __future__ import annotations

from beacon.extract import normalize_citation

#: The start page is 667. Page 3 cannot be interior to this opinion and 99999 is
#: beyond any reporter volume — so these are not merely wrong, they are
#: impossible, which is the strongest available input.
IMPOSSIBLE = ("3", "99999")
PLAUSIBLE = ("670",)


class TestThePinciteIsDiscardedBeforeAnyCheckRuns:
    def test_a_plausible_pincite_does_not_survive_normalisation(self) -> None:
        base, _ = normalize_citation("585 U.S. 667 (2018)")
        for page in PLAUSIBLE:
            got, _ = normalize_citation(f"585 U.S. 667, {page} (2018)")
            assert got == base, (
                f"pincite {page!r} survived normalization as {got!r}. If this is "
                "intentional, the wrong-pincite coverage claim is now false and "
                "must be re-stated — it asserts the pincite is discarded."
            )

    def test_an_IMPOSSIBLE_pincite_is_equally_discarded(self) -> None:
        """🔑 The discriminating arm. A normalizer that kept only implausible
        pincites would still satisfy the test above while changing the claim."""
        base, _ = normalize_citation("585 U.S. 667 (2018)")
        for page in IMPOSSIBLE:
            got, _ = normalize_citation(f"585 U.S. 667, {page} (2018)")
            assert got == base, (
                f"impossible pincite {page!r} survived normalization as {got!r} — "
                "Beacon may now be able to see it, and the coverage claim that it "
                "cannot must be revisited."
            )

    def test_the_arms_are_not_vacuous(self) -> None:
        """🛑 POSITIVE CONTROL. Every assertion above compares against `base`. If
        `normalize_citation` returned None for all of them the comparisons would
        pass while measuring nothing — the failure that produced this claim in the
        first place, where `checks=[]` meant RUN NOTHING and four identical
        UNVERIFIED arms read exactly like a finding."""
        base, _ = normalize_citation("585 U.S. 667 (2018)")
        assert base == "585 U.S. 667", (
            f"the base citation normalized to {base!r}, so the arms above are not "
            "comparing what they claim to compare"
        )


class TestTheClaimIsRegistered:
    """🛑 THE FIRST VERSION OF THIS TEST WAS VACUOUS AND PASSED BEFORE THE CLAIM
    EXISTED. It asserted `"pincite" in render_statement()`, which was already true
    because a DIFFERENT claim (claims-table disambiguation) mentions pincites in
    its own not-reached list. A pin that passes for another row's reason pins
    nothing. Fire-tested after correcting: it failed before the claim was added."""

    SUBJECT = "Incorrect pincite (right case, wrong page)"

    def test_the_claim_is_registered_under_its_own_subject(self) -> None:
        from beacon.coverage import COVERAGE

        subjects = [c.subject for c in COVERAGE]
        assert self.SUBJECT in subjects, (
            f"no coverage claim with subject {self.SUBJECT!r}; a limitation that "
            "is measured and not declared is the gap this repo keeps finding"
        )

    def test_the_claim_is_NOT_CHECKED_rather_than_partial(self) -> None:
        """PARTIAL would read as 'some pincites are checked'. None are."""
        from beacon.coverage import COVERAGE, CoverageStatus

        claim = next(c for c in COVERAGE if c.subject == self.SUBJECT)
        assert claim.status is CoverageStatus.NOT_CHECKED, (
            f"status is {claim.status!r}; PARTIAL or CHECKED would overstate"
        )

    def test_the_statement_carries_BOTH_blockers(self) -> None:
        """🔑 THE ANTI-FLATTENING ASSERTION. The defect has two independent
        causes — the pincite is discarded in CODE, and the corpus carries no
        page-level pagination as DATA. A statement naming only one implies the
        other is solved, and a fix aimed at one would read as covering both."""
        from beacon.coverage import COVERAGE

        s = next(c for c in COVERAGE if c.subject == self.SUBJECT).statement.lower()
        assert "normalis" in s or "normaliz" in s or "discard" in s, (
            "the statement does not name the CODE blocker (the pincite is "
            "discarded before any check runs)"
        )
        assert "pagination" in s or "case-start" in s, (
            "the statement does not name the DATA blocker (no page-level "
            "pagination to check an interior page against)"
        )

    def test_the_statement_says_the_result_is_VERIFIED_not_an_abstention(self) -> None:
        """🔑 The reader-facing half. Beacon does not go quiet on a wrong pincite
        — it returns VERIFIED. 'Not checked' understates a FALSE CLEAR."""
        from beacon.coverage import COVERAGE

        s = next(c for c in COVERAGE if c.subject == self.SUBJECT).statement
        assert "VERIFIED" in s, (
            "the statement does not say the citation still returns VERIFIED, so a "
            "reader may take this as an abstention rather than a false clear"
        )
