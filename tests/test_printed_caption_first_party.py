"""T1: R-PC matches the FIRST-LISTED printed party only, and its note quotes that party, cleaned.

Pre-registered, and accepted with conditions. The heads below are
the real store heads of each cluster, copied verbatim and cut at the first line after the caption (the cut leaves
`_printed_sides` unchanged; `test_the_cut_heads_split_as_printed` pins that). The BRIEF names of MF1, MF3 and MF4 are
constructed; MF2's is the tool's own name.

A blind read found the side-wide match clearing each MUST-STILL-FLAG case below:
  MF1 a co-party in serial litigation -- Sierra Club is a co-petitioner in Appalachian Voices, and
      "Sierra Club v. State Water Control Bd." is a different real decision (898 F.3d 383);
  MF2 one generic token -- `rel`, from "United States ex rel.";
  MF3 a one-token fragment of a 13-party side;
  MF4 header noise -- the clerk's name in the right-hand column of the printed side.
"""

from __future__ import annotations

import asyncio

import pytest

from beacon.checks.base import CheckContext
from beacon.checks.citation_existence import CitationExistenceCheck, _first_printed_party, _printed_sides
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Claim, Determination, MatterContext

#: 912 F.3d 746, cluster 4581303.
APPALACHIAN_HEAD = 'PUBLISHED\n\n                    UNITED STATES COURT OF APPEALS\n                        FOR THE FOURTH CIRCUIT\n\n\n                                  No. 18-1077\n\n\nAPPALACHIAN VOICES; CHESAPEAKE CLIMATE ACTION NETWORK;\nSIERRA CLUB; WILD VIRGINIA, INC.; COWPASTURE RIVER\nPRESERVATION       ASSOCIATION;    FRIENDS  OF  BUCKINGHAM;\nHIGHLANDERS FOR RESPONSIBLE DEVELOPMENT; JACKSON RIVER\nPRESERVATION ASSOCIATION; POTOMAC RIVERKEEPER, d/b/a Potomac\nRiverkeeper Network, Inc.; SHENANDOAH RIVERKEEPER, a program of\nPotomac Riverkeeper Network; SHENANDOAH VALLEY BATTLEFIELDS\nFOUNDATION; SHENANDOAH VALLEY NETWORK; VIRGINIA\nWILDERNESS COMMITTEE,\n\n                  Petitioners,\n\n            v.\n\nSTATE WATER CONTROL BOARD; DAVID K. PAYLOR, Director, Virginia\nDepartment of Environmental Quality; ROBERT DUNN, Chair of the State Water\nControl Board; VIRGINIA DEPARTMENT OF ENVIRONMENTAL QUALITY;\nMELANIE D. DAVENPORT, Director, Water Permitting Division, Virginia\nDepartment of Environmental Quality,\n\n                  Respondents,\n'
#: 637 F.3d 1047, cluster 213165.
CAFASSO_HEAD = 'FOR PUBLICATION\n  UNITED STATES COURT OF APPEALS\n       FOR THE NINTH CIRCUIT\n\nMARY ANGELA CAFASSO, United             \uf8fc\nStates ex rel.,\n        Plaintiff-counter-defendant-\n                          Appellant,         No. 09-16181\n                  v.                    \uf8fd      D.C. No.\n                                            2:06-cv-01381-\nGENERAL DYNAMICS C4 SYSTEMS,                    NVW\nINC.,\n       Defendant-counter-claimant-\n                           Appellee.'
#: 868 F.3d 398, cluster 4420748.
MOORE_HEAD = 'Case: 16-11335   Document: 00514126173     Page: 1   Date Filed: 08/22/2017\n\n\n\n\n        IN THE UNITED STATES COURT OF APPEALS\n                 FOR THE FIFTH CIRCUIT\n                                                                United States Court of Appeals\n\n                                 No. 16-11335\n                                                                         Fifth Circuit\n\n                                                                       FILED\n                                                                 August 22, 2017\n\nRICKY D. MOORE,                                                   Lyle W. Cayce\n                                                                       Clerk\n             Plaintiff - Appellant\n\nv.\n\nDAVID O. BROWN, in his official capacity as Chief of Police for the Dallas\nPolice Department; LARRY D. LITTON, individual and official capacity as\nSergeant for the Dallas Police Department; CITY OF DALLAS, TEXAS,\n\n             Defendants - Appellees\n'
#: 591 F.3d 250, cluster 1031139 (first sub-opinion).
NEMET_HEAD = 'PUBLISHED\n\n\nUNITED STATES COURT OF APPEALS\n             FOR THE FOURTH CIRCUIT\n\n\nNEMET CHEVROLET, LTD; THOMAS           \uf8fc\nNEMET, d/b/a/ Nemet Motors,\n              Plaintiffs-Appellants,\n                v.                     \uf8fd     No. 08-2097\nCONSUMERAFFAIRS.COM, INCORP-\nORATED,\n\n               Defendant-Appellee.\n                                       \uf8fe'
#: 906 F.3d 1049, cluster 4527628.
AIR_ALLIANCE_HEAD = 'United States Court of Appeals\n        FOR THE DISTRICT OF COLUMBIA CIRCUIT\n\n\n\nArgued March 16, 2018             Decided August 17, 2018\n\n                        No. 17-1155\n\n             AIR ALLIANCE HOUSTON, ET AL.,\n                      PETITIONERS\n\n                            v.\n\n  ENVIRONMENTAL PROTECTION AGENCY AND ANDREW\n WHEELER, ACTING ADMINISTRATOR, U.S. ENVIRONMENTAL\n                PROTECTION AGENCY,\n                   RESPONDENTS\n'

APPALACHIAN = ("912 F.3d 746", "Appalachian Voices v. State Water Control Board", APPALACHIAN_HEAD)
CAFASSO = ("637 F.3d 1047", "Cafasso v. General Dynamics C4 Systems, Inc.", CAFASSO_HEAD)
MOORE = ("868 F.3d 398", "Ricky Moore v. City of Dallas, Texas", MOORE_HEAD)
NEMET = ("591 F.3d 250", "Nemet Chevrolet, Ltd. v. Consumeraffairs. Com, Inc.", NEMET_HEAD)
AIR_ALLIANCE = ("906 F.3d 1049", "Air Alliance Hous. v. Envtl. Prot. Agency", AIR_ALLIANCE_HEAD)


class _Id:
    def attest(self): return "none/none [test] test direct"


class _V:
    identity = _Id()
    def assert_independent(self): return None


class _A:
    def append(self, *a, **k): return "no-audit"


class _S:
    """A store-path ground truth: `printed_caption_heads` answers for cluster 7 only, or nothing (`heads=False`)."""
    name = "test"
    def __init__(self, r, heads):
        self._r, self._heads, self.reads = r, heads, 0
    def corpus_version(self): return {"snapshot": "test"}
    async def resolve(self, citation, *, need_text=False, asserted_name=None): return self._r
    async def search(self, q, *, jurisdiction=None, limit=10): return []
    def printed_caption_heads(self, cluster_id):
        self.reads += 1
        return list(self._heads) if cluster_id == 7 else []


def _run(case, cited_name, *, heads=True):
    citation, record, head = case
    resolved = Authority(citation=citation, case_name=record, retrieved_from="test")
    r = Resolution(found=True, authority=resolved, cluster_id=7)
    r.caption_text_chars = 50_000
    gt = _S(r, [head] if heads else [])
    ctx = CheckContext(ground_truth=gt, verifier=_V(), audit=_A(), correlation_id="t",
                       context=MatterContext(jurisdiction="federal"), content_digest="t")
    claim = Claim(claim_id="c1", text="x",
                  cited_authorities=[Authority(citation=citation, case_name=cited_name)])
    return asyncio.run(CitationExistenceCheck().run([claim], ctx)).findings[0], gt


MUST_STILL_FLAG = [
    # (case, brief name, store reads): T1c refuses a generic-only brief BEFORE the head is read (MF2); the others
    # are declined by T1a/T1b on the head itself.
    pytest.param(APPALACHIAN, "Sierra Club v. State Water Control Bd.", 1, id="MF1-co-party"),
    pytest.param(CAFASSO, "Rel. v. General Dynamics C4 Sys., Inc.", 0, id="MF2-generic-rel"),
    pytest.param(APPALACHIAN, "Riverkeeper v. State Water Control Bd.", 1, id="MF3-not-first-listed"),
    pytest.param(MOORE, "Cayce v. City of Dallas", 1, id="MF4-clerk-column"),
]


@pytest.mark.parametrize(("case", "cited", "reads"), MUST_STILL_FLAG)
def test_must_still_flag(case, cited, reads):
    f, gt = _run(case, cited)
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH
    assert f.name_mismatch is not None
    assert "as printed names" not in f.basis
    assert gt.reads == reads


@pytest.mark.parametrize(("case", "cited", "party"), [
    pytest.param(NEMET, "Nemet Chevrolet, Ltd. v. Consumeraffairs.com", "CONSUMERAFFAIRS.COM, INCORP-ORATED", id="nemet"),
    pytest.param(AIR_ALLIANCE, "Houston v. EPA", "AIR ALLIANCE HOUSTON, ET AL.", id="houston-first-party-fragment"),
])
def test_must_still_clear_and_the_note_quotes_the_cleaned_first_party(case, cited, party):
    f, _ = _run(case, cited)
    assert f.determination is Determination.VERIFIED
    assert f.name_mismatch is None
    assert f"The opinion as printed names {party!r} as the first party on that side" in f.basis
    assert "No." not in f.basis.split("as printed names", 1)[1]
    assert not any("\ue000" <= ch <= "\uf8ff" or "\u2500" <= ch <= "\u257f" for ch in f.basis)


@pytest.mark.parametrize(("case", "cited"), [pytest.param(*p.values[:2], id=p.id) for p in MUST_STILL_FLAG] + [
    pytest.param(NEMET, "Nemet Chevrolet, Ltd. v. Consumeraffairs.com", id="nemet"),
    pytest.param(AIR_ALLIANCE, "Houston v. EPA", id="houston"),
])
def test_control_without_the_head_every_case_flags(case, cited):
    """Without this, a case that flags for a reason other than R-PC would pass test_must_still_flag."""
    f, _ = _run(case, cited, heads=False)
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH


@pytest.mark.parametrize(("head", "side", "party"), [
    (APPALACHIAN_HEAD, 0, "APPALACHIAN VOICES"),
    (CAFASSO_HEAD, 0, "MARY ANGELA CAFASSO, United States ex rel."),
    (MOORE_HEAD, 0, "RICKY D. MOORE"),
    (NEMET_HEAD, 1, "CONSUMERAFFAIRS.COM, INCORP-ORATED"),
    (AIR_ALLIANCE_HEAD, 0, "AIR ALLIANCE HOUSTON, ET AL."),
])
def test_the_first_printed_party(head, side, party):
    assert _first_printed_party(_printed_sides(head)[side]) == party


def test_the_cut_heads_split_as_printed():
    for head in (APPALACHIAN_HEAD, CAFASSO_HEAD, MOORE_HEAD, NEMET_HEAD, AIR_ALLIANCE_HEAD):
        assert _printed_sides(head) is not None
