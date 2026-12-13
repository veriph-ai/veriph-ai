"""A bracketed alteration is a disclosed alteration, like an ellipsis.

🔑 A bracket that REPLACED or ADDED words (`[it]` for "claimed", `[plaintiff]`
inserted) failed every match path, and on the varied VERBATIM set the store-backed check
FLAGGED all 54 bracketed word substitutions as misquotes — an accusation against a
correctly-marked quotation.

Now the words outside the brackets are verified, the brackets are named in the basis,
and a guard keeps a mostly-bracketed quotation from passing. A quotation whose words all
place but that fails the guard is reported UNVERIFIED, "too little unbracketed text to
verify": it used to keep today's FLAG, an accusation against a quotation whose every
word was found.

Each test asserts the tier it exercises, so a fixture that drifts to another tier fails
here rather than passing for a different reason.
"""

from __future__ import annotations

import asyncio

import pytest

from beacon.checks.base import CheckContext
from beacon.checks.quote_integrity import (
    BRACKET_GAP_MAX_CHARS,
    EMPTY_BRACKET,
    MatchTier,
    QuoteIntegrityCheck,
    match_quote,
)
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Claim, Determination, MatterContext

SOURCE = (
    "The district court held that the statute bars recovery for purely economic loss "
    "in every case. The courts held that notice was due to all parties in the action."
)


def tier(quote: str, source: str = SOURCE) -> MatchTier:
    return match_quote(quote, source)[0]


class TestTheBracketedTier:
    def test_a_substituted_word_verifies_and_names_what_it_replaced(self):
        t, why = match_quote("the statute bars [it] for purely economic loss in every case", SOURCE)
        assert t is MatchTier.BRACKETED
        assert "'[it]' in place of 'recovery'" in why

    def test_an_inserted_bracket_verifies_and_is_named_as_inserted(self):
        t, why = match_quote("the statute bars [plaintiff] recovery for purely economic loss", SOURCE)
        assert t is MatchTier.BRACKETED
        assert "'[plaintiff]' inserted" in why

    def test_a_bracket_longer_than_forty_characters_verifies(self):
        long = "[the party that bears the burden of persuasion here]"
        assert len(long) > 40
        t, why = match_quote(f"the statute bars recovery for purely {long} loss in every case", SOURCE)
        assert t is MatchTier.BRACKETED
        assert f"{long!r} in place of 'economic'" in why

    def test_a_leading_bracket_verifies(self):
        t, why = match_quote("[it] bars recovery for purely economic loss in every case", SOURCE)
        assert t is MatchTier.BRACKETED
        assert "'[it]'" in why

    def test_a_bracket_beside_an_ellipsis_verifies(self):
        t, why = match_quote("The courts held . . . [the] notice was due to all parties", SOURCE)
        assert t is MatchTier.BRACKETED
        assert "'[the]'" in why

    def test_a_meaning_changing_bracket_verifies_with_the_change_named(self):
        """The content question belongs to the holding check; this one names it."""
        t, why = match_quote(
            "the statute [does not bar] recovery for purely economic loss in every case", SOURCE)
        assert t is MatchTier.BRACKETED
        assert "'[does not bar]' in place of 'bars'" in why

    def test_the_disclosure_names_every_bracket(self):
        q = "[the] statute bars [its] recovery for purely economic loss in [each] case"
        t, why = match_quote(q, SOURCE)
        assert t is MatchTier.BRACKETED
        for b in ("'[the]'", "'[its]' inserted", "'[each]' in place of 'every'"):
            assert b in why


class TestTodaysPathsStillDecideFirst:
    def test_a_case_change_bracket_stays_normalised(self):
        assert tier("[t]he statute bars recovery for purely economic loss") is MatchTier.NORMALISED

    def test_the_sources_own_brackets_stay_normalised(self):
        src = "The standard is state[ ] clearly in the complaint, and the rule applies."
        assert tier("The standard is state clearly in the complaint", src) is MatchTier.NORMALISED

    def test_the_closing_mark_rule_decides_before_the_bracket_path(self):
        """The terminal-punctuation match is NORMALISED, and it ran before any bracket
        path existed. A merge that put it after this one moved 48 real quotations off it."""
        t, why = match_quote("the statute bars recovery for purely economic loss in every case[,]", SOURCE)
        assert t is MatchTier.NORMALISED
        assert why.startswith("found once the punctuation mark closing the quotation is set aside")

    def test_a_misquote_without_a_bracket_keeps_todays_miss(self):
        """The bracket path needs a `[`; this is NOT_FOUND either way."""
        assert tier("the statute bars recovery for purely economic harm in every case") \
            is MatchTier.NOT_FOUND


class TestWhatStillFails:
    def test_a_wording_error_outside_the_bracket_is_not_bracketed(self):
        """The bracket is faithful, another word is not."""
        t = tier("the statute bars [it] for purely economic harm in every case")
        assert t is not MatchTier.BRACKETED
        assert t in (MatchTier.NEAR_MISS, MatchTier.NOT_FOUND)

    def test_a_dropped_word_beside_an_insertion_is_not_bracketed(self):
        """`[plaintiff]` inserted, "purely" dropped with no ellipsis."""
        assert tier("the statute bars [plaintiff] recovery for economic loss in every case") \
            is not MatchTier.BRACKETED

    def test_a_wording_error_under_the_guard_keeps_todays_miss(self):
        """The guard fails AND a word is wrong. The search fails first,
        so the result is today's, and today's accusation stands."""
        t = tier("the statute bars recovery against [as counsel summarises the remainder]")
        assert t in (MatchTier.NEAR_MISS, MatchTier.NOT_FOUND)

    def test_a_fabrication_under_the_guard_keeps_todays_miss(self):
        """Words from elsewhere, then a long bracket."""
        assert tier("the jury found for plaintiff [as counsel summarises the remainder]") \
            is MatchTier.NOT_FOUND


    def test_the_gap_bound_is_on_the_replaced_words(self):
        """An omission longer than a phrase needs an ellipsis. The bound
        counts the source words the bracket replaced, not the spaces around them."""
        q = "the district court held that the rule [it] applies to every claim in this action"

        def src(n: int) -> str:
            return f"the district court held that the rule {'y' * n} applies to every claim in this action"

        assert tier(q, src(BRACKET_GAP_MAX_CHARS)) is MatchTier.BRACKETED
        assert tier(q, src(BRACKET_GAP_MAX_CHARS + 1)) is not MatchTier.BRACKETED

    def test_a_detached_bracket_cannot_hide_part_of_a_word(self):
        """Beyond the letter of the requirement, disclosed: "court [held]" must not
        match "courts held" by letting the gap swallow the "s"."""
        assert tier("The court [held] that notice was due to all parties") \
            is not MatchTier.BRACKETED

    def test_an_unbalanced_bracket_keeps_todays_result(self):
        assert tier("the statute bars [it for purely economic loss in every case") \
            is MatchTier.NOT_FOUND


class TestFoundInReview:
    """Two defects found in the first build of this path."""

    DIVERSITY = ("The court held that where, as here, there is no diversity of citizenship "
                 "between the parties, the action must be dismissed.")

    def test_a_case_change_bracket_is_not_a_split_point(self):
        """A planted misquote: "as here" dropped, with `[W]here` covering the join.
        Split at `[W]`, "here, there is…" matched inside "as HERE, there is…"."""
        q = "[W]here, there is no diversity of citizenship between the parties"
        assert tier(q, self.DIVERSITY) in (MatchTier.NEAR_MISS, MatchTier.NOT_FOUND)

    def test_a_case_change_is_named_when_another_bracket_verifies(self):
        q = "[T]he court held that where, as here, there is no [federal] diversity of citizenship"
        t, why = match_quote(q, self.DIVERSITY)
        assert t is MatchTier.BRACKETED
        assert "'[federal]' inserted" in why and "'[T]' a change of case" in why

    def test_a_first_word_bracket_inside_a_source_word_does_not_verify(self):
        """`[Re]allowed` against "disallowed": the bracket stands inside the source word.
        A leading-edge bracket must start at a word boundary, or the quotation is
        UNVERIFIED, with the word named."""
        src = "The claim was disallowed in every respect, and the appeal is barred."
        t, why = match_quote("[Re]allowed in every respect, and the appeal is barred", src)
        assert t is MatchTier.BRACKETED_UNDER_GUARD
        assert why.startswith(
            "the bracket joined to the quotation's first word stands inside the source word 'disallowed'")

    def test_an_attached_edge_bracket_that_adds_letters_says_so(self):
        src = "The delay was reasonable in every respect, and the claim is barred."
        t, why = match_quote("[Un]reasonable in every respect, and the claim is barred", src)
        assert t is MatchTier.BRACKETED
        assert "'[Un]' added to the word" in why

    def test_the_search_is_not_exponential(self):
        """Three ellipses and a bracket, last fragment absent, repetitive source: 0.51 s at
        8 KB and over 60 s at 16 KB before memoisation."""
        import time

        unit = "the court held that the rule applies to every claim in the action. "
        src = unit * (16 * 1024 // len(unit))
        q = ("the court held that the rule . . . applies to every claim . . . in the action "
             "[and] . . . a sentence that is nowhere in the source at all")
        start = time.perf_counter()
        assert tier(q, src) is MatchTier.NOT_FOUND
        assert time.perf_counter() - start < 1.0

    def test_a_single_letter_before_a_space_or_after_a_letter_is_an_alteration(self):
        """The case-change reading is narrow: `[a] threat` and `extend[s]` are the author's
        words, and a broader reading withheld 173 real verifications."""
        src = "The agency must extend the deadline, and the party faces the threat of suit."
        t, why = match_quote("The agency must extend[s] the deadline, and the party faces", src)
        assert t is MatchTier.BRACKETED and "'[s]' inserted" in why
        t, why = match_quote("the deadline, and the party faces [a] threat of suit", src)
        assert t is MatchTier.BRACKETED and "'[a]' in place of 'the'" in why

    def test_a_capital_after_a_dropped_leading_word_verifies_on_todays_path(self):
        """`[T]he` for "Accordingly, the" is standard practice, and it is NORMALISED
        before the bracket path is reached. A row that fails with it fails on other words."""
        src = "Accordingly, the court held that the statute bars recovery in every case."
        assert tier("[T]he court held that the statute bars recovery", src) is MatchTier.NORMALISED

    def test_a_letter_inserted_before_a_word_keeps_todays_result(self):
        """The cost of the case-change reading, stated: `[s]he` for "he" reads as "she",
        which the source does not say. It keeps today's result rather than verifying."""
        src = "He was not free to leave the station at any time during the interview."
        assert tier("[s]he was not free to leave the station at any time", src) is MatchTier.NOT_FOUND

    def test_a_multi_letter_edge_bracket_cannot_absorb_a_dropped_clause(self):
        """The dropped-clause case, pinned: `[W]here, there…` was caught while
        `[Wh]ere, there…` verified, "as here" unnamed. Now UNVERIFIED, naming the source
        word "here"; never a pass."""
        t, why = match_quote("[Wh]ere, there is no diversity of citizenship between the parties",
                             self.DIVERSITY)
        assert t is MatchTier.BRACKETED_UNDER_GUARD
        assert why.startswith(
            "the bracket joined to the quotation's first word stands inside the source word 'here'")
        assert tier("[W]here, there is no diversity of citizenship between the parties",
                    self.DIVERSITY) in (MatchTier.NEAR_MISS, MatchTier.NOT_FOUND)

    def test_the_faithful_form_of_the_same_quotation_still_verifies(self):
        assert tier("[Wh]ere, as here, there is no diversity of citizenship between the parties",
                    self.DIVERSITY) is MatchTier.NORMALISED

    def test_the_edge_case_is_reported_unverified_with_its_own_summary(self):
        r = Resolution(found=True, full_text=self.DIVERSITY, opinion_type="010combined",
                       authority=TestTheFinding._AUTH)
        [f] = _run(r, "[Wh]ere, there is no diversity of citizenship between the parties")
        assert f.determination is Determination.UNVERIFIED
        assert f.summary == ("Quotation from 630 F.3d 952 not verified "
                             "(a bracket at its start stands inside a source word)")

class TestUnderTheGuard:
    """The words place, but too few sit outside the brackets: UNVERIFIED, not FLAGGED."""

    def test_under_six_unbracketed_words(self):
        t, why = match_quote("the statute bars recovery for [as counsel summarises the remainder]", SOURCE)
        assert t is MatchTier.BRACKETED_UNDER_GUARD
        assert "5 word(s) outside the brackets, under 6" in why
        assert "'[as counsel summarises the remainder]' at the edge of the quotation" in why

    def test_mostly_bracketed(self):
        q = ("the statute bars recovery for purely [the loss that no party to the "
             "action could recover under any theory]")
        t, why = match_quote(q, SOURCE)
        assert t is MatchTier.BRACKETED_UNDER_GUARD
        assert "6 word(s) outside the brackets against 13 inside them" in why

    def test_short_fragments_only(self):
        q = "the [x] statute [x] bars [x] recovery [x] for [x] purely [x] economic loss"
        t, why = match_quote(q, SOURCE)
        assert t is MatchTier.BRACKETED_UNDER_GUARD
        assert "the longest unbracketed stretch is 13 characters, under 24" in why

    def test_it_ranks_below_a_match_and_above_a_miss(self):
        from beacon.checks.quote_integrity import _TIER_RANK

        assert _TIER_RANK[MatchTier.BRACKETED] < _TIER_RANK[MatchTier.BRACKETED_UNDER_GUARD] \
            < _TIER_RANK[MatchTier.NEAR_MISS]

    def test_it_is_not_an_absence_tier(self):
        from beacon.checks.quote_integrity import _ABSENCE_TIERS

        assert MatchTier.BRACKETED_UNDER_GUARD not in _ABSENCE_TIERS

    def test_verify_article_does_not_count_it_as_confirmed(self, tmp_path, capsys, monkeypatch):
        """`evals/verify_article.py` counted every tier but NOT_FOUND as confirmed."""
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
        (kb / "note.md").write_text(SOURCE + "\n")
        quote = "the statute bars recovery for [as counsel summarises the remainder]"
        draft = tmp_path / "draft.md"
        draft.write_text(f'The note says "{quote}" and more.\n')
        monkeypatch.setattr("sys.argv", ["verify_article", str(draft), "--corpus", str(kb)])
        mod.main()
        out = capsys.readouterr().out
        assert mod.extract_quotes(draft.read_text()) == [quote], "the fixture must extract the quotation"
        assert "0/1 quotations located" in out
        assert "[bracketed_under_guard]" in out.split("NOT FOUND IN CORPUS")[1]


class _Identity:
    def attest(self) -> str:
        return "none/none [test] test direct"


class _Verifier:
    identity = _Identity()

    def assert_independent(self) -> None:
        return None


class _Audit:
    def append(self, *a, **k) -> str:
        return "no-audit"


class _Source:
    name = "test"

    def __init__(self, resolution: Resolution) -> None:
        self._r = resolution

    def corpus_version(self):
        return {"snapshot": "test"}

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return self._r

    async def search(self, q, *, jurisdiction=None, limit=10):
        return []


def _run(resolution: Resolution, quote: str):
    ctx = CheckContext(
        ground_truth=_Source(resolution),
        verifier=_Verifier(),
        audit=_Audit(),
        correlation_id="t",
        context=MatterContext(jurisdiction="ca9"),
        content_digest="t",
    )
    claim = Claim(
        claim_id="c1",
        text=f'The court said "{quote}" in Destfino.',
        cited_authorities=[Authority(citation="630 F.3d 952")],
        quoted_texts=[quote],
    )
    return asyncio.run(QuoteIntegrityCheck().run([claim], ctx)).findings


class TestTheFinding:
    _AUTH = Authority(citation="630 F.3d 952", case_name="Destfino v. Reiswig", retrieved_from="test")
    QUOTE = "the statute bars [it] for purely economic loss in every case"

    def test_verified_against_a_stub_with_the_brackets_named(self):
        """BRACKETED is a match tier, so absence blocking does not withhold it."""
        r = Resolution(found=True, full_text=SOURCE, opinion_type="010combined", authority=self._AUTH)
        assert r.absence_claim_support, "the fixture must block absence claims"
        assert tier(self.QUOTE, r.full_text) is MatchTier.BRACKETED
        [f] = _run(r, self.QUOTE)
        # Scope 3, Rule B: a bracket that changes or adds words reads unverified.
        assert f.determination is Determination.UNVERIFIED and f.reached and f.severity is None
        assert f.summary == "Quotation from 630 F.3d 952 not verified (a bracket changes or adds words)"
        assert "'[it]' in place of 'recovery'" in f.basis
        assert f.basis.startswith("The words outside the brackets")
        assert f.basis.endswith(". " + SCOPE3_B_TAIL)

    def test_under_the_guard_is_unverified_not_flagged(self):
        """Against full text that COULD carry an absence claim, so nothing else withholds."""
        q = "the statute bars recovery for [as counsel summarises the remainder]"
        r = Resolution(found=True, full_text=SOURCE + " " + "The court considered the record. " * 60,
                       opinion_type="010combined", authority=self._AUTH)
        assert not r.absence_claim_support, "the fixture must permit absence claims"
        assert tier(q, r.full_text) is MatchTier.BRACKETED_UNDER_GUARD
        [f] = _run(r, q)
        assert f.determination is Determination.UNVERIFIED
        assert f.severity is None
        assert f.summary == "Quotation from 630 F.3d 952 not verified (too little unbracketed text to verify)"
        assert "NOT a finding that the quotation is inaccurate" in f.basis
        assert "'[as counsel summarises the remainder]'" in f.basis


NEGATION = (
    "The district court cannot review the agency decision in this case, and the court did "
    "not find that the agency acted in bad faith. The proceedings were stayed pending appeal "
    "of the order below. The court must state[ ] clearly the grounds for its ruling in every case."
)


class TestAnEmptyBracket:
    """An empty bracket names nothing, so it can stand in for anything, a dropped "not"
    included. UNVERIFIED, never a pass and never an accusation. Before, `can[]`
    verified against "cannot"."""

    def _unverified(self, quote: str) -> str:
        t, why = match_quote(quote, NEGATION)
        assert t is MatchTier.BRACKETED_UNDER_GUARD, (t, why)
        assert why.startswith(EMPTY_BRACKET)
        return why

    def test_an_attached_empty_bracket_standing_for_not_does_not_verify(self):
        why = self._unverified("The district court can[] review the agency decision in this case")
        assert "'[]' in place of 'not'" in why

    def test_a_detached_empty_bracket_standing_for_cannot_does_not_verify(self):
        why = self._unverified("The district court [] review the agency decision in this case")
        assert "'[]' in place of 'cannot'" in why

    def test_a_detached_bracket_holding_a_space_does_not_verify(self):
        why = self._unverified("The district court [ ] review the agency decision in this case")
        assert "'[ ]' in place of 'cannot'" in why

    def test_a_detached_empty_bracket_for_a_dropped_not_is_unverified_not_accused(self):
        """The shape of a population row: a bare "[]" where the source says "not"."""
        self._unverified("the court did [] find that the agency acted in bad faith")

    def test_the_faithful_negation_keeps_its_tier(self):
        assert tier("The district court can[not] review the agency decision in this case", NEGATION) \
            is MatchTier.NORMALISED

    def test_an_empty_bracket_standing_for_nothing_keeps_its_tier(self):
        assert tier("The proceedings[] were stayed pending appeal of the order below", NEGATION) \
            is MatchTier.NORMALISED
        assert tier("The district court [ ] held that the statute bars recovery") is MatchTier.NORMALISED

    def test_the_sources_own_empty_bracket_keeps_its_tier(self):
        assert tier("The court must state[ ] clearly the grounds for its ruling", NEGATION) \
            is MatchTier.EXACT

    def test_a_quotation_that_does_not_place_keeps_todays_result(self):
        assert tier("The district court can[] review the agency choice in this case", NEGATION) \
            is MatchTier.NOT_FOUND

    def test_the_finding_is_unverified_with_its_own_summary(self):
        q = "The district court can[] review the agency decision in this case"
        r = Resolution(found=True, full_text=NEGATION + " " + "The court considered the record. " * 60,
                       opinion_type="010combined", authority=TestTheFinding._AUTH)
        assert not r.absence_claim_support, "the fixture must permit absence claims"
        [f] = _run(r, q)
        assert f.determination is Determination.UNVERIFIED
        assert f.severity is None
        assert f.summary == "Quotation from 630 F.3d 952 not verified (an empty bracket stands in for omitted text)"
        assert "NOT a finding that the quotation is inaccurate" in f.basis
        assert "'[]' in place of 'not'" in f.basis


ENDINGS = (
    "The proceedings were stayed pending appeal of the order below, and the defendant waived "
    "any objection to venue in the district court. The court's holding that the claim was "
    "barred rests on the rule that the parties submitted their dispute to arbitration before "
    "the deadline. The holdings were affirmed on appeal. The agency retained exclusive authority "
    "over the program is what the statute says. A dispute occurring after the effective date of "
    "the statute is governed by the new rule, and it is plain that the rule and its exceptions "
    "apply to every contract in the record."
)


class TestAWordEndingOmittedByAnEmptyBracket:
    """In standard citation practice `[]` marks letters omitted from a word. An empty bracket joined to a
    stem of 3 or more letters, standing for the whole of an ending that stops at a source word
    boundary, verifies: s, es, 's, d, ed, ing, or a doubled consonant + ed/ing. Every
    other empty bracket stays UNVERIFIED."""

    def _verified(self, quote: str, ending: str) -> None:
        t, why = match_quote(quote, ENDINGS)
        assert t is MatchTier.BRACKETED, (t, why)
        assert f"in place of {ending!r} (letters omitted from the word's ending)" in why

    def _unverified(self, quote: str) -> str:
        t, why = match_quote(quote, ENDINGS)
        assert t is MatchTier.BRACKETED_UNDER_GUARD, (t, why)
        assert why.startswith(EMPTY_BRACKET)
        return why

    def test_a_plural_ending_at_the_edge_verifies(self):
        self._verified("The proceeding[] were stayed pending appeal of the order below", "s")

    def test_a_past_tense_ending_verifies(self):
        self._verified("and the defendant waive[] any objection to venue in the district court", "d")

    def test_an_ing_ending_inside_the_quotation_verifies(self):
        self._verified("The court's hold[] that the claim was barred rests on the rule", "ing")

    def test_a_doubled_consonant_ending_verifies(self):
        self._verified("the rule that the parties submit[] their dispute to arbitration before the deadline", "ted")
        self._verified("A dispute occur[] after the effective date of the statute is governed by the new rule", "ring")

    def test_an_ending_before_punctuation_verifies(self):
        """`complaint[].`: the period after the bracket is not a word joined to it (five
        faithful population rows)."""
        t, why = match_quote("The court dismissed the amended complaint[].",
                             "The court dismissed the amended complaints. The appeal followed.")
        assert t is MatchTier.BRACKETED, (t, why)
        assert "in place of 's' (letters omitted from the word's ending)" in why

    def test_a_negation_before_punctuation_does_not_verify(self):
        t, why = match_quote("The court held that the district court can[].",
                             "The court held that the district court cannot. The appeal followed.")
        assert t is MatchTier.BRACKETED_UNDER_GUARD, (t, why)
        assert why.startswith(EMPTY_BRACKET)

    def test_a_possessive_verifies(self):
        self._verified("The court[] holding that the claim was barred rests on the rule", "'s")

    def test_a_stem_under_three_letters_does_not_verify(self):
        self._unverified("and it i[] plain that the rule and its exceptions apply to every contract")
        self._unverified("it is plain that the rule an[] its exceptions apply to every contract in the record")

    def test_a_dropped_word_after_the_ending_does_not_verify(self):
        """The ending must be the WHOLE gap: `retain[]` for "retained exclusive" drops a word."""
        why = self._unverified("The agency retain[] authority over the program is what the statute says")
        assert "'[]' in place of 'ed exclusive'" in why

    def test_an_ending_not_on_the_list_does_not_verify(self):
        self._unverified(
            "The hold[] were affirmed on appeal. The agency retained exclusive authority over the program")

    def test_an_ending_that_stops_inside_the_source_word_does_not_verify(self):
        """`hold[]s` against "holdings": `ing` is on the list, but the word runs on past it."""
        self._unverified(
            "The hold[]s were affirmed on appeal. The agency retained exclusive authority over the program")

    def test_two_brackets_in_one_group_do_not_verify(self):
        self._unverified("The court's hold[][] that the claim was barred rests on the rule")

    def test_an_empty_bracket_joined_to_the_next_word_does_not_verify(self):
        """`waive[]any`: the ending is right, but the bracket is joined on both sides."""
        self._unverified("and the defendant waive[]any objection to venue in the district court")

    def test_a_possessive_that_runs_on_into_a_word_does_not_verify(self):
        """A run-together source, "court'sholding": the `'s` does not end the word. The
        `[precluded]` keeps the quotation off the NORMALISED path, which strips `[]`."""
        t, why = match_quote("the claim was [precluded] rests on the rule of the court[]",
                             "the claim was barred rests on the rule of the court'sholding below")
        assert t is MatchTier.BRACKETED_UNDER_GUARD, (t, why)
        assert why.startswith(EMPTY_BRACKET)

    def test_an_empty_bracket_beside_an_ellipsis_does_not_verify(self):
        """Paired: the same `hold[]` verifies without the ellipsis, so the ellipsis decides it."""
        self._unverified("The court's hold[] . . . that the claim was [precluded] rests on the rule that the parties")
        t, _ = match_quote("The court's hold[] that the claim was [precluded] rests on the rule that the parties",
                           ENDINGS)
        assert t is MatchTier.BRACKETED

    def test_the_finding_is_verified_and_names_the_ending(self):
        q = "The proceeding[] were stayed pending appeal of the order below"
        r = Resolution(found=True, full_text=ENDINGS, opinion_type="010combined", authority=TestTheFinding._AUTH)
        [f] = _run(r, q)
        # Scope 3, Rule B (D2, literal): an empty bracket excused as a word ending is BRACKETED.
        assert f.determination is Determination.UNVERIFIED and f.reached
        assert f.summary == "Quotation from 630 F.3d 952 not verified (a bracket changes or adds words)"
        assert "'[]' in place of 's' (letters omitted from the word's ending)" in f.basis


#: Scope 3, W-B2: the basis tail of a BRACKETED row.
SCOPE3_B_TAIL = 'A bracketed change can alter what the court said, and veriph.ai does not judge meaning, so the quotation is not verified. This is NOT a finding that the quotation is inaccurate. Compare the bracketed words with the source.'
