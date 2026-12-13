"""Positions for Word write-back: `VerificationVerdict.claim_anchors`.

The gate fills it from the same extraction its checks use, so a position can never belong
to a claim the checks did not see. It is excluded from every dump: no record, log or MCP
result changes. All case names here are made up.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from beacon.extract import extract_claims, law_citation_places
from beacon.schema import SCHEMA_VERSION, CheckClass, VerificationRequest
from beacon.verifier.base import StubVerifier
from test_gate import REAL_CITE, StubGroundTruth, _claim, _gate

TEXT = (
    "The rule is long settled in this circuit and others. "
    f"Alder v. Birch, {REAL_CITE} (1954), held that \"a promise in writing binds the party who signs it.\" "
    "See also Cedar Co. v. Dunmore, 999 F.3d 1234 (2d Cir. 2021). "
    "The statute reaches it. 42 U.S.C. § 1983. Accord 42 U.S.C. § 1983."
)


async def _verdict(tmp_path, text=TEXT, claims=None):
    gate = _gate(tmp_path, StubGroundTruth(), StubVerifier())
    return await gate.verify(
        VerificationRequest(output_text=text, claims=claims or [], checks=[CheckClass.CITATION_EXISTENCE])
    )


async def test_each_citation_and_quotation_is_placed_on_its_own_words(tmp_path) -> None:
    verdict = await _verdict(tmp_path)
    anchors = verdict.claim_anchors
    assert anchors is not None
    placed = {c.citation: TEXT[c.start:c.end] for a in anchors.claims.values() for c in a.citations}
    assert placed == {REAL_CITE: REAL_CITE, "999 F.3d 1234": "999 F.3d 1234"}
    quotes = [TEXT[s:e] for a in anchors.claims.values() for s, e in a.quotes]
    assert quotes == ['"a promise in writing binds the party who signs it."']
    for anchor in anchors.claims.values():
        s, e = anchor.sentence
        for c in anchor.citations:
            assert s <= c.start < c.end <= e


async def test_every_finding_with_a_claim_has_that_claims_anchor(tmp_path) -> None:
    verdict = await _verdict(tmp_path)
    ids = {f.claim_id for f in verdict.findings if f.claim_id}
    assert ids, "the run made claim-level findings"
    assert ids <= set(verdict.claim_anchors.claims)
    for f in verdict.findings:
        if f.claim_id and f.about_citation:
            assert f.about_citation in {c.citation for c in verdict.claim_anchors.claims[f.claim_id].citations}


async def test_a_statute_written_twice_is_placed_twice_without_its_period(tmp_path) -> None:
    verdict = await _verdict(tmp_path)
    places = [TEXT[p.start:p.end] for p in verdict.claim_anchors.statutes]
    assert places == ["42 U.S.C. § 1983", "42 U.S.C. § 1983"]


def test_statute_places_match_the_extractors_citation_text() -> None:
    places, unplaced = law_citation_places("Under 28 U.S.C. § 1331, and 28  U.S.C.  § 1331.")
    assert [p.citation for p in places] == ["28 U.S.C. § 1331", "28 U.S.C. § 1331"]
    assert unplaced == []


async def test_the_digest_is_of_the_checked_text(tmp_path) -> None:
    verdict = await _verdict(tmp_path)
    assert verdict.claim_anchors.text_sha256 == hashlib.sha256(TEXT.encode()).hexdigest()


async def test_caller_claims_carry_no_anchors(tmp_path) -> None:
    verdict = await _verdict(tmp_path, claims=[_claim("Segregation is unlawful.", REAL_CITE)])
    assert verdict.claim_anchors is None


async def test_anchors_are_in_no_dump(tmp_path) -> None:
    verdict = await _verdict(tmp_path)
    assert verdict.claim_anchors is not None
    assert "claim_anchors" not in verdict.model_dump()
    assert "claim_anchors" not in json.loads(verdict.model_dump_json())


def test_asking_for_anchors_does_not_change_the_claims() -> None:
    anchors: dict = {}
    assert extract_claims(TEXT, anchors=anchors) == extract_claims(TEXT)
    assert set(anchors) == {c.claim_id for c in extract_claims(TEXT)}


def test_the_schema_change_log_names_claim_anchors() -> None:
    path = Path(__file__).resolve().parents[1] / "src" / "beacon" / "schema.py"
    head = path.read_text(encoding="utf-8").split("\nSCHEMA_VERSION =", 1)[0]
    assert any(line.lstrip().startswith("#") and "claim_anchors" in line for line in head.splitlines())
    assert SCHEMA_VERSION == "0.3.0"
