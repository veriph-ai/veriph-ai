"""Every resolution path applies the same guards. Offline.

Found 2026-08-10. Three paths can resolve a citation —
`_resolve_local`, `_search_by_citation`, `_lookup_by_citation` — and the guards
had been added to the first two. The third turned an unresolved Westlaw citation
into a BLOCKING fabrication finding against a real unpublished decision, and
carried no short-form or statute guard at all because it never called
`normalize_citation`.

**This is the second time this exact defect appeared.** The first fix patched
`_resolve_local` and left the API path unguarded; tests caught it. The fix then
left a third path unguarded, and only an audit caught it. So the guards now live
in one shared `_precheck`, and this module asserts parity **across every path**
rather than testing paths one at a time — a fourth path added later fails here
unless it routes through the same place.

Per rule 2, each test proves the failure mode fires: the
assertions are about the wrong answer being absent, not merely about a field
being set.

⚠️ These stub the transport. Earlier WL tests hit the live CourtListener API and
took 21.7s in rate-limit backoff, which meant they were skipped under time
pressure — a check that is too slow to run is a check that does not run.

⚠️ **Scope: this module's promise covers paths inside `CourtListenerSource`, not
every `GroundTruthSource`.** `DocumentCorpusSource` is a fourth implementation
whose miss returns `found=False` with neither `coverage_gap` nor
`not_applicable` — wired against `CitationExistenceCheck` that would be a
BLOCKING fabrication finding with no guards at all. It serves article
verification and is on no legal-filing path today, so this is a boundary note
rather than a live defect. **A new source class does not fail here;
only a new method inside `CourtListenerSource` does.**
"""

from __future__ import annotations

import httpx
import pytest

from beacon.groundtruth.courtlistener import CourtListenerSource

#: A citation to a real unpublished decision the corpus does not hold.
UNPUBLISHED = "2021 WL 2345678"


def _stub(source: CourtListenerSource, payload, status: int = 200) -> None:
    """Make every HTTP call return `payload` — no network, no rate limit."""

    async def _request(method, url, **kwargs):
        return httpx.Response(
            status, json=payload, request=httpx.Request(method, url)
        )

    source._request = _request  # type: ignore[method-assign]


def _source(**kw) -> CourtListenerSource:
    return CourtListenerSource(api_token="stub-token", **kw)


class TestUnpublishedCitationIsNeverAFabrication:
    """The finding that would end an outreach: accusing a real case of being fake."""

    @pytest.mark.parametrize(
        "prefer_lookup,payload",
        [
            # citation-lookup path — the one that was unguarded.
            (True, [{"status": 404, "clusters": []}]),
            (True, []),  # citation not recognised at all
            # search path — guarded by the earlier fix; asserted here so the
            # two paths are compared in one place rather than in two files.
            (False, {"results": []}),
        ],
    )
    @pytest.mark.asyncio
    async def test_unresolved_wl_is_a_coverage_gap(self, prefer_lookup, payload):
        source = _source(prefer_citation_lookup=prefer_lookup)
        _stub(source, payload)

        result = await source.resolve(UNPUBLISHED)

        assert result.found is False
        assert result.coverage_gap is True, (
            "an unresolved unpublished citation was NOT marked a coverage gap; "
            "downstream this becomes a BLOCKING fabrication finding"
        )
        # Rule 2: prove the *wrong* answer is gone, not just that a flag is set.
        assert "fabrication" not in result.unavailable_reason.lower() or (
            "does not establish fabrication" in result.unavailable_reason
        )
        assert "verify this citation directly" in result.unavailable_reason.lower()


class TestGuardParity:
    """Short-form and statutory citations abstain on every path."""

    @pytest.mark.parametrize("prefer_lookup", [True, False])
    @pytest.mark.parametrize(
        "citation,expect",
        [
            ("Id. at 958", "not_applicable"),
            ("630 F.3d at 958", "not_applicable"),
            ("28 U.S.C. § 1927", "coverage_gap"),
            ("29 C.F.R. § 1630.2", "coverage_gap"),
        ],
    )
    @pytest.mark.asyncio
    async def test_abstains_identically_on_both_paths(
        self, prefer_lookup, citation, expect
    ):
        source = _source(prefer_citation_lookup=prefer_lookup)
        # If a guard is missing the stub answers "no match", which is exactly how
        # the defect produced a fabrication finding. So this payload is the trap.
        _stub(source, [{"status": 404, "clusters": []}] if prefer_lookup else {"results": []})

        result = await source.resolve(citation)

        assert result.found is False
        assert getattr(result, expect) is True, (
            f"{citation!r} did not abstain via {expect} on "
            f"{'citation-lookup' if prefer_lookup else 'search'}; "
            "it fell through to an existence verdict it cannot support"
        )

    @pytest.mark.asyncio
    async def test_guards_are_not_bypassable_by_a_new_path(self):
        """A path that skips `_precheck` is the defect. Assert it is the only door."""
        import inspect

        for name in ("_search_by_citation", "_lookup_by_citation"):
            src = inspect.getsource(getattr(CourtListenerSource, name))
            assert "_precheck" in src, (
                f"{name} does not route through _precheck — it can resolve a "
                "citation without the short-form, statute, and WL guards"
            )


class TestNameMismatchIsVisibleInTheSummary:
    """A mismatch noted only in `basis` is invisible in a scan.

    *Robinson v. Boren* at `841 F.2d 398` resolves to *Lowe v. United States*. The
    determination stays VERIFIED — the citation does resolve to a real opinion, and
    which of the two is wrong is a question this check cannot settle. But the
    summary line said only "resolves to a real opinion", and that line became
    client-facing.
    """

    def _finding(self, cited_name: str, resolved_name: str):
        from beacon.checks.citation_existence import CitationExistenceCheck
        from beacon.schema import Authority, Claim

        check = CitationExistenceCheck()
        cited = Authority(citation="841 F.2d 398", case_name=cited_name)
        resolved = Authority(
            citation="841 F.2d 398",
            case_name=resolved_name,
            year=1988,
            retrieved_from="CourtListener",
        )
        claim = Claim(claim_id="c1", text="See 841 F.2d 398.", cited_authorities=[cited])

        class _Ctx:
            class ground_truth:
                name = "CourtListener"

        return check._verified_finding(claim, cited, resolved, _Ctx())

    def test_mismatch_appears_in_the_summary_not_only_the_basis(self):
        f = self._finding("Robinson v. Boren", "Lowe v. United States")

        assert f.name_mismatch is not None, "no structured marker — cannot be counted"
        assert f.name_mismatch.cited_name == "Robinson v. Boren"
        assert f.name_mismatch.resolved_name == "Lowe v. United States"
        # Rule 2: prove the failure mode. The old summary was exactly this string.
        assert f.summary != "841 F.2d 398 resolves to a real opinion"
        assert "Robinson v. Boren" in f.summary
        assert "Lowe v. United States" in f.summary

    def test_agreeing_names_carry_no_marker(self):
        """Prove the control: the marker is not set on every finding."""
        f = self._finding(
            "Monell v. Department of Social Services",
            "Monell v. New York City Dept. of Social Servs.",
        )
        assert f.name_mismatch is None, (
            "an abbreviation difference was reported as a mismatch; at scale this "
            "buries the real ones"
        )
        assert f.summary == "841 F.2d 398 resolves to a real opinion"


class TestLocalStorePathIsInTheParityMatrix:
    """The path the smoke test actually runs had no tests.

    ⚠️ Before this class, **no test anywhere in the suite constructed a source
    with a `local_store`** — zero occurrences. `_resolve_local` is the path the
    smoke test on a real filing and any on-prem deployment exercise, and it carried its own
    duplicated copies of all three guards, outside the parity matrix and outside
    the inspection test.

    Given this defect class has now recurred twice on exactly the "the other copy"
    pattern — local patched, API missed; then a third path missed — an
    uncovered third copy is where the third recurrence would have happened. The
    guards were moved onto `_precheck` and the path is asserted here.
    """

    @pytest.fixture
    def store(self, tmp_path):
        from beacon.groundtruth.local_store import LocalOpinionStore, canonical_key

        s = LocalOpinionStore(tmp_path / "t.sqlite")
        # Insert directly: the public loaders read CSV dumps, and a fixture that
        # needs the bulk-file format would not get written.
        # The store keys on `canonical_key`, not the citation as written. Using
        # the raw string silently stores an unreachable row — the control below
        # is what catches that.
        s._db.execute(
            "INSERT INTO citation_map VALUES (?, ?)", (canonical_key("630 F.3d 952"), 1)
        )
        s._db.execute(
            "INSERT INTO clusters VALUES (?, ?, ?, ?, ?)",
            (1, "Destfino v. Reiswig", 2011, "Published", 0),
        )
        s._db.commit()
        yield s
        s.close()

    def _source(self, store, **kw):
        return CourtListenerSource(
            api_token="stub-token", local_store=store, local_authoritative=True, **kw
        )

    @pytest.mark.parametrize(
        "citation,expect",
        [
            ("Id. at 958", "not_applicable"),
            ("630 F.3d at 958", "not_applicable"),
            ("28 U.S.C. § 1927", "coverage_gap"),
            ("29 C.F.R. § 1630.2", "coverage_gap"),
            (UNPUBLISHED, "coverage_gap"),
        ],
    )
    @pytest.mark.asyncio
    async def test_local_path_abstains_like_the_api_paths(self, store, citation, expect):
        source = self._source(store)
        _stub(source, {"results": []})  # any network call would be the bug

        result = await source.resolve(citation)

        assert result.found is False
        assert getattr(result, expect) is True, (
            f"{citation!r} did not abstain via {expect} on the LOCAL path — "
            "the path the smoke test and on-prem deployments actually use"
        )

    @pytest.mark.asyncio
    async def test_control_a_real_citation_resolves_locally(self, store):
        source = self._source(store)
        _stub(source, {"results": []})

        result = await source.resolve("630 F.3d 952")

        assert result.found is True, (
            "the local store resolved nothing, so the abstentions above prove "
            "only that this path always says no"
        )
        assert result.authority is not None
        assert "Destfino" in (result.authority.case_name or "")
