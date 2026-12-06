"""Tool descriptions must not claim more (or less) than the code does.

Two reviews found descriptions that overstated what Beacon checks and one that
said the audit held no text at all. These tests hold the wording to the code:

  * the record descriptions are checked against an audit record produced by a
    REAL gate run — the categories the description lists must each be present
    in what `_record_impl` actually returns;
  * `verify_filing` must state every check's limit and every status value,
    and must say that a clean call reads `ready_for_review` at best and why;
  * the adverse-authority description must state Rule 3.3(a)(2)'s conditions;
  * the three whole-document tools must say what leaves the machine;
  * `lookup_citations` must state its retention.
"""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
from pathlib import Path

import pytest

import beacon.mcp_server as m
from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.checks.base import Check, CheckContext, CheckResult, CheckRegistry
from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.gate import SubmissionGate
from beacon.groundtruth.courtlistener import GroundTruthSource, Resolution
from beacon.provenance import AuditLog
from beacon.schema import (
    Authority,
    CheckClass,
    Claim,
    GateStatus,
    MatterContext,
    VerificationRequest,
    VerificationVerdict,
)
from beacon.verifier.base import Adjudication, StubVerifier

BRIEF = "The rule is settled. See Jones v. Buchanan, 325 F.3d 520 (4th Cir. 2003)."
#: A fragment of the input, quoted by the failing check exactly as an error may.
QUOTED_FRAGMENT = "The rule is settled."


def _tool_descriptions() -> dict[str, str]:
    return {
        t.name: (t.description or "")
        for t in asyncio.run(m._mcp.list_tools())
    }


class _Source(GroundTruthSource):
    """Holds one cited opinion and returns one search candidate."""

    name = "description-test-source"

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
            full_text=("The question presented is whether the entry was reasonable. "
                       "We hold that it was reasonable, because the record shows no "
                       "exigency and therefore the search was valid. " * 30),
            name_confirmed=True,
        )

    async def search(self, query: str, *, jurisdiction: str | None = None,
                     limit: int = 10) -> list[Authority]:
        return [Authority(
            citation="500 F.3d 1", case_name="Roe v. Doe", court="ca4",
            year=2007, retrieved_from=self.name,
        )]


class _Raises(Check):
    """A check that fails, with its error text quoting the input."""

    check_class = CheckClass.CITATION_DATE

    async def run(self, claims: list[Claim], ctx: CheckContext) -> CheckResult:
        raise RuntimeError(f"the input text was rejected: {QUOTED_FRAGMENT!r}")


def _verifier() -> StubVerifier:
    return StubVerifier(responses={
        "The brief advances the legal position": Adjudication(
            answer="separate but equal", reasoning="query"),
        "BIND the stated forum": Adjudication(answer="BINDING", reasoning="binds"),
        "hold AGAINST the position": Adjudication(answer="ADVERSE", reasoning="adverse"),
    })


def _record(tmp_path: Path, court: str | None = "E.D. Va.") -> tuple[dict, StubVerifier]:
    """A gate run over the three-check registry, and the verifier it used.

    The run carries a forum court by default: the court test below reads it
    out of the verifier's `claim` arguments and the record events.
    """
    audit = AuditLog(tmp_path / "audit.jsonl")
    registry = CheckRegistry()
    registry.register(CitationExistenceCheck())
    registry.register(AdverseAuthorityOmissionCheck())
    registry.register(_Raises())
    verifier = _verifier()

    async def go():
        gate = SubmissionGate(
            registry=registry,
            ground_truth=_Source(),
            verifier=verifier,
            audit=audit,
        )
        return await gate.verify(VerificationRequest(
            output_text=BRIEF,
            context=MatterContext(jurisdiction="ca4", court=court),
            checks=[
                CheckClass.CITATION_EXISTENCE,
                CheckClass.ADVERSE_AUTHORITY_OMISSION,
                CheckClass.CITATION_DATE,
            ],
        ))

    verdict = asyncio.run(go())
    old_gate, old_audit = m._gate, m._audit
    try:
        m._gate, m._audit = None, audit
        record = asyncio.run(m._record_impl(verdict.audit_event_id))
    finally:
        m._gate, m._audit = old_gate, old_audit
    return record, verifier


def _payloads(record: dict) -> list[dict]:
    return [event["payload"] for event in record["events"]]


# --------------------------------------------------------------------------
# 1. The record descriptions, held to what `_record_impl` returns
# --------------------------------------------------------------------------

#: Each category the brief requires the description to name, and the property
#: of the actual record that makes it true.
CATEGORIES = {
    "authorities the draft cites": lambda ps: any(
        p.get("citation") == "325 F.3d 520" and p.get("found") is True for p in ps
    ),
    "search queries": lambda ps: any(
        str(p.get("citation", "")).startswith("[search] ") for p in ps
    ),
    "candidate authorities": lambda ps: any(p.get("candidate") for p in ps),
    "verdict": lambda ps: any(p.get("verdict") for p in ps),
    "jurisdiction": lambda ps: any(p.get("jurisdiction") == "ca4" for p in ps),
    "error": lambda ps: any("rejected" in str(p.get("error", "")) for p in ps),
}


@pytest.mark.parametrize("tool", ["get_verification_audit", "get_record"])
def test_the_record_description_names_what_the_record_actually_holds(tmp_path, tool):
    record, _ = _record(tmp_path)
    assert record["found"] is True
    desc = _tool_descriptions()[tool].lower()
    payloads = _payloads(record)
    for phrase, present in CATEGORIES.items():
        assert phrase in desc, f"{tool} does not name {phrase!r}"
        assert present(payloads), (
            f"{tool} says the record holds {phrase!r}, but the record does not"
        )


@pytest.mark.parametrize("tool", ["get_verification_audit", "get_record"])
def test_the_record_description_no_longer_claims_the_record_is_text_free(tmp_path, tool):
    record, _ = _record(tmp_path)
    desc = _tool_descriptions()[tool].lower()
    assert "no privileged text" not in desc
    assert "never the content itself" not in desc
    # The draft itself is not stored — only its digest — but the record is not
    # text-free: the query and the error text are there.
    assert "digest" in desc
    assert record["content_digest"]
    blob = json.dumps(record["events"])
    assert BRIEF not in blob
    assert any("[search] " in json.dumps(p) for p in _payloads(record))
    assert any(QUOTED_FRAGMENT in str(p) for p in _payloads(record))


def test_the_error_payload_can_quote_the_input(tmp_path):
    record, _ = _record(tmp_path)
    errors = [p for p in _payloads(record) if p.get("status") == "error"]
    assert errors and QUOTED_FRAGMENT in errors[0]["error"]


# --------------------------------------------------------------------------
# 2, 3. verify_filing: each check and its limit; all six status values
# --------------------------------------------------------------------------

def test_verify_filing_states_each_checks_limit():
    desc = _tool_descriptions()["verify_filing"].lower()
    # cited cases: CourtListener, incomplete coverage of state trial/recent
    assert "courtlistener" in desc
    assert "state trial courts" in desc and "very recent" in desc
    # statutes: existence only, only with an index, text never compared
    assert "u.s.c." in desc and "c.f.r." in desc
    assert "existence only" in desc
    assert "statute index is installed" in desc
    assert "text is never compared" in desc
    assert "other codes and rules are not examined" in desc
    # adverse: jurisdiction + API key, bounded by recall
    assert "jurisdiction" in desc and "model api key" in desc
    assert "bounded by search recall" in desc


def test_verify_filing_lists_every_status_value():
    desc = _tool_descriptions()["verify_filing"].lower()
    for value in GateStatus:
        assert value.value in desc, value.value


def test_verify_filing_says_a_clean_call_reads_ready_for_review_at_best_and_why():
    desc = _tool_descriptions()["verify_filing"].lower()
    assert "ready_for_review at best, never passed" in desc
    assert "warning at best" not in desc
    assert "holding check does not run" in desc
    assert "never a pass" in desc


# --------------------------------------------------------------------------
# 4. Rule 3.3(a)(2), with its conditions and what the tool cannot do
# --------------------------------------------------------------------------

def test_verify_adverse_authority_states_rule_3_3_a_2_with_its_conditions():
    desc = _tool_descriptions()["verify_adverse_authority"].lower()
    assert "3.3(a)(2)" in desc
    assert "knowingly" in desc
    assert "known to the lawyer" in desc
    assert "not disclosed by opposing counsel" in desc
    assert "controlling jurisdiction" in desc
    assert "directly adverse" in desc
    # and what a candidate is not
    assert "cannot establish what the lawyer knew" in desc
    assert "does not decide that the rule was broken" in desc


# --------------------------------------------------------------------------
# 6. What leaves the machine
# --------------------------------------------------------------------------

@pytest.mark.parametrize("tool", ["verify_filing", "verify_adverse_authority", "verify"])
def test_the_whole_document_tools_say_what_leaves_the_machine(tool):
    desc = _tool_descriptions()[tool].lower()
    assert "anthropic api" in desc
    assert "openai api" in desc
    assert "composes search queries" in desc
    assert "courtlistener api" in desc
    assert "always, even when a local courtlistener store is installed" in desc
    assert "unless a local courtlistener store is installed" in desc
    assert "kept in the audit record" in desc


def test_lookup_citations_states_its_retention():
    desc = _tool_descriptions()["lookup_citations"].lower()
    assert "caller's identity" in desc
    assert "7 days" in desc
    assert "30 days" in desc
    assert "counts" in desc


# --------------------------------------------------------------------------
# 7. The record holds adjudicated candidates, not search results (fix 2 item 1)
# --------------------------------------------------------------------------


class _RecordSource(GroundTruthSource):
    """Three candidates per search: two uncited, one the draft already cites.

    The first uncited candidate carries opinion text and is adjudicable; the
    second carries text as well, and the record test's verifier answers for it
    with a verdict that parses as none of the tokens — the model-mediated
    "could not classify" path. A candidate with no text at all is a different
    path (it never reaches the model) and has its own source further down.
    The third is the very case the draft cites, so it is filtered before any
    adjudication is attempted.
    """

    name = "record-source"

    async def resolve(self, citation: str, *, need_text: bool = False,
                      asserted_name: str | None = None) -> Resolution:
        if citation == "500 F.3d 1":
            return Resolution(
                found=True,
                authority=Authority(
                    citation="500 F.3d 1", case_name="Roe v. Doe",
                    court="ca4", year=2007, retrieved_from=self.name,
                ),
                full_text=("The question presented is whether the entry was "
                           "reasonable. We hold that it was. " * 40),
                name_confirmed=True,
            )
        if citation == "789 F.3d 9":
            return Resolution(
                found=True,
                authority=Authority(
                    citation="789 F.3d 9", case_name="Unparseable v. Verdict",
                    court="ca4", year=2011, retrieved_from=self.name,
                ),
                full_text=("The question presented is whether the entry was "
                           "reasonable. We hold that it was. " * 40),
                name_confirmed=True,
            )
        return Resolution(found=False, unavailable_reason=f"not held: {citation}")

    async def search(self, query: str, *, jurisdiction: str | None = None,
                     limit: int = 10) -> list[Authority]:
        return [
            Authority(citation="500 F.3d 1", case_name="Roe v. Doe", court="ca4",
                      year=2007, retrieved_from=self.name),
            Authority(citation="789 F.3d 9", case_name="Unreadable v. Textless",
                      court="ca4", year=2011, retrieved_from=self.name),
            Authority(citation="325 F.3d 520", case_name="Jones v. Buchanan",
                      court="4th Cir.", year=2003, retrieved_from=self.name),
        ]


class _UnclassifiableVerifier(StubVerifier):
    """Answers every call, but gives one candidate a verdict that parses as
    no token — so that candidate reaches the model twice and still leaves no
    row. The old fixture reached "could not classify" with no model call at
    all, because its candidate had no text; that path is a different cause
    and carries its own test below."""

    def __init__(self, citation: str) -> None:
        super().__init__(responses={
            "The brief advances the legal position": Adjudication(
                answer="separate but equal", reasoning="query"),
            "BIND the stated forum": Adjudication(answer="BINDING", reasoning="binds"),
            "hold AGAINST the position": Adjudication(answer="ADVERSE", reasoning="adverse"),
        })
        self._citation = citation
        self.asked: list[tuple[str, str]] = []

    async def adjudicate(self, *, question, source_material, claim, max_tokens=1024):
        self.asked.append((question, source_material))
        if self._citation in source_material:
            return Adjudication(answer="MAYBE", reasoning="r")
        return await super().adjudicate(
            question=question, source_material=source_material,
            claim=claim, max_tokens=max_tokens,
        )


def _adverse_record(tmp_path: Path) -> tuple[dict, VerificationVerdict, _UnclassifiableVerifier]:
    """A gate run whose search returns three candidates, as `class _RecordSource`
    describes: one adjudicated, one the model cannot classify, one already cited."""
    audit = AuditLog(tmp_path / "audit.jsonl")
    registry = CheckRegistry()
    registry.register(AdverseAuthorityOmissionCheck())
    verifier = _UnclassifiableVerifier("789 F.3d 9")

    async def go():
        gate = SubmissionGate(
            registry=registry,
            ground_truth=_RecordSource(),
            verifier=verifier,
            audit=audit,
        )
        return await gate.verify(VerificationRequest(
            output_text=BRIEF,
            context=MatterContext(jurisdiction="ca4"),
            checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
        ))

    verdict = asyncio.run(go())
    old_gate, old_audit = m._gate, m._audit
    try:
        m._gate, m._audit = None, audit
        record = asyncio.run(m._record_impl(verdict.audit_event_id))
    finally:
        m._gate, m._audit = old_gate, old_audit
    return record, verdict, verifier


def test_the_record_holds_a_row_for_the_adjudicated_candidate_only(tmp_path):
    record, verdict, verifier = _adverse_record(tmp_path)
    assert record["found"] is True
    payloads = _payloads(record)

    # the search ran once and found the three candidates
    searches = [p for p in payloads if str(p.get("citation", "")).startswith("[search] ")]
    assert len(searches) == 1 and searches[0]["found"] is True

    # and the candidate rows name the adjudicated one ONLY: the unclassified
    # and the already-cited candidates leave no row
    rows = {p["candidate"] for p in payloads if p.get("candidate")}
    assert rows == {"500 F.3d 1"}


def test_the_unclassifiable_candidate_reaches_the_model_and_leaves_no_row(tmp_path):
    """The second candidate has text, is sent, and its verdict does parse as
    no token — the model-mediated classification failure, from the same run."""
    record, verdict, verifier = _adverse_record(tmp_path)

    # the model WAS asked about the second candidate, twice — its judgment calls
    second = [q for q, src in verifier.asked if "789 F.3d 9" in src]
    assert len(second) == 2, verifier.asked

    # it is reported as unclassified, fail-closed ...
    unclassified = [
        f for f in verdict.findings
        if "could not be classified" in f.summary and "789 F.3d 9" in f.summary
    ]
    assert len(unclassified) == 1

    # ... and it still holds no row: only the parsed verdict is recorded
    payloads = _payloads(record)
    assert not any(
        p.get("candidate") == "789 F.3d 9" for p in payloads
    )


def test_a_candidate_without_usable_text_is_never_sent_to_the_model(tmp_path):
    """The separate case: no text at all. `_classify` returns before any model
    call, so the candidate is set aside unadjudicated and the model is asked
    about the texted candidate only."""
    audit = AuditLog(tmp_path / "audit.jsonl")
    registry = CheckRegistry()
    registry.register(AdverseAuthorityOmissionCheck())

    class _NoTextSecondSource(_RecordSource):
        """The second candidate resolves to nothing readable, so there is no
        opinion text to send: the pre-model classification failure."""

        async def resolve(self, citation, *, need_text=False, asserted_name=None):
            if citation == "789 F.3d 9":
                return Resolution(
                    found=True,
                    authority=Authority(
                        citation="789 F.3d 9", case_name="Unreadable v. Textless",
                        court="ca4", year=2011, retrieved_from=self.name,
                    ),
                    name_confirmed=True,
                )
            return await super().resolve(
                citation, need_text=need_text, asserted_name=asserted_name
            )

    verifier = _UnclassifiableVerifier("999 F.3d 99")   # never fires: both parse

    async def go():
        gate = SubmissionGate(
            registry=registry,
            ground_truth=_NoTextSecondSource(),
            verifier=verifier,
            audit=audit,
        )
        return await gate.verify(VerificationRequest(
            output_text=BRIEF,
            context=MatterContext(jurisdiction="ca4"),
            checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
        ))

    verdict = asyncio.run(go())
    # one texted candidate, judged twice; the textless one never got there
    binding = [
        src for question, src in verifier.asked
        if "BIND the stated forum" in question
    ]
    assert len(binding) == 1 and "500 F.3d 1" in binding[0]
    assert not any("789 F.3d 9" in src for _, src in verifier.asked)
    # and the textless candidate is disclosed, not silently dropped
    assert any(
        "No opinion text is available" in f.basis and "789 F.3d 9" in f.basis
        for f in verdict.findings
    ), [f.basis for f in verdict.findings]


@pytest.mark.parametrize("tool", ["get_verification_audit", "get_record"])
def test_the_record_descriptions_claim_the_adjudicated_rows_not_the_searches(tool):
    desc = _tool_descriptions()[tool].lower()
    # the corrected wording: rows follow adjudication, and the old
    # "each search returned" claim is gone
    assert "each search returned" not in desc
    assert "a row for each" in desc
    assert "not stored" in desc


# --------------------------------------------------------------------------
# 8. The model-call limits, from the code (fix 2 item 2)
# --------------------------------------------------------------------------

@pytest.mark.parametrize("tool", ["verify_filing", "verify_adverse_authority", "verify"])
def test_the_whole_document_tools_state_the_model_call_limits(tool):
    desc = _tool_descriptions()[tool].lower()
    # the position is the draft's own sentence, verbatim, and capped
    assert "verbatim" in desc and "not a summary" in desc
    assert "at most 12 positions" in desc
    # the judgment calls, their per-position candidate cap, and the text bound
    assert "two further calls per candidate" in desc
    assert "at most 5 candidate authorities per position" in desc
    assert "200,000 characters" in desc
    # what each judgment call carries, and where the forum court does not go
    assert "the position again" in desc
    assert "the forum court" in desc
    assert "not kept in the audit record" in desc


# --------------------------------------------------------------------------
# 9. The fix 2 item 5 wording, held (guards added before the landing review)
# --------------------------------------------------------------------------

def test_verify_filing_says_the_holding_is_not_checked_at_all():
    desc = _tool_descriptions()["verify_filing"]
    # "how" would imply some holding check runs; none does
    assert "does NOT check whether the draft states a cited case's holding" in desc
    assert "check how the draft states" not in desc


def test_lookup_says_every_caller_shares_one_identity():
    desc = _tool_descriptions()["lookup_citations"]
    assert m._UNAUTHENTICATED_KEY_ID == "loopback-unauthenticated"
    assert f"identity {m._UNAUTHENTICATED_KEY_ID!r}" in desc
    assert "one shared count, not one count per caller" in desc


# --------------------------------------------------------------------------
# 10. The kept-query exception, on the record and in every description (fix 3)
# --------------------------------------------------------------------------


class _EverySearchFails(GroundTruthSource):
    """A source whose every per-court search raises: CourtListener down."""

    name = "failing-search-source"

    async def resolve(self, citation: str, *, need_text: bool = False,
                      asserted_name: str | None = None) -> Resolution:
        return Resolution(found=False, unavailable_reason=f"not held: {citation}")

    async def search(self, query: str, *, jurisdiction: str | None = None,
                     limit: int = 10) -> list[Authority]:
        from beacon.groundtruth.courtlistener import GroundTruthUnavailable

        raise GroundTruthUnavailable("the search endpoint did not answer")


def test_a_run_whose_every_search_fails_keeps_no_query_row(tmp_path):
    """Every binding court's search raises: the check records the position as
    unsearched and `continue`s before `record_ground_truth`, so the record
    holds no row for that position's query — though the searches reached
    toward CourtListener."""
    audit = AuditLog(Path(tmp_path) / "audit.jsonl")
    registry = CheckRegistry()
    registry.register(AdverseAuthorityOmissionCheck())

    async def go():
        gate = SubmissionGate(
            registry=registry,
            ground_truth=_EverySearchFails(),
            verifier=_verifier(),
            audit=audit,
        )
        return await gate.verify(VerificationRequest(
            output_text=BRIEF,
            context=MatterContext(jurisdiction="ca4"),
            checks=[CheckClass.ADVERSE_AUTHORITY_OMISSION],
        ))

    verdict = asyncio.run(go())
    old_gate, old_audit = m._gate, m._audit
    try:
        m._gate, m._audit = None, audit
        record = asyncio.run(m._record_impl(verdict.audit_event_id))
    finally:
        m._gate, m._audit = old_gate, old_audit

    # the position was not silently dropped: it is reported as unsearched ...
    assert any(
        "ground truth unavailable" in f.summary for f in verdict.findings
    ), [f.summary for f in verdict.findings]
    assert CheckClass.ADVERSE_AUTHORITY_OMISSION in verdict.checks_not_run

    # ... and the record holds no query row for it
    payloads = _payloads(record)
    assert payloads, "the run itself is recorded"
    assert not any(
        str(p.get("citation", "")).startswith("[search] ") for p in payloads
    ), [p for p in payloads if "citation" in p]


@pytest.mark.parametrize("tool", [
    "verify_filing", "verify_adverse_authority", "verify",
    "get_verification_audit", "get_record",
])
def test_every_tool_saying_the_queries_are_kept_states_the_exception(tool):
    desc = _tool_descriptions()[tool].lower()
    assert "kept" in desc, tool
    # the three no-row paths (fix 3b widened fix 3's two), stated wherever
    # the kept-claim is made, with the count a reader can check
    assert "three cases" in desc, tool
    assert "a query whose every binding court's search failed" in desc, tool
    assert "a search that failed another way" in desc, tool
    assert "position whose query the model never composed" in desc, tool
    assert "check rejected" in desc, tool


def test_the_exception_sits_in_the_constants_the_tools_are_built_from():
    for constant in (m._EGRESS_NOTE, m._RECORD_CONTENTS):
        # both constants state both no-row causes, in their own phrasing
        assert "every binding court's search failed" in constant
        assert "never composed" in constant


# --------------------------------------------------------------------------
# 11. The forum court: sent to the model, absent from the record (fix 3)
# --------------------------------------------------------------------------

def test_the_forum_court_reaches_the_model_and_not_the_record(tmp_path):
    record, verifier = _record(Path(tmp_path), court="E.D. Va.")
    # the court reached the model: the judgment calls carry it as the forum
    claims = [c["claim"] for c in verifier.calls if c["claim"].startswith("FORUM: ")]
    assert claims and all(c.startswith("FORUM: E.D. Va.") for c in claims)
    # and the jurisdiction did not travel in the claim block in its place
    assert all("ca4" not in c for c in claims)
    # while the record's every event carries the jurisdiction and no
    # trace of the court string
    blob = json.dumps(record)
    assert "E.D. Va." not in blob
    assert "ca4" in blob


# --------------------------------------------------------------------------
# 12. The egress note's limits are the check's own, not retyped literals
# --------------------------------------------------------------------------

def test_the_egress_note_speaks_the_adverse_check_s_limits():
    check = AdverseAuthorityOmissionCheck()
    note = m._EGRESS_NOTE
    assert f"at most {check.max_positions} positions per draft" in note
    assert (
        f"at most {check.max_candidates_per_position} "
        "candidate authorities per position"
    ) in note
    assert f"up to its first {check.max_source_chars:,} characters" in note


# --------------------------------------------------------------------------
# 13. Sentence tests (fix 3b): each clause this job requires, in the
#     sentence that must carry it
#
# A substring test passes when the clause is moved to a neighbouring
# sentence or stated of the wrong subject; these checks anchor every clause
# to the sentence that names its subject, and the test after them shows the
# anchor refusing the misplaced and negated shapes.
# --------------------------------------------------------------------------

_RECORD_TOOLS = ["get_verification_audit", "get_record"]
_EGRESS_TOOLS = ["verify_filing", "verify_adverse_authority", "verify"]

#: The three no-row markers, as the constants state them.
_NO_ROW_MARKERS = (
    "every binding court's search failed",
    "did not parse",
    "never composed",
    "check rejected",
)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=\.)\s+", text) if s.strip()]


def _sentence_containing(text: str, anchor: str) -> str:
    for sentence in _sentences(text):
        if anchor in sentence:
            return sentence
    raise AssertionError(f"no sentence contains {anchor!r}")


def _record_sentence_clauses(desc: str) -> None:
    """The record text's clauses, each in the sentence that must carry it."""
    # the independence failure: file-only, no record tool returns it
    failure = _sentence_containing(desc, "independence check")
    assert "audit log file" in failure
    assert "no record tool can return" in failure
    # per-event fields, with nothing once-per-record claimed of them
    per_event = _sentence_containing(desc, "Each event carries")
    assert "event type" in per_event
    assert "recorded" in per_event
    assert "payload" in per_event
    assert "correlation" not in per_event
    assert "digest" not in per_event and "intact" not in per_event
    # ... and the once-per-record fields, in the sentence that says once
    once = _sentence_containing(desc, "stated once for the whole record")
    for clause in (
        "correlation id", "SHA-256 digest", "chain is intact", "break",
    ):
        assert clause in once, clause
    # the ground-truth rows' fields, their writers, and when none exist
    cited = _sentence_containing(desc, "The authorities the draft cites")
    for clause in (
        "whether it was found", "ground-truth source's name", "a reason",
        "citation-existence", "quotation", "holding", "statute citations",
    ):
        assert clause in cited, clause
    # what a search row's found means, and that partial is unmarked
    found = _sentence_containing(desc, "found means")
    assert "reporter citation" in found
    assert "not marked" in found and "partial" in found
    # a not-found row's second meaning, and where those opinions are reported
    not_found = _sentence_containing(desc, "can also mean")
    assert "search returned no opinions" in not_found
    assert "reporter citation" in not_found
    assert "findings, not in the row" in not_found
    # the request row's registry state, declared-not-registered named
    requested = _sentence_containing(desc, "which checks were requested")
    assert "registered" in requested
    assert "declared but not registered" in requested
    # the could-not-classify causes, from _classify's return-None sites
    unclassified = _sentence_containing(desc, "could not be classified")
    for cause in (
        "source unreachable", "no opinion text", "too slight",
        "did not parse", "retracted",
    ):
        assert cause in unclassified, cause
    # the three no-row cases, counted, with the CourtListener caveat scoped
    three = _sentence_containing(desc, "Three cases leave a sent query")
    for marker in _NO_ROW_MARKERS:
        assert marker in three, marker
    assert "reached CourtListener" in _sentence_containing(
        desc, "the request may already have reached"
    )
    # and every sentence that says the queries are kept either carries the
    # three cases or points at the list of them in the same text
    for sentence in _sentences(desc):
        if "kept" in sentence and "query" in sentence.lower():
            carries = all(marker in sentence for marker in _NO_ROW_MARKERS)
            points = "no-row cases" in sentence and "named above" in sentence
            assert carries or points, sentence


def _egress_sentence_clauses(desc: str) -> None:
    """The egress text's clauses, each in the sentence that must carry it."""
    # the three-case kept-claim, counted, in the kept sentence itself
    kept = _sentence_containing(desc, "The composed search queries are kept")
    assert "three cases" in kept
    for marker in _NO_ROW_MARKERS:
        assert marker in kept, marker
    # the draft's own case names, and which checks send them
    names = _sentence_containing(desc, "draft's own name")
    assert "CourtListener" in names
    assert "citation" in names
    assert "quotation check" in names
    assert "citation-date" in names
    # the year and the provenance line, each only when the source gives one
    judged = _sentence_containing(desc, "ground truth's own line")
    assert "year" in judged
    assert judged.count("when the source gives one") == 2, judged


@pytest.mark.parametrize("tool", _RECORD_TOOLS)
def test_the_record_sentences_carry_the_required_clauses(tool):
    _record_sentence_clauses(_tool_descriptions()[tool])


@pytest.mark.parametrize("tool", _EGRESS_TOOLS)
def test_the_egress_sentences_carry_the_required_clauses(tool):
    _egress_sentence_clauses(_tool_descriptions()[tool])


def test_the_sentence_test_refuses_misplaced_and_negated_shapes():
    """The anchors above are load-bearing: moved or negated clauses fail."""
    desc = _tool_descriptions()["get_record"]
    _record_sentence_clauses(desc)   # the real thing passes

    # the failure row's file-only half, moved into the next sentence
    moved = desc.replace(
        "the caller is given no audit_event_id and no record tool can "
        "return the row — it is in the audit log file only.",
        "the caller is given no audit_event_id. The row is in the audit "
        "log file only, and no record tool can return it.",
    )
    assert moved != desc
    with pytest.raises(AssertionError):
        _record_sentence_clauses(moved)

    # the once-per-record fields claimed of every event, the old shape
    negated = desc.replace(
        "The correlation id that ties the run's events together, the "
        "SHA-256 digest of the draft the text was verified from, and "
        "whether the audit log file's hash chain is intact — the whole "
        "file, every run's events, not only this record's — with the "
        "place and reason of any break, are stated once for the whole "
        "record, not on each event.",
        "The correlation id, the SHA-256 digest of the draft and the "
        "hash-chain place travel on every event.",
    )
    assert negated != desc
    with pytest.raises(AssertionError):
        _record_sentence_clauses(negated)

    # the year and the provenance line, stated unconditionally, as before
    egress = _tool_descriptions()["verify_filing"]
    _egress_sentence_clauses(egress)
    unconditional = egress.replace(
        "the year when the source gives one, and the ground truth's own "
        "line saying what the retrieved text is, when the source gives one",
        "the year, and the ground truth's own line saying what the "
        "retrieved text is",
    )
    assert unconditional != egress
    with pytest.raises(AssertionError):
        _egress_sentence_clauses(unconditional)


# --------------------------------------------------------------------------
# 14. The full record list, and the record text against a real reply
# --------------------------------------------------------------------------

@pytest.mark.parametrize("tool", _RECORD_TOOLS)
def test_the_record_description_lists_every_category(tool):
    desc = _tool_descriptions()[tool].lower()
    for anchor in (
        "the request",
        "one status row for each check the run attempted",
        "the authorities the draft cites",
        "the search queries",
        "a row for each of the candidate",
        "the run's outcome",
        "a failure row",
        "each event carries",
    ):
        assert anchor in desc, (tool, anchor)


def test_the_record_text_names_every_top_level_field_and_event_key(tmp_path):
    """The reply's own fields, held against the text the server serves."""
    record, _ = _record(tmp_path)
    assert record["found"] is True
    for tool in _RECORD_TOOLS:
        desc = _tool_descriptions()[tool]
        for field, phrase in {
            "found": "found",
            "correlation_id": "correlation id",
            "content_digest": "SHA-256 digest",
            "chain_intact": "chain is intact",
            "chain_breaks": "break",
            "events": "event",
        }.items():
            assert field in record, field
            assert phrase in desc, (tool, field)
    assert record["events"], "the run recorded events"
    for event in record["events"]:
        assert set(event) == {"event_type", "recorded_at", "payload"}
    for tool in _RECORD_TOOLS:
        desc = _tool_descriptions()[tool]
        for field, phrase in {
            "event_type": "event type",
            "recorded_at": "time it was recorded",
            "payload": "payload",
        }.items():
            assert phrase in desc, (tool, field)


class _HalfFoundSource(GroundTruthSource):
    """Resolves the first cited authority, holds nothing under the second."""

    name = "half-found-source"

    async def resolve(self, citation: str, *, need_text: bool = False,
                      asserted_name: str | None = None) -> Resolution:
        if citation == "471 U.S. 1":
            return Resolution(
                found=True,
                authority=Authority(
                    citation="471 U.S. 1",
                    case_name="Richmond Newspapers, Inc. v. Virginia",
                    court="U.S.", year=1980, retrieved_from=self.name,
                ),
                name_confirmed=True,
            )
        return Resolution(found=False, unavailable_reason=f"not held: {citation}")


def test_the_record_text_names_every_key_of_a_ground_truth_row(tmp_path):
    """Every key a real ground-truth row carries, the text names — including
    the reason, whose text quotes the source's failure."""
    audit = AuditLog(tmp_path / "audit.jsonl")
    registry = CheckRegistry()
    registry.register(CitationExistenceCheck())
    draft = Claim(
        claim_id="c1",
        text="Richmond Newspapers, 471 U.S. 1; and also 999 F.3d 9.",
        cited_authorities=[
            Authority(citation="471 U.S. 1",
                      case_name="Richmond Newspapers, Inc. v. Virginia",
                      court="U.S.", year=1980, retrieved_from="half-found-source"),
            Authority(citation="999 F.3d 9", case_name="A Later Circle",
                      court="9th Cir.", year=2020,
                      retrieved_from="half-found-source"),
        ],
    )

    async def go():
        gate = SubmissionGate(
            registry=registry,
            ground_truth=_HalfFoundSource(),
            verifier=StubVerifier(),
            audit=audit,
        )
        return await gate.verify(VerificationRequest(
            output_text=draft.text,
            claims=[draft],
            context=MatterContext(),
            checks=[CheckClass.CITATION_EXISTENCE],
        ))

    verdict = asyncio.run(go())
    old_gate, old_audit = m._gate, m._audit
    try:
        m._gate, m._audit = None, audit
        record = asyncio.run(m._record_impl(verdict.audit_event_id))
    finally:
        m._gate, m._audit = old_gate, old_audit

    rows = [
        event["payload"] for event in record["events"]
        if event["event_type"].startswith("ground_truth")
    ]
    assert len(rows) == 2
    # one found row without a reason, one not-found row with the reason
    # quoting the source's own words — both shapes from the real run
    found_rows = [p for p in rows if p["found"] is True]
    not_found_rows = [p for p in rows if p["found"] is False]
    assert found_rows and not_found_rows
    assert all("reason" not in p for p in found_rows)
    assert all("999 F.3d 9" in p["reason"] for p in not_found_rows)
    # every key the rows carry, the text names
    keys: set[str] = set().union(*(set(p) for p in rows))
    for tool in _RECORD_TOOLS:
        desc = _tool_descriptions()[tool]
        for key, phrase in {
            "citation": "citation",
            "source": "ground-truth source's name",
            "found": "whether it was found",
            "reason": "a reason",
        }.items():
            if key in keys:
                assert phrase in desc, (tool, key)
    # and the rows carry what the text promises: the source's name
    assert all(p["source"] == "half-found-source" for p in rows)


# --------------------------------------------------------------------------
# 15. Who can read a record (MCP tip fix round, item 5)
# --------------------------------------------------------------------------

_RECORD_ACCESS = (
    "Anyone who can call this tool and holds a record's audit_event_id can "
    "read that record: records have no per-caller owner."
)


@pytest.mark.parametrize("tool", _RECORD_TOOLS)
def test_both_record_descriptions_say_who_can_read_a_record(tool):
    desc = " ".join(_tool_descriptions()[tool].split())
    assert _RECORD_ACCESS in desc


def test_the_alias_docstring_says_what_it_is():
    assert m.get_verification_audit.__doc__ == (
        "ALIAS of `get_record`, kept for this release."
    )


# --------------------------------------------------------------------------
# 16. The record text against a real run's record (MCP tip fix round, item 6)
# --------------------------------------------------------------------------


def _run_and_read(tmp_path, *, registry, checks, audit=None, text=BRIEF):
    audit = audit or AuditLog(tmp_path / "audit.jsonl")

    async def go():
        gate = SubmissionGate(
            registry=registry,
            ground_truth=_Source(),
            verifier=_verifier(),
            audit=audit,
        )
        return await gate.verify(VerificationRequest(
            output_text=text,
            context=MatterContext(jurisdiction="ca4"),
            checks=checks,
        ))

    verdict = asyncio.run(go())
    old_gate, old_audit = m._gate, m._audit
    try:
        m._gate, m._audit = None, audit
        record = asyncio.run(m._record_impl(verdict.audit_event_id))
    finally:
        m._gate, m._audit = old_gate, old_audit
    return verdict, record, audit


def test_a_requested_check_with_no_status_row_is_named_in_checks_not_run(tmp_path):
    """The record text promises the absence is not silent: the check has no
    status row, and the answer's checks_not_run lists it."""
    registry = CheckRegistry()
    registry.register(CitationExistenceCheck())
    verdict, record, _ = _run_and_read(
        tmp_path,
        registry=registry,
        checks=[CheckClass.CITATION_EXISTENCE, CheckClass.HOLDING_MISREPRESENTATION],
    )
    status_rows = [
        e["payload"] for e in record["events"]
        if e["event_type"] == "check.executed"
    ]
    assert all(p["check"] != str(CheckClass.HOLDING_MISREPRESENTATION)
               for p in status_rows)
    assert CheckClass.HOLDING_MISREPRESENTATION in verdict.checks_not_run
    desc = " ".join(_tool_descriptions()["get_record"].split())
    assert (
        "A requested check that is not registered, and a check the run did not "
        "attempt but expected to hear from, has no status row; the answer's "
        "checks_not_run lists each."
    ) in desc


def test_the_completion_row_holds_conflicts_as_a_number(tmp_path):
    registry = CheckRegistry()
    registry.register(CitationExistenceCheck())
    _, record, _ = _run_and_read(
        tmp_path, registry=registry, checks=[CheckClass.CITATION_EXISTENCE],
    )
    completions = [
        e["payload"] for e in record["events"]
        if e["event_type"] == "verification.completed"
    ]
    assert completions and isinstance(completions[0]["conflicts"], int)
    desc = " ".join(_tool_descriptions()["get_record"].split())
    assert "and the number of conflicts" in desc


def test_a_break_outside_this_records_events_is_reported_in_its_chain_verdict(
    tmp_path,
):
    """The chain verdict is the whole file's: a tampered first event, written
    by an earlier run, is reported on a later record's reply."""
    audit = AuditLog(tmp_path / "audit.jsonl")
    registry = CheckRegistry()
    registry.register(CitationExistenceCheck())
    _, first, _ = _run_and_read(
        tmp_path, registry=registry, checks=[CheckClass.CITATION_EXISTENCE],
        audit=audit,
    )
    second_verdict, second, _ = _run_and_read(
        tmp_path, registry=registry, checks=[CheckClass.CITATION_EXISTENCE],
        audit=audit,
    )
    assert first["chain_intact"] is True and second["chain_intact"] is True

    lines = audit.path.read_text().splitlines()
    tampered = json.loads(lines[0])
    tampered["payload"]["status"] = "tampered"
    lines[0] = json.dumps(tampered)
    audit.path.write_text("\n".join(lines) + "\n")

    old_gate, old_audit = m._gate, m._audit
    try:
        m._gate, m._audit = None, audit
        second_after = asyncio.run(m._record_impl(second_verdict.audit_event_id))
    finally:
        m._gate, m._audit = old_gate, old_audit
    assert second_after["found"] is True
    assert second_after["chain_intact"] is False
    assert [b["index"] for b in second_after["chain_breaks"]] == [0]
    assert "tampered" in second_after["chain_breaks"][0]["reason"]

    desc = " ".join(_tool_descriptions()["get_record"].split())
    assert (
        "whether the audit log file's hash chain is intact — the whole file, "
        "every run's events, not only this record's — with the place and "
        "reason of any break"
    ) in desc


def test_the_chain_block_docstring_says_whole_file():
    assert " ".join(m._chain_block.__doc__.split()).startswith(
        "The record's provenance constituents, inline. `chain_intact` and "
        "`chain_breaks` are for the whole audit log file, not only this "
        "verdict's events."
    )


# --------------------------------------------------------------------------
# 17. lookup_citations against a real answer (MCP tip fix round, item 7)
# --------------------------------------------------------------------------


def test_the_lookup_description_names_every_field_a_real_answer_holds(tmp_path):
    from test_lookup_endpoint import build_store

    from beacon.lookup_service import (
        CAPTION_SIDE_CHARS,
        DEFAULT_DAILY_KEY_CAP,
        MAX_CLAIMANTS,
        MAX_CLAIMANTS_FOR_DISAMBIGUATION,
        MAX_KEYS,
        LookupLog,
        LookupService,
        answer_key,
    )

    store = build_store(tmp_path / "s.sqlite")
    try:
        resolved = answer_key(store, "347 us 483")
        miss = answer_key(store, "172 f3d 999")
        service = LookupService(store, log=LookupLog(tmp_path / "log"))
        whole = service.handle(["347 us 483"], key_id="t")
    finally:
        store.close()

    assert set(resolved) == {"status", "hit", "claimants", "clusters"}
    assert resolved["status"] == "resolved"
    assert set(miss) == {"status", "neighbourhood_count"}
    assert isinstance(miss["neighbourhood_count"], int)
    [facts] = resolved["clusters"].values()
    # decided_line joins the facts in MCP tidy 4b (R6, W5).
    assert set(facts) == {
        "caption_sides", "year_evidence", "decided_year", "decided_line",
        "sibling_clusters", "opinion_type", "has_text",
    }
    assert "snapshot_id" in whole and "snapshot_stale" in whole

    desc = " ".join(_tool_descriptions()["lookup_citations"].split())
    for phrase in (
        "its status",
        "names the corpus snapshot once for the whole answer",
        "the decision it resolves to and every decision that claims it",
        "the two sides of each printed caption",
        "the year evidence and the decided year",
        "the names of its sibling clusters",
        "its opinion type",
        "whether the corpus holds its text",
        "answered too_many_claimants, with no decisions listed",
        "answered not_found, with the number of citations the corpus holds "
        "in that reporter and volume",
        "never returns an opinion's body and never takes a case name",
    ):
        assert phrase in desc, phrase
    # each printed figure is the constant the code enforces
    assert MAX_KEYS == 500 and f"at most {MAX_KEYS}" in desc
    assert CAPTION_SIDE_CHARS == 199 and f"cut to {CAPTION_SIDE_CHARS} characters" in desc
    assert MAX_CLAIMANTS_FOR_DISAMBIGUATION == 9
    assert f"2 to {MAX_CLAIMANTS_FOR_DISAMBIGUATION} decisions claim the key" in desc
    assert MAX_CLAIMANTS == 500
    assert f"more than {MAX_CLAIMANTS} decisions claim" in desc
    assert DEFAULT_DAILY_KEY_CAP == 20_000
    assert f"at most {DEFAULT_DAILY_KEY_CAP:,} keys a day" in desc


def test_a_key_more_than_500_decisions_claim_is_too_many_claimants():
    from beacon.lookup_service import MAX_CLAIMANTS, answer_key

    class _Crowded:
        def resolve(self, key):
            return object()

        def claimants(self, key):
            return [object()] * (MAX_CLAIMANTS + 1)

    assert answer_key(_Crowded(), "1 us 1") == {"status": "too_many_claimants"}


def test_the_lookup_description_keeps_the_identity_and_the_call_record_text():
    desc = " ".join(_tool_descriptions()["lookup_citations"].split())
    assert (
        "the identity is the token's issuer joined to its sub, or to its "
        "client_id when the token has no sub"
    ) in desc
    # the call-record paragraph, word for word where it now sits
    assert (
        "Every tool call that reaches a tool body, this one included, also "
        "writes one call record: the tool's name, the caller's identity (null "
        "when authentication is configured and the call has no verified token), "
        "the verified token's scopes, the outcome (ok, refused or error), the "
        "duration in milliseconds, and counts (here, how many keys were "
        "requested and how many were not found)."
    ) in desc
    import beacon.lookup_service as ls

    assert " ".join(ls.answer_key.__doc__.split()) == (
        "One key's answer. Never carries an opinion's body; the printed "
        "caption travels as its two sides, each cut to 199 characters."
    )
    assert (
        "They never carry an opinion's body or internal rule traces; "
        "lookup_citations returns the printed caption's two sides, each cut "
        "to 199 characters."
    ) in " ".join(m.__doc__.split())


# --------------------------------------------------------------------------
# 18. The small description changes (MCP tip fix round, item 10a and 10g)
# --------------------------------------------------------------------------

_VERIFY_CITATIONS_EGRESS = (
    "What leaves the machine: each case citation is sent alone to the "
    "CourtListener API unless a local CourtListener store is installed. "
    "Statutory citations are not sent; they are checked against a statute "
    "index on this machine when one is installed. No model is asked and no "
    "search query is composed. Two scans also run on the passage on this "
    "machine and can return a blocking finding: the embedded-instruction scan "
    "and the reporter-series check."
)


def test_verify_citations_says_what_leaves_the_machine_and_what_does_not():
    desc = " ".join(_tool_descriptions()["verify_citations"].split())
    assert _VERIFY_CITATIONS_EGRESS in desc
    assert "anthropic api" not in desc.lower()


def test_the_verify_description_says_whose_judgment_a_flag_is():
    desc = " ".join(_tool_descriptions()["verify"].split())
    assert (
        "flag (this check's verdicts are a model's judgment; never a "
        "confirmation)"
    ) in desc
    assert "flag (a model judged; never a confirmation)" not in desc
