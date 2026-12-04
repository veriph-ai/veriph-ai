"""The source kind on a declared source.

`parse_source_ref` already strips a trailing parenthetical gloss; a `kind:`
item in that gloss now declares what kind of source it is, and `SourceRef`
answers whether the source can carry an attribution at all.
"""

from __future__ import annotations

import dataclasses

import pytest

from beacon.groundtruth.documents import SourceRef, parse_source_ref
from beacon.schema import SourceKind, supports_attribution


class TestSourceRefShape:
    def test_source_kind_and_speaker_default_to_none(self) -> None:
        ref = parse_source_ref("https://example.com/a")
        assert ref.source_kind is None
        assert ref.speaker is None

    def test_the_declared_fields_are_exactly_these_in_this_order(self) -> None:
        assert [f.name for f in dataclasses.fields(SourceRef)] == [
            "raw",
            "kind",
            "target",
            "source_kind",
            "speaker",
        ]

    @pytest.mark.parametrize(
        ("with_kind", "without_kind", "expected_kind", "expected_target"),
        [
            (
                "https://example.com/a (Zorvel; kind: article)",
                "https://example.com/a (Zorvel)",
                "url",
                "https://example.com/a",
            ),
            (
                "[[note]] (Zorvel; kind: article)",
                "[[note]] (Zorvel)",
                "wikilink",
                "note",
            ),
            (
                "raw/ediscovery/note.md (Zorvel; kind: article)",
                "raw/ediscovery/note.md (Zorvel)",
                "file",
                "raw/ediscovery/note.md",
            ),
            (
                "WebSearch syntheses on the topic (Zorvel; kind: article)",
                "WebSearch syntheses on the topic (Zorvel)",
                "prose",
                "WebSearch syntheses on the topic",
            ),
            (
                # The second `file` branch: a rooted path with no extension.
                "/srv/notes/transcript (Zorvel; kind: article)",
                "/srv/notes/transcript (Zorvel)",
                "file",
                "/srv/notes/transcript",
            ),
        ],
    )
    def test_kind_and_target_survive_a_kind_item_for_every_reference_form(
        self,
        with_kind: str,
        without_kind: str,
        expected_kind: str,
        expected_target: str,
    ) -> None:
        with_ref = parse_source_ref(with_kind)
        without_ref = parse_source_ref(without_kind)
        assert with_ref.kind == without_ref.kind == expected_kind
        assert with_ref.target == without_ref.target == expected_target
        assert with_ref.source_kind == SourceKind.ARTICLE
        assert without_ref.source_kind is None

    def test_source_ref_stays_slotted_and_positional(self) -> None:
        ref = SourceRef("https://example.com/a", "url", "https://example.com/a")
        assert (ref.raw, ref.kind, ref.target) == (
            "https://example.com/a", "url", "https://example.com/a",
        )
        assert ref.source_kind is None
        assert not hasattr(ref, "__dict__")


class TestGlossParsing:
    def test_the_readme_example(self) -> None:
        ref = parse_source_ref("https://example.com/a (Zorvel; kind: article)")
        assert ref.source_kind == SourceKind.ARTICLE

    def test_key_is_case_insensitive_and_space_tolerant(self) -> None:
        ref = parse_source_ref(
            "https://example.com/a (Zorvel; KIND:   primary_text  )"
        )
        assert ref.source_kind == SourceKind.PRIMARY_TEXT

    @pytest.mark.parametrize("value", [k.value for k in SourceKind])
    def test_every_declared_value_parses(self, value: str) -> None:
        ref = parse_source_ref(f"https://example.com/a (note; kind: {value})")
        assert ref.source_kind == SourceKind(value)

    def test_a_member_name_is_not_a_value(self) -> None:
        # "The value must be exactly one of the SourceKind values" — the
        # upper-case member spellings are not among them.
        ref = parse_source_ref("https://example.com/a (note; kind: ARTICLE)")
        assert ref.source_kind is None

    def test_an_unknown_value_gives_none(self) -> None:
        ref = parse_source_ref("https://example.com/a (Zorvel; kind: podcast)")
        assert ref.source_kind is None

    def test_a_gloss_without_a_kind_item_gives_none(self) -> None:
        ref = parse_source_ref("https://example.com/a (Zorvel, 2026-05-23)")
        assert ref.source_kind is None

    def test_no_gloss_at_all_gives_none(self) -> None:
        ref = parse_source_ref("https://example.com/a")
        assert ref.source_kind is None

    def test_a_kind_item_without_a_value_gives_none(self) -> None:
        ref = parse_source_ref("https://example.com/a (Zorvel; kind:)")
        assert ref.source_kind is None

    def test_an_item_that_is_just_kind_counts_as_a_kind_item(self) -> None:
        # An item with no colon still counts, so this is two kind items and
        # the gloss is ambiguous: None, not ARTICLE.
        ref = parse_source_ref("https://example.com/a (kind: article; kind)")
        assert ref.source_kind is None

    def test_two_kind_items_give_none_even_when_they_agree(self) -> None:
        ref = parse_source_ref(
            "https://example.com/a (note; kind: article; kind: article)"
        )
        assert ref.source_kind is None

    def test_two_kind_items_give_none_when_they_disagree(self) -> None:
        # The defect this pins: first-match returned ARTICLE and failed OPEN
        # on a source that cannot carry an attribution.
        ref = parse_source_ref(
            "https://example.com/a (note; kind: article; kind: undiarized_asr)"
        )
        assert ref.source_kind is None

    @pytest.mark.parametrize(
        "gloss",
        [
            "kind: article; KIND: article",  # key case does not matter
            "  kind : article ;  Kind :  primary_text  ",  # nor spacing
            "kind:; kind: article",  # a valueless item still counts
        ],
    )
    def test_two_kind_items_are_counted_by_key_not_value(self, gloss: str) -> None:
        ref = parse_source_ref(f"https://example.com/a ({gloss})")
        assert ref.source_kind is None

    def test_two_kind_items_leave_kind_and_target_unchanged(self) -> None:
        with_two = parse_source_ref(
            "raw/ediscovery/note.md (note; kind: article; kind: undiarized_asr)"
        )
        without = parse_source_ref("raw/ediscovery/note.md (note)")
        assert (with_two.kind, with_two.target) == (without.kind, without.target)
        assert with_two.source_kind is None

    def test_the_kind_item_need_not_be_first(self) -> None:
        ref = parse_source_ref(
            "raw/ediscovery/notes.md "
            "(CiteLaw, researched 2026-05-23; kind: secondary_transcription)"
        )
        assert ref.kind == "file"
        assert ref.source_kind == SourceKind.SECONDARY_TRANSCRIPTION

    def test_a_file_source_kind_round_trips(self) -> None:
        ref = parse_source_ref("raw/ediscovery/notes.md (kind: primary_text)")
        assert ref.kind == "file"
        assert ref.source_kind == SourceKind.PRIMARY_TEXT

    def test_supports_attribution_property_reads_the_parsed_kind(self) -> None:
        diarized = parse_source_ref("https://example.com/a (kind: diarized_transcript)")
        undiarized = parse_source_ref("https://example.com/a (kind: undiarized_asr)")
        unkind = parse_source_ref("https://example.com/a")
        assert diarized.supports_attribution is True
        assert undiarized.supports_attribution is False
        assert unkind.supports_attribution is False
        # And it agrees with the standalone predicate.
        for ref in (diarized, undiarized, unkind):
            assert ref.supports_attribution == supports_attribution(ref.source_kind)
