"""A cited authority with no name is never a name mismatch. Offline.

This is the product half of a zero count (0 nameless instances among 1,420 case_name FLAGs): `_verified_finding`
builds a `NameMismatch` only when the claim's OWN `cited.case_name` is non-empty. A FLAG read as
nameless therefore means a reader missed a name the product's extractor had -- never that the product
compared nothing. Until this file, no test pinned it; the only `case_name=None` in tests/ was the date check.

Each case is built so that WITHOUT the guard it would be a mismatch -- the record's caption shares no party
with anything, and the printed-caption rule (R-PC) has a store path with heads to read. The positive control shows the
same fixture does produce a mismatch once the brief carries a name.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.schema import Authority, Claim, Determination

CITATION = "590 F.3d 767"
#: Wholly different litigants from any brief name, as in test_name_mismatch_three_state.GENUINE_MISMATCH.
RECORD = "Dolberry v. Jakob"
#: A printed header that names neither side of RECORD, so R-PC cannot rescue the control either.
HEAD = "UNITED STATES COURT OF APPEALS\n\nJANE DOLBERRY,\n          Plaintiff-Appellant,\n\n     v.\n\nMARK JAKOB,\n          Defendant-Appellee.\n"


class _Store:
    """A store-path ground truth: R-PC has heads to read, and counts the reads."""
    name = "test-corpus"

    def __init__(self):
        self.reads = 0

    def printed_caption_heads(self, cluster_id):
        self.reads += 1
        return [HEAD]


def _finding(cited_name, gt):
    claim = Claim(claim_id="c1", text=f"The court so held. {cited_name or ''} {CITATION}.".replace("  ", " "),
                  cited_authorities=[Authority(citation=CITATION, case_name=cited_name)])
    return CitationExistenceCheck()._verified_finding(
        claim,
        Authority(citation=CITATION, case_name=cited_name),
        Authority(citation=CITATION, case_name=RECORD, retrieved_from="test"),
        SimpleNamespace(ground_truth=gt),
        cluster_id=7,
    )


@pytest.mark.parametrize("nameless", [None, ""], ids=["None", "empty"])
def test_nameless_authority_verifies_with_no_mismatch(nameless) -> None:
    gt = _Store()
    f = _finding(nameless, gt)
    assert f.determination is Determination.VERIFIED
    assert f.determination is not Determination.VERIFIED_WITH_MISMATCH
    assert f.name_mismatch is None
    assert f.severity is None
    assert "but the brief names it" not in f.summary
    assert "as printed names" not in f.basis          # no R-PC note: there was nothing to rescue
    assert "the brief names it" not in f.basis        # no mismatch note either
    assert gt.reads == 0                              # R-PC never ran: no comparison was attempted


def test_control_the_same_fixture_mismatches_once_the_brief_names_it() -> None:
    """Without this, a fixture that can never mismatch would pass the test above. One side agrees and one does not,
    so R-PC reads the printed head (it only runs when exactly one side disagrees) and finds no rescue in it."""
    gt = _Store()
    f = _finding("Dolberry v. Smith", gt)
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH
    assert f.name_mismatch is not None
    assert gt.reads == 1                              # R-PC looked at the head and did not rescue
