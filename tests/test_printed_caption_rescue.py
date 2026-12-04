"""R-PC: a name the opinion's OWN printed caption carries is not a mismatch.

Pre-registered and amended. The three real headers below are
copied verbatim from the store (the first opinion of each cluster, up to the
line after the caption); the state-court headers K1-K3 are CONSTRUCTED, because
none of the three opinions has one (by amendment).
"""

from __future__ import annotations

import asyncio

import pytest

from beacon.checks.base import CheckContext
from beacon.checks.citation_existence import CitationExistenceCheck, _printed_sides
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Claim, Determination, MatterContext

#: 119 F.4th 270, cluster 10143247 (record: New York v. Niagara-Wheatfield ...).
NY_HEAD = '22-2178-cv\nNew York v. Niagara-Wheatfield Central School District\n\n                           UNITED STATES COURT OF APPEALS\n                               FOR THE SECOND CIRCUIT\n                                          August Term, 2023\n               (Argued: October 27, 2023                  Decided: October 15, 2024)\n                                       Docket No. 22-2178-cv\n\n\n\nPEOPLE OF THE STATE OF NEW YORK, BY LETITIA JAMES, ATTORNEY GENERAL\n                    OF THE STATE OF NEW YORK,\n                         Plaintiff-Appellant,\n\n                                                     v.\n\n              NIAGARA-WHEATFIELD CENTRAL SCHOOL DISTRICT,\n                           Defendant-Appellee.\n\n\n\nBefore:'
#: 978 F. Supp. 2d 15, cluster 2660154 (record: Aviles-Wynkoop v. Robertson).
AVILES_HEAD = 'UNITED STATES DISTRICT COURT\n                            FOR THE DISTRICT OF COLUMBIA\n\n\n ELIZABETH AVILES-WYNKOOP,\n\n        Plaintiff,\n\n                v.                                          Civil Action No. 13-1240 (JDB)\n\n KEIA NEAL et al.,\n\n        Defendants.\n\n\n                                  MEMORANDUM OPINION'
#: 892 F. Supp. 2d 199, cluster 2661791 (record: Brunotte v. Tangherlini).
BRUNOTTE_HEAD = 'UNITED STATES DISTRICT COURT\r\nDISTRICT OF COLUMBIA\r\n______________________________________________\r\n\r\nREBECCA A. BRUNOTTE,\r\n\r\n                                     Plaintiff,\r\n\r\n                      v.                                                   1:08-CV-587\r\n                                                                               (FJS)\r\nMARTHA N. JOHNSON, Administrator of the\r\nGeneral Services Administration,\r\n\r\n                              Defendant.\r\n______________________________________________\r\n\r\nAPPEARANCES                                 OF COUNSEL\r\n\r\nPASSMAN & KAPLAN, P.C.                      JOSEPH V. KAPLAN, ESQ.\r\n1828 L Street, NW                           ANDREW J. PERLMUTTER, ESQ.\r\nSuite 600\r\nWashington, DC 20036\r\nAttorneys for Plaintiff\r\n\r\nOFFICE OF THE UNITED                        HEATHER D. GRAHAM-OLIVER, AUSA\r\nSTATES ATTORNEY\r\n501 3rd Street\r\nRoom 44808\r\nWashington, DC 20530\r\nAttorneys for Defendant\r\n\r\n\r\nSCULLIN, Senior Judge'

NY = ("119 F.4th 270", "New York v. Niagara-Wheatfield Central School District", NY_HEAD)
AVILES = ("978 F. Supp. 2d 15", "Aviles-Wynkoop v. Robertson", AVILES_HEAD)
BRUNOTTE = ("892 F. Supp. 2d 199", "Brunotte v. Tangherlini", BRUNOTTE_HEAD)

# CONSTRUCTED: a state-court line above side 1.
K1 = ("SUPREME COURT OF THE STATE OF NEW YORK\nCOUNTY OF KINGS\n\n\nJOHN DOE,\n\n"
      "          Plaintiff,\n\n     v.\n\nRICHARD ROE,\n\n          Defendant.\n")
K2 = ("SUPREME COURT OF THE STATE OF NEW YORK\nCOUNTY OF KINGS\nJOHN DOE,\n"
      "          Plaintiff,\n     v.\nRICHARD ROE,\n          Defendant.\n")
K3 = ("IN THE CIRCUIT COURT OF COOK COUNTY, ILLINOIS\nCOUNTY DEPARTMENT, CHANCERY DIVISION\n"
      "JANE ROE, Plaintiff,\nv.\nACME CORP., Defendant.\n")
DOE = ("1 N.Y.S.3d 1", "Doe v. Roe", K1)


class _Id:
    def attest(self): return "none/none [test] test direct"


class _V:
    identity = _Id()
    def assert_independent(self): return None


class _A:
    def append(self, *a, **k): return "no-audit"


class _S:
    """A store-path ground truth: `printed_caption_heads` answers for cluster 7 only."""
    name = "test"
    def __init__(self, r, heads):
        self._r, self._heads, self.reads = r, heads, 0
    def corpus_version(self): return {"snapshot": "test"}
    async def resolve(self, citation, *, need_text=False, asserted_name=None): return self._r
    async def search(self, q, *, jurisdiction=None, limit=10): return []
    def printed_caption_heads(self, cluster_id):
        self.reads += 1
        return list(self._heads) if cluster_id == 7 else []


class _Api(_S):
    """The API path: no store, so no printed caption at all."""
    printed_caption_heads = None


def _run(case, cited_name, *, record_name=None, cluster_id=7, page=None, source=_S):
    citation, record, head = case
    resolved = Authority(citation=citation, case_name=record_name or record, retrieved_from="test")
    r = Resolution(found=True, authority=resolved, cluster_id=cluster_id)
    r.caption_text_chars = 50_000
    if page:
        r.page_candidates = [resolved] + [
            Authority(citation=citation, case_name=n, retrieved_from="test") for n in page]
    gt = source(r, [head])
    ctx = CheckContext(ground_truth=gt, verifier=_V(), audit=_A(), correlation_id="t",
                       context=MatterContext(jurisdiction="federal"), content_digest="t")
    claim = Claim(claim_id="c1", text="x",
                  cited_authorities=[Authority(citation=citation, case_name=cited_name)])
    return asyncio.run(CitationExistenceCheck().run([claim], ctx)).findings[0], gt


# --- the four rows: rescued, and the note says why ----------------------------

@pytest.mark.parametrize(("case", "cited"), [
    (NY, "James v. Niagara-Wheatfield Central School District"),          # rows 2-3, side 1
    (NY, "Letitia James v. Niagara-Wheatfield Central School District"),
    (AVILES, "Aviles-Wynkoop v. Neal"),                                    # row 9, side 2
    (BRUNOTTE, "Brunotte v. Johnson"),                                     # row 11, side 2
])
def test_a_party_the_opinion_prints_on_that_side_is_not_a_mismatch(case, cited):
    f, _ = _run(case, cited)
    assert f.determination is Determination.VERIFIED
    assert f.name_mismatch is None
    assert "The opinion as printed names" in f.basis
    assert "not treated as disagreeing" in f.basis


# --- negatives: the flag stands -----------------------------------------------

@pytest.mark.parametrize(("case", "cited", "record"), [
    # side 1
    (AVILES, "United States v. Robertson", None),                 # sovereign word, court line
    (AVILES, "Columbia v. Robertson", None),                      # court-line word
    (NY, "Underwood v. Niagara-Wheatfield Central School District", None),  # counsel
    (NY, "Niagara-Wheatfield v. Niagara-Wheatfield Central School District", None),  # side swap
    (BRUNOTTE, "Johnson v. Tangherlini", None),                   # officer on the wrong side
    # side 2
    (AVILES, "Aviles-Wynkoop v. Bates", None),                    # judge, initials only
    (BRUNOTTE, "Brunotte v. Murphy", None),                       # same office, other person
    (AVILES, "Aviles-Wynkoop v. Osborn", None),                   # a name only in the body
    (BRUNOTTE, "Brunotte v. Kaplan", None),                       # counsel, appearances block
    # both sides failing
    (AVILES, "United States v. Neal", None),
    # constructed state-court headers
    (("1 N.Y.S.3d 1", "Doe v. Roe", K1), "Kings v. Roe", None),
    (("1 N.Y.S.3d 1", "Doe v. Roe", K2), "Kings v. Roe", None),
    (("1 Ill. App. 1", "Roe v. Acme Corp.", K3), "Cook v. Acme Corp.", None),
])
def test_the_flag_stands(case, cited, record):
    f, _ = _run(case, cited, record_name=record)
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH
    assert f.name_mismatch is not None



# CHANGED LANDED EXPECTATION (T3). This case was in test_the_flag_stands ("the
# sovereign named where the record names the officer (limit 6): the owner decides"). A
# government name the printed caption carries ABSTAINs under T3. ABSTAIN is not
# CLEAR, so the owner may still decide the sovereign-for-officer shape later.
def test_t3_the_sovereign_the_printed_caption_carries_abstains():
    f, _ = _run(NY, "New York v. Niagara-Wheatfield Central School District",
                record_name="James v. Niagara-Wheatfield Central School District")
    assert f.determination is Determination.VERIFIED
    assert f.name_mismatch is None
    assert "was NOT compared" in f.basis and "cannot be confirmed from a caption" in f.basis

@pytest.mark.parametrize(("case", "cited"), [
    (("1 N.Y.S.3d 1", "Smith v. Roe", K2), "Doe v. Roe"),   # the record says Smith; K2 prints Doe
    (("1 Ill. App. 1", "Smith v. Acme Corp.", K3), "Roe v. Acme Corp."),
])
def test_controls_the_court_line_filter_leaves_the_party_line(case, cited):
    f, _ = _run(case, cited)
    assert f.determination is Determination.VERIFIED
    assert f.name_mismatch is None


# --- where the rule is not reached --------------------------------------------

def test_the_api_path_has_no_printed_caption_and_the_flag_stands():
    f, _ = _run(AVILES, "Aviles-Wynkoop v. Neal", source=_Api)
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH


def test_no_cluster_id_means_no_rescue():
    f, gt = _run(AVILES, "Aviles-Wynkoop v. Neal", cluster_id=None)
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH


def test_a_page_is_decided_by_the_page_rule_and_the_store_is_not_read():
    f, gt = _run(AVILES, "Aviles-Wynkoop v. Neal", page=["Smith v. Jones"])
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH
    assert gt.reads == 0


def test_agreeing_names_never_read_the_store():
    f, gt = _run(AVILES, "Aviles-Wynkoop v. Robertson")
    assert f.determination is Determination.VERIFIED
    assert gt.reads == 0


# CHANGED LANDED EXPECTATION (T3). This asserted reads == 0 for 'United States v.
# Robertson'. T3 reads the printed caption for a side the stop refuses, so a STOPPED
# side costs one read; its FLAG still stands. A side that no caption could change
# still costs none.
def test_a_stopped_side_reads_the_caption_once_and_the_flag_stands():
    f, gt = _run(AVILES, "United States v. Robertson")
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH
    assert gt.reads == 1


def test_a_flag_no_caption_could_change_never_reads_the_store():
    f, gt = _run(AVILES, "Smith v. Jones")          # both sides fail: not one failing side
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH
    assert gt.reads == 0


# --- the parse itself ----------------------------------------------------------

def test_the_printed_sides_of_the_real_headers():
    s1, s2 = _printed_sides(NY_HEAD)
    assert "LETITIA JAMES" in s1 and "UNITED STATES COURT" not in s1
    assert "NIAGARA-WHEATFIELD" in s2
    s1, s2 = _printed_sides(BRUNOTTE_HEAD.replace("\r\n", "\n"))
    assert "BRUNOTTE" in s1 and "JOHNSON" in s2 and "KAPLAN" not in s2


def test_the_store_reads_the_head_of_every_sub_opinion_in_rank_order(tmp_path):
    from beacon.groundtruth.local_store import LocalOpinionStore

    store = LocalOpinionStore(tmp_path / "s.sqlite")
    db = store._db
    db.execute("INSERT INTO opinion_texts (opinion_id, cluster_id, plain_text, type_rank) VALUES (2, 7, ?, 2)", ("b" * 5000,))
    db.execute("INSERT INTO opinion_texts (opinion_id, cluster_id, plain_text, type_rank) VALUES (1, 7, ?, 1)", ("a" * 5000,))
    db.commit()
    heads = store.printed_caption_heads(7)
    assert heads == ["a" * 4000, "b" * 4000]
    assert store.printed_caption_heads(8) == []
