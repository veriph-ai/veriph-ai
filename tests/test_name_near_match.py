"""A party name one letter off, or one word short, is labeled a near match.

1.0.0 reported every case-name disagreement the same way: "resolves to a real
opinion — but the brief names it X, not Y". On the development set, 4 of 12
false alarms were a party name misspelled by one letter or missing a word, with
volume, page and year right (beacon-roadmap and beacon-derive, 2026-12-02).

1.0.2 (ruling R2, 2026-12-04): the finding stays VERIFIED_WITH_MISMATCH
at WARNING, so no run status changes. When the names differ by exactly one
letter in one word, or the brief's name lacks exactly one word, and the cited
year equals the record's year, the line says the name differs slightly instead
of calling it a different name. A different case name keeps 1.0's wording.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from beacon.checks.citation_existence import CitationExistenceCheck, near_miss
from beacon.schema import Authority, Claim, Determination, Severity

CTX = SimpleNamespace(ground_truth=SimpleNamespace(name="test-corpus"))
CITE = "590 F.3d 767"


def _finding(cited_name: str, resolved_name: str, cited_year=1999, resolved_year=1999):
    claim = Claim(
        claim_id="c1",
        text=f"An officer may not use force against a passive subject. {cited_name}, {CITE}.",
        cited_authorities=[Authority(citation=CITE, case_name=cited_name, year=cited_year)],
    )
    return CitationExistenceCheck()._verified_finding(
        claim,
        Authority(citation=CITE, case_name=cited_name, year=cited_year),
        Authority(citation=CITE, case_name=resolved_name, year=resolved_year, retrieved_from="test"),
        CTX,
    )


NEAR = [
    ("Harrington v. Kowalski", "Harington v. Kowalski"),   # one letter missing
    ("Harrington v. Kowalsky", "Harrington v. Kowalski"),  # one letter changed
]


@pytest.mark.parametrize("cited,resolved", NEAR)
def test_a_near_miss_reads_as_a_slight_difference_and_stays_warning(cited, resolved):
    f = _finding(cited, resolved)
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH
    assert f.severity is Severity.WARNING
    assert "differs slightly" in f.summary, f.summary
    assert "but the brief names it" not in f.summary, f.summary
    assert "differs slightly" in f.basis


def test_a_different_case_name_keeps_the_mismatch_wording():
    """Control: wholly different litigants are a mismatch, as in 1.0."""
    f = _finding("Tinch v. Video Indus. Servs., Inc.", "Dolberry v. Jakob")
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH
    assert "but the brief names it" in f.summary
    assert "differs slightly" not in f.summary


def test_two_differences_are_not_a_near_miss():
    f = _finding("Harington v. Kowalsky", "Harrington v. Kowalski")
    assert "but the brief names it" in f.summary
    assert "differs slightly" not in f.summary


@pytest.mark.parametrize("cited_year,resolved_year", [(1998, 1999), (None, 1999), (1999, None)])
def test_without_the_same_year_it_is_not_a_near_miss(cited_year, resolved_year):
    """Control: the ruling's condition includes the year; unknown is not right."""
    f = _finding("Harrington v. Kowalsky", "Harrington v. Kowalski", cited_year, resolved_year)
    assert "but the brief names it" in f.summary
    assert "differs slightly" not in f.summary


def test_the_rule_itself():
    """The helper, directly. A brief name one word short of the record's reads as
    agreeing names already in 1.0 for every shape tried (5 of 5), so the word half
    of the rule is tested here rather than end to end."""
    assert near_miss("Harrington v. Kowalski", "Harington v. Kowalski")
    assert near_miss("Kowalski Trucking v. Harrington", "Northern Kowalski Trucking v. Harrington")
    assert not near_miss("Harington v. Kowalsky", "Harrington v. Kowalski")  # two letters
    assert not near_miss("Trucking v. Harrington", "Northern Kowalski Trucking v. Harrington")  # two words
    assert not near_miss("Tinch v. Video", "Dolberry v. Jakob")
    assert not near_miss("Harrington v. Kowalski", "Harrington v. Kowalski")  # equal is not a miss
