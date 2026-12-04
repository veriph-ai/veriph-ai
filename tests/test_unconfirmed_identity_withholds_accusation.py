"""Withhold the ACCUSATION, not the TEXT.

## The defect this closes

`names.names_agree` SKIPS a side it cannot read, so a caption the extractor
half-read clears on its other half with one party never compared. Measured on
the eval corpus: 21 of 485 clears (4.3%) were decided by a single side, one of
them by a party shared by 762,569 corpus captions.

That reached `_apply_name_confirmation`, which set `name_confirmed=True` and
RETAINED the opinion text — defeating the one mechanism built to stop the wrong
case's text reaching the quotation checks. The false-accusation path.

## Why the obvious fix was rejected, measured

Requiring both sides before retaining text withholds from 21 of 485 text-bearing
clears — and ALL 21 ARE CORRECT RESOLVES (`R. Co. v. Tompkins` → `Erie Railroad
v. Tompkins`; `Inc. v. Natural Res. Def. Council` → `Chevron U.S.A. Inc. v.
NRDC`). It costs 4.3% of quotation coverage to close a hole with no observed
harm.

    ⭐ A quotation check against unconfirmed text is ASYMMETRIC:
        FOUND     -> still evidence the language appears at this citation
        NOT FOUND -> no evidence at all, reported BLOCKING against a brief

    So the text stays and the accusation goes.
"""

from __future__ import annotations

import inspect

import pytest

from beacon.caption_grade import GradeBasis, MatchLikelihood, grade_captions
from beacon.groundtruth.courtlistener import Resolution, _apply_name_confirmation
from beacon.schema import Authority

ONE_SIDED = ("Inc. v. United States", "Some Other Plaintiff v. United States")
BOTH_AGREE = ("Smith v. Jones", "Smith v. Jones")
BOTH_DIFFER = (
    "Heartland Regional Med. Ctr. v. Sebelius",
    "Denmark v. Liberty Life Assurance Co.",
)


def _resolve(cited: str, resolved: str) -> Resolution:
    r = Resolution(
        found=True,
        authority=Authority(citation="410 U.S. 113", case_name=resolved),
        full_text="THE OPINION TEXT",
    )
    return _apply_name_confirmation(r, cited)


class TestTheResolveGateKeepsTextAndWithholdsConfirmation:
    def test_a_one_sided_clear_keeps_its_text(self):
        """The 4.3% coverage this change exists to preserve."""
        out = _resolve(*ONE_SIDED)
        assert out.full_text == "THE OPINION TEXT"

    def test_but_does_not_claim_the_identity_is_confirmed(self):
        out = _resolve(*ONE_SIDED)
        assert out.name_confirmed is False, (
            "before this change it was True — a citation clearing on half a "
            "caption while the other party was never compared"
        )

    def test_a_genuine_disagreement_still_withholds_text(self):
        """The pre-existing protection must survive. If this regresses, the "
        change traded one hole for another."""
        out = _resolve(*BOTH_DIFFER)
        assert out.full_text is None
        assert out.name_confirmed is False

    def test_a_full_agreement_is_unchanged(self):
        out = _resolve(*BOTH_AGREE)
        assert out.full_text == "THE OPINION TEXT"
        assert out.name_confirmed is True


class TestTheGateIsTheSTRUCTURALFACTNotTheGRADE:
    """🛑 The load-bearing test in this file.

    A graded number is a knob, and a knob that gates safety can be turned under
    scoring pressure. `_mismatch_reason` already carries a pre-registration
    against exactly that. Had the grade become the gate, that guard would have
    been routed around by a change that never mentions it.
    """

    def test_confirmation_is_derived_from_both_sides_readable(self):
        src = inspect.getsource(_apply_name_confirmation)
        assert "both_sides_readable" in src
        assert "caption_grade" not in src.split("name_confirmed =")[1].split("\n")[0], (
            "name_confirmed must not be computed from the grade"
        )

    def test_a_low_grade_with_both_sides_compared_still_confirms(self):
        """Grade 1 on a genuine both-sides comparison: the caption AGREES on
        both sides, so identity is confirmed however weak the grade looks.
        A grade-driven gate would get this wrong."""
        out = _resolve("Doe v. Doe", "Doe v. Doe")
        assert out.name_confirmed is True

    def test_a_high_grade_cannot_be_manufactured_to_open_the_gate(self):
        g = grade_captions(*ONE_SIDED, party_frequency=lambda p: 1)
        assert g.likelihood is MatchLikelihood.MODERATE  # best a one-sided gets
        assert _resolve(*ONE_SIDED).name_confirmed is False, (
            "even the most favorable discriminating-power reading must not "
            "confirm an identity that was never tested on both sides"
        )


class TestTheGradeItself:
    @pytest.mark.parametrize(
        "cited,resolved,expected,basis",
        [
            ("Smith v. Jones", "Smith v. Jones", 5, GradeBasis.BOTH_SIDES_DIRECT),
            (
                "EEOC v. Jones",
                "Equal Employment Opportunity Commission v. Jones",
                4,
                GradeBasis.BOTH_SIDES_EQUIVALENCE,
            ),
            ("Plyer v. Doe", "Plyler v. Doe", 3, GradeBasis.NEAR_IDENTICAL_PARTY),
            (
                "Regional Med. Ctr. v. Sebelius",
                "Heartland Regional Medical Center v. Leavitt",
                2,
                GradeBasis.SOLE_PARTY_DIFFERS,
            ),
            ("Doe v. GTE Corp.", "Speer v. State", 1, GradeBasis.BOTH_PARTIES_DIFFER),
        ],
    )
    def test_grades_and_their_bases(self, cited, resolved, expected, basis):
        g = grade_captions(cited, resolved)
        assert int(g.likelihood) == expected
        assert g.basis is basis

    @pytest.mark.parametrize(
        "frequency,expected,basis",
        [
            (7, 3, GradeBasis.ONE_SIDE_DISCRIMINATING),
            (1_089, 2, GradeBasis.ONE_SIDE_COMMON),
            (762_569, 1, GradeBasis.ONE_SIDE_UBIQUITOUS),
        ],
    )
    def test_discriminating_power_bands(self, frequency, expected, basis):
        """Powers of ten. ⚠️ NOT pre-registered in the strong sense — the
        distribution had already been measured when they were chosen, and the
        module says so. A future tuning is a score-pressure change."""
        g = grade_captions(*ONE_SIDED, party_frequency=lambda p: frequency)
        assert int(g.likelihood) == expected
        assert g.basis is basis
        assert g.corpus_consulted is True

    def test_without_a_corpus_the_grade_declares_it_rather_than_guessing(self):
        g = grade_captions(*ONE_SIDED)
        assert g.corpus_consulted is False
        assert g.basis is GradeBasis.ONE_SIDE_UNMEASURED
        assert int(g.likelihood) == 2, (
            "capped, not silently graded as though discriminating power had "
            "been measured"
        )

    def test_every_grade_level_is_reachable(self):
        """Rule 8 aimed at a scale: a level nothing can reach is a level that
        reports nothing. All five occur on the eval corpus (449/15/18/57/32)."""
        seen = {
            int(grade_captions(c, r, party_frequency=f).likelihood)
            for c, r, f in [
                ("Smith v. Jones", "Smith v. Jones", None),
                ("EEOC v. Jones", "Equal Employment Opportunity Commission v. Jones", None),
                ("Plyer v. Doe", "Plyler v. Doe", None),
                (
                    "Regional Med. Ctr. v. Sebelius",
                    "Heartland Regional Medical Center v. Leavitt",
                    None,
                ),
                ("Doe v. GTE Corp.", "Speer v. State", None),
            ]
        }
        assert seen == {1, 2, 3, 4, 5}


class TestAnAmbiguousSeparatorAbstainsRatherThanGuessing:
    """`_V_RE` matches a bare `v` as a word, so a MIDDLE INITIAL is
    indistinguishable from the party separator and `maxsplit=1` silently takes
    the first candidate.

        'Linda V. Hill v. Norfolk Southern Railway Co.'
          -> ['Linda', 'Hill v. Norfolk Southern Railway Co.']

    ⚠️ 20,730 of 10,021,076 corpus captions (0.21%) carry more than one
    candidate separator.

    🛑 THE OBVIOUS HEURISTIC IS WRONG AND THAT IS WHY THIS ABSTAINS. "A
    single-token left side means the split was wrong" flags 4,066 captions and
    its false positives are immediate — `Castro v. Angela V Morales Est` and
    `Snook v. Jan v. Popiel, Inc.` both split CORRECTLY at the first match,
    while `Siddiq Asad v. James v. Crosby` has its initial in the SECOND party
    and is also correct. Telling them apart needs to know `V.` is an initial
    rather than a verb.
    """

    def test_a_clean_caption_is_unambiguous(self):
        from beacon.names import separator_is_unambiguous

        assert separator_is_unambiguous("Smith v. Jones")

    def test_a_middle_initial_makes_it_ambiguous(self):
        from beacon.names import separator_is_unambiguous

        assert not separator_is_unambiguous(
            "Linda V. Hill v. Norfolk Southern Railway Co."
        )

    def test_ambiguity_on_EITHER_side_withholds_confirmation(self):
        from beacon.names import both_sides_readable

        assert not both_sides_readable(
            "Smith v. Jones", "Linda V. Hill v. Norfolk Southern Railway Co."
        )
        assert not both_sides_readable(
            "Linda V. Hill v. Norfolk", "Smith v. Jones"
        )

    def test_the_mis_split_yields_READABLE_sides_so_the_token_check_misses_it(self):
        """🔑 The reason this needed its own predicate rather than falling out of
        the existing one. A mis-split does not produce an empty side — it
        produces two perfectly readable ones that are not the parties."""
        from beacon.names import _V_RE, party_tokens

        left, right = _V_RE.split(
            "Linda V. Hill v. Norfolk Southern Railway Co.", maxsplit=1
        )
        assert party_tokens(left) and party_tokens(right), (
            "if either side were empty the pre-existing untestable-side rule "
            "would already have caught this, and the new predicate would be "
            "redundant"
        )

    def test_the_ambiguous_case_keeps_its_text_and_loses_only_the_accusation(self):
        """Same asymmetry as the rest of this file — measured cost on the eval
        corpus is ONE of 571 resolved pairs (0.18%)."""
        AMBIGUOUS = "Linda V. Hill v. Norfolk Southern Railway Co."
        out = _resolve(AMBIGUOUS, AMBIGUOUS)
        assert out.full_text == "THE OPINION TEXT"
        assert out.name_confirmed is False

    def test_the_first_draft_of_the_case_above_tested_nothing(self):
        """⚠️ It used ("Smith v. Jones", "Linda V. Hill v. Norfolk ...") — two
        captions that genuinely DISAGREE. `names_agree` returned False, the
        pre-existing withholding path nulled the text, and the assertion failed
        for a reason unrelated to ambiguity.

        🔑 It failed IDENTICALLY with and without the abstention. A test whose
        result does not change when you remove the thing it names is not testing
        that thing — the mutation run is what said so, not the failure itself.

        The captions must AGREE for the ambiguity to be the deciding factor,
        which is why the case above compares a caption with itself.
        """
        from beacon.names import names_agree

        assert not names_agree(
            "Smith v. Jones", "Linda V. Hill v. Norfolk Southern Railway Co."
        )
