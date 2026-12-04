"""An unextracted quotation must read as UNCHECKED, never as "no quotation".

Found 2026-08-22 in the run I had just published. Fixing that silence, I replaced
`continue` with an affirmative NOT_APPLICABLE — and `extract.py` drops quoted spans
under 20 characters, so a document that DOES quote produced the finding "cited
without a quotation, so there is nothing to check."

⛔ That is strictly worse than the silence it replaced. Silence is invisible;
an affirmative NOT_APPLICABLE is a statement about the document, it was false,
and nothing downstream can tell it from a true one. Demonstrated on a 15-character
quotation ("Dates may vary."), which reached FLAG only because the holding check
independently caught the item -- had holding verified, this was a CLEAR resting
on an affirmative falsehood.

Rule 2, both directions: a document with no quotation must still say
NOT_APPLICABLE, or the fix has merely moved the failure.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from beacon.checks.quote_integrity import _QUOTE_MARK_RE  # noqa: E402

SHORT_QUOTE = (
    'The governing authority is clear. As the court stated in 242 F. Supp. 3d '
    '850, “Dates may vary.” That reasoning controls the present dispute.'
)
NO_QUOTE = (
    "The governing authority is clear. See 242 F. Supp. 3d 850. That reasoning "
    "controls the present dispute."
)


def test_a_short_quotation_is_still_a_quotation():
    """A 15-character quotation, dropped by the 20-char span filter."""
    assert _QUOTE_MARK_RE.search(SHORT_QUOTE), (
        "quotation marks must be visible to the check even when no span survived "
        "extraction — otherwise it reports 'no quotation' about a document that quotes"
    )


def test_a_document_without_quotations_is_still_not_applicable():
    """Rule 2's other half. A detector that fires on everything is not a detector,
    and NOT_APPLICABLE must survive for the case it was built for."""
    assert not _QUOTE_MARK_RE.search(NO_QUOTE)


@pytest.mark.parametrize("mark", ["“", "”", "‘", "’", '"', "'"])
def test_every_mark_the_extractor_recognises_is_covered(mark):
    """N2's neighbourhood: straight marks pair positionally and mispair on odd
    counts, which is a second silent-drop path. The guard must see them all."""
    assert _QUOTE_MARK_RE.search(f"the court said {mark}something{mark} today")
