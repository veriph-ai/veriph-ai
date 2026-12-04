"""The audit record identifies the corpus and the wiring, not just the request.

⚠️ **An audit record that is accurate and misleading is the failure this module
exists to prevent.** On 2026-08-10 `QuoteIntegrityCheck` was implemented and
registered nowhere. The gate ran, logged `"requested_checks": "default"`, returned
WARNING on a brief a court had sanctioned, and detected 0 of 4. **Every record
from that period was true.** An affidavit built from them would have been true.

Delaware's *Leiske v. Kidd* ordered counsel to describe *"the tools used for
verification"* — and the honest answer depends on facts the log did not hold:
which corpus answered, and which checks were actually wired.

Two fields close that: `corpus_version` and `registry_state`.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from beacon.checks.base import CheckRegistry
from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.gate import SubmissionGate, default_registry
from beacon.provenance import AuditLog
from beacon.schema import CheckClass, MatterContext, VerificationRequest


class _Identity:
    def attest(self) -> str:
        return "none/none [test] test-provisioned direct"


class _Verifier:
    identity = _Identity()

    def assert_independent(self) -> None:
        return None


class _Source:
    name = "test-source"

    def __init__(self, version):
        self._version = version

    def corpus_version(self):
        return self._version

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        from beacon.groundtruth.courtlistener import Resolution

        return Resolution(found=False, unavailable_reason="test")

    async def search(self, query, *, jurisdiction=None, limit=10):
        return []


def _first_record(path: Path) -> dict:
    line = path.read_text().splitlines()[0]
    return json.loads(line)


def _run(tmp_path, registry, version):
    gate = SubmissionGate(
        registry=registry,
        ground_truth=_Source(version),
        verifier=_Verifier(),
        audit=AuditLog(tmp_path / "audit.jsonl"),
    )
    asyncio.run(
        gate.verify(
            VerificationRequest(
                output_text="The court held otherwise. See 347 U.S. 483.",
                context=MatterContext(jurisdiction="ca9"),
                checks=[CheckClass.CITATION_EXISTENCE],
            )
        )
    )
    return _first_record(tmp_path / "audit.jsonl")


class TestCorpusVersionIsRecorded:
    def test_the_record_names_which_corpus_answered(self, tmp_path):
        version = {"source": "test-source", "snapshot": "local-store", "store_bytes": 42}
        record = _run(tmp_path, default_registry(), version)

        assert record["payload"]["corpus_version"] == version, (
            "the record cannot say WHICH corpus produced its abstentions"
        )

    def test_a_source_that_cannot_identify_a_snapshot_says_so(self, tmp_path):
        """Not reproducible is a fact to record, not one to hide."""
        version = {"source": "test-source", "snapshot": "live-api", "reproducible": False}
        record = _run(tmp_path, default_registry(), version)

        assert record["payload"]["corpus_version"]["reproducible"] is False


class TestRegistryStateIsRecorded:
    def test_the_record_names_what_was_wired(self, tmp_path):
        record = _run(tmp_path, default_registry(), {"snapshot": "x"})

        state = record["payload"]["registry_state"]
        assert "quote_integrity" in state["registered"]
        assert "citation_existence" in state["registered"]

    def test_a_gate_missing_a_check_is_visible_in_its_own_record(self, tmp_path):
        """Reproduces the 2026-08-10 configuration and proves it now shows.

        This is the whole point: the same run that produced a true-but-misleading
        record must now produce one a reader can catch.
        """
        thin = CheckRegistry()
        thin.register(CitationExistenceCheck())

        record = _run(tmp_path, thin, {"snapshot": "x"})
        state = record["payload"]["registry_state"]

        assert "quote_integrity" not in state["registered"]
        assert "quote_integrity" in state["declared_not_registered"], (
            "a gate running without the check that catches fabricated quotations "
            "produced a record that does not say so"
        )


class TestTheRecordIsCheapToProduce:
    def test_corpus_version_does_not_scan_the_corpus(self, tmp_path):
        """A provenance field that degrades the product is not worth having.

        The first implementation called `stats()` — three COUNT(*) over 10M rows,
        measured at **over seven minutes**. That would have turned a 0.2s, $0.00
        verification into a seven-minute one on every single run.

        ⚠️ Behavioural, not a source grep. The first version of this test searched
        for `"stats()"` in the source and failed on the comment explaining why it
        must not be called — the same string-matching fragility that has now bitten
        three controls in this codebase. A stub that raises cannot be tripped by
        prose.
        """
        from beacon.groundtruth.courtlistener import CourtListenerSource
        from beacon.groundtruth.local_store import LocalOpinionStore

        store = LocalOpinionStore(tmp_path / "t.sqlite")

        def _explode():
            raise AssertionError("corpus_version scanned the corpus")

        store.stats = _explode  # type: ignore[method-assign]

        version = CourtListenerSource(local_store=store).corpus_version()

        assert version["snapshot"] == "local-store"
        assert "store_bytes" in version, "identity must still come from stat(2)"
        store.close()
