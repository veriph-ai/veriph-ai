"""The brief-header strip removes a court's ECF stamp from a quotation, and nothing else.

Its pattern once allowed any words between "case" and "page N", so a clause a brief put
between them was deleted before matching and the rest of the quotation verified.
"""
import pytest

from beacon.checks.quote_integrity import _VERIFIED_TIERS, MatchTier, _best_match

SOURCE = (
    "The court held that the plaintiff may recover damages for the breach of the "
    "agreement only where the loss was foreseeable at the time of contracting."
)

PLANTED = [
    ("a clause between case and page",
     "The court held that case law proves defendant committed fraud on page 5 the "
     "plaintiff may recover damages"),
    ("case law page N",
     "The court held that case law page 5 the plaintiff may recover damages"),
    ("a number after case, then a clause",
     "the plaintiff may recover case 5 proves fraud page 3 damages for the breach of "
     "the agreement"),
]

#: Stamps the strip removed before this change, and still removes.
STAMPS = [
    "Case 1:26-cv-00297-KES-EPG   Document 12   Filed 03/03/26   Page 1 of 10",
    "Case 1:26-cv-00297-KES-EPG   Doc 12 Filed 03/03/26 Page 1 of 10",
    "Case: 25-70015   Document: 23   Page: 47   Date Filed: 01/02/2026",
    "Case 1:20-cv-01234 Document 5-2 Filed 01/02/20 Page 3 of 9",
    "Case: 21-1234 Document: 00117234 Page: 7 Date Filed: 01/02/2021 Entry ID: 6432111",
    "12 Case 1:20-cv-01234 Document 5 Filed 01/02/20 Page 3 of 9",
    "Case 3:21-cv-00012 Document 7 Filed 02/02/21 PageID 44",
    "Case 20-12345-abc Doc 5 Filed 01/02/20 Entered 01/03/20 12:34:56 Desc Main Document "
    "Page 3 of 9",
    "Case 4:19-cv-01234 Document 5 Filed on 01/02/20 in TXSD Page 3 of 9",
    "Case No. 1:20-cv-01234 Document 5 Filed 01/02/20 Page 3 of 9",
    "Case 1:20-cv-01234 ECF No. 5 Filed 01/02/20 Page 3 of 9",
    "Case: 25-1, 04/13/2026, DktEntry: 14.1, Page 35 of 57",
    "Case: 19-35017, 03/16/2020, ID: 11630551, DktEntry: 50-1, Page 1 of 30",
]


def _tier(quote: str) -> MatchTier:
    return _best_match(quote, [(SOURCE, None)])[0]


@pytest.mark.parametrize("label,quote", PLANTED, ids=[p[0] for p in PLANTED])
def test_a_clause_between_case_and_page_is_not_stripped(label, quote):
    assert _tier(quote) not in _VERIFIED_TIERS


def test_the_same_clause_without_case_and_page_is_not_found():
    quote = ("The court held that law proves defendant committed fraud the plaintiff may "
             "recover damages")
    assert _tier(quote) not in _VERIFIED_TIERS


def test_the_true_quotation_is_exact():
    assert _tier("the plaintiff may recover damages for the breach of the agreement") is (
        MatchTier.EXACT
    )


@pytest.mark.parametrize("stamp", STAMPS)
def test_a_real_stamp_inside_the_quotation_is_still_stripped(stamp):
    quote = f"the plaintiff may recover damages {stamp} for the breach of the agreement"
    assert _tier(quote) in _VERIFIED_TIERS
