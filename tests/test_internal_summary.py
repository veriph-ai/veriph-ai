"""One record, two renderings — and the internal one is held to every rule.

The internal summary (the record's reader is
adversarial, the observed demand is internal) is a READABILITY rendering of
the same verification. These tests hold it to the same discipline as the
record's own export tests, plus the rules specific to a second rendering:

  1. formatter-not-author — the segment-tracing guard, with its negative
     fixture proving the guard fires;
  2. three states stay three — VERIFIED and VERIFIED_WITH_MISMATCH are never
     summed into a "passed" figure (the results table carries them in fixed
     separate columns, which is also the comparison property);
  3. limits never soften — every derived coverage row appears, the run's own
     limitation findings render verbatim, and there is NO coverage override
     parameter on this path;
  4. the two renderings are unconfusable — the summary names the record it
     derives from, carries its own format marker, and embeds no chain.
"""

from __future__ import annotations

import inspect
import re

import pytest

from beacon.verification_record import (
    FOR_REVIEW_COUNT,
    MODE_DECIDE,
    MODE_FLAG,
    MODE_UNREACHED,
    REVIEW_LABEL,
    SKELETON_FOR_REVIEW,
    SKELETON_FOR_REVIEW_EMPTY,
)

from beacon.coverage import COVERAGE as COVERAGE_CLAIMS
from beacon.coverage import render_statement
from beacon.internal_summary import (
    INTERNAL_FORMAT_VERSION,
    REVIEW_DETERMINATIONS,
    SKELETON_INTERNAL_WHAT,
    SKELETON_READING_GUIDE,
    SKELETON_REVIEW_EMPTY,
    SKELETON_WHERE_THE_RECORD_IS,
    TABLE_COLUMNS,
    render_internal_summary,
)
from beacon.provenance import AuditLog, EventType
from beacon.schema import (
    Authority,
    CheckClass,
    Determination,
    Finding,
    GateStatus,
    Severity,
    VerificationVerdict,
)
from beacon.verification_record import (
    CHECK_LABELS,
    REFERENCE_VERIFIER,
    render_verification_record,
)

CORR = "internal-run-0001"
DIGEST = "sha256:" + "cd" * 32


def _chain(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.append(EventType.VERIFICATION_REQUESTED, CORR, {"checks": ["citation_existence"]}, DIGEST)
    log.append(EventType.CHECK_EXECUTED, CORR, {"check": "citation_existence"}, DIGEST)
    log.append(EventType.VERIFICATION_COMPLETED, CORR, {"status": "completed"}, DIGEST)
    return list(log)


def _authority(cite: str, name: str) -> Authority:
    return Authority(citation=cite, case_name=name, retrieved_from="courtlistener-local")


def _findings() -> list[Finding]:
    return [
        Finding(
            check=CheckClass.CITATION_EXISTENCE,
            claim_id="c1",
            determination=Determination.VERIFIED,
            summary="477 U.S. 317 resolves to a real opinion",
            basis="Citation 477 U.S. 317 matched Celotex Corp. v. Catrett in the corpus.",
            checked_against=[_authority("477 U.S. 317", "Celotex Corp. v. Catrett")],
        ),
        Finding(
            check=CheckClass.CITATION_EXISTENCE,
            claim_id="c2",
            determination=Determination.VERIFIED,
            summary="475 U.S. 574 resolves to a real opinion",
            basis="Citation 475 U.S. 574 matched Matsushita Elec. Indus. Co. in the corpus.",
            checked_against=[_authority("475 U.S. 574", "Matsushita Elec. Indus. Co. v. Zenith Radio")],
        ),
        Finding(
            check=CheckClass.CITATION_EXISTENCE,
            claim_id="c3",
            determination=Determination.VERIFIED_WITH_MISMATCH,
            severity=Severity.WARNING,
            summary="559 U.S. 573 resolves, and the cited case name disagrees with the reporter caption",
            basis=(
                "Citation 559 U.S. 573 resolves to a real opinion whose caption "
                "does not carry the cited name. The disagreement is reported "
                "without escalation."
            ),
            checked_against=[_authority("559 U.S. 573", "Milavetz, Gallop & Milavetz v. United States")],
        ),
        Finding(
            check=CheckClass.QUOTE_INTEGRITY,
            claim_id="c4",
            determination=Determination.FLAGGED,
            severity=Severity.WARNING,
            summary="Quotation attributed to 477 U.S. 317 does not appear in the opinion",
            basis=(
                "The quoted passage was not found in the retrieved opinion text, "
                "under normalisation. The attribution does not survive comparison "
                "with the source."
            ),
            checked_against=[_authority("477 U.S. 317", "Celotex Corp. v. Catrett")],
        ),
        Finding(
            check=CheckClass.ADVERSE_AUTHORITY_OMISSION,
            claim_id="c5",
            determination=Determination.UNVERIFIED,
            summary="Candidate 887 F. Supp. 2d 1125 could not be classified — unverified",
            basis=(
                "The verifier did not return a recognised binding verdict. "
                "Candidate 887 F. Supp. 2d 1125 has not been cleared; whether it "
                "is binding and adverse remains undetermined."
            ),
        ),
        Finding(
            check=CheckClass.ADVERSE_AUTHORITY_OMISSION,
            claim_id=None,
            determination=Determination.VERIFIED,
            summary="No binding adverse authority surfaced for the argued position",
            checked_against=[_authority("475 U.S. 574", "Matsushita Elec. Indus. Co. v. Zenith Radio")],
            basis=(
                "The courts binding this forum were searched in the snapshot "
                "corpus on the stated date; eleven candidate authorities were "
                "examined and none was found binding and adverse. This is a "
                "search result over a stated population, not a finding that no "
                "adverse authority exists."
            ),
        ),
        Finding(
            check=CheckClass.SUBSEQUENT_HISTORY,
            claim_id="doc",
            determination=Determination.NOT_APPLICABLE,
            summary="Subsequent history was NOT checked — no citation in this report was examined for whether it is still good law",
            basis=(
                "Beacon does not check currency. It performs no citator "
                "function. This is a statement that the check was not "
                "performed. It is not a finding that the citations are current."
            ),
        ),
    ]


def _render(tmp_path, findings=None):
    verdict = VerificationVerdict(
        status=GateStatus.PASSED,
        findings=_findings() if findings is None else findings,
        audit_event_id="evt-1",
    )
    return render_internal_summary(
        verdict,
        _chain(tmp_path),
        document_digest=DIGEST,
        filing="Motion for Summary Judgment",
        case_caption="Anderson v. Coastal Freight Lines, No. 2:26-cv-01437",
        forum="U.S. District Court, W.D. Washington (wawd)",
        corpus_snapshot="a9e8bb2cfc0be99d",
        coverage_edition="2026-08-31",
    )


# --- limits never soften ------------------------------------------------------


def test_every_coverage_row_appears_verbatim(tmp_path):
    """The derived statement is attached in full. A summary that dropped the
    awkward row would read as an improvement — that is the softening."""
    rendered = _render(tmp_path)
    for claim in COVERAGE_CLAIMS:
        assert claim.statement in rendered
    assert render_statement() in rendered


def test_no_coverage_override_parameter_exists():
    """The record accepts an override (deliberate, diff-visible). The readable
    rendering is where a rewrite would land, so this path has no channel."""
    assert "coverage_statement" not in inspect.signature(render_internal_summary).parameters


def test_run_declared_limits_render_verbatim(tmp_path):
    rendered = _render(tmp_path)
    for f in _findings():
        if f.check is CheckClass.SUBSEQUENT_HISTORY:
            assert f.summary in rendered and f.basis in rendered
        if f.check is CheckClass.ADVERSE_AUTHORITY_OMISSION and f.claim_id is None:
            assert f.basis in rendered


# --- three states stay three --------------------------------------------------


def _table_row(rendered: str, label: str) -> list[str]:
    for line in rendered.splitlines():
        if line.startswith(f"| {label} |"):
            return [c.strip() for c in line.strip("|").split("|")]
    raise AssertionError(f"no results row for {label}")


def test_the_two_passing_states_are_never_summed(tmp_path):
    """2 VERIFIED + 1 VERIFIED_WITH_MISMATCH must render as 2 and 1 in fixed
    separate columns — never as a combined 3 anywhere but the findings count,
    which counts findings, not passes."""
    rendered = _render(tmp_path)
    row = _table_row(rendered, CHECK_LABELS[CheckClass.CITATION_EXISTENCE])
    # row: label, findings, then TABLE_COLUMNS in order
    cols = dict(zip(("label", "findings"), row[:2])) | dict(zip((d.value for d in TABLE_COLUMNS), row[2:]))
    assert cols["findings"] == "3"
    assert cols[Determination.VERIFIED.value] == "2"
    assert cols[Determination.VERIFIED_WITH_MISMATCH.value] == "1"
    assert "passed" not in rendered.split("## 4.")[0].lower()  # no passed figure above the guide


def test_table_columns_are_fixed_regardless_of_data(tmp_path):
    """Comparison property: two summaries of two runs must have identical
    column sets, so their tables diff. Every determination appears as a
    column even when its count is zero everywhere."""
    rendered = _render(tmp_path)
    header = next(l for l in rendered.splitlines() if l.startswith("| check |"))
    for det in Determination:
        assert det.value in header


def test_a_mismatch_renders_under_review_with_its_own_label(tmp_path):
    """The three-state rule, visibly: the mismatch is in the review section
    with the VERIFIED_WITH_MISMATCH label, not folded under a passing one."""
    rendered = _render(tmp_path)
    review = rendered.split("## 2.")[0]
    assert "**DECIDE · VERIFIED WITH MISMATCH** — 559 U.S. 573 resolves" in review
    assert "**DECIDE · FLAGGED** — Quotation attributed to 477 U.S. 317" in review
    assert "**UNREACHED · UNVERIFIED** — Candidate 887 F. Supp. 2d 1125" in review
    # A passing finding's block does NOT render in the review section:
    assert "**DECIDE · VERIFIED** — 477 U.S. 317 resolves" not in review


def test_review_selection_is_mechanical_and_states_itself(tmp_path):
    rendered = _render(tmp_path)
    heading = next(l for l in rendered.splitlines() if l.startswith("## 1."))
    for det in REVIEW_DETERMINATIONS:
        assert det.value.upper() in heading


def test_an_all_clear_run_says_so_in_skeleton_text(tmp_path):
    clean = [f for f in _findings() if f.determination not in REVIEW_DETERMINATIONS]
    rendered = _render(tmp_path, findings=clean)
    assert SKELETON_REVIEW_EMPTY in rendered


# --- the two renderings are unconfusable --------------------------------------


def test_summary_names_the_record_and_embeds_no_chain(tmp_path):
    rendered = _render(tmp_path)
    assert INTERNAL_FORMAT_VERSION in rendered
    assert "INTERNAL RENDERING" in rendered
    assert CORR in rendered  # derives-from identity
    assert "```jsonl" not in rendered
    assert REFERENCE_VERIFIER not in rendered
    assert "record_hash" not in rendered


def test_the_record_does_not_carry_the_internal_banner(tmp_path):
    record = render_verification_record(
        VerificationVerdict(status=GateStatus.PASSED, findings=_findings(), audit_event_id="evt-1"),
        _chain(tmp_path),
        document_digest=DIGEST,
        filing="Motion for Summary Judgment",
        case_caption="Anderson v. Coastal Freight Lines, No. 2:26-cv-01437",
        forum="U.S. District Court, W.D. Washington (wawd)",
        corpus_snapshot="a9e8bb2cfc0a1b2c",
        coverage_edition="2026-08-31",
    )
    assert INTERNAL_FORMAT_VERSION not in record
    assert SKELETON_INTERNAL_WHAT not in record


def test_an_empty_chain_is_refused(tmp_path):
    with pytest.raises(ValueError, match="no chain, no record, no summary"):
        render_internal_summary(
            VerificationVerdict(status=GateStatus.PASSED, findings=[], audit_event_id="evt-1"),
            [],
            document_digest=DIGEST,
            filing="f",
            case_caption="c",
            forum="wawd",
            corpus_snapshot="a9e8bb2cfc0be99d",
            coverage_edition="2026-08-31",
        )


# --- formatter, not author ----------------------------------------------------


def _authored_fragments(rendered: str, findings) -> list[str]:
    """Prose fragments tracing to NO allowed source. Same mechanics as the
    record's guard (tests/test_verification_record_export.py), with this
    renderer's skeleton as the allowed set."""
    allowed = " ".join(
        [
            SKELETON_INTERNAL_WHAT, SKELETON_READING_GUIDE, SKELETON_REVIEW_EMPTY,
            SKELETON_WHERE_THE_RECORD_IS, INTERNAL_FORMAT_VERSION,
            # The statement both raw and with the guard's own markup-stripping
            # applied: fragments are compared after `[*`>#]` removal, so an
            # allowed source containing backticks must be allowed in that form
            # too, or it fails to trace to itself.
            render_statement(),
            re.sub(r"[*`>#]", "", render_statement()),
            "BEACON VERIFICATION SUMMARY — INTERNAL RENDERING",
            "Derived from record", "Produced", "Format",
            "Filing", "Case", "Document digest",
            "Forum stated for binding-authority analysis", "Verified against",
            "corpus snapshot", "Coverage statement",
            "edition (attached below; its scope limits govern every result)",
            "Findings for review — every finding whose determination is",
            "every finding whose determination is "
            + ", ".join(d.value.upper() for d in REVIEW_DETERMINATIONS)
            + ", verbatim",
            "verbatim", "Results by check", "check", "findings",
            # schema 0.3.0: the review section and the for-review count.
            SKELETON_FOR_REVIEW, SKELETON_FOR_REVIEW_EMPTY, FOR_REVIEW_COUNT,
            REVIEW_LABEL, "For your review — not findings", "for review",
            "1a. For your review", "3a. For your review", "not findings",
            "Limits this run declared, verbatim", "Reading the determinations",
            "Where the verifiable record is",
            "ATTACHED — Jurisdictional Coverage Statement",
            "Motion for Summary Judgment",
            "Anderson v. Coastal Freight Lines, No. 2:26-cv-01437",
            "U.S. District Court, W.D. Washington (wawd)",
            "a9e8bb2cfc0be99d", DIGEST, "2026-08-31", CORR,
        ]
        + list(CHECK_LABELS.values())
        + [d.value for d in Determination]
        + [d.value.upper() for d in REVIEW_DETERMINATIONS]
        # The record's mode labels, spelled from their fixed parts.
        + [f"{m} · {d.value.upper().replace('_', ' ')}"
           for m in (MODE_DECIDE, MODE_UNREACHED) for d in Determination]
        + [f"{MODE_FLAG} · {d.value.upper().replace('_', ' ')} (model-judged)" for d in Determination]
        + [f"{MODE_FLAG} · NOT FLAGGED (model-judged)", f"{MODE_FLAG} · {REVIEW_LABEL}"]
        + [f.summary for f in findings]
        + [f.basis or "" for f in findings]
    )
    allowed_ci = allowed.lower()

    def _ok(frag: str) -> bool:
        if frag.lower() in allowed_ci:
            return True
        tokens = [
            t for t in frag.split()
            if not re.fullmatch(
                r"\d{4}-\d{2}-\d{2}|\d{2}:\d{2}:\d{2}|UTC|[0-9a-f]{8,}|\d+[.)]?|[().;:]+",
                t.strip("().;:,"),
            ) and t.strip("().;:,")
        ]
        stripped = " ".join(tokens).strip(" .;()")
        if stripped and stripped.lower() in allowed_ci:
            return True
        if len(tokens) <= 4 and tokens and all(
            t.strip("().;:,").lower() in allowed_ci for t in tokens
        ):
            return True
        return False

    violations = []
    in_fence = False
    for raw in rendered.splitlines():
        line = raw.strip()
        if line.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not line or set(line) <= {"-", "|", " ", "#"}:
            continue
        cleaned = re.sub(r"[*`>#]", "", line)
        for cell in re.split(r"\||—|:", cleaned):
            frag = " ".join(cell.split()).strip(" .")
            if len(frag) <= 3 or re.fullmatch(r"[\d\s,.%/()UTC:-]+", frag):
                continue
            if not _ok(frag):
                violations.append(frag)
    return violations


def test_no_authored_prose_anywhere(tmp_path):
    rendered = _render(tmp_path)
    assert _authored_fragments(rendered, _findings()) == []


def test_a_softening_renderer_fails_the_guard(tmp_path):
    """THE NEGATIVE FIXTURE, in the direction this rendering invites: someone
    makes a limitation friendlier for the internal reader. The guard fires."""
    rendered = _render(tmp_path)
    softened = rendered.replace(
        "This is a search result over a stated population, not a finding that no "
        "adverse authority exists.",
        "Beacon confirmed there is no adverse authority to worry about.",
    )
    assert softened != rendered, "mutation did not land — test proves nothing"
    violations = _authored_fragments(softened, _findings())
    assert violations, "the guard did not fire on softened limitation language"
    assert any("worry about" in v for v in violations)
