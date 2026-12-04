"""A caption too short to corroborate itself cannot support an accusation.

🔴 THE DEFECT: `294 U.S. 330` resolves to a
62-character cluster — *"Mr. Chief Justice Hughes delivered the opinion of the
Court."* — captioned `Perey v. United States`. The case is **Perry**, the brief
printed **Perry**, and the record's own text cannot say which spelling is right.
The name check reported the brief.

⭐ THE VALUE IS PRE-REGISTERED WITH ITS CURVE, measured across 361
name flags on 2026-09-03:

    floor   false flags removed   genuine lost   confirmations lost
      500            10                0*               7  (0.06%)
     1000            20                0*              15  (0.13%)
     2000            27                0*              30  (0.26%)
     5000            33                2              117  (1.01%)

    * the one CONFIRMED_ERROR these touch IS the Perey stub, whose caption is
      itself the defect; withholding it is the correct outcome, not a loss.

    ⚠️ "confirmations lost": UNIT NOT RECOVERABLE.
    The 09-03 instrument is lost, and agreeing names are never withheld
    (`test_agreeing_names_are_unaffected_by_the_floor`), so the column is the
    record of what was claimed, not a cost this rule is known to pay.

🔑 AND THE MORE PRINCIPLED RULE MEASURED WORSE. "Does the opinion's own body use
its caption?" removes 11, loses 3 GENUINE detections (`Curly`/`Curley`,
`Schlitz`/`Schiltz`), and costs 95 confirmations (same unrecoverable unit). It is
the better-sounding test and the genuine detections it loses rejected it.

🔑 NO TEXT AT ALL IS BELOW THE FLOOR. A caption whose
cluster has no opinion text in the store reports 0 characters and is withheld
like the stub. None still means "not measured" (no store, the API path) and
never withholds: "no text" is a KNOWN store absence, not an unknown length.
"""

from __future__ import annotations

import asyncio

import pytest

from beacon.datapaths import data_root_if_set
from beacon.checks.base import CheckContext
from beacon.checks.citation_existence import CAPTION_CORROBORATION_FLOOR, CitationExistenceCheck
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Claim, Determination, MatterContext

STUB = "Mr. Chief Justice Hughes \n delivered the opinion of the Court."


class _Id:
    def attest(self): return "none/none [test] test direct"


class _V:
    identity = _Id()
    def assert_independent(self): return None


class _A:
    def append(self, *a, **k): return "no-audit"


class _S:
    name = "test"
    def __init__(self, r): self._r = r
    def corpus_version(self): return {"snapshot": "test"}
    async def resolve(self, citation, *, need_text=False, asserted_name=None): return self._r
    async def search(self, q, *, jurisdiction=None, limit=10): return []


def _run(*, cited_name: str, record_name: str, chars: int | None):
    resolved = Authority(citation="294 U.S. 330", case_name=record_name, retrieved_from="test")
    r = Resolution(found=True, authority=resolved)
    r.caption_text_chars = chars
    ctx = CheckContext(ground_truth=_S(r), verifier=_V(), audit=_A(), correlation_id="t",
                       context=MatterContext(jurisdiction="scotus"), content_digest="t")
    claim = Claim(claim_id="c1", text="x",
                  cited_authorities=[Authority(citation="294 U.S. 330", case_name=cited_name)])
    return asyncio.run(CitationExistenceCheck().run([claim], ctx)).findings[0]


def test_the_perey_stub_no_longer_accuses_a_brief_that_printed_perry():
    f = _run(cited_name="Perry v. United States", record_name="Perey v. United States", chars=len(STUB))
    assert f.determination is Determination.VERIFIED
    assert f.name_mismatch is None
    assert "too short to corroborate" in (f.basis or "")


def test_positive_control_the_same_disagreement_on_a_full_opinion_still_accuses():
    """Without this the test above passes for any reason at all — including the
    two names silently agreeing."""
    f = _run(cited_name="Perry v. United States", record_name="Perey v. United States", chars=23641)
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH
    assert f.name_mismatch is not None


@pytest.mark.parametrize("chars", [None, CAPTION_CORROBORATION_FLOOR, CAPTION_CORROBORATION_FLOOR + 1])
def test_the_floor_is_exclusive_and_an_unknown_length_never_withholds(chars):
    """A corpus that predates `opinion_texts` reports None, and None must not be
    read as 'short' — an unknown length is not evidence of a stub."""
    f = _run(cited_name="Perry v. United States", record_name="Perey v. United States", chars=chars)
    assert f.determination is Determination.VERIFIED_WITH_MISMATCH


def test_a_caption_with_no_text_at_all_is_withheld_and_says_so():
    """The 2026-09-28 gap: a cluster with a caption and no opinion text used to
    report None and be ACCUSED against, where a 62-character stub was protected.
    The store now reports 0 for a known absence."""
    f = _run(cited_name="Perry v. United States", record_name="Perey v. United States", chars=0)
    assert f.determination is Determination.VERIFIED
    assert f.name_mismatch is None
    assert "holds no opinion text" in (f.basis or "")
    assert "0 characters" not in (f.basis or "")


def test_the_stub_note_is_unchanged_for_a_measured_length():
    f = _run(cited_name="Perry v. United States", record_name="Perey v. United States", chars=len(STUB))
    assert (
        f"The record's opinion is {len(STUB)} characters — too short to corroborate "
        "its own caption — so a disagreement with it is not evidence about this filing."
    ) in (f.basis or "")


def test_agreeing_names_are_unaffected_by_the_floor():
    f = _run(cited_name="Perry v. United States", record_name="Perry v. United States", chars=len(STUB))
    assert f.determination is Determination.VERIFIED and f.name_mismatch is None
    assert "too short" not in (f.basis or "")


def test_the_floor_is_the_ruled_value():
    """1,000 is the RULED value and the conservative point, not a measured
    optimum. What it rests on: false flags removed (10 / 20 / 27 / 33 at 500 /
    1,000 / 2,000 / 5,000), and genuine detections, which start to go only at
    5,000. Those columns do not select 1,000 over 2,000; the reason once given
    for that (confirmations lost) is in a unit that cannot be recovered.
    Raising the floor needs a new ruling and a new measurement, so a move here
    must fail until one exists."""
    assert CAPTION_CORROBORATION_FLOOR == 1000


def test_the_store_reports_the_length_and_the_real_stub_is_below_the_floor():
    """The wire, against the live corpus: the defect's own citation."""

    from beacon.groundtruth.local_store import LocalOpinionStore

    root = data_root_if_set()
    if root is None:
        pytest.skip("$BEACON_DATA_ROOT is not set; local corpus not present")
    db = root / "courtlistener/beacon.sqlite"
    if not db.exists():
        pytest.skip("local corpus not present")
    store = LocalOpinionStore(db)
    try:
        stub = store.resolve("294 U.S. 330")
        full = store.resolve("347 U.S. 483")
        assert stub.caption_text_chars is not None and stub.caption_text_chars < CAPTION_CORROBORATION_FLOOR
        assert full.caption_text_chars > CAPTION_CORROBORATION_FLOOR, (
            "the positive control failed: a landmark opinion must be well above "
            "the floor, or the floor is withholding everywhere"
        )
    finally:
        store.close()


def test_the_coverage_statement_carries_the_measurement_and_the_rejected_alternative():
    from beacon.coverage import COVERAGE, CoverageStatus

    claim = next(c for c in COVERAGE if c.subject == "Case names checked against a stub authority")
    assert claim.status is CoverageStatus.PARTIAL
    for phrase in ("1,000 characters", "no genuine detection lost", "rejected", "claims table"):
        assert phrase in claim.statement


def _temp_store(tmp_path, *, text=None, texts=()):
    """One cluster, captioned, claiming `1 U.S. 1`, with text placed exactly
    where the case says: `opinion_text` (the four-column flush path fills only
    this), `opinion_texts` (every sub-opinion), both, or neither."""
    from beacon.groundtruth.local_store import LocalOpinionStore, canonical_key

    store = LocalOpinionStore(tmp_path / "s.sqlite")
    db = store._db
    db.execute("INSERT INTO clusters (cluster_id, case_name) VALUES (7, 'Perey v. United States')")
    db.execute("INSERT INTO citation_map (norm_cite, cluster_id) VALUES (?, 7)", (canonical_key("1 U.S. 1"),))
    if text is not None:
        db.execute("INSERT INTO opinion_text (cluster_id, plain_text) VALUES (7, ?)", (text,))
    for i, t in enumerate(texts):
        db.execute("INSERT INTO opinion_texts (opinion_id, cluster_id, plain_text) VALUES (?, 7, ?)", (100 + i, t))
    db.commit()
    return store


@pytest.mark.parametrize(
    ("text", "texts", "expected"),
    [
        (None, (), 0),                       # a KNOWN absence: neither table holds text
        ("x" * 62, (), 62),                  # text exists but was never measured in opinion_texts
        ("x" * 62, ("y" * 40, "z" * 5000), 5000),  # opinion_texts wins, longest sub-opinion
        (None, ("y" * 900,), 900),
    ],
)
def test_the_store_reports_zero_only_for_a_known_absence(tmp_path, text, texts, expected):
    store = _temp_store(tmp_path, text=text, texts=texts)
    try:
        hit = store.resolve("1 U.S. 1")
        assert hit is not None and hit.caption_text_chars == expected
    finally:
        store.close()


def test_the_claimants_path_reports_the_same_length(tmp_path):
    """`courtlistener.py` can swap the hit for a claimant, so `claimants()`
    must measure the same way `resolve()` does."""
    from beacon.groundtruth.local_store import canonical_key

    store = _temp_store(tmp_path)
    try:
        store.ensure_claims_table()
        store._db.execute(
            "INSERT INTO citation_claims (norm_cite, cluster_id) VALUES (?, 7)", (canonical_key("1 U.S. 1"),)
        )
        (claimant,) = store.claimants("1 U.S. 1")
        assert claimant.caption_text_chars == 0
    finally:
        store.close()
