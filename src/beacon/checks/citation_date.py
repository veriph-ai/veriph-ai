"""Citation date — is the year the brief attaches to a citation the decision's year?

Added 2026-09-02 to score the date class; rewritten the same day to READ THE SAME THREE
SOURCES THE SAME WAY as the labeler, so the checker is never stricter than the
answer key on the same data and never lenient where the key is strict:

    D  the opinion's own Decided / Filed line (`beacon.decided_line`, shared)
    F  `clusters.year` — CourtListener's date_filed
    K  the cluster's own Westlaw / Lexis key year (`cluster_year_evidence`)

    D present  →  brief == D            VERIFIED
                  brief == F or == K    UNVERIFIED — the record disagrees with
                                        itself; a brief that matches one of its
                                        sources is never accused
                  otherwise             FLAGGED, warning
    D absent   →  line unread           UNVERIFIED — the line could not be read,
                                        so F and K are not compared without it
                  K present and F == K  compare to F: VERIFIED / FLAGGED
                  otherwise             UNVERIFIED — F uncorroborated

Equality is exact. The ±1 band the first version carried was a design input for
a check that read F and K only; with D as the governing source it is not needed,
and keeping it would have cleared what the key calls an error.

Two things stay the checker's own: an unconfirmed case identity withholds (the
year of a possibly-wrong case is not evidence about the brief), and a citation
whose store row carries no text at all has no D and falls to the F/K rule.

Severity WARNING, not BLOCKING, on the same reasoning as the name mismatch: a
wrong year is a thing a filer must look at, not a thing that stops a filing.
"""

from __future__ import annotations

from datetime import date

from beacon.checks.base import Check, CheckContext, CheckResult
from beacon.schema import Authority, CheckClass, Claim, Determination, Finding, Severity
from beacon.verifier.base import ModelTier


#: Slack on a reporter's first year of publication. Volume 1 of a series often
#: binds opinions decided shortly before the series itself began, so the bound
#: is deliberately loose — this check exists to catch the impossible, not the
#: merely early.
YEAR_SLACK = 1

#: Share of year-bearing citations whose reporter series the local edition table
#: does not carry, measured 2026-09-03 over 25,472 year-bearing citations in the
#: 861-brief corpus. Those citations are NOT year-checked against their series.
UNCOVERED_SERIES_BASELINE = 0.489

#: How far above the baseline the uncovered share may drift before the table is
#: reported as having aged. ⭐ THIS IS THE TABLE'S EXPIRY CONDITION, and it is
#: deliberately not a date. The reason is that a date needs someone to remember
#: it, while a share that rises says so on its own: the citations being written
#: today name series the table was built without. A dependency that announces
#: its own staleness beats one that waits to be audited.
#:
#: 🔴 IT IS A CORPUS CONDITION, NOT A PER-RUN ONE. Until 2026-10-02 each run compared ITS
#: OWN share with this corpus baseline and said "the reporter table looks out of
#: date" — so a brief citing one U.S. Reports case (1 of 1 uncovered) read as
#: evidence the table had aged. One
#: brief's reporter mix is not a sample of the corpus: a Supreme Court-heavy
#: brief is uncovered almost entirely whatever the table's age, and no per-brief
#: N fixes that. The run still DISCLOSES what it skipped; the aging check is a
#: corpus re-measure against the baseline, and nothing in `src` reads this.
UNCOVERED_SERIES_DRIFT = 0.05


class CitationDateCheck(Check):
    check_class = CheckClass.CITATION_DATE
    tier = ModelTier.FIXED_FORM
    requires_source_text = False

    async def run(self, claims: list[Claim], ctx: CheckContext) -> CheckResult:
        findings: list[Finding] = []
        year_bearing = 0
        uncovered: dict[str, int] = {}
        for claim in claims:
            for cited in claim.cited_authorities:
                if cited.year is None:
                    findings.append(
                        self._not_applicable(
                            "the brief attaches no year to this citation",
                            claim_id=claim.claim_id,
                            about_citation=cited.citation,
                        )
                    )
                    continue
                year_bearing += 1
                missing = self._series_absent_from_table(cited)
                if missing is not None:
                    uncovered[missing] = uncovered.get(missing, 0) + 1
                # BEFORE any lookup. A year the citation cannot have is decided
                # without ground truth, and the record must not be the arbiter of
                # a defect the record itself may be carrying.
                impossible = self._impossible_year(claim, cited)
                if impossible is not None:
                    findings.append(impossible)
                    continue
                # need_text: D lives in the opinion's head
                resolution = await ctx.ground_truth.resolve(
                    cited.citation, need_text=True, asserted_name=cited.case_name or None
                )
                # Its own lookup (need_text and the name are in the cache key), so its own row:
                # without it the audit log could not show where a year row's answer came from.
                ctx.record_ground_truth(
                    cited.citation,
                    found=resolution.found,
                    reason=resolution.unavailable_reason,
                )
                findings.append(self._grade(claim, cited, resolution, ctx))
        note = self._coverage_note(year_bearing, uncovered)
        if note is not None:
            findings.append(note)
        return self._result(
            findings,
            nothing_reason=(
                "no citation carrying a year was extracted from this document, so there was no date to test"
            ),
        )

    def _series_absent_from_table(self, cited: Authority) -> str | None:
        """The reporter token, when the edition table does not carry it.

        Returns None both when the series IS carried and when the citation
        cannot be parsed at all — those are different states, and neither is a
        coverage gap in the table. An unparseable citation is a gap somewhere
        else and is not this counter's business to claim.
        """
        from beacon.groundtruth.citation_keys import editions_by_token, split_key
        from beacon.groundtruth.local_store import canonical_key

        parts = split_key(canonical_key(cited.citation))
        if not parts:
            return None
        token = parts[1]
        return None if token in editions_by_token() else token

    def _coverage_note(self, year_bearing: int, uncovered: dict[str, int]) -> Finding | None:
        """What this run did NOT year-check, reported whether or not it is news.

        🔑 A check that did not run must not read as a check that passed, and it
        is the whole reason this is a finding rather than a log line. 48.9% of
        year-bearing citations in the corpus name a series the table does not
        carry, so on a typical brief the SILENT majority is large — and a reader
        seeing no date findings would otherwise conclude the dates were checked.

        It does NOT judge whether the table has aged: that is a corpus
        re-measure against `UNCOVERED_SERIES_BASELINE`, never one brief's share
        (see `UNCOVERED_SERIES_DRIFT`).
        """
        missed = sum(uncovered.values())
        if year_bearing == 0 or missed == 0:
            # Nothing was skipped, so there is nothing to disclose. An UNVERIFIED
            # finding here would assert an absence of checking that did not
            # happen — the mirror of the error this note exists to prevent.
            return None
        share = missed / year_bearing
        worst = sorted(uncovered.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
        named = ", ".join(f"{tok} ({n})" for tok, n in worst) if worst else "none"
        head = (
            f"{missed} of {year_bearing} dated citations were not checked against "
            f"their reporter series"
        )
        basis = (
            f"veriph.ai rejects a year its citation cannot have — later than the "
            f"present, or earlier than the reporter series began. The second half "
            f"needs the series' first year, and the local table carries 33 "
            f"editions. {missed} citations here ({share:.1%}) name a series it "
            f"does not carry and were not checked that way: {named}. Their years "
            f"may still have been compared against the record; this states only "
            f"that the impossible-year test was silent on them."
        )
        # 🔴 NOT_APPLICABLE, NOT UNVERIFIED — corrected 2026-09-03 after the
        # first version shipped as UNVERIFIED and changed the GATE STATUS.
        #
        # `status_for` returns WARNING for ANY unverified finding, so a run in
        # which every citation's date VERIFIED returned `warning` instead of
        # `passed`, with this note as the only difference. That is the value a
        # caller branches on, and the docstring of that function makes the
        # argument itself: nothing downstream reads `basis`, so a bound
        # invisible in the status is a bound that does not exist.
        #
        # ⚠️ Every alternative was tested rather than reasoned about:
        #
        #   UNVERIFIED                     -> warning        (wrong status)
        #   NOT_APPLICABLE                 -> passed         ✅
        #   VERIFIED                       -> REJECTED, needs a grounded
        #                                     authority, and a run-level note
        #                                     grounds nothing
        #   VERIFIED + bounded_negative    -> REJECTED, same reason
        #   UNVERIFIED + bounded_negative  -> REJECTED, the flag qualifies a
        #                                     VERIFIED absence only
        #
        # ⭐ And it is not a workaround. NOT_APPLICABLE states what actually
        # happened: the impossible-year test WAS not applicable to these
        # citations, because their reporter series is absent from the table.
        # The determination describes the check's applicability, which is
        # precisely what this note reports.
        #
        # 🔑 THE COST, stated so it is not discovered later: the note's text no
        # longer renders in the INTERNAL SUMMARY's review section, which shows
        # only FLAGGED, VERIFIED_WITH_MISMATCH and UNVERIFIED. It still renders
        # VERBATIM in the client record's §3, which filters on nothing, and it
        # still counts in both results tables. The reader who most needs it —
        # the one holding the record — keeps it.
        return Finding(
            check=self.check_class,
            claim_id=None,
            determination=Determination.NOT_APPLICABLE,
            summary=head,
            basis=basis,
        )

    def _impossible_year(self, claim: Claim, cited: Authority) -> Finding | None:
        """A year that cannot belong to this citation, decided with NO ground truth.

        🔴 WHY THIS IS NOT REDUNDANT WITH THE THREE-SOURCE COMPARISON BELOW.
        Measured 2026-09-03 over 25,472 year-bearing citations in 861 corpus
        briefs: 10 carry an impossible year, and the comparison already flags
        only 4 of them. The other 6 are the reason this exists.

            905 F.3d 1349 (1990)        not in the store        -> ABSTAIN
            18 F.4th 395 (2013)         not in the store        -> ABSTAIN
            110 F.4th 817 (234)         record uncorroborated   -> ABSTAIN
            108 F.4th 458 (2014)        record uncorroborated   -> ABSTAIN
            61 F. Supp. 3d 740 (2004)   record ALSO says 2004   -> VERIFIED 🛑
            46 F.2d 84 (1912)           record ALSO says 1912   -> VERIFIED 🛑

        ⭐ THE LAST TWO ARE THE ARGUMENT. `F. Supp. 3d` began in 2014 and `F.2d`
        in 1924, so each record carries a year its own reporter makes
        impossible — and the comparison CONFIRMS the brief against it, because
        every source it consults agrees. A check that reads the record cannot
        catch the record. This one consults no record at all, which is why it
        can.

        ⚠️ PHRASED ABOUT THE TEXT. Beacon is handed extracted text and never
        sees the page, so "your brief cites an impossible year" can be false —
        and it would be false
        exactly when someone's own intake misread a digit, which is the
        false-accusation harm this project is most careful about. "The text
        supplied carries a year this citation cannot have" is true either way,
        and a reader holding the document resolves it at a glance.
        """
        from beacon.groundtruth.citation_keys import editions_by_token, split_key
        from beacon.groundtruth.local_store import canonical_key

        year = cited.year
        if year is None:
            return None

        def finding(basis: str) -> Finding:
            return Finding(
                check=self.check_class,
                claim_id=claim.claim_id,
                determination=Determination.FLAGGED,
                severity=Severity.WARNING,
                about_citation=cited.citation,
                summary=f"{cited.citation} carries a year it cannot have: {year}",
                basis=basis,
            )

        # HALF ONE: later than the present. Needs no data and cannot go stale.
        # ⚠️ It also fired ZERO times on the corpus above. Kept because its cost
        # is one comparison and its failure mode is nil, NOT because it is
        # earning anything here — see the coverage claim, which says so.
        if year > date.today().year:
            return finding(
                f"The text supplied dates {cited.citation} to {year}, which has "
                f"not happened yet. No reporter table, record or lookup is "
                f"involved in this finding: a decided case cannot carry a future "
                f"year. If the filing prints a different year, the text given to "
                f"veriph.ai was mis-extracted."
            )

        # HALF TWO: before the reporter series existed. This one has a data
        # dependency and it ABSTAINS wherever the table is silent — 48.9% of
        # year-bearing citations in this corpus, so silence is the common case
        # and must never read as a pass.
        parts = split_key(canonical_key(cited.citation))
        if not parts:
            return None
        edition = editions_by_token().get(parts[1])
        if edition is None:
            return None
        if year < edition.first_year - YEAR_SLACK:
            return finding(
                f"The text supplied dates {cited.citation} to {year}, but "
                f"{edition.name} did not begin publishing until "
                f"{edition.first_year}, so no volume of it can carry that year. "
                f"Reporter start dates come from `reporters_db`, corrected where "
                f"this corpus contradicted it; a series absent from that table is "
                f"not checked at all. If the filing prints a different year, the "
                f"text given to veriph.ai was mis-extracted."
            )
        return None

    def _grade(self, claim: Claim, cited: Authority, resolution, ctx: CheckContext) -> Finding:
        if resolution.not_applicable or not resolution.found or resolution.authority is None:
            return self._unverified(
                f"the year could not be checked: {resolution.unavailable_reason or 'citation not resolved'}",
                claim_id=claim.claim_id,
                about_citation=cited.citation,
                reached=False,
            )
        # ⚠️ `is False`, not falsy. None means no caption was asserted.
        if resolution.name_confirmed is False:
            return self._unverified(
                f"the year attached to {cited.citation} was not checked: the case "
                "identity is not confirmed, and the year of a possibly-wrong case "
                "is not evidence about the brief",
                claim_id=claim.claim_id,
                summary="Year not checked — the case could not be confirmed as the one cited",
                about_citation=cited.citation,
                reached=False,
            )
        # A cite with NO name on a key naming several decisions. The first
        # pick's year, from text or metadata, is not
        # evidence about the brief's.
        if getattr(resolution, "identity_ambiguous", False):
            return self._unverified(
                f"the year attached to {cited.citation} was not checked: the citing "
                "text gives no case name and more than one decision may sit at this "
                "citation, and the year of a possibly-wrong case is not evidence "
                "about the brief",
                claim_id=claim.claim_id,
                summary="Year not checked — more than one decision may sit at this citation",
                about_citation=cited.citation,
                reached=False,
            )
        ay = cited.year
        D = getattr(resolution, "decided_year", None)
        F = resolution.authority.year
        K = getattr(resolution, "year_evidence", None)
        F_as_recorded = F
        # 🔴 Impeach the RECORD's sources before corroboration. The
        # brief-side test above already rejects a cited year later than the
        # present; this is its mirror. Measured 2026-09-05: a record whose
        # Decided line, date_filed and key year all agreed on 2028 FLAGGED a
        # brief citing 2020 — corroboration of two wrong sources read as
        # evidence. A source later than today's year is dropped by name; if
        # nothing plausible remains the record, not the brief, is at fault.
        # The bound is date.today().year on purpose — a product must accept a
        # decision from the year it runs in. The labeler's bound is the corpus
        # collection year; the two rightly diverge on 2027-01-01.
        today = date.today().year
        impeached = {
            name: year
            for name, year in (("Decided line", D), ("date_filed", F), ("key year", K))
            if year is not None and year > today
        }
        if "Decided line" in impeached:
            D = None
        if "date_filed" in impeached:
            F = None
        if "key year" in impeached:
            K = None
        sources = f"Decided line {D}, date_filed {F}, key year {K}"
        if impeached:
            named = ", ".join(f"{n} {y}" for n, y in impeached.items())
            sources += f"; impeached as later than {today}: {named}"
        # A Decided line that could not be read (decided_line "unread"): the other
        # two sources are not compared without it, so no year can pass or be accused
        # here. It runs before the all-impeached return below, so an unread line
        # gives its own reason even when every other source is impeached.
        if D is None and getattr(resolution, "decided_line", None) == "unread":
            return self._unverified(
                f"{cited.citation}: the opinion's Decided line could not be read, so the "
                f"year is not compared with it; no determination on the year ({sources}).",
                summary="Could not verify — the opinion's Decided line could not be read",
                claim_id=claim.claim_id, about_citation=cited.citation,
                reached=False,
            )
        if impeached:
            if D is None and F is None and K is None:
                return self._unverified(
                    f"{cited.citation}: every record source carries a year no decided "
                    f"case can have ({named}) — the record is certainly wrong about its "
                    f"own date, and a record that cannot be right is not evidence against "
                    f"the brief's {ay}. The assertion is undetermined, not accused.",
                    summary="Could not verify — every date in the case record is later than this year",
                    claim_id=claim.claim_id, about_citation=cited.citation,
                    reached=False,
                )

        def verified(against: str) -> Finding:
            return Finding(
                check=self.check_class, claim_id=claim.claim_id,
                determination=Determination.VERIFIED, about_citation=cited.citation,
                summary=f"{cited.citation} ({ay}) — year agrees with the record",
                basis=f"The brief's {ay} matches {against} ({ctx.ground_truth.name}; {sources}).",
                checked_against=[resolution.authority],
            )

        def flagged(against: str) -> Finding:
            return Finding(
                check=self.check_class, claim_id=claim.claim_id,
                determination=Determination.FLAGGED, severity=Severity.WARNING,
                about_citation=cited.citation,
                summary=f"{cited.citation} is cited as {ay}; the decision is from {against}",
                basis=(
                    f"The brief attaches {ay} to {cited.citation}; the record's "
                    f"decision year is {against} and the brief's year matches no "
                    f"record source ({ctx.ground_truth.name}; {sources})."
                ),
                checked_against=[resolution.authority],
            )

        if D is not None:  # D governs
            if ay == D:
                return verified(f"the opinion's own Decided line ({D})")
            if ay == F or ay == K:
                return self._unverified(
                    f"{cited.citation}: the brief's {ay} matches a record source "
                    f"({'date_filed' if ay == F else 'the key year'}) that disagrees "
                    f"with the opinion's own Decided line ({D}) — the record "
                    f"disagrees with itself, so this is not evidence against the brief",
                    summary="Could not verify — the case record's dates disagree with each other",
                    claim_id=claim.claim_id, about_citation=cited.citation,
                    reached=False,
                )
            return flagged(str(D))
        if K is not None and F is not None and F == K:  # D absent: F only when K corroborates
            return verified(f"date_filed ({F}), corroborated by the key year") if ay == F else flagged(str(F))
        return self._unverified(
            f"{cited.citation}: the record carries no Decided line and its "
            f"date_filed ({F_as_recorded}{', impeached' if 'date_filed' in impeached else ''}) "
            f"is not corroborated by a key year ({K}) — no determination on the year "
            f"({sources})",
            summary="Could not verify — the decision date could not be confirmed from the case record",
            claim_id=claim.claim_id, about_citation=cited.citation,
            reached=False,
        )
