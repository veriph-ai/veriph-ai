"""The attribution check after the fix round.

Each class names the README item it covers. Fixtures are a Markdown document
and the declared sources' texts; the check performs no I/O.
"""

from __future__ import annotations

import pytest

from beacon.attribution_check import DeclaredSource, check_attributions
from beacon.groundtruth.documents import parse_source_ref
from beacon.schema import (
    AttributionOutcome,
    CheckClass,
    Determination,
    SourceKind,
)

DOC = '"You can show your work," Jane Smith said.'
CROSS_TURN = '"we can show our work and ship it," Jane Smith said.'


def _declared(
    kind: SourceKind | str | None, text: str | None, *, target: str = "source"
) -> DeclaredSource:
    value = kind.value if isinstance(kind, SourceKind) else kind
    raw = f"{target} (kind: {value})" if value else target
    return DeclaredSource(parse_source_ref(raw), text)


def _one(document: str, sources: list[DeclaredSource]):
    result = check_attributions(document, sources)
    assert len(result.findings) == 1, [f.summary for f in result.findings]
    return result.findings[0], result


# --- item 1: one speaker, many labels --------------------------------------


class TestVariantLabels:
    @pytest.mark.parametrize(
        "turns",
        [
            "00:00:01 Jane  Smith: we can show our work\n"
            "00:00:02 Jane Smith: and ship it",
            "00:00:01 Jane Smith: we can show our work\n"
            "00:00:02 Jane  Smith: and ship it",
        ],
    )
    def test_variant_spellings_of_one_label_verify(self, turns: str) -> None:
        finding, _ = _one(
            CROSS_TURN,
            [_declared(SourceKind.DIARIZED_TRANSCRIPT, turns)],
        )
        assert finding.determination is Determination.VERIFIED

    def test_two_different_first_names_across_turns_cannot_decide(self) -> None:
        finding, _ = _one(
            CROSS_TURN,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 John Smith: we can show our work\n"
                    "00:00:02 Jane Smith: and ship it",
                )
            ],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert finding.attribution is not None
        assert finding.attribution.outcome is None
        assert "labels cannot be told apart" in finding.basis


# --- item 7: name suffixes, titles, first names ----------------------------


class TestNameRule:
    def test_a_suffix_sharing_surname_in_a_transcript_is_a_mismatch(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Goldsmith: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert finding.attribution.outcome is AttributionOutcome.SPEAKER_MISMATCH

    def test_a_suffix_sharing_surname_in_an_article_is_a_mismatch(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.ARTICLE,
                    '"You can show your work," Goldsmith said.',
                )
            ],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert finding.attribution.outcome is AttributionOutcome.SPEAKER_MISMATCH

    def test_a_name_suffix_matches_the_bare_surname(self) -> None:
        finding, _ = _one(
            '"You can show your work," Smith said.',
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 John Smith Jr.: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED

    def test_a_suffix_on_a_blockquote_credit_matches_the_bare_surname(self) -> None:
        finding, _ = _one(
            "> You can show your work,\n> — John Smith Jr.\n",
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED

    def test_different_first_names_in_a_transcript_cannot_decide(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 John Smith: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert finding.attribution is not None
        assert finding.attribution.outcome is None
        assert "first name cannot be told apart" in finding.basis

    def test_different_first_names_in_an_article_cannot_decide(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.ARTICLE,
                    '"You can show your work," John Smith said.',
                )
            ],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert finding.attribution is not None
        assert finding.attribution.outcome is None
        assert "first name cannot be told apart" in finding.basis

    @pytest.mark.parametrize("label", ["Smith", "Mr. Smith", "Judge Smith"])
    def test_a_bare_or_titled_surname_matches_a_full_name(self, label: str) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    f"00:00:01 {label}: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED

    def test_an_initial_against_a_full_first_name_cannot_decide(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 J. Smith: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert "first name cannot be told apart" in finding.basis

    def test_equal_initials_match(self) -> None:
        finding, _ = _one(
            '"You can show your work," J Smith said.',
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 J. Smith: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED


# --- item 2: capital letters ------------------------------------------------


class TestCapitalLetters:
    @pytest.mark.parametrize(
        "label",
        [
            "Ángela Smith",
            "Élodie Smith",
            "Łukasz Smith",
            "Øyvind Smith",
            "Çağla Smith",
        ],
    )
    def test_a_non_ascii_capital_starts_a_turn_label(self, label: str) -> None:
        finding, _ = _one(
            '"You can show your work," Smith said.',
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    f"00:00:01 {label}: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED

    @pytest.mark.parametrize(
        "label",
        [
            "Ángela Smith",
            "Élodie Smith",
            "Łukasz Smith",
            "Øyvind Smith",
            "Çağla Smith",
        ],
    )
    def test_a_non_ascii_capital_starts_a_blockquote_credit(
        self, label: str
    ) -> None:
        finding, _ = _one(
            f"> You can show your work,\n> — {label}\n",
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED


# --- item 3: word boundaries ------------------------------------------------


class TestWordBoundaries:
    @pytest.mark.parametrize(
        "source_text",
        [
            "The settlement is unfair.",
            "The rule is fairly clear.",
        ],
    )
    def test_a_quotation_inside_a_longer_word_is_not_held(
        self, source_text: str
    ) -> None:
        finding, _ = _one(
            '"fair," Smith said.',
            [_declared(SourceKind.ARTICLE, source_text)],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert finding.attribution.outcome is AttributionOutcome.CONTENT_NOT_FOUND

    def test_a_standalone_word_is_held(self) -> None:
        finding, _ = _one(
            '"fair," Smith said.',
            [_declared(SourceKind.ARTICLE, "It is fair.")],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert (
            finding.attribution.outcome
            is AttributionOutcome.UNATTRIBUTED_IN_SOURCE
        )

    def test_a_turn_does_not_hold_the_word_inside_a_longer_word(self) -> None:
        finding, _ = _one(
            '"fair," Smith said.',
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: the settlement is unfair",
                )
            ],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert finding.attribution.outcome is AttributionOutcome.CONTENT_NOT_FOUND

    def test_an_attribution_content_needs_the_word_on_boundaries(self) -> None:
        # The source holds a standalone "fair", but the anchored attribution
        # holds "unfair", so it does not claim the quotation.
        finding, _ = _one(
            '"fair," Smith said.',
            [
                _declared(
                    SourceKind.ARTICLE,
                    'Fair notice is the rule. He said "unfair".',
                )
            ],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert (
            finding.attribution.outcome
            is AttributionOutcome.UNATTRIBUTED_IN_SOURCE
        )


# --- item 4: a transcript it cannot read ------------------------------------


class TestUnreadableTranscript:
    @pytest.mark.parametrize(
        "first_line",
        [
            "Charles de Gaulle: You can show your work,",
            "McCormack (via Zoom): You can show your work,",
            "00:01 Klapper: You can show your work,",
            "Speaker 1: You can show your work,",
            "The note: You can show your work,",
        ],
    )
    def test_a_label_like_line_that_is_not_a_turn_cannot_decide(
        self, first_line: str
    ) -> None:
        finding, _ = _one(
            DOC,
            [_declared(SourceKind.DIARIZED_TRANSCRIPT, first_line)],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert finding.attribution is not None
        assert finding.attribution.outcome is None
        assert "label-like line is not a turn label" in finding.basis

    def test_no_turn_label_at_all_is_unverified_not_not_held(self) -> None:
        finding, _ = _one(
            DOC,
            [_declared(SourceKind.DIARIZED_TRANSCRIPT, "You can show your work,")],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert "no line is a turn label" in finding.basis

    def test_text_before_the_first_label_cannot_be_placed(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "You can show your work,\n"
                    "00:00:01 Smith: Something else entirely.",
                )
            ],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert "outside every turn" in finding.basis

    def test_a_readable_transcript_without_the_words_is_not_held(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: Something else entirely.",
                )
            ],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert finding.attribution.outcome is AttributionOutcome.CONTENT_NOT_FOUND


# --- item 5: every occurrence -----------------------------------------------


class TestEveryOccurrence:
    @pytest.mark.parametrize(
        "turns",
        [
            "00:00:01 Klapper: You can show your work,\n"
            "00:00:02 Smith: You can show your work,",
            "00:00:01 Smith: You can show your work,\n"
            "00:00:02 Klapper: You can show your work,",
        ],
    )
    def test_a_matching_turn_wins_in_a_transcript_whatever_the_order(
        self, turns: str
    ) -> None:
        finding, _ = _one(
            DOC,
            [_declared(SourceKind.DIARIZED_TRANSCRIPT, turns)],
        )
        assert finding.determination is Determination.VERIFIED

    @pytest.mark.parametrize(
        "source_text",
        [
            '"You can show your work," Klapper said. '
            '"You can show your work," Jane Smith said.',
            '"You can show your work," Jane Smith said. '
            '"You can show your work," Klapper said.',
        ],
    )
    def test_a_matching_attribution_wins_in_an_article_whatever_the_order(
        self, source_text: str
    ) -> None:
        finding, _ = _one(
            DOC,
            [_declared(SourceKind.ARTICLE, source_text)],
        )
        assert finding.determination is Determination.VERIFIED

    @pytest.mark.parametrize(
        "source_text",
        [
            '"You can show your work," John Smith said. '
            '"You can show your work," Klapper said.',
            '"You can show your work," Klapper said. '
            '"You can show your work," John Smith said.',
        ],
    )
    def test_an_undecided_occurrence_beats_a_mismatch_in_one_source(
        self, source_text: str
    ) -> None:
        finding, _ = _one(
            DOC,
            [_declared(SourceKind.ARTICLE, source_text)],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert finding.attribution is not None
        assert finding.attribution.outcome is None
        assert "first name cannot be told apart" in finding.basis


# --- item 6: the empty quotation -------------------------------------------


class TestEmptyQuotation:
    def test_an_empty_quotation_gets_no_finding_but_a_coverage_note(self) -> None:
        result = check_attributions('"“…”", Jane Smith said.', [])
        assert result.findings == []
        [note] = result.coverage
        assert note.check is CheckClass.ATTRIBUTION_INTEGRITY
        assert note.examined == 1
        assert note.reached == 0
        assert note.summary == (
            "attribution not checked: 1 of 1 quotations have no words after "
            "normalization"
        )

    def test_an_empty_blockquote_is_counted_too(self) -> None:
        result = check_attributions("> — Jane Smith\n", [])
        assert result.findings == []
        [note] = result.coverage
        assert note.examined == 1
        assert note.reached == 0

    def test_a_real_quotation_still_numbers_from_one(self) -> None:
        document = (
            '"“…”", Jane Smith said. '
            '"You can show your work," Jane Smith said.'
        )
        finding, result = _one(
            document,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: You can show your work,",
                )
            ],
        )
        assert finding.claim_id == "attribution-1"
        assert finding.determination is Determination.VERIFIED
        [note] = [n for n in result.coverage if "no words" in n.summary]
        assert note.examined == 2
        assert note.reached == 1
        assert note.summary == (
            "attribution not checked: 1 of 2 quotations have no words after "
            "normalization"
        )


# --- rule precedence across sources ----------------------------------------


class TestRulePrecedence:
    def test_a_mismatch_wins_over_a_verifying_source(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Klapper: You can show your work,",
                    target="mismatch",
                ),
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: You can show your work,",
                    target="verify",
                ),
            ],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert finding.attribution.outcome is AttributionOutcome.SPEAKER_MISMATCH
        assert "Klapper" in finding.summary

    def test_a_verifying_source_wins_over_an_unattributed_one(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: You can show your work,",
                    target="verify",
                ),
                _declared(
                    SourceKind.ARTICLE, "You can show your work.", target="own"
                ),
            ],
        )
        assert finding.determination is Determination.VERIFIED

    def test_an_unattributed_source_wins_over_an_undecided_one(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.ARTICLE, "You can show your work.", target="own"
                ),
                _declared(
                    SourceKind.PRIMARY_TEXT,
                    "You can show your work.",
                    target="undecided",
                ),
            ],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert (
            finding.attribution.outcome
            is AttributionOutcome.UNATTRIBUTED_IN_SOURCE
        )

    def test_an_undecided_source_wins_over_an_unreadable_one(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.PRIMARY_TEXT,
                    "You can show your work.",
                    target="undecided",
                ),
                _declared(SourceKind.ARTICLE, None, target="unreadable"),
            ],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert "primary text and no author is declared" in finding.basis


# --- item 8: say only what was compared ------------------------------------


class TestSummaries:
    def test_a_transcript_verified_summary_names_both_labels(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: You can show your work,",
                )
            ],
        )
        assert finding.summary == (
            "the source's turn is labelled 'Smith', which matches the surname "
            "of Jane Smith."
        )

    def test_an_article_verified_summary_names_both_labels(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.ARTICLE,
                    '"You can show your work," Jane Smith said.',
                )
            ],
        )
        assert finding.summary == (
            "the source credits the quotation to 'Jane Smith', which matches "
            "the surname of Jane Smith."
        )

    def test_a_secondary_transcription_verified_summary_says_so(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.SECONDARY_TRANSCRIPTION,
                    '"You can show your work," Jane Smith said.',
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED
        assert finding.attribution is not None
        assert finding.attribution.source_kind is SourceKind.SECONDARY_TRANSCRIPTION
        assert finding.summary == (
            "the source credits the quotation to 'Jane Smith', which matches "
            "the surname of Jane Smith. This is a secondary transcription: it "
            "shows what the transcription says, not what the speaker said."
        )

    def test_the_unattributed_summary_does_not_say_own_words(self) -> None:
        finding, _ = _one(
            DOC,
            [_declared(SourceKind.ARTICLE, "You can show your work.")],
        )
        assert finding.summary == (
            "the source holds these words but no anchored attribution there "
            "names Jane Smith."
        )
        assert "own words" not in finding.summary.lower()

    def test_the_unattributed_secondary_summary_says_it_is_second_hand(self) -> None:
        finding, _ = _one(
            DOC,
            [_declared(SourceKind.SECONDARY_TRANSCRIPTION, "You can show your work.")],
        )
        assert finding.summary == (
            "the source holds these words but no anchored attribution there "
            "names Jane Smith. This is a secondary transcription: it shows what "
            "the transcription says, not what the speaker said."
        )


# --- second fix round, item 1: every holder, every pair ---------------------

CROSS_JOHN = '"we can show our work and ship it," John Smith said.'

_NAMES_UNDECIDED = "cannot be told apart"


def _assert_undecided_by_names(finding) -> None:
    assert finding.determination is Determination.UNVERIFIED
    assert finding.reached is True
    assert finding.attribution is not None
    assert finding.attribution.outcome is None
    assert _NAMES_UNDECIDED in finding.basis


def _assert_undecided_by_suffixes(finding) -> None:
    assert finding.determination is Determination.UNVERIFIED
    assert finding.reached is True
    assert finding.attribution is not None
    assert finding.attribution.outcome is None
    assert "suffixes differ" in finding.basis
    assert "first name" not in finding.basis


class TestEveryHolderEveryPair:
    def test_a_bare_surname_and_a_full_name_cannot_decide_against_a_first_name(
        self,
    ) -> None:
        finding, _ = _one(
            CROSS_JOHN,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: we can show our work\n"
                    "00:00:02 Jane Smith: and ship it",
                )
            ],
        )
        _assert_undecided_by_names(finding)

    def test_a_bare_surname_and_a_full_name_verify_for_the_full_name(self) -> None:
        finding, _ = _one(
            CROSS_TURN,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: we can show our work\n"
                    "00:00:02 Jane Smith: and ship it",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED
        assert finding.summary == (
            "the source's turns are labelled 'Smith' and 'Jane Smith', which "
            "match the surname of Jane Smith."
        )

    def test_three_labels_of_one_person_verify_with_every_label_named(self) -> None:
        finding, _ = _one(
            CROSS_TURN,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: we can show\n"
                    "00:00:02 Jane Smith: our work and\n"
                    "00:00:03 Mr. Smith: ship it",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED
        assert finding.summary == (
            "the source's turns are labelled 'Smith', 'Jane Smith', and "
            "'Mr. Smith', which match the surname of Jane Smith."
        )

    @pytest.mark.parametrize(
        "turns",
        [
            "00:00:01 Smith: we can show\n"
            "00:00:02 Jane Smith: our work and\n"
            "00:00:03 John Smith: ship it",
            "00:00:01 John Smith: we can show\n"
            "00:00:02 Smith: our work and\n"
            "00:00:03 Jane Smith: ship it",
        ],
    )
    def test_three_labels_including_two_people_cannot_decide(
        self, turns: str
    ) -> None:
        # The name rule is not transitive: Smith matches both Jane Smith and
        # John Smith, but Jane Smith and John Smith cannot be told apart.
        finding, _ = _one(
            CROSS_TURN,
            [_declared(SourceKind.DIARIZED_TRANSCRIPT, turns)],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert "labels cannot be told apart" in finding.basis

    @pytest.mark.parametrize(
        "turns",
        [
            "00:00:01 Smith: we can show our work\n"
            "00:00:02 Klapper: and ship it",
            "00:00:01 Klapper: we can show our work\n"
            "00:00:02 Smith: and ship it",
        ],
    )
    def test_two_people_across_turns_are_credited_to_someone_else(
        self, turns: str
    ) -> None:
        finding, _ = _one(
            CROSS_TURN,
            [_declared(SourceKind.DIARIZED_TRANSCRIPT, turns)],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert finding.attribution.outcome is AttributionOutcome.SPEAKER_MISMATCH
        assert "different speakers" in finding.basis


# --- second fix round, item 3: different suffixes ---------------------------


class TestDifferentSuffixes:
    @pytest.mark.parametrize(
        ("document", "label"),
        [
            ('John Smith Jr. said, "You can show your work."', "John Smith Sr."),
            ('John Smith II said, "You can show your work."', "John Smith III"),
            ('John Smith Jr. said, "You can show your work."', "John Smith Esq."),
            ('John Smith Jr. said, "You can show your work."', "John Smith III"),
        ],
    )
    def test_different_suffixes_in_a_transcript_cannot_decide(
        self, document: str, label: str
    ) -> None:
        finding, _ = _one(
            document,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    f"00:00:01 {label}: You can show your work,",
                )
            ],
        )
        _assert_undecided_by_suffixes(finding)

    @pytest.mark.parametrize(
        ("document", "source_text"),
        [
            (
                'John Smith Jr. said, "You can show your work."',
                '"You can show your work," said John Smith Sr.',
            ),
            (
                'John Smith II said, "You can show your work."',
                '"You can show your work," said John Smith III.',
            ),
        ],
    )
    def test_different_suffixes_in_an_article_cannot_decide(
        self, document: str, source_text: str
    ) -> None:
        finding, _ = _one(
            document,
            [_declared(SourceKind.ARTICLE, source_text)],
        )
        _assert_undecided_by_suffixes(finding)

    def test_stacked_suffix_lists_that_differ_cannot_decide(self) -> None:
        finding, _ = _one(
            'John Smith Jr. Esq. said, "You can show your work."',
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 John Smith Esq. Jr.: You can show your work,",
                )
            ],
        )
        _assert_undecided_by_suffixes(finding)

    def test_equal_stacked_suffix_lists_match(self) -> None:
        finding, _ = _one(
            'John Smith Jr. Esq. said, "You can show your work."',
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith Jr. Esq.: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED

    def test_the_same_suffix_on_both_sides_matches(self) -> None:
        finding, _ = _one(
            'John Smith Jr. said, "You can show your work."',
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 John Smith Jr.: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED

    def test_a_suffix_on_the_source_only_is_dropped(self) -> None:
        finding, _ = _one(
            'John Smith Jr. said, "You can show your work."',
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED


# --- second fix round, item 4: unreadable transcript holds joined turns -----


class TestUnreadableTranscriptHoldsJoinedTurns:
    def test_a_cross_turn_quotation_in_an_unreadable_transcript_cannot_decide(
        self,
    ) -> None:
        # The quotation only the joined turns hold: the label words sit between
        # its parts in the whole text, so it is not held there.
        finding, _ = _one(
            CROSS_TURN,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: we can show our work\n"
                    "00:00:02 Smith: and ship it\n"
                    "McCormack (via Zoom): something else",
                )
            ],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert finding.attribution is not None
        assert finding.attribution.outcome is None
        assert "label-like line is not a turn label" in finding.basis

    def test_an_unreadable_transcript_never_credits_someone_else(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "Charles de Gaulle: You can show your work,\n"
                    "00:00:01 Klapper: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert "label-like line is not a turn label" in finding.basis


# --- second fix round, item 5: each undecided reason says why ---------------


def _reason_from_basis(basis: str) -> str:
    """The sentence after the source clause, which is the reason."""
    return basis.split(" holds the quotation, but ", 1)[-1]


class TestUndecidedReasons:
    def test_each_reason_has_its_own_detail(self) -> None:
        name_finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 John Smith: You can show your work,",
                )
            ],
        )
        unreadable_finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "Speaker 1: You can show your work,",
                )
            ],
        )
        unplaceable_finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "You can show your work,\n00:00:01 Smith: Something else.",
                )
            ],
        )
        pronoun_finding, _ = _one(
            DOC,
            [_declared(SourceKind.ARTICLE, 'He said, "You can show your work."')],
        )

        assert "cannot be told apart" in name_finding.basis
        assert "label-like line is not a turn label" in unreadable_finding.basis
        assert "outside every turn" in unplaceable_finding.basis
        assert "uses a pronoun" in pronoun_finding.basis

        phrases = [
            _reason_from_basis(name_finding.basis),
            _reason_from_basis(unreadable_finding.basis),
            _reason_from_basis(unplaceable_finding.basis),
            _reason_from_basis(pronoun_finding.basis),
        ]
        assert len(set(phrases)) == 4


# --- second fix round, item 6: the duplicate-quotation key ------------------


class TestDuplicateQuotationKey:
    def test_the_restored_key_keeps_a_raw_name_variant_as_two_quotations(
        self,
    ) -> None:
        # The same words appear in an attributed quotation and in a blockquote
        # whose credit prints the name with one space instead of two. The
        # restored key compares the speaker as printed, so these stay two
        # quotations; the fix round's name-rule key merged them.
        document = (
            '"You can show your work," Jane  Smith said.\n\n'
            "> You can show your work,\n"
            "> — Jane Smith\n"
        )
        result = check_attributions(
            document,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: You can show your work,",
                )
            ],
        )
        assert [finding.claim_id for finding in result.findings] == [
            "attribution-1",
            "attribution-2",
        ]
        assert all(
            finding.determination is Determination.VERIFIED
            for finding in result.findings
        )


# --- third fix round, item 1: the reason when suffixes decide ---------------


class TestFixPass3SuffixReason:
    def test_a_transcript_turn_with_a_different_suffix_has_its_own_reason(
        self,
    ) -> None:
        finding, _ = _one(
            'John Smith Jr. said, "You can show your work."',
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 John Smith Sr.: You can show your work,",
                )
            ],
        )
        _assert_undecided_by_suffixes(finding)

    def test_an_article_attribution_with_a_different_suffix_has_its_own_reason(
        self,
    ) -> None:
        finding, _ = _one(
            'John Smith Jr. said, "You can show your work."',
            [
                _declared(
                    SourceKind.ARTICLE,
                    '"You can show your work," said John Smith Sr.',
                )
            ],
        )
        _assert_undecided_by_suffixes(finding)

    def test_a_first_name_undecided_result_keeps_its_reason(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 John Smith: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert "first name cannot be told apart" in finding.basis
        assert "suffixes differ" not in finding.basis

    def test_different_first_names_and_suffixes_take_the_suffix_reason(
        self,
    ) -> None:
        # The suffixes are compared before the first names, so this undecided
        # result is a suffix one and never mentions the first name.
        finding, _ = _one(
            'John Smith Jr. said, "You can show your work."',
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Jane Smith Sr.: You can show your work,",
                )
            ],
        )
        _assert_undecided_by_suffixes(finding)

    def test_a_junior_against_an_initial_junior_cannot_decide(self) -> None:
        finding, _ = _one(
            'John Smith Jr. said, "You can show your work."',
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 J. Smith Jr.: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert finding.attribution is not None
        assert finding.attribution.outcome is None
        assert "first name cannot be told apart" in finding.basis


# --- third fix round, item 2: a two-people pair wins ------------------------


class TestFixPass3TwoPeopleWin:
    def test_a_two_people_pair_wins_over_an_undecided_pair(self) -> None:
        # John Smith and Jane Smith cannot be told apart, but Klapper is a
        # pair with each of them, so the quotation is credited to someone else.
        finding, _ = _one(
            CROSS_TURN,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 John Smith: we can show\n"
                    "00:00:02 Jane Smith: our work and\n"
                    "00:00:03 Klapper: ship it",
                )
            ],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert finding.attribution.outcome is AttributionOutcome.SPEAKER_MISMATCH
        assert "different speakers" in finding.basis

    def test_an_undecided_label_and_a_different_person_credit_someone_else(
        self,
    ) -> None:
        # The document's speaker (Jane Smith) is undecided against John Smith,
        # but Klapper is a different person from John Smith.
        finding, _ = _one(
            CROSS_TURN,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 John Smith: we can show our work\n"
                    "00:00:02 Klapper: and ship it",
                )
            ],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert finding.attribution.outcome is AttributionOutcome.SPEAKER_MISMATCH
        assert "different speakers" in finding.basis

    def test_one_person_labels_against_a_different_document_speaker(
        self,
    ) -> None:
        # Smith and Jane Smith are one person under the name rule, but the
        # document names Klapper, so the source credits someone else.
        finding, _ = _one(
            '"we can show our work and ship it," Klapper said.',
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: we can show our work\n"
                    "00:00:02 Jane Smith: and ship it",
                )
            ],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert finding.attribution.outcome is AttributionOutcome.SPEAKER_MISMATCH
        assert "different speakers" not in finding.basis
        assert "not 'Klapper'" in finding.basis


# --- third fix round, item 3: an unreadable transcript with two people ------


class TestFixPass3UnreadableTwoPeople:
    def test_an_unreadable_transcript_with_two_people_is_undecided(self) -> None:
        # The turns hold Smith and Klapper, two people, and the document names
        # Smith. An unreadable transcript may not use that pair to decide, so
        # the result is undecided, never "credits someone else".
        finding, _ = _one(
            '"we can show our work and ship it," Smith said.',
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: we can show our work\n"
                    "00:00:02 Klapper: and ship it\n"
                    "McCormack (via Zoom): something else",
                )
            ],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert finding.attribution is not None
        assert finding.attribution.outcome is None
        assert "label-like line is not a turn label" in finding.basis
        assert "different speakers" not in finding.basis
