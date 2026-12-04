"""How search results become candidates.

A search result carrying no reporter citation keys to "" under `_key`, so
every such result collapsed onto one key: the first was kept and the rest
vanished uncounted, and the survivor was sent to `resolve("")`, producing
"Candidate  (Name) could not be classified". A citation-less result cannot be
resolved, so it is now reported by name as NOT EXAMINED and NOT CLEARED, and it
counts as unadjudicated in the roll-up.

Candidates were deduplicated on the PRIMARY citation only, so one case
returned as two clusters ("595 U.S. 9" and "142 S. Ct. 9") took two of the five
slots and pushed a distinct case out. Deduplication now uses the whole citation
set, and the dropped copy's reporters are merged into the kept one -- without
that, a brief citing only the dropped copy's reporter would read as uncited and
be accused of omitting a case it cites.
"""
from __future__ import annotations

import pytest

from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.checks.base import CheckContext
from beacon.groundtruth.courtlistener import CourtListenerSource, Resolution
from beacon.provenance import AuditLog
from beacon.schema import Authority, Claim, Determination, MatterContext
from beacon.verifier.base import Adjudication, StubVerifier

TEXT = (
    "The court considered whether qualified immunity shields an officer where no "
    "precedent placed the constitutional question beyond debate, and held it did. "
) * 16   # long enough to clear the sufficiency gate (MIN_TEXT_FOR_HOLDING_CLAIM)

POSITION = Claim(
    claim_id="c1",
    text="Qualified immunity never applies where the officer acted unreasonably.",
)


def _a(citation, name="X v. Y", parallel=()):
    return Authority(
        citation=citation,
        case_name=name,
        retrieved_from="stub",
        parallel_citations=list(parallel),
    )


def _ctx(tmp_path, results, *, adverse_marker=None):
    resolved: list[str] = []

    class Source(CourtListenerSource):
        @property
        def supports_search(self):
            return True

        async def search(self, query, *, jurisdiction=None, limit=10):
            return list(results)[:limit]

        async def resolve(self, citation, *, need_text=False, **kwargs):
            resolved.append(citation)
            return Resolution(found=True, authority=_a(citation), full_text=TEXT)

    class Verifier(StubVerifier):
        async def adjudicate(self, *, question, source_material, claim, max_tokens=1024):
            if "Compose a search query" in question:
                return Adjudication(answer="qualified immunity", reasoning="s")
            if "BIND the stated forum" in question:
                return Adjudication(answer="BINDING", reasoning="s")
            hit = adverse_marker is not None and adverse_marker in source_material
            return Adjudication(answer="ADVERSE" if hit else "NOT_ADVERSE", reasoning="s")

    ctx = CheckContext(
        ground_truth=Source(),
        verifier=Verifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"),
        correlation_id="r",
        context=MatterContext(jurisdiction="scotus"),
        content_digest="sha256:0",
    )
    return ctx, resolved


def _rows(result):
    return [(f.determination.value, f.summary, f.basis or "") for f in result.findings]


# -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_citation_less_results_are_reported_by_name_not_resolved(tmp_path):
    ctx, resolved = _ctx(
        tmp_path,
        [_a("", "Alpha v. Beta"), _a("", "Gamma v. Delta"), _a("1 F.3d 1")],
    )
    result = await AdverseAuthorityOmissionCheck().run([POSITION], ctx)

    assert "" not in resolved, resolved
    assert resolved == ["1 F.3d 1"]
    rows = _rows(result)
    disclosed = [
        r for r in rows
        if r[0] == "unverified" and "Alpha v. Beta" in r[2] and "Gamma v. Delta" in r[2]
    ]
    assert len(disclosed) == 1, rows
    assert "2" in disclosed[0][1], rows
    assert not any("Candidate  " in r[1] for r in rows), rows
    assert not any(r[0] == "verified" and "already cited" in r[1] for r in rows), rows


@pytest.mark.asyncio
async def test_a_position_with_only_citation_less_results_is_not_an_empty_search(tmp_path):
    ctx, resolved = _ctx(tmp_path, [_a("", "Alpha v. Beta")])
    result = await AdverseAuthorityOmissionCheck().run([POSITION], ctx)

    assert resolved == []
    rows = _rows(result)
    assert not any("search returned nothing" in r[1] for r in rows), rows
    assert not any(r[0] == "verified" for r in rows), rows


# -------------------------------------------------------------------

DISTINCT = [f"{700 + i} F.3d {i + 1}" for i in range(4)]


@pytest.mark.asyncio
async def test_parallel_clusters_of_one_case_take_one_slot(tmp_path):
    ctx, resolved = _ctx(
        tmp_path,
        [
            _a("595 U.S. 9", "Rivas-Villegas v. Cortesluna", ["142 S. Ct. 9"]),
            _a("142 S. Ct. 9", "Rivas-Villegas v. Cortesluna", ["595 U.S. 9"]),
            *[_a(c) for c in DISTINCT],
        ],
    )
    result = await AdverseAuthorityOmissionCheck().run([POSITION], ctx)

    assert resolved == ["595 U.S. 9", *DISTINCT], resolved
    assert not any("coverage capped" in r[1] for r in _rows(result)), _rows(result)


@pytest.mark.asyncio
async def test_a_brief_citing_only_the_dropped_clusters_reporter_is_not_accused(tmp_path):
    """The kept cluster lists no parallels; only the dropped one names both.
    Merging is what lets the kept candidate recognize the brief's cite."""
    cited = Claim(
        claim_id="c1",
        text=POSITION.text,
        cited_authorities=[_a("142 S. Ct. 9", "Rivas-Villegas v. Cortesluna")],
    )
    ctx, resolved = _ctx(
        tmp_path,
        [
            _a("595 U.S. 9", "Rivas-Villegas v. Cortesluna"),
            _a("142 S. Ct. 9", "Rivas-Villegas v. Cortesluna", ["595 U.S. 9"]),
        ],
        adverse_marker="595 U.S. 9",
    )
    result = await AdverseAuthorityOmissionCheck().run([cited], ctx)

    assert not any(
        f.determination == Determination.FLAGGED for f in result.findings
    ), _rows(result)
    assert resolved == [], resolved


@pytest.mark.asyncio
async def test_distinct_cases_in_one_reporter_are_not_merged(tmp_path):
    """Negative control: dedup must not collapse different cases."""
    ctx, resolved = _ctx(
        tmp_path,
        [_a("508 U.S. 223", "Smith v. United States"),
         _a("568 U.S. 106", "Smith v. United States")],
    )
    await AdverseAuthorityOmissionCheck().run([POSITION], ctx)
    assert resolved == ["508 U.S. 223", "568 U.S. 106"], resolved
