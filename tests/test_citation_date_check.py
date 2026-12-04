"""The citation-date check — three sources, read the way the answer key reads them.

Every branch of `CitationDateCheck._grade` has a case, and the FLAG has its
positive control: the same brief year with the Decided line removed and the key
year withdrawn must ABSTAIN, or the flag is not the branch under test.
"""

from __future__ import annotations

import asyncio

import pytest

from beacon.checks.base import CheckContext
from beacon.checks.citation_date import CitationDateCheck
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Claim, Determination, MatterContext, Severity

CITE = "978 F.3d 842"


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


class _Source:
    name = "test"

    def __init__(self, r: Resolution) -> None:
        self._r = r
        self.calls: list[tuple[str, bool]] = []

    def corpus_version(self):
        return {"snapshot": "test"}

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        self.calls.append((citation, need_text))
        return self._r

    async def search(self, q, *, jurisdiction=None, limit=10):
        return []


def _resolution(*, D, F, K, name_confirmed=None, found=True):
    r = Resolution(
        found=found,
        authority=Authority(citation=CITE, case_name="Velasco Lopez v. Decker", year=F, retrieved_from="test") if found else None,
        cluster_id=4800525 if found else None,
        unavailable_reason=None if found else "not found in an incomplete corpus",
    )
    r.name_confirmed = name_confirmed
    r.year_evidence = K
    r.decided_year = D
    return r


def _run(cited_year, resolution, *, case_name="Velasco Lopez v. Decker"):
    source = _Source(resolution)
    ctx = CheckContext(ground_truth=source, verifier=_Verifier(), audit=_Audit(), correlation_id="t",
                       context=MatterContext(jurisdiction="ca2"), content_digest="t")
    claim = Claim(claim_id="c1", text="x", cited_authorities=[Authority(citation=CITE, case_name=case_name, year=cited_year)])
    findings = asyncio.run(CitationDateCheck().run([claim], ctx)).findings
    assert len(findings) == 1
    return findings[0], source


# ------------------------------------------------------------ D governs


def test_a_brief_equal_to_the_decided_line_is_verified_whatever_date_filed_says():
    f, source = _run(2020, _resolution(D=2020, F=2021, K=2021))
    assert f.determination is Determination.VERIFIED
    assert source.calls == [(CITE, True)], "D lives in the opinion head, so text must be requested"


def test_a_brief_matching_date_filed_against_a_disagreeing_decided_line_abstains():
    f, _ = _run(2021, _resolution(D=2020, F=2021, K=2019))
    assert f.determination is Determination.UNVERIFIED
    assert "disagrees with itself" in f.basis


def test_a_brief_matching_the_key_year_against_a_disagreeing_decided_line_abstains():
    f, _ = _run(2019, _resolution(D=2020, F=2021, K=2019))
    assert f.determination is Determination.UNVERIFIED


def test_a_brief_matching_no_source_with_a_decided_line_is_flagged_as_a_warning():
    f, _ = _run(2015, _resolution(D=2020, F=2020, K=2020))
    assert f.determination is Determination.FLAGGED and f.severity is Severity.WARNING
    assert "2015" in f.summary and "2020" in f.summary


def test_equality_is_exact_not_within_a_year():
    f, _ = _run(2019, _resolution(D=2020, F=2020, K=2020))
    assert f.determination is Determination.FLAGGED


# ------------------------------------------------------------ D absent


def test_without_a_decided_line_a_corroborated_date_filed_decides():
    ok, _ = _run(2020, _resolution(D=None, F=2020, K=2020))
    bad, _ = _run(2015, _resolution(D=None, F=2020, K=2020))
    assert ok.determination is Determination.VERIFIED
    assert bad.determination is Determination.FLAGGED


def test_positive_control_the_flag_needs_a_source_the_brief_can_be_wrong_against():
    """Mutations of the flag fixtures: no D and no corroboration must abstain."""
    f, _ = _run(2015, _resolution(D=None, F=2020, K=None))
    assert f.determination is Determination.UNVERIFIED and "not corroborated" in f.basis
    g, _ = _run(2015, _resolution(D=None, F=2020, K=2018))
    assert g.determination is Determination.UNVERIFIED


# ------------------------------------------------------------ the checker's own withholds


def test_unconfirmed_identity_withholds_even_against_a_decided_line():
    f, _ = _run(2015, _resolution(D=2020, F=2020, K=2020, name_confirmed=False))
    assert f.determination is Determination.UNVERIFIED and "identity is not confirmed" in f.basis


def test_no_asserted_name_is_not_an_unconfirmed_one():
    f, _ = _run(2015, _resolution(D=2020, F=2020, K=2020, name_confirmed=None), case_name=None)
    assert f.determination is Determination.FLAGGED


def test_no_year_in_the_brief_is_not_applicable_and_resolves_nothing():
    f, source = _run(None, _resolution(D=2020, F=2020, K=2020))
    assert f.determination is Determination.NOT_APPLICABLE and source.calls == []


def test_an_unresolved_citation_is_unverified():
    f, _ = _run(2015, _resolution(D=None, F=None, K=None, found=False))
    assert f.determination is Determination.UNVERIFIED


# ------------------------------------------------------------ the wire


def test_the_local_store_path_carries_all_three_sources(tmp_path):
    from beacon.groundtruth.courtlistener import CourtListenerSource
    from beacon.groundtruth.local_store import LocalOpinionStore

    s = LocalOpinionStore(tmp_path / "d.sqlite")
    s._db.execute("INSERT INTO citation_map VALUES ('978 f3d 842', 4800525)")
    s._db.execute("INSERT INTO clusters VALUES (4800525, 'Velasco Lopez v. Decker', 2021, 'Published', 1)")
    s._db.execute("INSERT INTO opinion_texts VALUES (1, 4800525, ?, '010combined', 3)",
                  ("UNITED STATES COURT OF APPEALS\nArgued: March 3, 2020\nDecided: October 27, 2020\n" + "The court considered it. " * 60,))
    s.ensure_year_evidence_table()
    s._db.execute("INSERT INTO cluster_year_evidence VALUES (4800525, 2020)")
    s._db.commit()
    src = CourtListenerSource(api_token="stub-token", local_store=s, local_authoritative=True)
    r = asyncio.run(src.resolve(CITE, need_text=True))
    assert (r.decided_year, r.authority.year, r.year_evidence) == (2020, 2021, 2020)
    s.close()
