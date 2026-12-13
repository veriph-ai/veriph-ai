"""A question or exclamation quoted as a statement, or a statement quoted as a question.

The quotation's closing period is trimmed before matching, so "... damages for the delay."
verified against "... damages for the delay?", and rule U cleared "?" for "." as
punctuation. A changed question or exclamation mark now reads unverified. A closing period
where the source goes on, or has a comma, is ordinary quoting and verifies as before.
"""
import asyncio

import pytest

from beacon.checks.quote_integrity import (
    _VERIFIED_TIERS,
    QuoteIntegrityCheck,
    _best_match,
)
from beacon.schema import Determination
from test_about_citation_every_site import _claim, _ctx

QUESTION = ("The question is whether the plaintiff may recover damages for the delay? "
            "We hold that she may not.")
EXCLAIM = ("The court held that the plaintiff may recover damages for the delay! "
           "That ends the matter here.")
STATEMENT = ("The court held that the plaintiff may recover damages for the delay. "
             "That ends the matter here.")
GOES_ON = ("The court held that the plaintiff may recover damages for the delay only if "
           "notice was given.")


def _tier(quote, source):
    return _best_match(quote, [(source, None)])[0]


@pytest.mark.parametrize("quote,source", [
    ("whether the plaintiff may recover damages for the delay.", QUESTION),
    ("the plaintiff may recover damages for the delay.", EXCLAIM),
    ("the plaintiff may recover damages for the delay?", STATEMENT),
    ("whether the plaintiff may . . . damages for the delay.", QUESTION),
    ("whether the plaintiff may recover damages for the delay.”", QUESTION),
    ("[w]hether the plaintiff may recover damages for the delay.", QUESTION),
], ids=["question as statement", "exclamation as statement", "statement as question",
        "elided", "closing quotation mark", "bracketed"])
def test_a_changed_question_or_exclamation_mark_is_not_verified(quote, source):
    tier = _tier(quote, source)
    assert tier not in _VERIFIED_TIERS, tier
    assert tier.value == "end_mark_changed", tier


@pytest.mark.parametrize("quote,source", [
    ("whether the plaintiff may recover damages for the delay?", QUESTION),
    ("the plaintiff may recover damages for the delay!", EXCLAIM),
    ("the plaintiff may recover damages for the delay.", STATEMENT),
    ("the plaintiff may recover damages for the delay.", GOES_ON),
    ("whether the plaintiff may recover damages", QUESTION),
    ("whether the plaintiff may recover damages for the delay,", QUESTION),
], ids=["question kept", "exclamation kept", "period kept", "period where the source goes on",
        "no closing mark", "comma"])
def test_ordinary_quoting_verifies_as_before(quote, source):
    assert _tier(quote, source) in _VERIFIED_TIERS


@pytest.mark.parametrize("accuse", [False, True])
def test_the_finding_is_unverified_and_never_an_accusation(accuse):
    quote = "whether the plaintiff may recover damages for the delay."
    claim = _claim("The court asked “" + quote + "” Smith v. Jones, 123 F.3d 456.",
                   ["123 F.3d 456"], [quote])
    fs = asyncio.run(QuoteIntegrityCheck(accuse=accuse).run(
        [claim], _ctx({"123 F.3d 456": "x " * 300 + QUESTION}))).findings
    assert [f.determination for f in fs] == [Determination.UNVERIFIED], [(f.determination, f.summary) for f in fs]
    assert "question" in fs[0].basis and "NOT a finding" in fs[0].basis
