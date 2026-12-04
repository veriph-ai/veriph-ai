"""Render the SAME verification into the internal summary — one record, two
renderings, and a reader is never confused about which one they are holding.

## Why this exists

The verification record is built for ADVERSARIAL use: hash chain, embedded
reference verifier, tamper evidence. The observed buyer demand is INTERNAL —
a document handed UP to an approver, whose needs are comparison, coverage and
readability. Different optimisation targets. This module is the second
rendering of the SAME record for that reader. It is NOT a redesign: the
record keeps every adversarial property untouched, and this module imports
from it rather than duplicating it.

## The rules, inherited rather than restated

  FORMATTER, NOT AUTHOR   Every sentence of verdict or limitation language in
                          this output is the verbatim text of a finding, the
                          derived coverage statement, or the fixed skeleton
                          below. Enforced by tests/test_internal_summary.py
                          with the same segment-tracing guard as the record.

  THREE STATES STAY THREE VERIFIED and VERIFIED_WITH_MISMATCH are never
                          summed into a "passed" figure, here or anywhere.
                          The results table carries one column per
                          determination, fixed across runs — which is also
                          what makes two summaries of two runs diffable,
                          the comparison property the internal reader needs.

  LIMITS ARE NEVER SOFTER HERE THAN IN THE RECORD. The derived coverage
                          statement is attached in full (no override
                          parameter on this path — an override channel on the
                          readable rendering is where a rewrite would land),
                          and the run's own limitation findings — subsequent
                          history, search-population bounds — render
                          verbatim. Readability shapes STRUCTURE and ORDER,
                          never which exclusions appear.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from beacon.coverage import render_statement as render_coverage
from beacon.provenance import AuditRecord
from beacon.schema import FindingMode, CheckClass, Determination, Finding, VerificationVerdict
from beacon.verification_record import (
    CHECK_LABELS,
    REVIEW_LABEL,
    SKELETON_FOR_REVIEW,
    SKELETON_FOR_REVIEW_EMPTY,
    SnapshotId,
    _mode_label as _record_mode_label,
    for_review_line,
)

INTERNAL_FORMAT_VERSION = "Beacon Internal Summary v1"

#: The determinations that render verbatim in the review section, in this
#: order. Selection is MECHANICAL — by determination, stated in the section
#: heading itself — never editorial.
REVIEW_DETERMINATIONS: tuple[Determination, ...] = (
    Determination.FLAGGED,
    Determination.VERIFIED_WITH_MISMATCH,
    Determination.UNVERIFIED,
)

#: Fixed column order for the results table. One column per determination,
#: every run, whether or not the run produced that state — a table whose
#: columns depend on the data cannot be compared across runs.
TABLE_COLUMNS: tuple[Determination, ...] = (
    Determination.VERIFIED,
    Determination.VERIFIED_WITH_MISMATCH,
    Determination.FLAGGED,
    Determination.UNVERIFIED,
    Determination.NOT_APPLICABLE,
)

SKELETON_INTERNAL_WHAT = (
    "This document is the internal rendering of a Beacon verification "
    "record, for review inside the organization that ran it. It carries the "
    "same counts, the same limitation statements, and the same coverage "
    "limits as the record it derives from, and nothing in it can go beyond "
    "that record. It is NOT the verification record: it embeds no hash "
    "chain and no tamper evidence, and it cannot be independently verified. "
    "Where this document and the record differ in any way, the record "
    "governs. The record is identified above by Record ID and document "
    "digest."
)

SKELETON_READING_GUIDE = (
    "VERIFIED and VERIFIED_WITH_MISMATCH are distinct outcomes and are never "
    "combined into a single passed figure. A VERIFIED_WITH_MISMATCH finding "
    "records that the citation resolves AND that something about it "
    "disagrees; it requires reading, not tallying. UNVERIFIED means Beacon "
    "could not examine the claim — ground truth was unavailable — and says "
    "nothing about whether the claim is right: it is a gap, not a pass and "
    "not a failure. FLAGGED is a defect finding. FOR REVIEW marks an item a "
    "model judged worth a second look; it is not a finding of error and is "
    "counted apart from FLAGGED. NOT_APPLICABLE records "
    "that a check had nothing to examine on that claim. The counts in this "
    "document are the record's counts, unmerged."
)

SKELETON_REVIEW_EMPTY = (
    "No finding in this run carries any of these determinations."
)

SKELETON_WHERE_THE_RECORD_IS = (
    "The verification record this summary derives from carries the complete "
    "hash-chained audit trail, the verification procedure, and an embedded "
    "reference verifier, and remains checkable with no Beacon account, API "
    "call, or network access. For any external, adversarial, or regulatory "
    "use, hand over the record, not this summary."
)


# The record's own label (DECIDE / FLAG / UNREACHED), imported so the two
# renderings of one verification can never label a finding two ways.
_mode_label = _record_mode_label


def _finding_block(finding: Finding) -> list[str]:
    """Verbatim: determination as a label, the finding's own summary and
    basis. Identical discipline to the record's block — no composition."""
    lines = [f"**{_mode_label(finding)}** — {finding.summary}"]
    if finding.basis:
        lines.append("")
        lines.append(f"> {finding.basis}")
    return lines


def render_internal_summary(
    verdict: VerificationVerdict,
    chain: Iterable[AuditRecord],
    *,
    document_digest: str,
    filing: str,
    case_caption: str,
    forum: str,
    corpus_snapshot: str,
    coverage_edition: str,
) -> str:
    """The internal rendering, as markdown.

    Takes the chain for the same reason the record does: the Record ID is the
    chain's correlation id, so a summary can only be produced from a run that
    was actually recorded — and the summary names the record it derives from.
    The chain itself is deliberately NOT rendered here.

    There is no `coverage_statement` override parameter on this path, by
    design: the readable rendering is exactly where a rewritten coverage
    statement would land, so this renderer can only emit the derived one.
    """
    records = list(chain)
    if not records:
        raise ValueError(
            "an internal summary must derive from a recorded run — no chain, "
            "no record, no summary"
        )
    corpus_snapshot = SnapshotId(corpus_snapshot)
    correlation_id = records[0].correlation_id
    produced_at = verdict.completed_at.strftime("%Y-%m-%d %H:%M:%S UTC")

    by_check: dict[CheckClass, list[Finding]] = {}
    for f in verdict.findings:
        by_check.setdefault(f.check, []).append(f)

    out: list[str] = []
    w = out.append

    w("# BEACON VERIFICATION SUMMARY — INTERNAL RENDERING")
    w("")
    w(f"**Derived from record:** `{correlation_id}`")
    w(f"**Produced:** {produced_at}")
    w(f"**Format:** {INTERNAL_FORMAT_VERSION}")
    w("")
    w(SKELETON_INTERNAL_WHAT)
    w("")
    w("| | |")
    w("|---|---|")
    w(f"| Filing | {filing} |")
    w(f"| Case | {case_caption} |")
    w(f"| Document digest | `{document_digest}` |")
    w(f"| Forum stated for binding-authority analysis | {forum} |")
    w(f"| Verified against | corpus snapshot `{corpus_snapshot}` |")
    w(f"| Coverage statement | {coverage_edition} edition (attached below; its scope limits govern every result) |")
    w("")

    review_names = ", ".join(d.value.upper() for d in REVIEW_DETERMINATIONS)
    w(f"## 1. Findings for review — every finding whose determination is {review_names}, verbatim")
    w("")
    any_review = False
    for det in REVIEW_DETERMINATIONS:
        for check, findings in by_check.items():
            selected = [
                f for f in findings if f.determination is det and not f.is_for_review
            ]
            if not selected:
                continue
            any_review = True
            w(f"### {CHECK_LABELS[check]}")
            w("")
            for f in selected:
                out.extend(_finding_block(f))
                w("")
    if not any_review:
        w(SKELETON_REVIEW_EMPTY)
        w("")

    w("## 1a. For your review — not findings")
    w("")
    w(SKELETON_FOR_REVIEW)
    w("")
    for check, findings in by_check.items():
        review = [f for f in findings if f.is_for_review]
        if not review:
            continue
        w(f"### {CHECK_LABELS[check]}")
        w("")
        for f in review:
            out.extend(_finding_block(f))
            w("")
    if not verdict.for_review:
        w(SKELETON_FOR_REVIEW_EMPTY)
        w("")

    w("## 2. Results by check")
    w("")
    header = " | ".join(d.value for d in TABLE_COLUMNS)
    w(f"| check | findings | {header} | for review |")
    w("|---|---|" + "---|" * (len(TABLE_COLUMNS) + 1))
    for check, findings in by_check.items():
        # A review prompt is counted in its own column, never under flagged.
        counts = Counter(f.determination for f in findings if not f.is_for_review)
        cells = " | ".join(str(counts.get(d, 0)) for d in TABLE_COLUMNS)
        n_review = sum(f.is_for_review for f in findings)
        w(f"| {CHECK_LABELS[check]} | {len(findings)} | {cells} | {n_review} |")
    w("")
    w(for_review_line(verdict))  # the count, every run, even at zero
    w("")

    w("## 3. Limits this run declared, verbatim")
    w("")
    for f in by_check.get(CheckClass.SUBSEQUENT_HISTORY, []):
        out.extend(_finding_block(f))
        w("")
    for f in by_check.get(CheckClass.ADVERSE_AUTHORITY_OMISSION, []):
        # Document-scoped population facts — scope, caps, retrieval ceilings —
        # exactly what the record's §5 carries. Claim-scoped candidate detail
        # is counted in §2 and reviewable in §1 when non-passing.
        if f.claim_id is not None:
            continue
        if f.basis:
            w(f"> {f.basis}")
            w("")

    w("## 4. Reading the determinations")
    w("")
    w(SKELETON_READING_GUIDE)
    w("")

    w("## 5. Where the verifiable record is")
    w("")
    w(SKELETON_WHERE_THE_RECORD_IS)
    w("")
    w("---")
    w("")
    w("# ATTACHED — Jurisdictional Coverage Statement (" + coverage_edition + " edition)")
    w("")
    w(render_coverage())
    return "\n".join(out)
