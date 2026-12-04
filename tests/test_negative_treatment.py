"""Direction is the whole problem in a corpus-derived treatment signal.

There is no citator in `beacon.sqlite`, so the signal has to come from what later
opinions SAY. Every failure below was measured, not imagined, and each one flagged
a case that is still binding law:

  `[^.;]` between verb and citation   could not cross the "v." in "overruled
                                      Plessy v. Ferguson" — missed 2 of 3 real
                                      overrulings
  `[^;]`                              crossed SENTENCES — "overrule Monroe .
                                      Griffin simply enforced the landmark case"
                                      reported *Brown v. Board* as bad law
  lookahead for a sentence end        blocked "v. Maryland", which is identical in
                                      shape to a sentence boundary
  optional "by" after the verb        INVERTED the direction — "overruled on other
                                      grounds by Ashcroft v. Iqbal" reported Iqbal
                                      and Twombly as bad law

So the module works sentence-wise using `split_sentences`, which already knows
legal abbreviations, rather than maintaining a second and worse implementation.
"""

import re

import pytest

from beacon.groundtruth.treatment import _NEG, _sentence_verdict

TARGET = [
    ("the Court overruled Booth v. Maryland, 482 U.S. 496 (1987).", "482 U.S. 496"),
    ("Booth, 482 U.S. 496, was overruled in Payne v. Tennessee.", "482 U.S. 496"),
    ("overruling Plessy v. Ferguson, 163 U.S. 537", "163 U.S. 537"),
    ("abrogated Minersville School District v. Gobitis, 310 U.S. 586", "310 U.S. 586"),
]

SOURCE = [
    # The citation FOLLOWS "by" — it did the overruling.
    ("overruled on other grounds by Ashcroft v. Iqbal, 556 U.S. 662", "556 U.S. 662"),
    ("abrogated on other grounds by Bell Atl. Corp. v. Twombly, 550 U.S. 544",
     "550 U.S. 544"),
    # The citation PRECEDES an active verb — it did the overruling.
    ("Brown v. Board of Education, 347 U.S. 483, is a direct rejection and "
     "overruling of Gong Lum v. Rice.", "347 U.S. 483"),
]


@pytest.mark.parametrize("sentence,cite", TARGET)
def test_the_citation_is_the_target(sentence, cite):
    assert _sentence_verdict(sentence, cite)


@pytest.mark.parametrize("sentence,cite", SOURCE)
def test_the_citation_is_the_source_and_is_not_bad_law(sentence, cite):
    """Every one of these is still binding law, and an earlier version flagged
    each of them."""
    assert _sentence_verdict(sentence, cite) is None


def test_an_unrelated_sentence_is_not_treatment():
    assert _sentence_verdict(
        "We affirm the judgment of the district court, 482 U.S. 496.",
        "482 U.S. 496") is None


def test_a_citation_absent_from_the_sentence_returns_none():
    assert _sentence_verdict("the Court overruled something.", "482 U.S. 496") is None


@pytest.mark.parametrize("verb", ["overruled", "abrogated", "superseded"])
def test_the_verb_set_is_the_narrow_one(verb):
    assert re.search(_NEG, verb, re.I)


@pytest.mark.parametrize("verb", ["questioned", "criticized", "distinguished", "limited"])
def test_soft_treatment_is_deliberately_excluded(verb):
    """A case can be criticised for decades and remain binding. Precision over
    recall — a false 'bad law' is an accusation."""
    assert not re.search(_NEG, verb, re.I)


PROCEDURAL = [
    # "Overrule" is polysemous and courts overrule filings constantly. This sense
    # says nothing about any case's standing — and it was the FOURTH distinct way
    # this module found to report Brown v. Board as bad law.
    ("the Court erred: (1) in overruling the motion of the appellants to dismiss "
     "the petition, 347 U.S. 483", "347 U.S. 483"),
    ("the court overruled defendants' objections and cited 347 U.S. 483",
     "347 U.S. 483"),
    ("the trial court overruled the demurrer, see 347 U.S. 483", "347 U.S. 483"),
]


@pytest.mark.parametrize("sentence,cite", PROCEDURAL)
def test_overruling_a_filing_is_not_bad_law(sentence, cite):
    assert _sentence_verdict(sentence, cite) is None


def test_the_procedural_guard_does_not_swallow_a_real_overruling():
    """Rule 2's other half — the guard must not blunt the signal it narrows."""
    assert _sentence_verdict(
        "Barnette overruled Minersville School District v. Gobitis, 310 U.S. 586 "
        "(1940)", "310 U.S. 586")


def test_the_nearest_citation_is_the_object():
    """Legal sentences run long and carry several citations. A real overruling of
    ANOTHER case in the same sentence reported Brown v. Board as bad law — the
    fifth distinct way this module found to do that."""
    sentence = ("as the judges thought in the flag salute case, Barnette v. West "
                "Virginia, 319 U.S. 624, overruling Gobitis, 310 U.S. 586, and "
                "later 347 U.S. 483 followed")
    assert _sentence_verdict(sentence, "347 U.S. 483") is None
    # …and the case that IS the object still resolves.
    assert _sentence_verdict(sentence, "310 U.S. 586")
