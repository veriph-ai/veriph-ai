"""Render a completed verification into the portable record — Verification Record v2.

The exporter is a FORMATTER, NOT AN AUTHOR (normative, docs/
beacon-verification-record-format.md §1): every sentence of verdict or
limitation language in its output is the verbatim text of a finding, or part
of the fixed skeleton below. It composes structure — tables, headers, counts,
identifiers — and nothing else. `tests/test_verification_record_export.py`
enforces this mechanically: every prose segment of the rendered record must
trace to a finding, the skeleton, the chain, the coverage statement, or the
supplied identifiers, and a renderer that paraphrases fails the suite's
negative fixture.

Rendering decisions:
  - the COMPLETE chain is embedded, always — a summarized chain cannot be
    verified, and "full record available on request" fails portability the
    moment "available" means asking Beacon;
  - the coverage statement is ATTACHED IN FULL — a citation depends on the
    cited document still existing, which is the dependency this artifact
    exists to remove;
  - markdown is the source of truth; any PDF pipeline must prove (by
    render-extract-verify test) that the chain survives as byte-exact text;
  - the header's corpus snapshot is the DIGEST, never a label: the first
    real render stamped `corpus_version()["snapshot"]` — the label
    "local-store" — into the header, a populated field carrying no
    provenance. `SnapshotId` makes the wrong value unavailable and the
    exporter's shape check is the backstop;
  - §5 carries the document-scoped population facts only; per-candidate
    detail renders in §3 — RELOCATED, NEVER DROPPED, guarded by test.
"""

from __future__ import annotations

import re

from collections import Counter
from collections.abc import Iterable, Mapping

from beacon.provenance import AuditRecord
from beacon.coverage import render_statement as render_coverage
from beacon.schema import (
    CHECK_LABELS, CheckClass, Determination, Finding, FindingMode, GateStatus, Severity,
    VerificationVerdict,
)

#: The format's neutral name and version. v2 differs from v1 only in that the heading, this
#: line and the fixed skeleton text name no product; the sections, the chain and the
#: verification procedure are the same, so a v1 record is verified the same way.
FORMAT_VERSION = "Verification Record v2"


class SnapshotId(str):
    """The corpus snapshot DIGEST — constructed so a label cannot get in.

    🔴 The defect this exists for: `corpus_version()["snapshot"]` holds the
    LABEL `"local-store"`; the digest lives in `"snapshot_id"`. The first
    real render stamped the label into the header — a field that LOOKS like
    it carries provenance and identifies no corpus, failing quiet, because a
    reader who sees a populated field assumes it names one. The structural
    fix is `from_corpus_version`, an accessor that cannot read the label
    field; the shape check in the constructor is the backstop, so a label
    is refused on every caller path, not only the recommended one.
    """

    _SHAPE = re.compile(r"[0-9a-f]{16,64}")

    def __new__(cls, value: object) -> SnapshotId:
        text = str(value)
        if not cls._SHAPE.fullmatch(text):
            raise ValueError(
                f"corpus snapshot must be the snapshot digest, got {text!r} — "
                "labels like 'local-store', 'live-api' or 'unidentified' name "
                "a source, not a corpus; use SnapshotId.from_corpus_version()"
            )
        return super().__new__(cls, text)

    @classmethod
    def from_corpus_version(cls, version: Mapping[str, object]) -> SnapshotId:
        """Read the digest from the one field that cannot hold the label.

        Refuses a missing id and a stale manifest alike: a record naming a
        snapshot the store has moved past asserts a comparison that is not
        valid, which is worse than refusing to render.
        """
        snapshot_id = version.get("snapshot_id")
        if not snapshot_id:
            raise ValueError(
                "corpus_version() carries no snapshot_id — refusing to render "
                "a record that names no corpus identity "
                f"(source: {version.get('source')!r})"
            )
        if version.get("snapshot_stale"):
            raise ValueError(
                "corpus_version() reports snapshot_stale — the manifest no "
                "longer matches the store, so the id would name a corpus this "
                "run did not verify against; refusing to render"
            )
        return cls(snapshot_id)

#: Fixed skeleton paragraphs — invariant across every record, asserting
#: nothing about any particular run. Pinned via the format doc's Appendix B.
SKELETON_WHAT_THIS_IS = (
    "This record states which checks ran, against which corpus, on which "
    "date, and what they found. Each result below says exactly what was "
    "examined and no more. It is not a certification that the filing is "
    "correct, that its authorities remain good law, or that no adverse "
    "authority exists anywhere. Where a check could not examine something, "
    "that is stated as a limit, in the result itself. The limits are part "
    "of the record, not caveats to it."
)

SKELETON_RELIANCE = (
    "This record is designed to be attached to the filing, produced to the "
    "court, or handed to opposing counsel, and to remain checkable after "
    "the filer stops using the software that produced it. Verifying it "
    "requires this "
    "document and nothing else: no account, no API call, no network. The "
    "coverage statement it references is attached in full below, and the "
    "corpus snapshot is identified by hash, so re-verification against the "
    "same corpus is a defined operation."
)

SKELETON_INTEGRITY = (
    "This record is backed by an append-only, hash-chained audit log. Each "
    "record's hash covers its own content plus the previous record's hash. "
    "An edit, a reordering, or a deletion before the last row breaks the "
    "chain unless the hashes are recomputed. Rows dropped from the end are "
    "not detected. The chain exposes an edit that does not recompute the "
    "chain. It has no key, so it does not prove that the record was not "
    "altered, and it does not prove that the producing run was honest, and "
    "this record makes no such claim."
)

#: Two fixed sentences, one true state each — the renderer SELECTS, it never
#: composes. Authored here, in the skeleton, where the formatter-not-author
#: guard can see them; a sentence assembled at render time is exactly what that
#: guard exists to catch, and it caught this one on 2026-09-02.
SKELETON_REDERIVATION_STABLE = (
    "**Re-derivation:** citation extraction in this run is order-independent: "
    "it does not depend on the interpreter's hash seed, so re-running the same "
    "software at this commit against this corpus snapshot extracts the same citations. "
    "Findings can still differ when a model or a live search was used."
)

SKELETON_REDERIVATION_SEED_DEPENDENT = (
    "**Re-derivation:** citation extraction in this run used the upstream "
    "tokenizer, whose extractor order depends on the interpreter's hash seed. "
    "Re-running may extract different citations and reach different findings "
    "unless the same seed is used."
)

SKELETON_PROCEDURE = (
    "For each line: parse the JSON and remove the record_hash field; "
    "serialize the remaining fields as JSON with sorted keys and compact "
    "separators; compute the SHA-256 of the UTF-8 bytes. The digest must "
    "equal the removed record_hash, and each line's prev_hash must equal "
    "the previous line's record_hash (the first line's prev_hash is "
    "sixty-four zeros)."
)

REFERENCE_VERIFIER = '''import hashlib, json, sys
prev = "0" * 64
for line in open(sys.argv[1]):
    r = json.loads(line)
    claimed = r.pop("record_hash")
    digest = hashlib.sha256(json.dumps(r, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()
    assert digest == claimed and r["prev_hash"] == prev, "CHAIN BROKEN"
    prev = claimed
print("INTACT")'''

#: Fixed display labels — structure, not verdict language. Now `beacon.schema.CHECK_LABELS`
#: (exhaustive, 2026-10-13); imported above so existing importers keep working.


def _chain_lines(records: Iterable[AuditRecord]) -> list[str]:
    """Serialize each record in the CANONICAL, third-party-verifiable form.

    🔴 NOT `model_dump_json()`. Pydantic serializes the timestamp with a
    trailing `Z`; the hash material uses `datetime.isoformat()`, which writes
    `+00:00`. A verifier that parses the pydantic form and re-serializes per
    the published procedure computes a DIFFERENT digest — the chain reads
    BROKEN on an honest record, the false-alarm direction, found by this
    module's own test on the first genuine AuditLog chain it rendered. The
    export is the portability boundary, so the export writes the exact bytes
    the hash was computed over, and the printed procedure holds with no
    knowledge of pydantic.
    """
    import json as _json

    lines = []
    for r in records:
        material = {
            "event_id": r.event_id,
            "event_type": str(r.event_type),
            "recorded_at": r.recorded_at.isoformat(),
            "correlation_id": r.correlation_id,
            "content_digest": r.content_digest,
            "payload": r.payload,
            "prev_hash": r.prev_hash,
            "record_hash": r.record_hash,
        }
        lines.append(_json.dumps(material, sort_keys=True, separators=(",", ":")))
    return lines


#: The label every renderer gives a review prompt. One string, imported by
#: the CLI and the internal summary, so the three cannot drift apart.
REVIEW_LABEL = "FOR REVIEW (model-judged)"

SKELETON_FOR_REVIEW = (
    "A model marked each item below as worth a second look. These are NOT "
    "findings of error, they do not affect the status, and this record states no "
    "conclusion about them. The model's reasoning is not shown."
)

SKELETON_FOR_REVIEW_EMPTY = "No item in this run was marked for review."


FOR_REVIEW_COUNT = "item(s) marked for review (model-judged, not findings of error)"


def for_review_line(verdict: VerificationVerdict) -> str:
    """The count every renderer prints beside the status."""
    return f"{len(verdict.for_review)} {FOR_REVIEW_COUNT}"


#: A text with no citation in it gets WARNING like any no-key run, because
#: NOTHING_VERIFIED ranks below UNVERIFIED. Until that ranking is re-decided,
#: every renderer says so.
ZERO_CITATIONS = "0 citations were extracted from this text."


def zero_citations_line(verdict: VerificationVerdict) -> str | None:
    """ZERO_CITATIONS when the gate extracted none; None otherwise, and None when the
    count was not recorded (never read an unrecorded count as zero)."""
    return ZERO_CITATIONS if verdict.citations_extracted == 0 else None


#: The record says the criterion's three words. Each finding carries one; the
#: determination follows it.
MODE_DECIDE = "DECIDE"
MODE_FLAG = "FLAG"
MODE_UNREACHED = "UNREACHED"
MODE_NOT_IN_CORPUS = "NOT IN CORPUS"

SKELETON_MODES = (
    "Each finding below is labeled with how it was reached. DECIDE: checked "
    "deterministically against the stored source. FLAG: a model judged it; a "
    "model's judgment is an opinion about the text, not a decision against the "
    "source. UNREACHED: the source could not supply what the check needs, or the "
    "check did not run, so nothing was examined; it is never a pass and never an "
    "accusation. NOT IN CORPUS: the citation was looked up and is not in the corpus "
    "this check reads. A made-up citation looks exactly like this, and so does a real "
    "one the corpus lacks; it is never a pass and never an accusation. The word after "
    "the label is the result."
)

#: The block below is the audit chain: the one place internal keys may appear.
SKELETON_MACHINE_READABLE = (
    "The block below is machine-readable. Its field and check names are internal "
    "keys used to verify the chain, not findings or labels."
)

#: §5 when the adverse-authority search did not run: there is no population.
SKELETON_NO_SEARCH = (
    "The adverse-authority search did not run in this verification, so there is "
    "no search population to state. Section 3 says why."
)

#: The record's opening line and the CLI's line beside STATUS: one fixed
#: sentence per status, then the counts in one fixed form.
#: The renderer SELECTS the sentence and fills numbers; it composes nothing else.
STATUS_LEADS: dict[GateStatus, str] = {
    GateStatus.BLOCKED: "At least one finding blocks this filing.",
    GateStatus.WARNING: "Nothing blocks this filing, but some results are not a pass.",
    GateStatus.READY_FOR_REVIEW: (
        "The run completed and found nothing wrong in what it checks. Holdings are "
        "not checked in this release; confirm them before relying on the citations."
    ),
    GateStatus.NOTHING_VERIFIED: "No claim was examined against the source.",
    GateStatus.NOT_FLAGGED: (
        "Nothing was flagged, but at least one clean result is a model's judgment, "
        "not a decision."
    ),
    GateStatus.PASSED_BOUNDED: (
        "Nothing was found wrong, within the coverage of a search that cannot "
        "prove absence."
    ),
    GateStatus.PASSED: "Every result was decided against the source, and nothing was found wrong.",
}

STATUS_COUNTS = (
    "{blocking} blocking, {warning} warning, {unreached} UNREACHED, "
    "{not_in_corpus} NOT IN CORPUS, {unconfirmed} compared and not confirmed."
)


def is_not_in_corpus(finding: Finding) -> bool:
    """An UNVERIFIED citation that was looked up and is not in the corpus."""
    return finding.determination is Determination.UNVERIFIED and finding.not_in_corpus


def is_unreached(finding: Finding) -> bool:
    """UNVERIFIED (or a not-performed row) that the source could not reach. A row with
    no stamp counts as UNREACHED: the label claiming less examination, never more."""
    if finding.reached is False:
        return True
    return finding.determination is Determination.UNVERIFIED and finding.reached is None


def status_reason(verdict: VerificationVerdict) -> str:
    """The one-line reason printed beside STATUS by the CLI and opening the record."""
    fs = verdict.findings
    counts = STATUS_COUNTS.format(
        blocking=sum(
            1 for f in fs
            if f.determination is Determination.FLAGGED and f.severity is Severity.BLOCKING
        ),
        warning=sum(
            1 for f in fs
            if f.determination in (Determination.FLAGGED, Determination.VERIFIED_WITH_MISMATCH)
            and f.severity is Severity.WARNING
        ),
        unreached=sum(
            1 for f in fs
            if f.determination is Determination.UNVERIFIED
            and is_unreached(f) and not is_not_in_corpus(f)
        ),
        not_in_corpus=sum(1 for f in fs if is_not_in_corpus(f)),
        unconfirmed=sum(
            1 for f in fs
            if f.determination is Determination.UNVERIFIED
            and not is_unreached(f) and not is_not_in_corpus(f)
        ),
    )
    return f"{STATUS_LEADS[verdict.status]} {counts}"


def status_line(verdict: VerificationVerdict) -> str:
    return f"STATUS: {verdict.status.value.upper()}"


def _det_label(finding: Finding) -> str:
    return finding.determination.value.upper().replace("_", " ")


def _mode_label(finding: Finding) -> str:
    """The label a reader sees. 🔴 A FLAG-mode finding NEVER renders as a
    confirmation: its VERIFIED reads NOT FLAGGED (model-judged), because a
    model's pass and a deterministic pass must not share a word. The
    determination beneath is unchanged and is the scorer's input."""
    if is_not_in_corpus(finding):
        return f"{MODE_NOT_IN_CORPUS} · {_det_label(finding)}"
    if is_unreached(finding):
        # UNREACHED has its own label, apart from reached-not-confirmed.
        return f"{MODE_UNREACHED} · {_det_label(finding)}"
    if finding.is_for_review:
        # A model marked it worth a second look. It
        # is not a finding of error and must not share the word FLAGGED.
        return f"{MODE_FLAG} · {REVIEW_LABEL}"
    det = _det_label(finding)
    if finding.mode is FindingMode.FLAG:
        if finding.determination is Determination.VERIFIED:
            det = "NOT FLAGGED"
        return f"{MODE_FLAG} · {det} (model-judged)"
    return f"{MODE_DECIDE} · {det}"


def _finding_block(finding: Finding) -> list[str]:
    """One finding, rendered VERBATIM: determination as a label, then the
    finding's own summary and basis. No composition."""
    lines = [f"**{_mode_label(finding)}** — {finding.summary}"]
    if finding.basis:
        lines.append("")
        lines.append(f"> {finding.basis}")
    return lines


def _reproducibility_line() -> str:
    """State whether re-running this verification would extract the same citations.

    🔑 COMPUTED, NOT ASSERTED. eyecite's extractor order is a set iteration
    order keyed on `hash(repr(extractor))`, so upstream it depends on the
    interpreter's hash seed and two runs over one brief can differ (found
    2026-09-02). Beacon fixes the order by content — but the wrapper falls back
    to eyecite's own tokenizer if its internals move, and a record that
    PROMISED re-derivation while running on the fallback would be making the
    claim this whole document exists to support. So the line reports the state
    it finds, and says the opposite thing when it finds the opposite state.
    """
    from beacon.deterministic_eyecite import tokenizer_is_deterministic

    return (
        SKELETON_REDERIVATION_STABLE
        if tokenizer_is_deterministic()
        else SKELETON_REDERIVATION_SEED_DEPENDENT
    )


def derived_coverage_edition() -> str:
    """The edition the header names, DERIVED from the statement it attaches: the latest
    `as_of` among the claims, and a short hash of the rendered statement, because a claim
    with no `as_of` can change without moving the date."""
    import hashlib

    from beacon.coverage import claims_for

    dates = sorted(str(c.as_of) for c in claims_for() if c.as_of)
    digest = hashlib.sha256(render_coverage().encode("utf-8")).hexdigest()[:16]
    return f"{dates[-1] if dates else 'undated'}, statement {digest}"


#: Fixed labels for the intake rows — structure, not verdict language.
INTAKE_LABELS = {
    "original": "Original file, as received",
    "converter": "Text extracted from the original by",
    "notice": "Hidden-text notice (PDF intake)",
    "text_layer": "Text layer (PDF intake)",
    "docx": "Word file notes (Word intake)",
}


def _intake_rows(intake: Mapping[str, object], document_digest: str) -> list[str]:
    if intake.get("state") != "converted":
        raise ValueError("intake record is not a converted document; refusing to render it as one")
    text = intake["text"]
    if text["content_digest"] != document_digest:
        raise ValueError(
            f"intake text digest {text['content_digest']} is not the document digest "
            f"{document_digest} — the record would tie a file to text it did not check"
        )
    if intake["original"].get("detected_type") == "docx":
        return _docx_intake_rows(intake)
    original, converter, notice = intake["original"], intake["converter"], intake["hidden_text_notice"]
    layer = intake.get("text_layer")
    # Fail closed: an intake'd PDF's record never lacks the text-layer row, and a row that
    # FIRED (or could not be checked) never lacks its line. not_labelled prints nothing;
    # its counts stay in intake.json.
    if not layer or layer.get("state") not in ("labelled", "not_labelled", "not_checked"):
        raise ValueError("intake record carries no text-layer row; refusing to render a record without it")
    if layer["state"] != "not_labelled" and not layer.get("lines"):
        raise ValueError(f"intake text-layer row is {layer['state']} but carries no line; refusing")
    args = " ".join(converter["args"])
    cleaning = intake["cleaning"]
    return [
        f"| {INTAKE_LABELS['original']} | `{original['name']}` sha256 `{original['sha256']}` |",
        f"| {INTAKE_LABELS['converter']} | {converter['version']} — `{args}` — `{cleaning['name']}` source sha256 `{cleaning['source_sha256']}` — {intake['pages']} pages |",
        f"| {INTAKE_LABELS['notice']} | {notice['text']} |",
        *(f"| {INTAKE_LABELS['text_layer']} | {line} |" for line in layer["lines"]),
    ]


def _docx_intake_rows(intake: Mapping[str, object]) -> list[str]:
    """The intake rows for a Word file. Fail closed as for a PDF: the notes row is never missing,
    and a row that fired never lacks its line. Nothing fired prints one row saying so."""
    original, converter, notes = intake["original"], intake["converter"], intake.get("docx")
    if not notes or notes.get("state") not in ("labelled", "not_labelled"):
        raise ValueError("Word intake record carries no notes row; refusing to render a record without it")
    if notes["state"] == "labelled" and not notes.get("lines"):
        raise ValueError("Word intake notes row is labelled but carries no line; refusing")
    lines = notes["lines"] or ["No tracked changes, text marked hidden, text boxes or comments were found. "
                               "Text hidden by a style or by its color is not detected."]
    return [
        f"| {INTAKE_LABELS['original']} | `{original['name']}` sha256 `{original['sha256']}` |",
        f"| {INTAKE_LABELS['converter']} | {converter['version']} — {converter['library']} — "
        f"{intake['paragraphs']} paragraphs, {intake['footnotes']} footnotes, {intake['endnotes']} endnotes |",
        *(f"| {INTAKE_LABELS['docx']} | {line} |" for line in lines),
    ]


def render_verification_record(
    verdict: VerificationVerdict,
    chain: Iterable[AuditRecord],
    *,
    document_digest: str,
    filing: str,
    case_caption: str,
    forum: str,
    corpus_snapshot: str,
    coverage_edition: str,
    intake: Mapping[str, object] | None = None,
) -> str:
    """The portable record, as markdown. See module docstring for the rules.

    `intake` is the record `beacon-verify intake` wrote (intake.json) when the document
    arrived as a PDF. Its rows go under "Document verified" with fixed labels: the
    original file's hash, the converter, and the hidden-text notice row verbatim. Its
    text digest must BE the document digest, or the record is refused: a record that
    ties a file to text it did not check would assert a link that does not exist."""
    records = list(chain)
    if not records:
        raise ValueError(
            "a verification record without its chain is not verifiable — "
            "refuse rather than render an unattestable document"
        )
    intake_rows = _intake_rows(intake, document_digest) if intake is not None else []
    corpus_snapshot = SnapshotId(corpus_snapshot)
    correlation_id = records[0].correlation_id
    produced_at = verdict.completed_at.strftime("%Y-%m-%d %H:%M:%S UTC")

    by_check: dict[CheckClass, list[Finding]] = {}
    for f in verdict.findings:
        by_check.setdefault(f.check, []).append(f)

    out: list[str] = []
    w = out.append

    w("# VERIFICATION RECORD")
    w("")
    w(f"**{status_line(verdict)}** — {status_reason(verdict)}")
    w("")
    w(f"**Record ID:** `{correlation_id}`")
    w(f"**Produced:** {produced_at}")
    w(f"**Format:** {FORMAT_VERSION}")
    w("")
    w("---")
    w("")
    w("## Document verified")
    w("")
    w("| | |")
    w("|---|---|")
    w(f"| Filing | {filing} |")
    w(f"| Case | {case_caption} |")
    w(f"| Document digest | `{document_digest}` |")
    out.extend(intake_rows)
    w(f"| Forum stated for binding-authority analysis | {forum} |")
    w(f"| Verified against | corpus snapshot `{corpus_snapshot}` |")
    w(f"| Coverage statement | {coverage_edition} edition (attached below; its scope limits govern every result) |")
    w("")
    w("## 1. What this record is — and is not")
    w("")
    w(SKELETON_WHAT_THIS_IS)
    w("")
    w("## 2. Results")
    w("")
    w("| check | findings | breakdown |")
    w("|---|---|---|")
    for check, findings in by_check.items():
        counts = Counter(_mode_label(f) for f in findings)
        breakdown = ", ".join(f"{n} {d}" for d, n in sorted(counts.items()))
        w(f"| {CHECK_LABELS[check]} | {len(findings)} | {breakdown} |")
    w("")
    w(for_review_line(verdict))  # the count, every run, even at zero
    w("")
    zero = zero_citations_line(verdict)
    if zero:
        w(zero)
        w("")
    w("## 3. Findings, verbatim")
    w("")
    w(SKELETON_MODES)
    w("")
    for check, findings in by_check.items():
        if check is CheckClass.SUBSEQUENT_HISTORY:
            continue  # rendered in §4, where its coverage statement belongs
        shown = [f for f in findings if not f.is_for_review]
        if not shown:
            continue  # review prompts render in §3a, never as findings
        w(f"### {CHECK_LABELS[check]}")
        w("")
        for f in shown:
            out.extend(_finding_block(f))
            w("")
    w("## 3a. For your review — not findings")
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
    w("## 4. What was NOT checked — stated by the product itself, verbatim")
    w("")
    for f in by_check.get(CheckClass.SUBSEQUENT_HISTORY, []):
        out.extend(_finding_block(f))
        w("")
    w("## 5. Search population")
    w("")
    if CheckClass.ADVERSE_AUTHORITY_OMISSION in verdict.checks_not_run:
        w(SKELETON_NO_SEARCH)
        w("")
    for f in by_check.get(CheckClass.ADVERSE_AUTHORITY_OMISSION, []):
        # §5 is the POPULATION: document-scoped findings only (claim_id is
        # None — scope, caps, retrieval ceilings). On a real run the per-
        # candidate paragraphs repeated here across positions and BURIED the
        # material limitation (a ceiling hit on every position). Claim-scoped
        # candidate detail renders in §3 — relocated, never dropped.
        if f.claim_id is not None:
            continue
        if CheckClass.ADVERSE_AUTHORITY_OMISSION in verdict.checks_not_run:
            continue  # its not-run row is in §3; §5 says there is no population
        if f.basis:
            w(f"> {f.basis}")
            w("")
    w("## 6. Integrity — verify this record yourself")
    w("")
    w(SKELETON_INTEGRITY)
    w("")
    w(_reproducibility_line())
    w("")
    w(SKELETON_MACHINE_READABLE)
    w("")
    w("```jsonl")
    out.extend(_chain_lines(records))
    w("```")
    w("")
    w("**Verification procedure:** " + SKELETON_PROCEDURE)
    w("")
    w("```python")
    w(REFERENCE_VERIFIER)
    w("```")
    w("")
    w("## 7. Who can rely on this, and how")
    w("")
    w(SKELETON_RELIANCE)
    w("")
    w("---")
    w("")
    w("# ATTACHED — Jurisdictional Coverage Statement (" + coverage_edition + " edition)")
    w("")
    # 🔑 DERIVED, NOT SUPPLIED — 2026-08-31; NOT OVERRIDABLE — 2026-09-01.
    #
    # This was a REQUIRED STRING, emitted verbatim, produced nowhere in src/,
    # which was worse than it looked. The derived statement was then made the
    # default but an override parameter was kept for
    # compatibility. The override contradicted the rule that the reader
    # shapes STRUCTURE and ORDER, never WHICH EXCLUSIONS APPEAR — because a
    # caller substituting the whole statement is exactly the capability that
    # rule forbids. Removed after a
    # three-party caller check found no production caller (definition, the
    # fallback below, and the export test's pass-throughs only; the grep
    # positive-controlled against a symbol genuinely in use). The absence is
    # pinned by test: the record can only emit the statement whose every row a
    # failing test defends.
    w(render_coverage())
    return "\n".join(out)
