"""The attribution contract in `beacon.schema`.

A finding may say a quotation's words were altered, but until now the schema
could not carry WHO the quotation is attributed to, what form the document
claims, or whether the source can carry an attribution at all. These tests pin
that vocabulary: the enums, the two predicates on a source kind, the severity
mapping, the `Attribution` record and its one rule, and the optional
`Finding.attribution` field.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from beacon.schema import (
    ATTRIBUTION_OUTCOME_SEVERITY,
    Attribution,
    AttributionOutcome,
    Finding,
    QuoteForm,
    Severity,
    SourceKind,
    attribution_degraded,
    normalize_speaker_name,
    supports_attribution,
)

FIVE_KINDS = [
    SourceKind.DIARIZED_TRANSCRIPT,
    SourceKind.UNDIARIZED_ASR,
    SourceKind.ARTICLE,
    SourceKind.PRIMARY_TEXT,
    SourceKind.SECONDARY_TRANSCRIPTION,
]


class TestSourceKind:
    def test_exactly_these_members_and_values(self) -> None:
        assert [(k.name, k.value) for k in SourceKind] == [
            ("DIARIZED_TRANSCRIPT", "diarized_transcript"),
            ("UNDIARIZED_ASR", "undiarized_asr"),
            ("ARTICLE", "article"),
            ("PRIMARY_TEXT", "primary_text"),
            ("SECONDARY_TRANSCRIPTION", "secondary_transcription"),
        ]

    @pytest.mark.parametrize("kind", FIVE_KINDS)
    def test_members_are_string_enum(self, kind: SourceKind) -> None:
        assert isinstance(kind, str)


class TestSupportsAttribution:
    def test_none_carries_nothing(self) -> None:
        assert supports_attribution(None) is False

    def test_undiarized_asr_cannot_carry_one(self) -> None:
        # A raw machine transcript with no speaker labels cannot show who said a line.
        assert supports_attribution(SourceKind.UNDIARIZED_ASR) is False

    @pytest.mark.parametrize(
        "kind",
        [
            SourceKind.DIARIZED_TRANSCRIPT,
            SourceKind.ARTICLE,
            SourceKind.PRIMARY_TEXT,
            SourceKind.SECONDARY_TRANSCRIPTION,
        ],
    )
    def test_the_other_four_can(self, kind: SourceKind) -> None:
        assert supports_attribution(kind) is True

    def test_an_unknown_kind_fails_closed(self) -> None:
        assert supports_attribution("press_release") is False


class TestAttributionDegraded:
    def test_only_secondary_transcription_is_degraded(self) -> None:
        assert attribution_degraded(SourceKind.SECONDARY_TRANSCRIPTION) is True

    @pytest.mark.parametrize(
        "kind",
        [
            None,
            SourceKind.DIARIZED_TRANSCRIPT,
            SourceKind.UNDIARIZED_ASR,
            SourceKind.ARTICLE,
            SourceKind.PRIMARY_TEXT,
        ],
    )
    def test_everything_else_is_not(self, kind: SourceKind | None) -> None:
        assert attribution_degraded(kind) is False


class TestQuoteForm:
    def test_exactly_three_forms(self) -> None:
        assert [(f.name, f.value) for f in QuoteForm] == [
            ("VERBATIM", "verbatim"),
            ("PARAPHRASE", "paraphrase"),
            ("REPORTED", "reported"),
        ]


class TestAttributionOutcome:
    def test_exactly_five_outcomes(self) -> None:
        assert [(o.name, o.value) for o in AttributionOutcome] == [
            ("SPEAKER_MISMATCH", "speaker_mismatch"),
            ("CONTENT_ALTERED", "content_altered"),
            ("UNATTRIBUTED_IN_SOURCE", "unattributed_in_source"),
            ("CONTENT_NOT_FOUND", "content_not_found"),
            ("FORM_OVERCLAIM", "form_overclaim"),
        ]

    def test_severity_map_covers_every_outcome(self) -> None:
        assert set(ATTRIBUTION_OUTCOME_SEVERITY) == set(AttributionOutcome)

    @pytest.mark.parametrize(
        ("outcome", "severity"),
        [
            (AttributionOutcome.SPEAKER_MISMATCH, Severity.BLOCKING),
            (AttributionOutcome.CONTENT_ALTERED, Severity.BLOCKING),
            (AttributionOutcome.UNATTRIBUTED_IN_SOURCE, Severity.WARNING),
            (AttributionOutcome.CONTENT_NOT_FOUND, Severity.WARNING),
            (AttributionOutcome.FORM_OVERCLAIM, Severity.WARNING),
        ],
    )
    def test_severities(
        self, outcome: AttributionOutcome, severity: Severity
    ) -> None:
        assert ATTRIBUTION_OUTCOME_SEVERITY[outcome] is severity


class TestAttribution:
    def test_minimal_record(self) -> None:
        a = Attribution(speaker="Karen Towner", form_claimed=QuoteForm.VERBATIM)
        assert a.form_supported is None
        assert a.source_kind is None
        assert a.outcome is None

    def test_frozen(self) -> None:
        a = Attribution(speaker="Karen Towner", form_claimed=QuoteForm.VERBATIM)
        with pytest.raises(ValidationError):
            a.speaker = "Someone Else"

    @pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
    def test_a_blank_speaker_is_rejected(self, blank: str) -> None:
        with pytest.raises(ValidationError):
            Attribution(speaker=blank, form_claimed=QuoteForm.VERBATIM)

    @pytest.mark.parametrize(
        "given", [" Jane Smith ", "\tJane Smith\n", "  Jane Smith"]
    )
    def test_the_speaker_is_stripped_at_the_edges(self, given: str) -> None:
        a = Attribution(speaker=given, form_claimed=QuoteForm.VERBATIM)
        assert a.speaker == "Jane Smith"

    def test_interior_whitespace_collapses(self) -> None:
        a = Attribution(
            speaker="  Jane  Smith  ", form_claimed=QuoteForm.VERBATIM
        )
        assert a.speaker == "Jane Smith"

    def test_a_padded_name_compares_equal_to_an_unpadded_one(self) -> None:
        padded = Attribution(speaker=" Jane Smith ", form_claimed=QuoteForm.VERBATIM)
        plain = Attribution(speaker="Jane Smith", form_claimed=QuoteForm.VERBATIM)
        assert padded.speaker == plain.speaker

    def test_supports_attribution_reads_the_source_kind(self) -> None:
        diarized = Attribution(
            speaker="K", form_claimed=QuoteForm.VERBATIM,
            source_kind=SourceKind.DIARIZED_TRANSCRIPT,
        )
        undiarized = Attribution(
            speaker="K", form_claimed=QuoteForm.VERBATIM,
            source_kind=SourceKind.UNDIARIZED_ASR,
        )
        unkind = Attribution(speaker="K", form_claimed=QuoteForm.VERBATIM)
        assert diarized.supports_attribution is True
        assert undiarized.supports_attribution is False
        assert unkind.supports_attribution is False

    def test_degraded_reads_the_source_kind(self) -> None:
        secondary = Attribution(
            speaker="K", form_claimed=QuoteForm.VERBATIM,
            source_kind=SourceKind.SECONDARY_TRANSCRIPTION,
        )
        primary = Attribution(
            speaker="K", form_claimed=QuoteForm.VERBATIM,
            source_kind=SourceKind.PRIMARY_TEXT,
        )
        assert secondary.degraded is True
        assert primary.degraded is False

    def test_an_attributable_source_may_carry_an_outcome(self) -> None:
        a = Attribution(
            speaker="K", form_claimed=QuoteForm.VERBATIM,
            source_kind=SourceKind.DIARIZED_TRANSCRIPT,
            outcome=AttributionOutcome.SPEAKER_MISMATCH,
        )
        assert a.outcome is AttributionOutcome.SPEAKER_MISMATCH

    @pytest.mark.parametrize(
        "kind", [None, SourceKind.UNDIARIZED_ASR]
    )
    @pytest.mark.parametrize("outcome", list(AttributionOutcome))
    def test_a_source_that_cannot_carry_one_never_gets_an_outcome(
        self, kind: SourceKind | None, outcome: AttributionOutcome
    ) -> None:
        with pytest.raises(ValidationError):
            Attribution(
                speaker="K", form_claimed=QuoteForm.VERBATIM,
                source_kind=kind, outcome=outcome,
            )

    def test_no_outcome_is_fine_on_a_source_that_cannot_carry_one(self) -> None:
        a = Attribution(
            speaker="K", form_claimed=QuoteForm.VERBATIM,
            source_kind=SourceKind.UNDIARIZED_ASR,
        )
        assert a.outcome is None


class TestNormalizeSpeakerName:
    @pytest.mark.parametrize(
        "given",
        [
            "Jane  Smith",  # doubled space
            "Jane\tSmith",  # tab
            "Jane\nSmith",  # line break
            "Jane\xa0Smith",  # no-break space
            "  Jane   Smith  ",  # runs at the edges too
        ],
    )
    def test_whitespace_runs_collapse_to_one_space(self, given: str) -> None:
        assert normalize_speaker_name(given) == "Jane Smith"

    def test_it_changes_nothing_else(self) -> None:
        assert normalize_speaker_name("  O’Brien-Smith  ") == "O’Brien-Smith"
        assert normalize_speaker_name("jane smith") == "jane smith"

    def test_a_blank_name_normalizes_to_empty(self) -> None:
        assert normalize_speaker_name(" \t\n\xa0 ") == ""

    def test_the_check_module_uses_the_one_normalizer(self) -> None:
        import beacon.attribution_check as check
        import beacon.schema as schema

        assert (
            check.normalize_speaker_name is schema.normalize_speaker_name
        )


class TestFindingAttribution:
    def test_field_defaults_to_none_and_constructing_without_it_is_unchanged(
        self,
    ) -> None:
        from beacon.schema import Authority, CheckClass, Determination

        grounded = Authority(citation="347 U.S. 483", retrieved_from="courtlistener")
        finding = Finding(
            check=CheckClass.QUOTE_INTEGRITY,
            determination=Determination.VERIFIED,
            summary="matched",
            basis="the quotation appears verbatim in the source",
            checked_against=[grounded],
        )
        assert finding.attribution is None

    def test_carries_an_attribution_when_given(self) -> None:
        from beacon.schema import CheckClass, Determination

        attribution = Attribution(
            speaker="Karen Towner",
            form_claimed=QuoteForm.PARAPHRASE,
            source_kind=SourceKind.DIARIZED_TRANSCRIPT,
        )
        finding = Finding(
            check=CheckClass.QUOTE_INTEGRITY,
            determination=Determination.FLAGGED,
            severity=Severity.WARNING,
            summary="paraphrase presented as verbatim",
            basis="the source supports a paraphrase, not the words as printed",
            attribution=attribution,
        )
        assert finding.attribution is attribution
