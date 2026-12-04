"""A quotation's edges must meet source word boundaries.

🔑 Every match path was a substring test, so a quotation could begin or end inside
a source word: "constitutional as applied to the petitioner" verified EXACT inside
"unconstitutional as applied to the petitioner", reversing the holding it quoted, and
"The district court can . . . review" verified ELIDED against "cannot review".

Now a path takes only an occurrence whose edges meet word boundaries, and a quotation that
places only with an edge inside a word is UNVERIFIED (EDGE_INSIDE_WORD), naming the word:
never a pass, and never an accusation.

Each test asserts the tier it exercises, so a fixture that drifts to another tier fails
here rather than passing for a different reason.
"""

from __future__ import annotations

import pytest
from test_bracketed_alteration import _run

from beacon.checks.quote_integrity import (
    _ABSENCE_TIERS,
    _TIER_RANK,
    MatchTier,
    _best_match,
    match_quote,
)
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Determination

HOLDING = (
    "We hold that the statute is unconstitutional as applied to the petitioner in this case, "
    "and the courts below erred."
)
REVIEW = (
    "The district court cannot review the agency decision in this case, and the court did "
    "not find that the agency acted in bad faith. The proceedings were stayed pending appeal "
    "of the order below."
)


def _edge(quote: str, source: str, word: str, edge: str) -> str:
    t, why = match_quote(quote, source)
    assert t is MatchTier.EDGE_INSIDE_WORD, (t, why)
    assert why.startswith(edge), why
    assert f"inside the source word {word!r}" in why, why
    return why


BEGINS, ENDS = "the quotation begins", "the quotation ends"
BESIDE = "a fragment of the quotation beside an ellipsis stops"


class TestTheProbesOfSectionOne:
    """Each was EXACT or ELIDED before the fix."""

    def test_a_left_edge_inside_a_negating_prefix(self):
        _edge("constitutional as applied to the petitioner in this case", HOLDING,
              "unconstitutional", BEGINS)

    def test_a_right_edge_that_drops_a_plural(self):
        _edge("in this case, and the court", HOLDING, "courts", ENDS)

    def test_a_right_edge_that_stops_at_a_prefix(self):
        _edge("We hold that the statute is un", HOLDING, "unconstitutional", ENDS)

    def test_a_sloppy_start(self):
        _edge("e hold that the statute is unconstitutional as applied to the petitioner",
              HOLDING, "We", BEGINS)

    def test_an_ellipsis_standing_in_for_a_prefix(self):
        _edge("the statute is . . . constitutional as applied to the petitioner in this case",
              HOLDING, "unconstitutional", BESIDE)

    def test_the_anchored_twin_still_verifies_exact(self):
        q = "the statute is unconstitutional as applied to the petitioner in this case"
        assert match_quote(q, HOLDING)[0] is MatchTier.EXACT

    def test_a_detached_bracket_keeps_its_miss(self):
        q = "statute is [not] constitutional as applied to the petitioner"
        assert match_quote(q, HOLDING)[0] is MatchTier.NOT_FOUND


class TestEveryPath:
    def test_the_first_anchored_occurrence_is_taken_not_the_first_occurrence(self):
        """Found once mid-word and once at word boundaries is anchored."""
        source = HOLDING + " Here the rule is constitutional as applied to the petitioner in this case."
        q = "constitutional as applied to the petitioner in this case"
        assert match_quote(q, source)[0] is MatchTier.EXACT

    def test_an_edge_character_that_is_not_a_letter_is_anchored(self):
        """The quotation's own edge is a comma, so the letter after it does not matter."""
        assert match_quote("in this case,", "in this case,and so")[0] is MatchTier.EXACT

    def test_normalised(self):
        q = "constitutional as  applied to the petitioner in this case"
        assert q not in HOLDING, "the fixture must miss the exact path"
        _edge(q, HOLDING, "unconstitutional", BEGINS)

    def test_normalised_anchored_twin(self):
        q = "unconstitutional as  applied to the petitioner in this case"
        assert match_quote(q, HOLDING)[0] is MatchTier.NORMALISED

    def test_the_closing_mark_rule(self):
        """The source reads "case," where the quotation closes "case."; the left edge is
        checked, the right is a phrase boundary by that rule already."""
        _edge("constitutional as applied to the petitioner in this case.", HOLDING,
              "unconstitutional", BEGINS)

    def test_the_closing_mark_rule_anchored_twin(self):
        q = "unconstitutional as applied to the petitioner in this case."
        t, why = match_quote(q, HOLDING)
        assert t is MatchTier.NORMALISED and "closing the quotation" in why, (t, why)

    def test_an_elided_outer_edge(self):
        _edge("We hold that the statute . . . the courts below er", HOLDING, "erred", ENDS)

    def test_bracketed_outer_edge_not_covered_by_a_bracket(self):
        """The bracket path compares prepared text, which is lowercased, so the word is too."""
        _edge("e hold that the [law] is unconstitutional as applied to the petitioner",
              HOLDING, "we", BEGINS)

    def test_bracketed_right_edge_not_covered_by_a_bracket(self):
        _edge("the [law] is unconstitutional as applied to the petitioner in this case, and the court",
              HOLDING, "courts", ENDS)

    def test_bracketed_edge_beside_an_ellipsis(self):
        _edge("The district court can . . . review the [agency's] decision in this case",
              REVIEW, "cannot", BESIDE)

    def test_bracketed_anchored_twin(self):
        q = "We hold that the [law] is unconstitutional as applied to the petitioner"
        assert match_quote(q, HOLDING)[0] is MatchTier.BRACKETED


class TestAddendumTwo:
    """The fragment BEFORE an ellipsis ends inside a word."""

    def test_can_for_cannot_before_an_ellipsis(self):
        _edge("The district court can . . . review the agency decision in this case", REVIEW,
              "cannot", BESIDE)

    def test_an_empty_bracket_beside_an_ellipsis_is_neither_verified_nor_accused(self):
        source = "The holdings were affirmed on appeal. The agency retained exclusive authority."
        q = "The hold[] . . . were affirmed on appeal. The agency retained exclusive authority"
        t, why = match_quote(q, source)
        assert t in (MatchTier.EDGE_INSIDE_WORD, MatchTier.BRACKETED_UNDER_GUARD), (t, why)

    def test_strategys_control_still_verifies(self):
        q = "The district court cannot . . . the agency decision in this case"
        assert match_quote(q, REVIEW)[0] is MatchTier.ELIDED

    def test_a_word_not_in_the_source_is_still_a_miss(self):
        assert match_quote("may . . . review", REVIEW)[0] is MatchTier.NOT_FOUND


class TestK19TheBracketEdges:
    """Bracket edges beside a source word."""

    def test_a_bracket_joined_to_the_last_word_inside_a_source_word(self):
        q = "In this case the agency denied the claim[s]"
        t, why = match_quote(q, "In this case the agency denied the claimant a hearing on the merits.")
        assert t is MatchTier.BRACKETED_UNDER_GUARD, (t, why)
        assert why.startswith("the bracket joined to the quotation's last word stands inside "
                              "the source word 'claimant'"), why

    def test_the_same_bracket_after_a_whole_word_verifies(self):
        q = "In this case the agency denied the claim[s]"
        t, _ = match_quote(q, "In this case the agency denied the claim a hearing on the merits.")
        assert t is MatchTier.BRACKETED

    def test_extend_s_still_verifies(self):
        q = "the agency retained exclusive authority to extend[s] the"
        t, _ = match_quote(q, "the agency retained exclusive authority to extend the deadline")
        assert t is MatchTier.BRACKETED

    def test_a_leading_case_change_on_a_whole_word_still_verifies(self):
        q = "[Un]reasonable delay by the agency is not excused by the statute"
        t, _ = match_quote(q, "reasonable delay by the agency is not excused by the statute")
        assert t is MatchTier.BRACKETED

    def test_a_capitalised_first_word_after_other_words_is_anchored(self):
        q = "[T]he court did not find that the agency acted in bad faith"
        assert match_quote(q, "Accordingly, the court did not find that the agency acted in "
                              "bad faith.")[0] is MatchTier.NORMALISED

    def test_a_trailing_empty_bracket_is_anchored_at_the_end_of_its_ending(self):
        """`proceeding[]` for "proceedings" ends inside the source word by design."""
        q = "the court did not find that the agency acted in bad faith. The proceeding[]"
        t, why = match_quote(q, REVIEW)
        assert t is MatchTier.BRACKETED, (t, why)
        assert "in place of 's' (letters omitted from the word's ending)" in why


class TestK20TheRanking:
    def test_it_ranks_ahead_of_a_near_miss(self):
        assert _TIER_RANK[MatchTier.BRACKETED_UNDER_GUARD] < _TIER_RANK[MatchTier.EDGE_INSIDE_WORD] \
            < _TIER_RANK[MatchTier.NEAR_MISS] < _TIER_RANK[MatchTier.NOT_FOUND]

    def test_it_is_not_an_absence_tier(self):
        assert MatchTier.EDGE_INSIDE_WORD not in _ABSENCE_TIERS

    def test_a_mid_word_edge_in_one_text_is_not_accused_by_a_near_miss_in_another(self):
        """One stored text lost an em-dash."""
        q = "constitutional as applied to the petitioner in this case"
        near = "the statute is constitutional as applied to the petitioner in that case, and so on."
        assert match_quote(q, near)[0] is MatchTier.NEAR_MISS, "the fixture must near-miss"
        for texts in ([(near, "a"), (HOLDING, "b")], [(HOLDING, "b"), (near, "a")]):
            tier, _, matched_in = _best_match(q, texts)
            assert tier is MatchTier.EDGE_INSIDE_WORD
            assert matched_in == "b"


class TestTheFinding:
    _AUTH = Authority(citation="630 F.3d 952", case_name="Destfino v. Reiswig", retrieved_from="test")
    QUOTE = "constitutional as applied to the petitioner in this case"

    def test_unverified_not_flagged_and_not_verified(self):
        """Against full text that COULD carry an absence claim, so nothing else withholds."""
        r = Resolution(found=True, full_text=HOLDING + " " + "The court considered the record. " * 60,
                       opinion_type="010combined", authority=self._AUTH)
        assert not r.absence_claim_support, "the fixture must permit absence claims"
        [f] = _run(r, self.QUOTE)
        assert f.determination is Determination.UNVERIFIED
        assert f.severity is None
        assert f.summary == ("Quotation from 630 F.3d 952 not verified "
                             "(it begins or ends inside a source word)")
        assert f.basis.startswith("The quotation begins inside the source word 'unconstitutional'")
        assert "NOT a finding that the quotation is inaccurate" in f.basis

    def test_a_trailing_bracket_names_its_edge_in_the_summary(self):
        source = ("In this case the agency denied the claimant a hearing on the merits. "
                  + "The court considered the record. " * 60)
        r = Resolution(found=True, full_text=source, opinion_type="010combined", authority=self._AUTH)
        [f] = _run(r, "In this case the agency denied the claim[s]")
        assert f.determination is Determination.UNVERIFIED
        assert f.summary.endswith("(a bracket at its end stands inside a source word)")

    def test_verify_article_does_not_count_it_as_confirmed(self, tmp_path, capsys, monkeypatch):
        import importlib.util
        import pathlib

        if not (pathlib.Path(__file__).resolve().parents[1] / "evals").is_dir():
            pytest.skip("evals/ is not in this tree (a release)")
        path = pathlib.Path(__file__).resolve().parents[1] / "evals" / "verify_article.py"
        spec = importlib.util.spec_from_file_location("verify_article", path)
        mod = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(__import__("sys").modules, "verify_article", mod)  # dataclasses need it
        spec.loader.exec_module(mod)
        kb = tmp_path / "kb"
        kb.mkdir()
        (kb / "note.md").write_text(HOLDING + "\n")
        quote = "constitutional as applied to the petitioner in this case"
        draft = tmp_path / "draft.md"
        draft.write_text(f'The note says "{quote}" and more.\n')
        monkeypatch.setattr("sys.argv", ["verify_article", str(draft), "--corpus", str(kb)])
        mod.main()
        out = capsys.readouterr().out
        assert mod.extract_quotes(draft.read_text()) == [quote], "the fixture must extract the quotation"
        assert "0/1 quotations located" in out
        assert "[edge_inside_word]" in out.split("NOT FOUND IN CORPUS")[1]
