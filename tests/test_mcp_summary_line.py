"""The answer's first line, held to what a real gate run found.

Item 1 of the MCP tip fix round: `_summarise` counted every FLAG-mode finding
as model-judged, counted every UNVERIFIED finding as a claim, and so said a
model judged a claim when no model was asked and that at least one claim could
not be verified on every call, an empty draft included. These tests run the
real gate with the real registry, a fake network source and a fake model, and
compare the line exactly where the brief gives it exactly.

Item 2: a model's clean adverse-authority verdict must carry FLAG mode, so it
is never counted as verified.
"""

from __future__ import annotations

import asyncio
import hashlib
import json

import beacon.mcp_server as m
from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.checks.base import CheckRegistry
from beacon.gate import ADVERSE_MEASURED_VERIFIERS, SubmissionGate, default_registry
from beacon.groundtruth.courtlistener import GroundTruthSource, Resolution
from beacon.provenance import AuditLog
from beacon.schema import (
    Authority,
    CheckClass,
    FindingMode,
    MatterContext,
    VerificationRequest,
)
from beacon.statutes import StatuteIndex
from beacon.verifier.base import (
    Adjudication,
    ModelTier,
    StubVerifier,
    VerifierIdentity,
)

#: One cited case, in a federal reporter, with no year.
CITED = "The rule is settled. See Jones v. Buchanan, 325 F.3d 520."
#: A statute citation the test index does not hold.
STATUTE_ONLY = "Under 28 U.S.C. § 1002(32), the rule applies."


class _Source(GroundTruthSource):
    """Resolves one cited case and returns one uncited search candidate."""

    name = "summary-test-source"

    async def resolve(self, citation: str, *, need_text: bool = False,
                      asserted_name: str | None = None) -> Resolution:
        by_citation = {
            "325 F.3d 520": Authority(
                citation="325 F.3d 520", case_name="Jones v. Buchanan",
                court="4th Cir.", year=2003, retrieved_from=self.name,
            ),
            "500 F.3d 1": Authority(
                citation="500 F.3d 1", case_name="Roe v. Doe",
                court="ca4", year=2007, retrieved_from=self.name,
            ),
        }
        authority = by_citation.get(citation)
        if authority is None:
            return Resolution(found=False, unavailable_reason=f"not held: {citation}")
        return Resolution(
            found=True,
            authority=authority,
            full_text=(
                "The question presented is whether the entry was reasonable. "
                "We hold that it was reasonable, because the record shows no "
                "exigency and therefore the search was valid. " * 30
            ),
            name_confirmed=True,
        )

    async def search(self, query: str, *, jurisdiction: str | None = None,
                     limit: int = 10) -> list[Authority]:
        # One court search returns the candidate; the rest return nothing, so
        # the fixture does not trip the check's own multi-court page-ceiling
        # finding (which would be a genuine second UNVERIFIED row).
        if jurisdiction == "scotus":
            return [Authority(
                citation="500 F.3d 1", case_name="Roe v. Doe", court="ca4",
                year=2007, retrieved_from=self.name,
            )]
        return []


class _MeasuredStub(StubVerifier):
    """A prompt-keyed fake that reports the identity of a verifier on the gate's
    measured list, so its adverse findings are not capped (the cap's own tests
    are in tests/test_verifier_choice.py)."""

    @property
    def identity(self) -> VerifierIdentity:
        provider, model = "anthropic", "claude-opus-4-8"
        assert (provider, model) in ADVERSE_MEASURED_VERIFIERS
        return VerifierIdentity(provider=provider, model=model, tier=ModelTier.REASONING)


def _verifier(adverse: str = "ADVERSE") -> StubVerifier:
    return _MeasuredStub(responses={
        "The brief advances the legal position": Adjudication(
            answer="separate but equal", reasoning="query"),
        "BIND the stated forum": Adjudication(answer="BINDING", reasoning="binds"),
        "hold AGAINST the position": Adjudication(answer=adverse, reasoning="adverse"),
    })


class _NoKeyVerifier(StubVerifier):
    """A verifier that HAS no model key: the gate's no-key lane fires."""

    def credential_missing(self) -> str | None:
        return "ANTHROPIC_API_KEY"


def _write_index_file(directory, name: str, obj: dict) -> None:
    path = directory / name
    path.write_text(json.dumps(obj))
    (directory / (name.rsplit(".", 1)[0] + ".SHA256")).write_text(
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {name}\n"
    )


def _statute_index(tmp_path) -> StatuteIndex:
    """A real index on disk that holds 42 U.S.C. § 1983 and not § 1002."""
    directory = tmp_path / "statutes"
    directory.mkdir()
    _write_index_file(directory, "usc_index.json", {
        "points": [
            {"date": "2013-12-20", "rp": "113-65", "year": 2013},
            {"date": "2020-01-01", "rp": "116-91", "year": 2020},
            {"date": "2026-09-18", "rp": "119-111", "year": 2026},
        ],
        "sections": {"42/1983": {"0": "current", "1": "current", "2": "current"}},
        "ranges": [],
        "counts": [],
    })
    _write_index_file(directory, "ecfr_index.json", {
        "files": [], "sections": {}, "parts": {}, "ranges": [], "counts": [],
    })
    _write_index_file(directory, "ecfr_history.json", {
        "coverage_from": "2017-01-03", "sections": {}, "parts": {},
    })
    return StatuteIndex(directory)


class _Run:
    """A real gate, the audit it writes, and the module seams pointed at them."""

    def __init__(self, tmp_path, monkeypatch, verifier, *,
                 registry=None, statutes=None):
        self.audit = AuditLog(tmp_path / "audit.jsonl")
        self.gate = SubmissionGate(
            registry=registry or default_registry(),
            ground_truth=_Source(),
            verifier=verifier,
            audit=self.audit,
            statutes=statutes,
        )
        monkeypatch.setattr(m, "_gate", self.gate)
        monkeypatch.setattr(m, "_audit", self.audit)


def _filing(tmp_path, monkeypatch, text, jurisdiction, verifier, **kwargs):
    run = _Run(tmp_path, monkeypatch, verifier, **kwargs)
    return asyncio.run(m.verify_filing(text, jurisdiction))


def _citations(tmp_path, monkeypatch, text, jurisdiction, verifier):
    _Run(tmp_path, monkeypatch, verifier)
    return asyncio.run(m.verify_citations(text, jurisdiction))


def _adverse(tmp_path, monkeypatch, text, jurisdiction, verifier):
    _Run(tmp_path, monkeypatch, verifier)
    return asyncio.run(m.verify_adverse_authority(text, jurisdiction))


# --------------------------------------------------------------------------
# The exact lines the brief gives, against real runs
# --------------------------------------------------------------------------


def test_a_model_key_and_no_jurisdiction_does_not_say_model_judged(
    tmp_path, monkeypatch
):
    out = _filing(tmp_path, monkeypatch, CITED, None, _verifier())
    line = out["summary"]
    assert line == (
        "1 finding(s) verified against retrieved authority; "
        "2 check(s) not run: Adverse-authority search, Holding characterization"
    )
    # No model was asked about the holding, and the adverse search could not
    # run without a jurisdiction: neither is a model judgment, and neither is
    # one more unverified claim. Both are named in the not-run part.
    assert "model-judged" not in line
    assert "could NOT be verified" not in line


def test_an_empty_draft_with_no_key_names_only_the_two_checks_not_run(
    tmp_path, monkeypatch
):
    out = _filing(tmp_path, monkeypatch, "", None, _NoKeyVerifier())
    assert out["summary"] == (
        "no verifiable claims were found in the supplied text; "
        "2 check(s) not run: Adverse-authority search, Holding characterization"
    )


def test_verify_citations_with_one_resolving_citation(tmp_path, monkeypatch):
    out = _citations(tmp_path, monkeypatch, CITED, "scotus", _verifier())
    assert out["summary"] == (
        "1 finding(s) verified against retrieved authority; "
        "4 check(s) not run: Adverse-authority search, Citation date, "
        "Holding characterization, Quotation integrity"
    )


def test_verify_adverse_authority_with_no_key_on_a_cited_draft(
    tmp_path, monkeypatch
):
    out = _adverse(tmp_path, monkeypatch, CITED, "scotus", _NoKeyVerifier())
    assert out["summary"] == (
        "nothing in the supplied text was verified; "
        "5 check(s) not run: Adverse-authority search, Citation date, "
        "Citation existence, Holding characterization, Quotation integrity"
    )
    assert out["summary"].startswith("nothing in the supplied text was verified")


def test_adverse_authority_the_model_finds_one_binding_adverse_case(
    tmp_path, monkeypatch
):
    out = _adverse(tmp_path, monkeypatch, CITED, "scotus", _verifier("ADVERSE"))
    assert out["summary"] == (
        "1 finding(s) model-judged (flag only — not verified); "
        "1 item(s) marked for review (model-judged, not findings of error); "
        "4 check(s) not run: Citation date, Citation existence, "
        "Holding characterization, Quotation integrity"
    )


def test_adverse_authority_a_model_s_clean_verdict_is_not_verified(
    tmp_path, monkeypatch
):
    """The prompt-keyed fake model clears the candidate, and the fake source
    supplies opinion text for it. Item 2's FLAG mode is what keeps the clean
    verdict out of 'verified against retrieved authority'."""
    out = _adverse(tmp_path, monkeypatch, CITED, "scotus", _verifier("NOT_ADVERSE"))
    line = out["summary"]
    assert line == (
        "1 finding(s) model-judged (flag only — not verified); "
        "4 check(s) not run: Citation date, Citation existence, "
        "Holding characterization, Quotation integrity"
    )
    assert "verified against retrieved authority" not in line


def test_a_statute_the_installed_index_does_not_hold_is_one_warning(
    tmp_path, monkeypatch
):
    out = _filing(
        tmp_path, monkeypatch, STATUTE_ONLY, None, _NoKeyVerifier(),
        statutes=_statute_index(tmp_path),
    )
    assert out["summary"] == (
        "1 warning(s) to read before filing; "
        "2 check(s) not run: Adverse-authority search, Holding characterization"
    )


# --------------------------------------------------------------------------
# Item 2: the two clean-path findings' modes, through the real check
# --------------------------------------------------------------------------


class _SearchesTheCitedCase(GroundTruthSource):
    """The search returns only the case the draft cites."""

    name = "cited-search-source"

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return Resolution(found=False, unavailable_reason=f"not held: {citation}")

    async def search(self, query, *, jurisdiction=None, limit=10):
        return [Authority(
            citation="325 F.3d 520", case_name="Jones v. Buchanan",
            court="4th Cir.", year=2003, retrieved_from=self.name,
        )]


def _adverse_verdict_with_audit(tmp_path, source, verifier):
    registry = CheckRegistry()
    registry.register(AdverseAuthorityOmissionCheck())

    async def go():
        gate = SubmissionGate(
            registry=registry, ground_truth=source, verifier=verifier,
            audit=AuditLog(tmp_path / "audit.jsonl"),
        )
        return await gate.verify(VerificationRequest(
            output_text=CITED,
            context=MatterContext(jurisdiction="scotus"),
            checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
        ))

    return asyncio.run(go())


def test_a_model_s_clean_verdict_carries_flag_mode(tmp_path):
    verdict = _adverse_verdict_with_audit(
        tmp_path, _Source(), _verifier("NOT_ADVERSE")
    )
    [clean] = [
        f for f in verdict.findings
        if f.summary.startswith("No binding adverse authority found")
    ]
    assert clean.mode is FindingMode.FLAG
    assert clean.determination.value == "verified"


def test_the_definitional_all_cited_finding_stays_decide(tmp_path):
    verdict = _adverse_verdict_with_audit(
        tmp_path, _SearchesTheCitedCase(), _verifier()
    )
    [definitional] = [
        f for f in verdict.findings
        if f.summary.startswith("Every authority the search surfaced")
    ]
    assert definitional.mode is FindingMode.DECIDE


# --------------------------------------------------------------------------
# Item 3: the capability list does not claim a check this release never runs
# --------------------------------------------------------------------------


def test_the_capability_list_leaves_out_the_check_this_release_does_not_run(
    tmp_path, monkeypatch
):
    run = _Run(tmp_path, monkeypatch, StubVerifier())
    [item] = asyncio.run(m.list_grounding_sources())
    assert item["name"] == "courtlistener"
    assert "holding_misrepresentation" not in item["claim_classes"]
    # The rest of the real registry is still claimed, so the exclusion is
    # narrow rather than the list having broken.
    expected = {
        str(check.check_class)
        for check in run.gate._registry.resolve(None)
        if check.check_class is not CheckClass.HOLDING_MISREPRESENTATION
    }
    assert set(item["claim_classes"]) == expected
    assert expected
