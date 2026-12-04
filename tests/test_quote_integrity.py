"""Quote integrity, and the quoting conventions that must not be called fabrication.

Correct quotation deliberately alters the quoted string — ellipses for elision,
brackets for capitalisation, curly quotes from a PDF, line wrapping from a column
layout. Each of these is a chance to tell an author their accurate quotation is
made up. The permissive cases here are as important as the detection ones.
"""

from __future__ import annotations

import pytest

from beacon.checks.quote_integrity import MatchTier, match_quote

OPINION = (
    "We conclude that in the field of public education the doctrine of "
    '"separate but equal" has no place. Separate educational facilities are '
    "inherently unequal. Therefore, we hold that the plaintiffs and others "
    "similarly situated for whom the actions have been brought are, by reason "
    "of the segregation complained of, deprived of the equal protection of the "
    "laws guaranteed by the Fourteenth Amendment."
)


class TestVerbatimAndNormalised:
    def test_exact_quotation(self) -> None:
        tier, _ = match_quote("Separate educational facilities are inherently unequal", OPINION)
        assert tier is MatchTier.EXACT

    def test_curly_quotes_and_dashes_are_not_a_mismatch(self) -> None:
        """A passage copied from a PDF differs only in typography."""
        tier, _ = match_quote(
            "the doctrine of “separate but equal” has no place", OPINION
        )
        assert tier is MatchTier.NORMALISED

    def test_line_wrapping_is_not_a_mismatch(self) -> None:
        tier, _ = match_quote(
            "Separate educational\n   facilities are\ninherently unequal", OPINION
        )
        assert tier in (MatchTier.EXACT, MatchTier.NORMALISED)

    def test_bracketed_capitalisation_alteration(self) -> None:
        """'[S]eparate educational facilities' is correct practice, not fabrication."""
        tier, _ = match_quote(
            "[S]eparate educational facilities are inherently unequal", OPINION
        )
        assert tier is MatchTier.NORMALISED

    def test_case_difference_alone(self) -> None:
        tier, _ = match_quote(
            "SEPARATE EDUCATIONAL FACILITIES ARE INHERENTLY UNEQUAL", OPINION
        )
        assert tier is MatchTier.NORMALISED


class TestElision:
    def test_ellipsis_spanning_omitted_material(self) -> None:
        tier, explanation = match_quote(
            "We conclude that in the field of public education ... Separate "
            "educational facilities are inherently unequal",
            OPINION,
        )
        # Scope 3, Rule A: the left-out text holds "no", so the quotation is not verified.
        assert tier is MatchTier("elided_over_negation")
        assert "in order" in explanation and "holds a negation" in explanation

    def test_unicode_ellipsis_character(self) -> None:
        tier, _ = match_quote(
            "in the field of public education the doctrine … deprived of the equal "
            "protection of the laws",
            OPINION,
        )
        # Scope 3, Rule A: the left-out text holds "no".
        assert tier is MatchTier("elided_over_negation")

    def test_fragments_out_of_order_are_not_verified(self) -> None:
        """Reordering changes meaning; order is part of the quotation."""
        tier, _ = match_quote(
            "Separate educational facilities are inherently unequal ... We conclude "
            "that in the field of public education",
            OPINION,
        )
        assert tier is MatchTier.NOT_FOUND

    def test_trivially_short_fragments_are_not_accepted(self) -> None:
        """'the' ... 'of' appears in everything; coincidence is not verification."""
        tier, explanation = match_quote("the ... of ... we", OPINION)
        assert tier is MatchTier.NOT_FOUND
        assert "too short" in explanation


class TestDetection:
    def test_fabricated_quotation_is_caught(self) -> None:
        tier, _ = match_quote(
            "Segregation in public schools is permissible where facilities are equal",
            OPINION,
        )
        assert tier is MatchTier.NOT_FOUND

    def test_subtly_altered_wording_is_caught(self) -> None:
        """'are not inherently unequal' inverts the holding — the dangerous case.

        Reported as a near miss rather than an absence, because the passage IS in
        the source and the author needs to see the inserted word. Either way it
        must not verify.
        """
        tier, explanation = match_quote(
            "Separate educational facilities are not inherently unequal", OPINION
        )
        assert tier is not MatchTier.EXACT
        assert tier is not MatchTier.NORMALISED
        assert tier in (MatchTier.NEAR_MISS, MatchTier.NOT_FOUND)
        if tier is MatchTier.NEAR_MISS:
            assert "not" in explanation

    def test_empty_source_is_not_a_match(self) -> None:
        tier, _ = match_quote("anything at all", "")
        assert tier is MatchTier.NOT_FOUND


class TestSourceRefParsing:
    @pytest.mark.parametrize(
        ("raw", "kind"),
        [
            ("https://news.example.com/2025/12/brieflark-launches", "url"),
            ("https://example.com/a (Zorvel on Brieflark, Dec 2025)", "url"),
            ("[[made-up-note-name]]", "wikilink"),
            ("raw/notes/2026-07-22-made-up-note.md", "file"),
            ("WebSearch syntheses on Brieflark, Zorvelcheck (2026-05-23)", "prose"),
        ],
    )
    def test_classifies_declared_sources(self, raw: str, kind: str) -> None:
        from beacon.groundtruth.documents import parse_source_ref

        assert parse_source_ref(raw).kind == kind

    def test_url_gloss_is_stripped_from_target(self) -> None:
        from beacon.groundtruth.documents import parse_source_ref

        ref = parse_source_ref("https://example.com/story (a note about it)")
        assert ref.target == "https://example.com/story"

    def test_prose_entries_are_not_retrievable(self) -> None:
        """A described-but-unlinked source must be reported, not silently fetched."""
        from beacon.groundtruth.documents import parse_source_ref

        assert parse_source_ref("Interview with a source, May 2026").is_retrievable is False


class TestManifestParsing:
    MARKDOWN = (
        "---\n"
        'title: "A note"\n'
        "topic: ediscovery\n"
        "sources:\n"
        '  - "https://news.example.com/a-story (ZorvelNotes)"\n'
        "  - raw/ediscovery/note.md\n"
        "  - \"[[another-wiki-page]]\"\n"
        '  - "WebSearch syntheses (2026-05-23)"\n'
        "created: 2026-07-23\n"
        "---\n\n"
        "# Body\n"
    )

    def test_extracts_sources_in_order(self) -> None:
        from beacon.groundtruth.documents import parse_manifest

        refs = parse_manifest(self.MARKDOWN)
        assert [r.kind for r in refs] == ["url", "file", "wikilink", "prose"]

    def test_stops_at_next_frontmatter_key(self) -> None:
        from beacon.groundtruth.documents import parse_manifest

        refs = parse_manifest(self.MARKDOWN)
        assert all("2026-07-23" not in r.raw for r in refs)

    def test_no_frontmatter_yields_nothing(self) -> None:
        from beacon.groundtruth.documents import parse_manifest

        assert parse_manifest("# Just a heading\n\nText.") == []



class TestNearMiss:
    """A quotation that is present but misworded must say what differs.

    "Not found" is the least useful true statement available when the source
    plainly contains the passage. This is the verdict an author can act on.
    """

    def test_dropped_ellipsis_is_reported_as_a_misquotation(self) -> None:
        """The real defect found in Article 10: an elision rendered as continuous speech."""
        source = (
            "It's a lot easier to de-bias the data set than it is to de-bias a "
            "human… You can audit it. You can show your work."
        )
        quote = (
            "It's a lot easier to de-bias the data set than it is to de-bias a "
            "human. You can audit it. You can show your work."
        )
        tier, explanation = match_quote(quote, source)
        assert tier is MatchTier.NEAR_MISS
        assert "misquotation rather than an absence" in explanation

    def test_single_altered_word_is_located_and_named(self) -> None:
        source = "The statute requires notice within thirty days of the filing."
        quote = "The statute requires notice within sixty days of the filing."
        tier, explanation = match_quote(quote, source)
        assert tier is MatchTier.NEAR_MISS
        assert "sixty" in explanation and "thirty" in explanation

    def test_unrelated_text_is_not_forced_into_a_near_miss(self) -> None:
        """Similar shape is not similar wording; a bare absence must stay absent."""
        tier, _ = match_quote(
            "The defendant moved for summary judgment on the contract claim.",
            OPINION,
        )
        assert tier is MatchTier.NOT_FOUND


class TestHyphenation:
    """Printed opinions hyphenate across line breaks; quotations do not.

    A comparison that leaves the break in place reports a correctly copied
    quotation as a misquotation — the false-accusation failure again, arriving
    through typesetting rather than through wording.
    """

    def test_line_break_hyphenation_is_rejoined(self) -> None:
        source = "Separate educational facilities are inher-\nently unequal in context."
        tier, _ = match_quote(
            "Separate educational facilities are inherently unequal", source
        )
        assert tier is MatchTier.NORMALISED

    def test_soft_hyphen_is_ignored(self) -> None:
        source = "The statute is well­settled in this circuit."
        tier, _ = match_quote("The statute is wellsettled in this circuit.", source)
        assert tier in (MatchTier.EXACT, MatchTier.NORMALISED)

    def test_ordinary_hyphen_is_preserved(self) -> None:
        """A hyphen followed by a space is not a line break and must survive."""
        source = "The court applied a well-settled rule of construction here."
        tier, _ = match_quote("a well-settled rule of construction", source)
        assert tier in (MatchTier.EXACT, MatchTier.NORMALISED)
