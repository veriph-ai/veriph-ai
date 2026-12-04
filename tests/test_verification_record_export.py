"""The exporter is a formatter, not an author — enforced, not conventioned.

🔑 THE FAILURE MODE: six months from now someone
improves a sentence in the renderer because it reads awkwardly, and the
artifact starts asserting something the check never found. A convention will
not hold that; a substring guard will. Every prose fragment of the rendered
record must trace to one of: a finding's own text, the fixed skeleton, the
chain, the attached coverage statement, or the supplied identifiers. The
negative fixture proves the guard FIRES: a renderer that paraphrases one
sentence fails it.

The chain in these tests is GENUINE — produced by the real AuditLog, so the
rendered record's §6 verifies under the format doc's own procedure.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import re

import pytest

from beacon.verification_record import (
    FOR_REVIEW_COUNT,
    ZERO_CITATIONS,
    REVIEW_LABEL,
    SKELETON_FOR_REVIEW,
    SKELETON_FOR_REVIEW_EMPTY,
)

from beacon import hidden_text, text_layer
from beacon.coverage import render_statement
from beacon.provenance import AuditLog, EventType
from beacon.schema import (
    Authority,
    CheckClass,
    Determination,
    Finding,
    GateStatus,
    VerificationVerdict,
)
from beacon.verification_record import (
    CHECK_LABELS,
    FORMAT_VERSION,
    INTAKE_LABELS,
    REFERENCE_VERIFIER,
    SKELETON_INTEGRITY,
    SKELETON_PROCEDURE,
    SKELETON_RELIANCE,
    SKELETON_WHAT_THIS_IS,
    SnapshotId,
    render_verification_record,
    SKELETON_REDERIVATION_STABLE,
    SKELETON_REDERIVATION_SEED_DEPENDENT,
    MODE_DECIDE,
    MODE_FLAG,
    MODE_NOT_IN_CORPUS,
    MODE_UNREACHED,
    SKELETON_MACHINE_READABLE,
    SKELETON_MODES,
    SKELETON_NO_SEARCH,
    STATUS_COUNTS,
    STATUS_LEADS,
)

CORR = "test-run-0001"
DIGEST = "sha256:" + "ab" * 32
# The record can only emit the DERIVED statement (override removed
# 2026-09-01 — see test_the_coverage_override_is_gone).
COVERAGE = render_statement()


NOTICE_W1_PAGE_2 = hidden_text.NOTICE_W1.format(pages="2")
INTAKE = {
    "state": "converted",
    "original": {"name": "brief.pdf", "sha256": "cd" * 32},
    "converter": {"version": "pdftotext version 26.09.0", "args": ["-q"]},
    "cleaning": {"name": "clean_text", "port": "beacon.corpus_text",
                 "source_sha256": "9f6c823f7c36d0bd5a4152fa3fe7b6c5399dad78a9293e7434883596b24d42fe"},
    "pages": 3,
    "text": {"content_digest": DIGEST},
    "hidden_text_notice": {"state": "noticed", "text": NOTICE_W1_PAGE_2},
    "text_layer": {"state": "labelled", "lines": [text_layer.LABEL_SCAN]},
}


def _chain(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.append(EventType.VERIFICATION_REQUESTED, CORR, {"checks": ["citation_existence"]}, DIGEST)
    log.append(EventType.CHECK_EXECUTED, CORR, {"check": "citation_existence"}, DIGEST)
    log.append(EventType.VERIFICATION_COMPLETED, CORR, {"status": "passed"}, DIGEST)
    return list(log)


def _findings():
    return [
        Finding(
            check=CheckClass.CITATION_EXISTENCE,
            claim_id="c1",
            determination=Determination.VERIFIED,
            summary="477 U.S. 317 resolves to a real opinion",
            basis="Citation 477 U.S. 317 matched Celotex Corp. v. Catrett in the corpus.",
            checked_against=[Authority(
                citation="477 U.S. 317", case_name="Celotex Corp. v. Catrett",
                retrieved_from="courtlistener-local",
            )],
        ),
        Finding(
            check=CheckClass.ADVERSE_AUTHORITY_OMISSION,
            # Claim-scoped, as the check emits per-candidate findings: this is
            # what routes it to §3 and keeps it OUT of §5.
            claim_id="c2",
            determination=Determination.UNVERIFIED,
            summary="Candidate 887 F. Supp. 2d 1125 could not be classified — unverified",
            basis=(
                "The verifier did not return a recognised binding verdict. "
                "Candidate 887 F. Supp. 2d 1125 (Hickey v. Voxernet LLC) has "
                "not been cleared; whether it is binding and adverse remains "
                "undetermined."
            ),
        ),
        Finding(
            check=CheckClass.ADVERSE_AUTHORITY_OMISSION,
            # Document-scoped (claim_id None), as the check emits its scope,
            # cap and ceiling findings: this is what routes it to §5.
            claim_id=None,
            determination=Determination.VERIFIED,
            summary="No binding adverse authority surfaced for the argued position",
            checked_against=[Authority(
                citation="475 U.S. 574", case_name="Matsushita Elec. Indus. Co. v. Zenith Radio",
                retrieved_from="courtlistener-local",
            )],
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


def _verdict():
    return VerificationVerdict(
        status=GateStatus.PASSED,
        findings=_findings(),
        audit_event_id="evt-1",
    )


def _render(tmp_path, findings=None, intake=None, citations_extracted=None):
    verdict = _verdict() if findings is None else VerificationVerdict(
        status=GateStatus.PASSED, findings=findings, audit_event_id="evt-1"
    )
    verdict = verdict.model_copy(update={"citations_extracted": citations_extracted})
    return render_verification_record(
        verdict,
        _chain(tmp_path),
        document_digest=DIGEST,
        filing="Motion for Summary Judgment",
        case_caption="Anderson v. Coastal Freight Lines, No. 2:26-cv-01437",
        forum="U.S. District Court, W.D. Washington (wawd)",
        corpus_snapshot="a9e8bb2cfc0be99d",
        coverage_edition="2026-08-26",
        intake=intake,
    )


# --- intake rows --------------------------------------------------------------


def test_intake_rows_render_and_carry_no_authored_prose(tmp_path):
    rendered = _render(tmp_path, intake=INTAKE)
    section = rendered.split("## Document verified", 1)[1].split("## 1.", 1)[0]
    assert f"`brief.pdf` sha256 `{'cd' * 32}`" in section
    assert ("pdftotext version 26.09.0 — `-q` — `clean_text` source sha256 "
            "`9f6c823f7c36d0bd5a4152fa3fe7b6c5399dad78a9293e7434883596b24d42fe` — 3 pages") in section
    assert NOTICE_W1_PAGE_2 in section
    assert _authored_fragments(rendered, _findings()) == []


def test_the_text_layer_label_is_in_the_record(tmp_path):
    section = _render(tmp_path, intake=INTAKE).split("## Document verified", 1)[1].split("## 1.", 1)[0]
    assert f"| {INTAKE_LABELS['text_layer']} | {text_layer.LABEL_SCAN} |" in section


@pytest.mark.parametrize("layer, match", [
    (None, "no text-layer row"),
    ({"lines": []}, "no text-layer row"),
    ({"state": "labelled", "lines": []}, "carries no line"),
    ({"state": "not_checked", "lines": []}, "carries no line"),
])
def test_a_record_never_omits_the_text_layer_row_or_a_fired_label(tmp_path, layer, match):
    intake = {k: v for k, v in INTAKE.items() if k != "text_layer"}
    if layer is not None:
        intake["text_layer"] = layer
    with pytest.raises(ValueError, match=match):
        _render(tmp_path, intake=intake)


def test_a_not_labelled_record_prints_no_text_layer_line(tmp_path):
    """Nothing prints when the check does not fire."""
    intake = dict(INTAKE, text_layer={"state": "not_labelled", "lines": []})
    section = _render(tmp_path, intake=intake).split("## Document verified", 1)[1].split("## 1.", 1)[0]
    assert INTAKE_LABELS["text_layer"] not in section


def test_a_record_without_intake_has_no_intake_rows(tmp_path):
    rendered = _render(tmp_path)
    assert not any(label in rendered for label in INTAKE_LABELS.values())


def test_an_intake_for_other_text_is_refused(tmp_path):
    other = {**INTAKE, "text": {"content_digest": "sha256:" + "ef" * 32}}
    with pytest.raises(ValueError, match="not the document digest"):
        _render(tmp_path, intake=other)


def test_a_refused_intake_is_refused(tmp_path):
    with pytest.raises(ValueError, match="not a converted document"):
        _render(tmp_path, intake={"state": "refused"})


# --- the chain in the rendered record actually verifies -----------------------


def _verify_chain_block(rendered: str) -> int:
    block = re.search(r"```jsonl\n(.*?)```", rendered, re.S)
    assert block, "rendered record carries no chain block"
    lines = [ln for ln in block.group(1).splitlines() if ln.strip()]
    prev = "0" * 64
    for line in lines:
        r = json.loads(line)
        claimed = r.pop("record_hash")
        digest = hashlib.sha256(
            json.dumps(r, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        assert digest == claimed and r["prev_hash"] == prev, "CHAIN BROKEN"
        prev = claimed
    return len(lines)


def test_the_rendered_chain_is_complete_and_verifies(tmp_path):
    rendered = _render(tmp_path)
    assert _verify_chain_block(rendered) == 3  # complete, never summarised


def test_an_empty_chain_is_refused_not_rendered(tmp_path):
    with pytest.raises(ValueError):
        render_verification_record(
            _verdict(), [],
            document_digest=DIGEST, filing="f", case_caption="c", forum="x",
            corpus_snapshot="s", coverage_edition="d",
        )


def test_every_finding_text_appears_verbatim(tmp_path):
    rendered = _render(tmp_path)
    for f in _findings():
        assert f.summary in rendered
        assert f.basis in rendered
    assert COVERAGE in rendered  # attached in full, not cited


# --- the formatter-not-author guard ------------------------------------------


def _authored_fragments(rendered: str, findings) -> list[str]:
    """Prose fragments that trace to NO allowed source. Empty = conforming."""
    allowed = " ".join(
        [
            SKELETON_WHAT_THIS_IS, SKELETON_RELIANCE, SKELETON_INTEGRITY,
            SKELETON_REDERIVATION_STABLE, SKELETON_REDERIVATION_SEED_DEPENDENT,
            SKELETON_PROCEDURE, REFERENCE_VERIFIER, FORMAT_VERSION, COVERAGE,
            re.sub(r"[*`>#]", "", COVERAGE),
            "BEACON VERIFICATION RECORD", "Record ID", "Produced", "Format",
            "Document verified", "Filing", "Case", "Document digest",
            "Forum stated for binding-authority analysis", "Verified against",
            "corpus snapshot", "Coverage statement",
            "edition (attached below; its scope limits govern every result)",
            "What this record is — and is not", "Results",
            # The review section and the for-review count (schema 0.3.0).
            SKELETON_FOR_REVIEW, SKELETON_FOR_REVIEW_EMPTY, FOR_REVIEW_COUNT,
            REVIEW_LABEL, "For your review — not findings", "for review",
            "1a. For your review", "3a. For your review", "not findings",
            "check", "findings", "breakdown", "Findings, verbatim",
            "What was NOT checked — stated by the product itself, verbatim",
            "Search population", "Integrity — verify this record yourself",
            "Verification procedure", "Who can rely on this, and how",
            "ATTACHED — Jurisdictional Coverage Statement",
            "Motion for Summary Judgment",
            "Anderson v. Coastal Freight Lines, No. 2:26-cv-01437",
            "U.S. District Court, W.D. Washington (wawd)",
            "a9e8bb2cfc0be99d", DIGEST, "2026-08-26", CORR,
            # Intake rows: fixed labels, the notice row's fixed wording, and the
            # identifiers this file supplies in INTAKE.
            *INTAKE_LABELS.values(), NOTICE_W1_PAGE_2, "brief.pdf", "pdftotext version 26.09.0", "-q", "clean_text",
            "9f6c823f7c36d0bd5a4152fa3fe7b6c5399dad78a9293e7434883596b24d42fe", "pages",
            # The fixed 0-citations line.
            ZERO_CITATIONS,
            # The fixed text-layer label lines.
            text_layer.LABEL_SCAN,
            # The mode words, the machine-readable marker, the no-search line, and the
            # status line. Each status reason is allowed ONLY as its fixed lead followed
            # by the fixed count form, numbers removed: the one composition the renderer
            # performs.
            SKELETON_MODES, SKELETON_MACHINE_READABLE, SKELETON_NO_SEARCH,
            MODE_DECIDE, MODE_FLAG, MODE_UNREACHED, MODE_NOT_IN_CORPUS, "·", "STATUS", "(model-judged)", "NOT FLAGGED",
            *(f"{lead} {re.sub(r'[{][a-z_]+[}] ', '', STATUS_COUNTS)}" for lead in STATUS_LEADS.values()),
        ]
        + [g.value for g in GateStatus]
        + list(CHECK_LABELS.values())
        + [d.value for d in Determination]
        + [f.summary for f in findings]
        + [f.basis or "" for f in findings]
    )

    allowed_ci = allowed.lower()

    # The §2 breakdown cell: "<n> <mode label>, <n> <mode label>". A fragment
    # passes RULE C only if EVERY comma item is a count and one of the labels the renderer
    # can produce, spelled out here from its fixed parts rather than imported.
    dets = [d.value.upper().replace("_", " ") for d in Determination] + ["NOT FLAGGED"]
    mode_labels = (
        {f"{MODE_UNREACHED} · {d}" for d in dets}
        | {f"{MODE_NOT_IN_CORPUS} · UNVERIFIED"}
        | {f"{MODE_DECIDE} · {d}" for d in dets}
        | {f"{MODE_FLAG} · {d} (model-judged)" for d in dets}
        | {f"{MODE_FLAG} · {REVIEW_LABEL}"}
    )

    def _ok(frag: str) -> bool:
        items = frag.split(", ")
        if all(re.fullmatch(r"\d+ (.+)", i) and re.fullmatch(r"\d+ (.+)", i).group(1) in mode_labels
               for i in items):
            return True
        # RULE A: the fragment, as written, traces to an allowed source.
        if frag.lower() in allowed_ci:
            return True
        # RULE B: strip structural tokens (dates, hex identifiers, bare
        # numbers, leading section numbers) and retry; then, for SHORT
        # composed cells only (<= 4 tokens), allow token-wise tracing.
        # ⛔ Long fragments must be VERBATIM: a token-wise rule on sentences
        # would let authored prose recombine existing words unnoticed —
        # which is the exact defect this guard exists to catch.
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


def test_zero_citations_line_renders_only_at_zero_and_is_fixed_text(tmp_path):
    zero = _render(tmp_path, citations_extracted=0)
    assert zero.count(ZERO_CITATIONS) == 1
    assert _authored_fragments(zero, _findings()) == []
    assert ZERO_CITATIONS not in _render(tmp_path / "b", citations_extracted=3)
    assert ZERO_CITATIONS not in _render(tmp_path / "c")          # unrecorded is not zero


def test_no_authored_prose_anywhere(tmp_path):
    rendered = _render(tmp_path)
    assert _authored_fragments(rendered, _findings()) == []


def test_a_paraphrasing_renderer_fails_the_guard(tmp_path):
    """THE NEGATIVE FIXTURE. Someone 'improves' a sentence — the exact
    failure mode the guard exists for — and the guard must fire."""
    rendered = _render(tmp_path)
    paraphrased = rendered.replace(
        "This is a search result over a stated population, not a finding "
        "that no adverse authority exists.",
        "The search comprehensively confirmed that no adverse authority "
        "exists for this position.",
    )
    assert paraphrased != rendered, "mutation did not land — test proves nothing"
    violations = _authored_fragments(paraphrased, _findings())
    assert violations, "the guard did not fire on authored verdict language"
    assert any("comprehensively confirmed" in v for v in violations)


# --- §5 is the population; candidate detail is relocated, never dropped ------


def test_section5_is_population_facts_only(tmp_path):
    """On a real run the per-candidate paragraphs repeated
    across positions in §5 and BURIED the material limitation — a retrieval
    ceiling hit on every position. §5 carries the document-scoped population
    findings only; the discriminator is structural (claim_id), never prose."""
    rendered = _render(tmp_path)
    section5 = re.search(r"## 5\. Search population\n(.*?)## 6\.", rendered, re.S)
    assert section5, "rendered record carries no §5"
    body = section5.group(1)
    adverse = [
        f for f in _findings()
        if f.check is CheckClass.ADVERSE_AUTHORITY_OMISSION
    ]
    population = next(f for f in adverse if f.claim_id is None)
    candidate = next(f for f in adverse if f.claim_id is not None)
    assert population.basis in body
    assert candidate.basis not in body


def test_candidate_detail_is_relocated_never_dropped(tmp_path):
    """🛑 The condition on the ruling: a tidying change that silently drops a
    finding is the worst possible outcome. The claim-scoped candidate finding
    kept out of §5 must render, complete, in §3 — and every finding of the
    run must appear somewhere in the record."""
    rendered = _render(tmp_path)
    section3 = re.search(r"## 3\. Findings, verbatim\n(.*?)## 4\.", rendered, re.S)
    assert section3, "rendered record carries no §3"
    candidate = next(
        f for f in _findings()
        if f.check is CheckClass.ADVERSE_AUTHORITY_OMISSION
        and f.claim_id is not None
    )
    assert candidate.summary in section3.group(1)
    assert candidate.basis in section3.group(1)
    for f in _findings():
        assert f.summary in rendered
        assert f.basis in rendered


# --- the snapshot header field cannot hold a label ---------------------------


def test_a_label_in_the_snapshot_field_is_refused():
    """THE DEFECT THAT HAPPENED: `corpus_version()["snapshot"]` holds the
    label "local-store"; the digest lives in "snapshot_id". The first real
    render stamped the label into the header — a populated field identifying
    no corpus. Every label value the sources actually emit must be refused."""
    for label in ("local-store", "live-api", "unidentified"):
        with pytest.raises(ValueError):
            SnapshotId(label)
    assert SnapshotId("a9e8bb2cfc0be99d") == "a9e8bb2cfc0be99d"


def test_render_refuses_a_label_snapshot(tmp_path):
    """The backstop sits at the exporter boundary, not only in the accessor —
    a caller that picks the wrong key by hand is refused all the same."""
    with pytest.raises(ValueError):
        render_verification_record(
            _verdict(), _chain(tmp_path),
            document_digest=DIGEST, filing="f", case_caption="c", forum="x",
            corpus_snapshot="local-store", coverage_edition="d",
        )


def test_the_coverage_override_is_gone():
    """PINNED ABSENCE — specification: "the reader shapes the STRUCTURE and the
    ORDER; the reader never shapes WHICH EXCLUSIONS APPEAR." The
    coverage_statement override let a caller substitute the whole statement —
    exactly the capability that rule forbids — and survived as compatibility,
    not intent. Removed 2026-09-01 after a three-party no-production-caller
    check. This test is the door that cannot be reopened without a failure."""
    assert "coverage_statement" not in inspect.signature(
        render_verification_record
    ).parameters


def test_snapshot_accessor_reads_only_the_id_field():
    """`from_corpus_version` cannot return the label: it reads snapshot_id
    alone, refuses its absence, and refuses a stale manifest — the wrong
    value is unavailable rather than detectable."""
    version = {
        "source": "courtlistener", "snapshot": "local-store",
        "reproducible": True, "store_bytes": 252557791232,
        "snapshot_id": "a9e8bb2cfc0be99d", "snapshot_stale": False,
    }
    assert SnapshotId.from_corpus_version(version) == "a9e8bb2cfc0be99d"
    with pytest.raises(ValueError):
        SnapshotId.from_corpus_version(
            {"source": "courtlistener", "snapshot": "local-store"}
        )
    with pytest.raises(ValueError):
        SnapshotId.from_corpus_version({**version, "snapshot_stale": True})


def test_a_paraphrased_notice_row_fails_the_guard(tmp_path):
    rendered = _render(tmp_path, intake=INTAKE)
    bent = rendered.replace("is not a finding of concealment", "shows concealment was attempted")
    assert bent != rendered, "mutation did not land"
    assert any("concealment was attempted" in v for v in _authored_fragments(bent, _findings()))
