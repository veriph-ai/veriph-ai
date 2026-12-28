"""A faithful quotation of a bracketed passage must not be called a misquotation.

Found 2026-08-07 while building the Destfino fixture against real opinion text,
which is the only reason it was found at all — every synthetic fixture to date
used clean prose without reporter line wraps.

THE BUG WAS A COMPOUND, WHICH IS WHY IT SURVIVED.

`strip_bracket_alterations` was applied to the quotation and not to the source.
On its own that was masked: a quotation containing `state[ ] clearly` is usually
a literal substring of the source, so the exact-match path returned before the
asymmetry mattered.

But printed opinions hard-wrap. `Destfino v. Reiswig`, 630 F.3d 952, 958 renders
the passage as `alleged to\\nhave violated`. A brief quoting it as flowing text
defeats exact match — and *then* the bracket asymmetry decides the normalized
comparison, aligning `state` against `te[ ]`.

The result was **NEAR_MISS**, which `_finding_for` reports as **BLOCKING
"Quotation misquotes"** — a false accusation, at the highest severity, against
correctly copied work. That is the exact failure this check exists to prevent and
the one the Princeton benchmark measures at 24–66% for naive systems.
"""

from __future__ import annotations

import pytest

from beacon.checks.quote_integrity import MatchTier, match_quote

#: Verbatim from the real opinion, wrap included.
DESTFINO = (
    "The district court made clear in this order that plaintiffs must amend "
    "their “shotgun pleading” to “state[ ] clearly how each and "
    "every defendant is alleged to\nhave violated plaintiffs’ legal "
    "rights.” The second amended complaint was properly dismissed because "
    "it failed to do this, continuing to make “everyone did everything” "
    "allegations."
)


class TestFaithfulQuotationIsNotAMisquotation:
    def test_bracket_plus_line_wrap_resolves(self):
        """The regression. Faithful quote, source wraps mid-passage."""
        quote = (
            "state[ ] clearly how each and every defendant is alleged to have "
            "violated plaintiffs’ legal rights"
        )
        tier, _ = match_quote(quote, DESTFINO)

        assert tier is not MatchTier.NEAR_MISS, (
            "a faithful quotation was reported as a misquotation — BLOCKING "
            "severity on correct work"
        )
        assert tier in (MatchTier.EXACT, MatchTier.NORMALISED)

    def test_quote_dropping_the_brackets_also_resolves(self):
        """Briefs often silently drop the source's own bracketing."""
        quote = (
            "state clearly how each and every defendant is alleged to have "
            "violated plaintiffs’ legal rights"
        )
        tier, _ = match_quote(quote, DESTFINO)
        assert tier in (MatchTier.EXACT, MatchTier.NORMALISED)

    def test_short_verbatim_phrase_still_exact(self):
        tier, _ = match_quote("everyone did everything", DESTFINO)
        assert tier is MatchTier.EXACT


class TestTheFixDidNotWeakenDetection:
    """Symmetric stripping must not make fabrication easier to pass."""

    @pytest.mark.parametrize(
        "fabricated",
        [
            # On-topic, plausible, and absent — the pattern of a real filing.
            "A shotgun pleading that indiscriminately attributes every "
            "allegation to every defendant deprives each defendant of fair "
            "notice of the claims against him.",
            # Bracketed, to prove brackets are not a way through.
            "plaintiffs [must] plead each defendant's conduct with "
            "particularity in every instance",
        ],
    )
    def test_fabricated_quotations_still_fail(self, fabricated):
        tier, _ = match_quote(fabricated, DESTFINO)
        assert tier is MatchTier.NOT_FOUND

    def test_altered_wording_is_still_caught(self):
        """One inverted word must not slide through as a bracket artifact."""
        tier, _ = match_quote(
            "continuing to make “no one did anything” allegations",
            DESTFINO,
        )
        assert tier is not MatchTier.EXACT
        assert tier in (MatchTier.NEAR_MISS, MatchTier.NOT_FOUND)
