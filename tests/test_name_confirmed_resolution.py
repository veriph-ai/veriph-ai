"""The many-to-one volume-page defect — the caption comparison is LOAD-BEARING.

🔴 Real pair: `430 So. 2d 597` resolves in the corpus to *Behe v. Kirkley* while
the citing text names *Hiatt v. Vaughn*. `citation_map` stores ONE cluster per
volume-page key, and cert- and writ-denial pages host dozens of cases per
page — so a resolve that returns the stored cluster without confirming the
caption "does not fail to find a case. It confidently names the WRONG one."

The contract these tests pin:

  - a resolve given the citing text's caption must ABSTAIN on disagreement —
    `name_confirmed=False`, opinion text WITHHELD, NOT RESOLVED stated — and
    never hand back its best candidate with text;
  - the positive control must fire: the matching caption confirms and the
    text flows;
  - a textual check downstream must ABSTAIN (UNVERIFIED), not accuse, when
    the caption disagrees — checking a quotation against the wrong case's
    text manufactures a false "quotation not found".
"""

from __future__ import annotations

import asyncio

import pytest

from beacon.checks.base import CheckContext
from beacon.checks.quote_integrity import QuoteIntegrityCheck
from beacon.groundtruth.courtlistener import CourtListenerSource
from beacon.groundtruth.local_store import LocalOpinionStore, canonical_key
from beacon.schema import Authority, Claim, Determination, MatterContext

CITATION = "430 So. 2d 597"
CORPUS_NAME = "Behe v. Kirkley"          # what the corpus holds at this key
CITING_NAME = "Hiatt v. Vaughn"          # what the citing text calls the case
CLUSTER = 7595694

#: Long enough to clear MIN_TEXT_FOR_ABSENCE_CLAIM (1,000), so the ONLY thing
#: standing between a wrong-case text and an absence accusation is the name
#: confirmation under test.
BEHE_TEXT = (
    "The court affirmed the judgment of the trial court in all respects. " * 20
)


@pytest.fixture
def store(tmp_path):
    s = LocalOpinionStore(tmp_path / "pair.sqlite")
    s._db.execute(
        "INSERT INTO citation_map VALUES (?, ?)", (canonical_key(CITATION), CLUSTER)
    )
    s._db.execute(
        "INSERT INTO clusters VALUES (?, ?, ?, ?, ?)",
        (CLUSTER, CORPUS_NAME, 1983, "Published", 0),
    )
    s._db.execute(
        "INSERT INTO opinion_text VALUES (?, ?, ?, ?)",
        (CLUSTER, BEHE_TEXT, "020lead", 1),
    )
    s._db.commit()
    yield s
    s.close()


def _source(store):
    return CourtListenerSource(
        api_token="stub-token", local_store=store, local_authoritative=True
    )


def _resolve(store, **kw):
    return asyncio.run(_source(store).resolve(CITATION, need_text=True, **kw))


# --- the resolve-layer contract ---------------------------------------------


def test_the_negative_fixture_fires(store):
    """THE handed-to-us pair. Wrong caption → NOT RESOLVED, text withheld."""
    r = _resolve(store, asserted_name=CITING_NAME)
    assert r.found is True                      # a real case sits at the key
    assert r.name_confirmed is False            # but it is not the cited one
    assert r.full_text is None                  # wrong case's text withheld
    assert r.sub_opinions == []
    assert "NOT RESOLVED" in (r.unavailable_reason or "")
    assert CORPUS_NAME in r.unavailable_reason
    assert CITING_NAME in r.unavailable_reason
    assert "fabricat" in r.unavailable_reason   # ...is NOT evidence of fabrication
    # The abstain gate every textual check reads:
    assert r.can_support_representational_check is False


def test_the_positive_control_confirms(store):
    r = _resolve(store, asserted_name=CORPUS_NAME)
    assert r.name_confirmed is True
    assert r.full_text == BEHE_TEXT


def test_no_asserted_name_is_unknown_not_confirmed(store):
    r = _resolve(store)
    assert r.name_confirmed is None
    assert r.full_text == BEHE_TEXT             # behaviour unchanged for callers
                                                # that cannot supply a caption


def test_loose_agreement_still_confirms(store):
    """The comparison inherits the permissive rules — a style variant of the
    same caption must not trip the withhold path (the false-abstain
    direction)."""
    r = _resolve(store, asserted_name="Behe v. Kirkley, Jr.")
    assert r.name_confirmed is True
    assert r.full_text == BEHE_TEXT


def test_cache_entries_do_not_cross_captions(store):
    """The SAME citation under a different asserted caption is a different
    question. A cached mismatch must not starve a later correct caption of
    text, and a cached confirmation must not clear a later mismatch."""
    source = _source(store)

    async def both():
        wrong = await source.resolve(
            CITATION, need_text=True, asserted_name=CITING_NAME
        )
        right = await source.resolve(
            CITATION, need_text=True, asserted_name=CORPUS_NAME
        )
        wrong_again = await source.resolve(
            CITATION, need_text=True, asserted_name=CITING_NAME
        )
        return wrong, right, wrong_again

    wrong, right, wrong_again = asyncio.run(both())
    assert wrong.name_confirmed is False and wrong.full_text is None
    assert right.name_confirmed is True and right.full_text == BEHE_TEXT
    assert wrong_again.name_confirmed is False and wrong_again.full_text is None


# --- the downstream abstain, end to end through a real check ------------------


class _Identity:
    def attest(self) -> str:
        return "none/none [test] test direct"


class _Verifier:
    identity = _Identity()

    def assert_independent(self) -> None:
        return None


class _Audit:
    def append(self, *a, **k) -> str:
        return "no-audit"


def _run_quote_check(store, case_name: str):
    ctx = CheckContext(
        ground_truth=_source(store),
        verifier=_Verifier(),
        audit=_Audit(),
        correlation_id="t",
        context=MatterContext(jurisdiction="ca9"),
        content_digest="t",
    )
    claim = Claim(
        claim_id="c1",
        text=f'As the court held in {case_name}, "a quotation the opinion does not contain."',
        cited_authorities=[Authority(citation=CITATION, case_name=case_name)],
        quoted_texts=["a quotation the opinion does not contain"],
        locator="p. 1",
    )
    return asyncio.run(QuoteIntegrityCheck().run([claim], ctx))


def test_quote_check_abstains_on_the_wrong_caption(store):
    """The product path the defect corrupts: a quotation checked against the
    WRONG case's text reads as absent and draws a false accusation. With the
    caption load-bearing, the check must ABSTAIN instead."""
    result = _run_quote_check(store, CITING_NAME)
    dets = {f.determination for f in result.findings}
    assert Determination.FLAGGED not in dets, (
        "the check accused a brief over text belonging to a different case"
    )
    assert Determination.UNVERIFIED in dets
    assert any("NOT RESOLVED" in (f.basis or "") for f in result.findings)


def test_quote_check_still_operates_on_the_right_caption(store):
    """Both directions: the same claim under the CORRECT caption reaches the
    text and the absence machinery runs — the gate is a gate, not a
    suppression of the check."""
    result = _run_quote_check(store, CORPUS_NAME)
    assert any(
        f.determination in (Determination.FLAGGED, Determination.UNVERIFIED)
        for f in result.findings
    )
    # and it must NOT have abstained for the name-confirmation reason
    assert not any("NOT RESOLVED" in (f.basis or "") for f in result.findings)
