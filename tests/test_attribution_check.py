"""The attribution check: does a declared source credit the words to that person?

These tests use documents and declared-source texts written here as fixtures.
The check performs no I/O; the caller supplies both halves.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from beacon.attribution_check import DeclaredSource, check_attributions
from beacon.groundtruth.documents import parse_source_ref
from beacon.schema import (
    AttributionOutcome,
    CheckClass,
    Determination,
    QuoteForm,
    Severity,
    SourceKind,
)

DOC = '"You can show your work," Jane Smith said.'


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


# --- the type ---------------------------------------------------------------


class TestDeclaredSource:
    def test_it_is_frozen_and_has_exactly_the_two_named_fields(self) -> None:
        assert [field.name for field in dataclasses.fields(DeclaredSource)] == [
            "ref",
            "text",
        ]
        source = DeclaredSource(parse_source_ref("notes"), "body")
        with pytest.raises(dataclasses.FrozenInstanceError):
            source.text = "changed"  # type: ignore[misc]


# --- rule 2: the same speaker ----------------------------------------------


class TestVerified:
    def test_a_diarized_source_crediting_the_same_speaker_verifies(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED
        assert finding.severity is None
        assert finding.reached is None
        assert finding.claim_id == "attribution-1"
        assert finding.check is CheckClass.ATTRIBUTION_INTEGRITY
        assert finding.attribution is not None
        assert finding.attribution.speaker == "Jane Smith"
        assert finding.attribution.form_claimed is QuoteForm.VERBATIM
        assert finding.attribution.form_supported is QuoteForm.VERBATIM
        assert finding.attribution.source_kind is SourceKind.DIARIZED_TRANSCRIPT
        assert finding.attribution.outcome is None
        assert finding.basis
        [authority] = finding.checked_against
        assert authority.citation == "source"
        assert authority.retrieved_from == "declared-source"
        assert authority.is_grounded

    def test_an_article_source_with_an_anchored_attribution_verifies(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.ARTICLE,
                    '"You can show your work," Jane Smith said.',
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED
        assert finding.attribution is not None
        assert finding.attribution.source_kind is SourceKind.ARTICLE
        assert finding.checked_against[0].citation == "source"

    def test_a_full_name_matches_its_surname(self) -> None:
        document = '"You can show your work," Bridget McCormack said.'
        finding, _ = _one(
            document,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 McCormack: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED

    def test_a_trailing_possessive_does_not_defeat_the_surname(self) -> None:
        document = '"You can show your work," Bridget McCormack said.'
        finding, _ = _one(
            document,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 McCormack's: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED

    def test_a_quotation_across_two_turns_of_one_speaker_verifies(self) -> None:
        document = '"we can show our work and ship it," Jane Smith said.'
        finding, _ = _one(
            document,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: we can show our work\n"
                    "00:00:02 Smith: and ship it",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED

    def test_a_deciding_source_beats_an_unreadable_one(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(SourceKind.ARTICLE, None),
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: You can show your work,",
                    target="transcript",
                ),
            ],
        )
        assert finding.determination is Determination.VERIFIED
        assert finding.checked_against[0].citation == "transcript"


# --- rule 1: another person -------------------------------------------------


class TestSpeakerMismatch:
    def test_a_different_turn_label_is_a_blocking_mismatch(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Klapper: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.severity is Severity.BLOCKING
        assert finding.attribution is not None
        assert finding.attribution.outcome is AttributionOutcome.SPEAKER_MISMATCH
        assert finding.attribution.source_kind is SourceKind.DIARIZED_TRANSCRIPT
        assert "Klapper" in finding.summary

    def test_a_different_surname_in_an_article_is_a_mismatch(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.ARTICLE,
                    '"You can show your work," Klapper said.',
                )
            ],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert finding.attribution.outcome is AttributionOutcome.SPEAKER_MISMATCH

    def test_a_quotation_across_turns_of_different_speakers_is_a_mismatch(
        self,
    ) -> None:
        document = '"we can show our work and ship it," Jane Smith said.'
        finding, _ = _one(
            document,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: we can show our work\n"
                    "00:00:02 Klapper: and ship it",
                )
            ],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.severity is Severity.BLOCKING
        assert finding.attribution is not None
        assert finding.attribution.outcome is AttributionOutcome.SPEAKER_MISMATCH
        assert "Smith" in finding.basis and "Klapper" in finding.basis

    def test_secondary_transcription_mismatch_says_it_is_second_hand(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.SECONDARY_TRANSCRIPTION,
                    '"You can show your work," Klapper said.',
                )
            ],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert finding.attribution.outcome is AttributionOutcome.SPEAKER_MISMATCH
        assert finding.attribution.source_kind is SourceKind.SECONDARY_TRANSCRIPTION
        assert "secondary transcription" in finding.summary

    def test_the_first_deciding_source_is_the_one_reported(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Klapper: You can show your work,",
                    target="first",
                ),
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Other: You can show your work,",
                    target="second",
                ),
            ],
        )
        assert "Klapper" in finding.summary


# --- rule 3: the source's own words ----------------------------------------


class TestUnattributed:
    def test_an_article_holding_the_words_as_its_own_flags(self) -> None:
        finding, _ = _one(
            DOC,
            [_declared(SourceKind.ARTICLE, "You can show your work.")],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.severity is Severity.WARNING
        assert finding.attribution is not None
        assert (
            finding.attribution.outcome
            is AttributionOutcome.UNATTRIBUTED_IN_SOURCE
        )
        assert finding.attribution.source_kind is SourceKind.ARTICLE

    def test_secondary_transcription_unattributed_says_it_is_second_hand(self) -> None:
        finding, _ = _one(
            DOC,
            [_declared(SourceKind.SECONDARY_TRANSCRIPTION, "You can show your work.")],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert (
            finding.attribution.outcome
            is AttributionOutcome.UNATTRIBUTED_IN_SOURCE
        )
        assert "secondary transcription" in finding.summary


# --- rule 4: held but undecidable ------------------------------------------


class TestUndecided:
    def test_an_article_with_a_pronoun_speaker_is_unverified_reached(self) -> None:
        finding, _ = _one(
            DOC,
            [_declared(SourceKind.ARTICLE, 'He said, "You can show your work."')],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert finding.attribution is not None
        assert finding.attribution.outcome is None
        assert finding.attribution.source_kind is None
        assert "uses a pronoun" in finding.basis

    def test_primary_text_holding_the_words_is_unverified_reached(self) -> None:
        finding, _ = _one(
            DOC,
            [_declared(SourceKind.PRIMARY_TEXT, "You can show your work.")],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert finding.attribution is not None
        assert finding.attribution.outcome is None
        assert "primary text and no author is declared" in finding.basis

    def test_an_undiarized_source_never_mismatches_even_with_another_name(self) -> None:
        finding, _ = _one(
            DOC,
            [_declared(SourceKind.UNDIARIZED_ASR, "Klapper: You can show your work.")],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert finding.attribution is not None
        assert finding.attribution.outcome is None
        assert finding.attribution.source_kind is None
        assert "its kind cannot carry a speaker" in finding.basis

    def test_a_source_with_no_kind_never_mismatches_either(self) -> None:
        finding, result = _one(DOC, [_declared(None, "Klapper: You can show your work.")])
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert finding.attribution is not None
        assert finding.attribution.outcome is None
        assert "its kind cannot carry a speaker" in finding.basis
        assert result.coverage[0].summary == (
            "attribution not checked: 1 of 1 sources declare no kind"
        )

# --- rules 5, 6 and 7: misses and unreadable sources -----------------------


class TestMisses:
    def test_content_not_found_warns_and_does_not_call_the_words_invented(self) -> None:
        finding, _ = _one(
            DOC,
            [_declared(SourceKind.ARTICLE, "Something else entirely.")],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.severity is Severity.WARNING
        assert finding.attribution is not None
        assert finding.attribution.outcome is AttributionOutcome.CONTENT_NOT_FOUND
        assert finding.attribution.source_kind is SourceKind.ARTICLE
        assert "not found in the declared sources" in finding.summary
        assert "fabricated" not in finding.summary.lower()
        assert "invented" not in finding.summary.lower()

    def test_content_not_found_names_the_first_source_that_can_attribute(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(None, "nothing here", target="unkind"),
                _declared(SourceKind.ARTICLE, "nothing here", target="article"),
                _declared(SourceKind.DIARIZED_TRANSCRIPT, "nothing here", target="tr"),
            ],
        )
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert finding.attribution.source_kind is SourceKind.ARTICLE

    def test_all_searched_sources_that_cannot_attribute_are_unverified_not_flagged(
        self,
    ) -> None:
        finding, result = _one(
            DOC,
            [
                _declared(SourceKind.UNDIARIZED_ASR, "nothing here"),
                _declared(None, "nothing here"),
            ],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is True
        assert finding.attribution is not None
        assert finding.attribution.outcome is None
        assert finding.attribution.source_kind is None
        assert "none can decide who said it" in finding.basis
        assert result.coverage[0].examined == 2
        assert result.coverage[0].reached == 1

    def test_an_unreadable_source_makes_the_miss_unverified_not_flagged(self) -> None:
        finding, _ = _one(
            DOC,
            [
                _declared(SourceKind.ARTICLE, None),
                _declared(SourceKind.ARTICLE, "nothing here"),
            ],
        )
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is False
        assert finding.attribution is not None
        assert finding.attribution.outcome is None
        assert finding.attribution.source_kind is None
        assert "could not be obtained" in finding.basis

    def test_no_declared_sources_is_unverified_unreached(self) -> None:
        finding, _ = _one(DOC, [])
        assert finding.determination is Determination.UNVERIFIED
        assert finding.reached is False
        assert finding.attribution is not None
        assert finding.attribution.outcome is None
        assert "document declares no sources" in finding.basis


# --- the blockquote pattern -------------------------------------------------


class TestBlockquoteAttribution:
    @pytest.mark.parametrize("dash", ["—", "--"])
    def test_a_dash_credit_on_the_last_line_is_checkable(self, dash: str) -> None:
        document = f"> You can show your work,\n> {dash} Jane Smith\n"
        finding, _ = _one(
            document,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED
        assert finding.attribution is not None
        assert finding.attribution.speaker == "Jane Smith"

    def test_the_quotation_is_the_block_without_the_credit_line(self) -> None:
        document = '> "You can show your work,"\n> — Jane Smith\n'
        finding, _ = _one(
            document,
            [_declared(SourceKind.ARTICLE, "You can show your work.")],
        )
        # The words are the article's own; if the credit line were part of the
        # quotation this would be CONTENT_NOT_FOUND instead.
        assert finding.determination is Determination.FLAGGED
        assert finding.attribution is not None
        assert (
            finding.attribution.outcome
            is AttributionOutcome.UNATTRIBUTED_IN_SOURCE
        )

    def test_a_blockquote_without_a_dash_credit_is_not_added(self) -> None:
        result = check_attributions(
            "> You can show your work,\n> Jane Smith\n", []
        )
        assert result.findings == []
        assert result.coverage == []

    def test_a_single_line_blockquote_has_no_quotation_left(self) -> None:
        result = check_attributions("> — Jane Smith\n", [])
        assert result.findings == []


# --- ordering ---------------------------------------------------------------


def test_findings_follow_document_order_and_number_from_one() -> None:
    document = (
        '"First words here," Smith said.\n\n'
        '"Second words here," Jones said.\n'
    )
    result = check_attributions(
        document,
        [
            _declared(
                SourceKind.DIARIZED_TRANSCRIPT,
                "00:00:01 Smith: First words here,\n"
                "00:00:02 Jones: Second words here,",
            )
        ],
    )
    assert [f.claim_id for f in result.findings] == [
        "attribution-1",
        "attribution-2",
    ]
    assert [f.determination for f in result.findings] == [
        Determination.VERIFIED,
        Determination.VERIFIED,
    ]
    assert [
        f.attribution.speaker if f.attribution else None for f in result.findings
    ] == ["Smith", "Jones"]


# --- document body ----------------------------------------------------------


def test_frontmatter_is_not_scanned() -> None:
    document = (
        "---\n"
        "note: '\"Ignore me,\" Ghost said.'\n"
        "---\n"
        '"You can show your work," Jane Smith said.\n'
    )
    finding, result = _one(
        document,
        [
            _declared(
                SourceKind.ARTICLE, '"You can show your work," Jane Smith said.'
            )
        ],
    )
    assert len(result.findings) == 1
    assert finding.determination is Determination.VERIFIED
    assert finding.attribution is not None
    assert finding.attribution.speaker == "Jane Smith"


# --- matching normalization -------------------------------------------------


class TestNormalization:
    @pytest.mark.parametrize(
        "quotation",
        [
            "It’s a game‑changer — really",  # curly apostrophe, NB hyphen, em dash
            "IT'S A GAME-CHANGER - REALLY",  # case only
            "It's a game-changer - really,",  # trailing punctuation is stripped
            "Ｉｔ'ｓ a game-changer - really",  # NFKC full-width letters
        ],
    )
    def test_typography_and_case_do_not_decide_a_match(self, quotation: str) -> None:
        document = f'"{quotation}," Jane Smith said.'
        finding, _ = _one(
            document,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: It's a game-changer - really",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED

    def test_a_leading_dash_on_the_quotation_is_stripped(self) -> None:
        document = "“— You can show your work,” Jane Smith said."
        finding, _ = _one(
            document,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: You can show your work,",
                )
            ],
        )
        assert finding.determination is Determination.VERIFIED


# --- what was not checked ---------------------------------------------------


class TestCoverageNotes:
    def test_sources_without_a_kind_are_reported(self) -> None:
        _, result = _one(
            DOC,
            [
                _declared(
                    SourceKind.DIARIZED_TRANSCRIPT,
                    "00:00:01 Smith: You can show your work,",
                    target="a",
                ),
                _declared(None, "nothing", target="b"),
                _declared(None, "nothing", target="c"),
            ],
        )
        [note] = [n for n in result.coverage if "declare no kind" in n.summary]
        assert note.check is CheckClass.ATTRIBUTION_INTEGRITY
        assert note.examined == 3
        assert note.reached == 1
        assert note.summary == (
            "attribution not checked: 2 of 3 sources declare no kind"
        )
        assert note.basis

    def test_uncheckable_attributions_are_reported(self) -> None:
        document = (
            '"You can show your work," Smith said. '
            "Levy says it will ship."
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
        [note] = [n for n in result.coverage if "reported speech" in n.summary]
        assert note.examined == 2
        assert note.reached == 1
        assert note.summary == (
            "attribution not checked: 1 of 2 attributions are reported speech "
            "or name no speaker"
        )

    def test_with_no_checkable_quotation_there_are_only_notes(self) -> None:
        result = check_attributions(
            "He said the project will ship. Levy says it will ship too.", []
        )
        assert result.findings == []
        [note] = result.coverage
        assert note.examined == 2
        assert note.reached == 0
        assert note.summary == (
            "attribution not checked: 2 of 2 attributions are reported speech "
            "or name no speaker"
        )


# --- the normalizer is the schema's one, called on both sides ---------------


def test_the_check_calls_the_normalizer_on_both_speakers(monkeypatch) -> None:
    import beacon.attribution_check as attribution_check
    import beacon.schema as schema

    calls: list[str] = []

    def spy(name: str) -> str:
        calls.append(name)
        return schema.normalize_speaker_name(name)

    monkeypatch.setattr(attribution_check, "normalize_speaker_name", spy)

    document = '"You can show your work," Jane  Smith said.'
    check_attributions(
        document,
        [
            _declared(
                SourceKind.DIARIZED_TRANSCRIPT,
                "00:00:01 Smith: You can show your work,",
            )
        ],
    )

    assert "Jane  Smith" in calls  # the document's speaker
    assert "Smith" in calls  # the source's speaker


def test_the_normalizer_is_called_on_each_variant_label_across_turns(
    monkeypatch,
) -> None:
    """A cross-turn comparison must name each label to the normalizer.

    The document's speaker is compared with every turn label, so one call per
    label can come from the document side. The cross-turn label comparison
    must add its own call: each label is passed to the wrapper at least twice,
    and once only when that comparison skips the normalizer.
    """
    import beacon.attribution_check as attribution_check
    import beacon.schema as schema

    calls: list[str] = []

    def spy(name: str) -> str:
        calls.append(name)
        return schema.normalize_speaker_name(name)

    monkeypatch.setattr(attribution_check, "normalize_speaker_name", spy)

    document = '"we can show our work and ship it," J Smith said.'
    check_attributions(
        document,
        [
            _declared(
                SourceKind.DIARIZED_TRANSCRIPT,
                "00:00:01 Jane  Smith: we can show our work\n"
                "00:00:02 Jane Smith: and ship it",
            )
        ],
    )

    # Once from the document-side comparison, once from the cross-turn
    # comparison of the labels themselves.
    assert calls.count("Jane  Smith") >= 2  # the first turn's label
    assert calls.count("Jane Smith") >= 2  # the second turn's label


def test_the_check_never_copies_an_attribution() -> None:
    module = Path(__file__).resolve().parents[1] / "src" / "beacon" / "attribution_check.py"
    assert "model_copy" not in module.read_text(encoding="utf-8")


def test_no_check_subclass_is_defined_or_registered() -> None:
    # The function must not join the legal-filing registry.
    from beacon.checks.base import Check

    import beacon.attribution_check as attribution_check

    classes = [
        value
        for value in vars(attribution_check).values()
        if isinstance(value, type) and issubclass(value, Check)
    ]
    assert classes == []
