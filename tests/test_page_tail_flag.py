"""A page number that lost its tail is reported, never confirmed and never accused.

🔴 THE DEFECT (both key-level wrong-case resolutions): a brief prints
`716 F.3d 1079` but the text layer splits the page number,
`716 F.3d 1 079, 1087`, so the matcher stops at `1`. `716 F.3d 1` resolves to a
REAL opinion — *United States v. Gomez* — while the brief cites *Ridout v. JBS
USA*, and the citation class confirmed it: a misread key read as correct because
it resolves to anything. Twice.

Rule S1 was pre-registered before it was written and measured before it was
wired: 14 fires in 46,319 reporter citations, 0.030%, ceiling 0.5%. Every
fixture here is from the same source as that rule, and the identity controls run in BOTH
directions — a rule that fires on the named row and on nothing else is the rule
that was written, and a negative that the matcher cannot even see is an empty
query (one was caught).

The consequence is a FLAG, never a decision: the printed page is the arbiter
and this check runs without one. So the finding is UNVERIFIED whether the key
as read resolves (it must not be CONFIRMED) or fails to (it must not be ACCUSED).
"""

from __future__ import annotations

import asyncio
import re

import pytest
from test_gate import REAL_CITE, StubGroundTruth, _gate

import beacon.extract as extract_module
from beacon.checks.base import CheckContext
from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.cli import EXIT_CODES
from beacon.coverage import render_statement
from beacon.extract import CITATION_RE, extract_citations, extract_claims, page_continuation_after
from beacon.groundtruth.courtlistener import CourtListenerSource
from beacon.groundtruth.local_store import LocalOpinionStore, canonical_key
from beacon.schema import (
    SCHEMA_VERSION,
    Authority,
    CheckClass,
    Claim,
    Determination,
    GateStatus,
    MatterContext,
    VerificationRequest,
    VerificationVerdict,
)
from beacon.verifier.base import Adjudication, StubVerifier

#: The named row, verbatim from the text the labeler read (offset 59901).
P1 = "Ridout v. JBS USA, LLC,\n716 F.3d 1 079, 1087 (8th Cir. 2013)."

#: Negatives that the matcher SEES and that must not fire.
MATCHED_NEGATIVES = {
    "N1 no split":        "Ridout v. JBS USA, LLC,\n716 F.3d 1079, 1087 (8th Cir. 2013).",
    "N2 pin cite comma":  "Ridout v. JBS USA, LLC,\n716 F.3d 1, 079, 1087 (8th Cir. 2013).",
    "N3 form feed":       "Ridout v. JBS USA, LLC,\n716 F.3d 1\f079, 1087 (8th Cir. 2013).",
    "N4b period-joined":  "Tower Condo., 458 F. Supp. 2d 20.160 (S.D.N.Y. 2006) cma",
    "N5 six digits":      "Smith v. Jones, 716 F.3d 12 3456 (8th Cir. 2013).",
}

#: Row 0 as extracted: an OCR collapse of the series. The regex
#: does not match it at all; eyecite does.
ROW0 = "Tower Condo.,\n\n458 F.Supp. 20.160 GUDIN.Y. 2006) cma"

WRONG_CASE = "United States v. Gomez"
CITED_NAME = "Ridout v. JBS USA, LLC"
CLUSTER = 866609
GOMEZ_TEXT = "The judgment of the district court is affirmed in all respects. " * 20


# --- the extractor ------------------------------------------------------------


def test_the_named_row_fires() -> None:
    (authority,) = extract_citations(P1)
    assert authority.citation == "716 F.3d 1"
    assert authority.page_continuation == "079"
    assert authority.page_candidate == "716 F.3d 1079"


def test_both_sources_carry_the_flag(monkeypatch) -> None:
    """eyecite wins the overlap in production, so the regex path is proven by
    silencing eyecite, and the eyecite path by silencing the regex."""
    monkeypatch.setattr(extract_module, "_eyecite_matches", lambda text: [])
    (regex_only,) = extract_citations(P1)
    assert regex_only.page_continuation == "079", "regex path"

    monkeypatch.undo()
    monkeypatch.setattr(extract_module, "CITATION_RE", re.compile(r"(?!x)x"))
    (eyecite_only,) = extract_citations(P1)
    assert eyecite_only.page_continuation == "079", "eyecite path"


@pytest.mark.parametrize("label", sorted(MATCHED_NEGATIVES))
def test_a_matched_negative_does_not_fire(label: str) -> None:
    authorities = extract_citations(MATCHED_NEGATIVES[label])
    assert authorities, f"{label}: the matcher saw no citation — an empty query, not a pass"
    assert [a.page_continuation for a in authorities] == [None] * len(authorities), label


def test_row_zero_is_outside_the_regex_population_and_a_matched_must_not_fire_under_eyecite() -> None:
    assert CITATION_RE.findall(ROW0) == [], "the regex sees no citation in row 0"
    authorities = extract_citations(ROW0)
    assert [a.citation for a in authorities] == ["458 F.Supp. 20"], "eyecite sees it"
    assert authorities[0].page_continuation is None, "period-joined: not this rule's shape"


def test_the_rule_at_its_bounds() -> None:
    text = "716 F.3d 1 0791 x"
    assert page_continuation_after(text, 10, "1") == "0791", "five digits in total is allowed"
    assert page_continuation_after("716 F.3d 12 3456", 11, "12") is None, "six is not"
    assert page_continuation_after("716 F.3d 1\n\n079", 10, "1") is None, "two newlines end the position"
    assert page_continuation_after("716 F.3d 1\t\n 079", 10, "1") == "079", "one newline among spaces does not"
    assert page_continuation_after("716 F.3d 1\f079", 10, "1") is None, "a page boundary ends the position"
    assert page_continuation_after("716 F.3d 1079", 10, "1") is None, "no whitespace, nothing to flag"
    assert page_continuation_after(text, None, "1") is None
    assert page_continuation_after(text, 10, None) is None


def test_the_sentence_path_keeps_the_flag() -> None:
    text = 'The court rejected that reading of the statute. ' + P1 + " While the same court later narrowed it."
    flagged = [a for c in extract_claims(text) for a in c.cited_authorities if a.page_continuation]
    assert [(a.citation, a.page_continuation) for a in flagged] == [("716 F.3d 1", "079")]


# --- the existence check, both directions --------------------------------------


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


@pytest.fixture
def gomez_store(tmp_path):
    """`716 F.3d 1` resolves — to the WRONG case, which is the defect's signature."""
    s = LocalOpinionStore(tmp_path / "gomez.sqlite")
    s._db.execute("INSERT INTO citation_map VALUES (?, ?)", (canonical_key("716 F.3d 1"), CLUSTER))
    s._db.execute("INSERT INTO clusters VALUES (?, ?, ?, ?, ?)", (CLUSTER, WRONG_CASE, 2013, "Published", 0))
    s._db.execute("INSERT INTO opinion_text VALUES (?, ?, ?, ?)", (CLUSTER, GOMEZ_TEXT, "020lead", 1))
    s._db.commit()
    yield s
    s.close()


@pytest.fixture
def empty_store(tmp_path):
    s = LocalOpinionStore(tmp_path / "empty.sqlite")
    yield s
    s.close()


def _run_existence(store, authority: Authority):
    ctx = CheckContext(
        ground_truth=CourtListenerSource(api_token="stub-token", local_store=store, local_authoritative=True),
        verifier=_Verifier(),
        audit=_Audit(),
        correlation_id="t",
        context=MatterContext(jurisdiction="ca8"),
        content_digest="t",
    )
    claim = Claim(
        claim_id="c1",
        text=f"The court so held. {CITED_NAME}, {authority.citation}.",
        cited_authorities=[authority],
        locator="p. 1",
    )
    result = asyncio.run(CitationExistenceCheck().run([claim], ctx))
    (finding,) = result.findings
    return finding


FLAGGED_AUTHORITY = Authority(citation="716 F.3d 1", case_name=CITED_NAME, page_continuation="079")
CONTROL_AUTHORITY = Authority(citation="716 F.3d 1", case_name=CITED_NAME)


def test_a_key_that_resolves_is_not_confirmed(gomez_store) -> None:
    finding = _run_existence(gomez_store, FLAGGED_AUTHORITY)
    assert finding.determination is Determination.UNVERIFIED
    assert finding.severity is None
    assert finding.about_citation == "716 F.3d 1"
    assert "716 F.3d 1079" in finding.summary, "the candidate is named where a reader scans"
    assert WRONG_CASE in finding.basis and CITED_NAME in finding.basis, "what the key as read resolves to, and what the brief calls it"
    assert "not looked up" in finding.basis
    assert finding.reached is True and finding.not_in_corpus is False, "compared with an opinion: not a store miss"


def test_positive_control_without_the_flag_the_same_key_is_confirmed(gomez_store) -> None:
    """The flag is the only difference, so the branch is what changed the outcome."""
    finding = _run_existence(gomez_store, CONTROL_AUTHORITY)
    assert finding.determination in (Determination.VERIFIED, Determination.VERIFIED_WITH_MISMATCH)
    assert "truncated" not in finding.summary


def test_a_key_that_does_not_resolve_is_not_accused(empty_store) -> None:
    finding = _run_existence(empty_store, FLAGGED_AUTHORITY)
    assert finding.determination is Determination.UNVERIFIED, "a wrapped page number is an ordinary citation"
    assert finding.determination is not Determination.FLAGGED
    assert "716 F.3d 1079" in finding.summary
    assert finding.not_in_corpus is True and finding.reached is False, "the key is not in the corpus"


def test_positive_control_without_the_flag_the_unresolved_key_is_handled_as_before(empty_store) -> None:
    finding = _run_existence(empty_store, CONTROL_AUTHORITY)
    assert "truncated" not in finding.summary


# --- through the gate, and out the channel a caller sees ------------------------


def _wrapped(cite: str) -> str:
    head, page = cite.rsplit(" ", 1)
    return f"{head} {page[:1]} {page[1:]}"


def _supported() -> StubVerifier:
    return StubVerifier(default=Adjudication(answer="SUPPORTED", reasoning="the opinion says so"))


async def test_through_the_gate_a_wrapped_page_reads_warning_and_exits_nonzero(tmp_path):
    wrapped = _wrapped(REAL_CITE)
    verdict = await _gate(tmp_path, StubGroundTruth(), _supported()).verify(
        VerificationRequest(
            output_text=f"X is always required. Brown v. Board of Education, {wrapped} (1954).",
            checks=[CheckClass.CITATION_EXISTENCE],
        )
    )
    head, page = REAL_CITE.rsplit(" ", 1)
    truncated = f"{head} {page[:1]}"
    hits = [f for f in verdict.findings if f.about_citation == truncated]
    assert hits, [f.summary for f in verdict.findings]
    assert hits[0].determination is Determination.UNVERIFIED
    assert REAL_CITE in hits[0].summary, "the candidate is the real citation"
    assert verdict.status is GateStatus.WARNING
    assert EXIT_CODES[verdict.status] != 0, "the channel a caller sees does not read clean"


async def test_positive_control_the_same_brief_unwrapped_passes(tmp_path):
    verdict = await _gate(tmp_path, StubGroundTruth(), _supported()).verify(
        VerificationRequest(
            output_text=f"X is always required. Brown v. Board of Education, {REAL_CITE} (1954).",
            checks=[CheckClass.CITATION_EXISTENCE],
        )
    )
    assert verdict.status is GateStatus.PASSED
    assert EXIT_CODES[verdict.status] == 0


# --- the record --------------------------------------------------------------


def test_schema_version_bumped_for_the_new_field() -> None:
    # At least the version that introduced the field; 0.3.0 came after.
    assert tuple(map(int, SCHEMA_VERSION.split("."))) >= (0, 2, 1)


def test_the_coverage_statement_declares_the_shape_and_its_limit() -> None:
    statement = render_statement()
    assert "page number may have lost its tail" in statement
    assert "458 F.Supp. 20.160" in statement, "the shape this rule cannot see is declared"
    assert "PARKED 2026-09-07" in statement, "the ruling on the punctuation-joined shape, dated, so it cannot drift"


def test_status_for_reads_an_unverified_page_tail_as_warning() -> None:
    finding = extract_claims  # noqa: F841 — keep the import used if the gate test is skipped
    from beacon.schema import Finding

    f = Finding(
        check=CheckClass.CITATION_EXISTENCE,
        claim_id="c1",
        determination=Determination.UNVERIFIED,
        about_citation="716 F.3d 1",
        summary="716 F.3d 1 NOT confirmed — its page number may be truncated",
        basis="b",
    )
    assert VerificationVerdict.status_for([f]) is GateStatus.WARNING
