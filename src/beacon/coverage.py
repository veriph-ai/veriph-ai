"""Coverage claims as DATA, pinned to tests, rendered rather than written.

## Why this exists

`render_verification_record` took `coverage_statement` as a **string parameter**,
emitted verbatim as the record's last line, produced nowhere in `src/`. Two
consequences, and the second is worse:

  it could not be RE-PRESENTED   a second renderer for a different reader could
                                 reproduce it or REWRITE it, and rewriting is the
                                 softening we agreed must not happen
  it could not be VERIFIED       nothing connected "we did not check X" to the
                                 fact that X was not checked. The coverage
                                 statement is the identified differentiator, and
                                 it was unverified prose

> 🔑 A declared absence is only better than a silent one if the declaration is
> DERIVED. An unverified declaration is WORSE than silence, because silence
> prompts a question and a false declaration answers it.

## The mechanism

Each claim names the test that fails when the claim stops holding. That is not
documentation of the test — it is the claim's evidence, and
`tests/test_coverage_claims.py` asserts every named test EXISTS and is collected.
A claim whose pin disappears fails the suite.

Two claims here already had this shape before the pattern was named:
`test_the_treatment_detector_stays_unwired` pins the currency refusal to the fact
that nothing imports the treatment detector, and the lane's gap-declaring tests
pin its limits. This generalizes them.

## The rule that governs rendering

⚠️ **The reader shapes the STRUCTURE and the ORDER. The reader never shapes WHICH
EXCLUSIONS APPEAR.** A coverage statement made readable by dropping the awkward
line is the softening this whole design exists to prevent, and it will look like
an improvement when it happens.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class CoverageStatus(StrEnum):
    CHECKED = "checked"
    """Beacon examines this and will report what it finds."""

    NOT_CHECKED = "not_checked"
    """Beacon does not examine this at all. The absence of a finding is not
    evidence about the document."""

    PARTIAL = "partial"
    """Beacon examines some of this. The BOUND is the claim, not the coverage —
    a partial row must say what it does not reach, or it reads as complete."""


@dataclass(frozen=True, slots=True)
class CoverageClaim:
    """One statement about what Beacon does or does not check.

    `pinned_by` is the load-bearing field. It names a test that FAILS if this
    claim stops being true — which is what makes the claim derived rather than
    asserted. A claim with no pin is prose with a schema.
    """

    subject: str
    status: CoverageStatus
    statement: str
    pinned_by: str
    """`module::test` — asserted to exist by tests/test_coverage_claims.py."""
    as_of: str | None = None
    """Set where the claim depends on a dated external source. A claim that can
    expire must carry its date, or a reader cannot tell whether it still holds."""


#: ⚠️ ADDITIVE ONLY without a decision. Removing a row removes a disclosure, which
#: is the softening this design exists to prevent. If a limitation is genuinely
#: fixed, the row changes STATUS and keeps its history — it does not disappear.
COVERAGE: tuple[CoverageClaim, ...] = (
    CoverageClaim(
        subject="Subsequent history (whether a case is still good law)",
        status=CoverageStatus.NOT_CHECKED,
        statement=(
            "veriph.ai performs no citator function. It does not determine whether a "
            "cited decision has been reversed, overruled, abrogated, superseded, "
            "vacated, or limited. A veriph.ai result is consistent with every cited "
            "case being good law and with none of them being."
        ),
        pinned_by="tests/test_currency_coverage_statement.py::test_the_treatment_detector_stays_unwired",
    ),
    CoverageClaim(
        subject="Markdown emphasis markers in the input text",
        status=CoverageStatus.NOT_CHECKED,
        statement=(
            "veriph.ai's extractor expects plain text. It does not strip markdown "
            "emphasis markers (*italic*, _underscore_) before locating citations, "
            "and a case name wrapped in them is read from the first letter AFTER "
            "the marker — which loses the leading party. Measured 2026-09-01 on "
            "390 PDF-to-markdown briefs: 635 citations carried a case name with "
            "the markers present, 782 with them removed. Production filings "
            "sampled (RECAP, Internet Archive) do not carry the shape; the "
            "evaluation corpus does, and is corrected at load time. A document "
            "that arrives in markdown will have its caption comparison silently "
            "weakened, not fail."
        ),
        pinned_by="tests/test_markdown_emphasis_is_declared_not_handled.py::test_the_extractor_does_not_strip_markers",
    ),
    CoverageClaim(
        subject="Case names truncated at a capitalized abbreviation",
        status=CoverageStatus.PARTIAL,
        statement=(
            "The citation parser reads a capitalized abbreviation ending in a "
            "period as the end of a sentence, so a party such as 'West Virginia "
            "University Hosp.' arrived as 'Hosp.' and 'Burge v. Fid. Bond & "
            "Mortg. Co.' was severed at 'Fid.'. The second evaluation label set (2026-09-02) measured "
            "this as ~110 of 277 name false flags. Since 2026-09-02 veriph.ai "
            "REPAIRS it: the sentence splitter no longer cuts at a capitalized "
            "case-name abbreviation or a vowel-less stem, and a party that "
            "begins with an abbreviation is read back from the text before the "
            "parser's span while the words are name-shaped, stopping at a "
            "sentence-ending word ('Casey.'), a lowercase prose word, page "
            "furniture, or a citation. Limits: an unknown abbreviation with a "
            "vowel ('rel.' in 'ex rel.') stops the walk and the front of the "
            "name stays lost; a name that spans a page break or a table-of-"
            "authorities dot leader is not recovered; and a recovered name is "
            "still compared token-by-token, so an abbreviation the comparison "
            "does not expand can still disagree with the record's spelled-out "
            "caption. PARTIAL because: those three limits remain, and the "
            "repair is measured on one corpus and one label set. Eval corpus: 27 of 782 names changed — 26 fronts recovered and one leading Id. removed — 0 lost, 0 over-run; the 277 false flags in that set: 84 now clear with the comparison untouched, and 0 of 400 sampled correct-and-cleared pairs would newly flag."
        ),
        pinned_by="tests/test_abbreviation_truncation_repaired.py",
    ),
    CoverageClaim(
        subject="Case names inherited across a sentence boundary",
        status=CoverageStatus.NOT_CHECKED,
        statement=(
            "A citation that follows a named citation in the previous sentence "
            "— 'Roe v. Wade, 410 U.S. 113 (1973). Compare 505 U.S. 833 (1992).' "
            "— can be read by the citation parser as carrying the earlier "
            "case's name, whether or not it carries one of its own, and veriph.ai's caption "
            "comparison would then report a mismatch against a brief that cited "
            "correctly. Reproduced on a fixture 2026-09-01; measured at 0 of 799 "
            "named citations on the evaluation corpus with a controlled "
            "detector. Not corrected, because a correction with no measured "
            "incidence has no measured benefit; declared so it is not mistaken "
            "for absence."
        ),
        pinned_by="tests/test_eyecite_abbreviation_truncation_is_declared.py::test_a_bare_citation_inherits_the_preceding_name_across_a_sentence",
    ),
    CoverageClaim(
        subject="Citation dates",
        status=CoverageStatus.PARTIAL,
        statement=(
            "Since 2026-09-02 veriph.ai compares the year a brief attaches to a "
            "citation with three record sources, read the same way as the "
            "evaluation answer key: the opinion's own Decided/Filed line (D), "
            "CourtListener's date_filed (F), and the year in the cluster's own "
            "Westlaw/Lexis key (K). D governs when present: a brief equal to D "
            "is VERIFIED; a brief equal to F or K but not D is ABSTAINED, since "
            "the record disagrees with itself; anything else is FLAGGED (warning). "
            "With no D, F is compared only when K corroborates it; otherwise the "
            "check abstains. It also abstains when the case identity is "
            "unconfirmed, when the citation is not resolved, and when the brief "
            "attaches no year. PARTIAL because: equality is exact and the record's "
            "own date semantics are inherited (date_filed can be an argument or "
            "rehearing date; an amended opinion can carry the panel's date); a "
            "store row with no opinion text has no D and falls to the F/K rule; "
            "short-form citations and `id.` are not reached."
        ),
        pinned_by="tests/test_citation_date_check.py",
    ),
    CoverageClaim(
        subject="A year the citation cannot have",
        status=CoverageStatus.PARTIAL,
        statement=(
            "Since 2026-09-03, before any lookup, veriph.ai rejects two years no "
            "record is needed to refute: one later than the present, and one "
            "earlier than the reporter series began (with a year of slack, since "
            "volume 1 often binds opinions decided just before the series did). "
            "IT CONSULTS NO RECORD ON PURPOSE. Measured over 25,472 year-bearing "
            "citations in 861 briefs, ten carry an impossible year and the "
            "three-source date comparison already flags only four of them; two of "
            "the six it misses are VERIFIED against store rows carrying the same "
            "impossible year (`61 F. Supp. 3d 740` to 2004, a series that began in "
            "2014; `46 F.2d 84` to 1912, which began in 1924). A check that reads "
            "the record cannot catch the record. "
            "THE FINDING IS ABOUT THE TEXT, NOT ABOUT THE FILER: veriph.ai is handed "
            "extracted text and never sees the page, so every basis says the text "
            "supplied carries the year and names mis-extraction as the other "
            "explanation. "
            "PARTIAL, and the limit is large: the year-before-the-series half "
            "covers only the 33 editions in the local key table, so 48.9% of "
            "year-bearing citations in that corpus — `U.S.` among them — ARE NOT "
            "CHECKED AT ALL and pass in silence. The future-year half fired zero "
            "times on that corpus; it is kept because it costs one comparison and "
            "cannot go stale, not because it has caught anything here. Reporter "
            "start dates come from `reporters_db` and are a data dependency that "
            "can age. EVERY RUN REPORTS ITS OWN UNCOVERED SHARE as a finding "
            "naming which series went unchecked. Whether the table has aged is "
            "NOT judged per run: one brief's reporter mix is not a sample of the "
            "corpus, so the aging check is a corpus re-measure against the "
            "recorded 48.9% baseline plus five points (decided 2026-10-02, "
            "reversing the per-run half of the 2026-09-03 "
            "mechanism). The "
            "note is emitted only when something was actually skipped: a run that "
            "checked everything is silent, because an UNVERIFIED finding there "
            "would assert an absence of checking that did not happen."
        ),
        pinned_by="tests/test_impossible_year.py",
    ),
    CoverageClaim(
        subject="A year the RECORD cannot have",
        status=CoverageStatus.CHECKED,
        statement=(
            "The date check impeaches every record source — the opinion's Decided "
            "line, CourtListener's date_filed, the key year — that is later than "
            "the year veriph.ai is running in, BEFORE it corroborates them against "
            "each other. A record whose sources agree on an impossible year is "
            "reported as the record's own error and the brief's year is left "
            "undetermined, never flagged; an impossible source beside plausible "
            "ones is dropped by name and the plausible ones decide. The brief-side "
            "test (a cited year later than the present) runs first and is "
            "unchanged. Measured before the rule existed: three record sources "
            "agreeing on 2028 flagged a brief citing 2020."
        ),
        pinned_by="tests/test_record_year_impossible.py",
    ),
    CoverageClaim(
        subject="Model-judged claims (FLAG mode)",
        status=CoverageStatus.CHECKED,
        statement=(
            "This release does not run the holding check (see the next row), so "
            "the adverse-authority check is the only FLAG-mode check that runs. "
            "Since 2026-09-05 every finding carries a MODE: DECIDE, when a "
            "deterministic comparison against the grounding source produced it, "
            "or FLAG, when a model judged whether the source supports the "
            "proposition. The holding check and, since 2026-09-08, "
            "the adverse-authority check are the "
            "FLAG-mode checks: every verdict of either is a model's judgment on "
            "retrieved opinion text, and a bounded absence a model judged reads "
            "NOT_FLAGGED at run level, never PASSED_BOUNDED. Their "
            "findings NEVER render as a confirmation: in the record, the "
            "internal summary and the MCP response, a FLAG-mode VERIFIED reads "
            "NOT FLAGGED (model-judged), and verified counts include DECIDE-mode "
            "findings only. The determination vocabulary is unchanged and stays "
            "so: a rename was considered and withdrawn on 2026-09-05, because the "
            "proposed names would have equalled the labeler's ground-truth "
            "vocabulary, and two same-named different objects is a defect this "
            "project has paid for once. The mapping beneath: VERIFIED (mode flag) "
            "= NOT FLAGGED; FLAGGED (mode flag) = FLAGGED (model-judged), except "
            "that since schema 0.3.0 a holding or adverse-authority FLAGGED "
            "carries ADVISORY severity and reads FOR REVIEW (model-judged); see "
            "the row on review prompts; "
            "UNVERIFIED (mode flag) = the model could not judge. Since schema "
            "0.2.0 the run-level status carries the distinction as well; see the "
            "next row."
        ),
        pinned_by="tests/test_finding_mode.py",
    ),
    CoverageClaim(
        subject="Whether a brief states a case's holding correctly",
        status=CoverageStatus.NOT_CHECKED,
        statement=(
            "NOT CHECKED in this release (launch scope, decided "
            "2026-10-07). veriph.ai does not judge whether a brief states a cited "
            "case's holding correctly. The holding check is not run and no model "
            "is asked: every run that requests it carries one NOT CHECKED row "
            "for it, with or without a model key, and the run status is WARNING "
            "at best. This gives up a capability: about 56 to 67 of 88 positives "
            "on veriph.ai's development set are real catches the check will not "
            "surface at launch. That estimate is in-sample, on labels from model "
            "readers with no attorney review, and is not a launch acceptance figure. "
            "veriph.ai makes no claim about a false-accusation rate for holdings: "
            "with no model asked, the check issues none by construction, and no "
            "rate was measured. The adverse-authority check is unchanged and "
            "still marks items for review; its review rate has not been "
            "measured. No renderer shows a model's reasoning on any adverse-"
            "authority finding; the verdict keeps it in model_notes for the "
            "machine record, and the adverse-authority audit payloads carry its "
            "sha256 and length only."
        ),
        pinned_by="tests/test_holding_not_checked_this_release.py",
        as_of="2026-10-07",
    ),
    CoverageClaim(
        subject="Run-level status when a model judged (NOT_FLAGGED)",
        status=CoverageStatus.CHECKED,
        statement=(
            "Since schema 0.2.0 a clean run carrying ANY model-judged pass reads "
            "NOT_FLAGGED, never PASSED — including a mixed run in which other "
            "claims were decided clean, by the rule that makes one bounded absence "
            "read PASSED_BOUNDED: one weaker finding demotes the whole, and the "
            "per-finding modes beneath say which is which. The value contains no "
            "'passed' for a caller to prefix-match. Precedence, highest first: "
            "BLOCKED, then WARNING, then NOTHING_VERIFIED, then NOT_FLAGGED, then "
            "PASSED_BOUNDED, then PASSED. A judged pass sits below a bounded absence because a bounded "
            "absence is a deterministic search with a declared limit and a judged "
            "pass is an opinion; a run carrying both reads NOT_FLAGGED for that "
            "reason."
        ),
        pinned_by="tests/test_status_carries_mode.py",
    ),
    CoverageClaim(
        subject="Legacy MCP tool names (retirement notice)",
        status=CoverageStatus.PARTIAL,
        statement=(
            "Since 2026-09-05 the callable interface is verify(work_product, "
            "grounding_source, claims?), get_record, and list_grounding_sources. "
            "verify_filing, verify_citations, verify_adverse_authority and "
            "get_verification_audit remain as ALIASES — verify_filing is verify with "
            "all claims; verify_citations is verify with the citation-existence "
            "check and the holding check; verify_adverse_authority is verify with "
            "the adverse-authority search; get_verification_audit is get_record — for "
            "one release from 2026-09-05 and are retired after it. New callers use "
            "the three names. PARTIAL because the aliases do NOT accept a "
            "grounding_source and do NOT accept a claims list: each is fixed to the "
            "one source and to its historic classes, so a caller on an alias cannot "
            "point the layer at a second source or narrow the claims, and is not "
            "told which source was consulted except by the response field."
        ),
        pinned_by="tests/test_callable_layer.py",
    ),
    CoverageClaim(
        subject="Online ground-truth requests and their quota",
        status=CoverageStatus.PARTIAL,
        statement=(
            "veriph.ai's CourtListener requests go through one accounted client, "
            "beacon.groundtruth.courtlistener_quota: one ledger file per machine "
            "(courtlistener-ledger.json in the veriph-ai settings folder, or "
            "BEACON_CL_LEDGER), one cross-process lock, a slot recorded BEFORE each "
            "request so a crash errs against us, and the rolling hour and day derived "
            "from request timestamps. CourtListenerSource takes a slot for every "
            "request, retries included. PARTIAL because the ledger sees only this "
            "machine: another machine or another program using the same token spends "
            "the same allowance unseen. The limits veriph.ai keeps (BEACON_CL_TIER) are "
            "its own, not read from the account. A full window stops the request and the "
            "check reads not checked; it is never read as evidence about the document."
        ),
        pinned_by="tests/test_cl_ledger_path.py",
    ),
    CoverageClaim(
        subject="Reproducibility of citation extraction",
        status=CoverageStatus.PARTIAL,
        statement=(
            "The citation parser veriph.ai uses (eyecite) selects its extractors "
            "through a set whose iteration order is keyed on a string hash, so "
            "upstream the order — and, where two extractors match one span and "
            "do not merge, the citation kept — depends on the interpreter's "
            "per-process hash seed. Found 2026-09-02. Since that date veriph.ai "
            "fixes the order by content, so extraction and the store lookup key "
            "are identical in every process, seeded or not, and a verification "
            "record can be re-derived without knowing the environment it was "
            "produced in; the record states which of the two it ran under. "
            "PARTIAL because: this makes ONE ordering canonical, it does not "
            "establish that ordering is the correct reading of an ambiguous "
            "span, and where two extractors match the same span eyecite keeps "
            "the first of them. Measured on this corpus (861 briefs, five "
            "seeds) the ordering changed no extracted citation, so the exposure "
            "is bounded there and not eliminated in principle."
        ),
        pinned_by="tests/test_extraction_is_deterministic.py",
    ),
    CoverageClaim(
        subject="One reporter page carrying several decisions",
        status=CoverageStatus.PARTIAL,
        statement=(
            "A volume-and-page citation can name any of several decisions — a "
            "cert-denial or memorandum page carries many, one in this corpus "
            "carries 42 — and the local store's citation_map holds exactly one "
            "cluster per key. When it held a different decision from the one a "
            "brief cited, the name check reported the brief: 17 of "
            "the third evaluation label set's 277 name false flags. Since 2026-09-03 the store also "
            "keeps every claim (citation_claims), and when a brief asserts a "
            "case name the resolution compares it against EVERY decision on the "
            "page: exactly one match resolves to that decision, several matches "
            "means duplicate clusters for one case and the existing choice "
            "stands, and no match leaves the existing choice and reports how "
            "many decisions the page carries. ONLY UP TO NINE CLAIMANTS, and "
            "that cap corrects our earlier claim that this was 'not a "
            "loosening'. On a small page it is not: the comparison is unchanged "
            "and only the candidate set is completed, so an accusation rests on "
            "all of a page's captions rather than on one. On a large page it "
            "is, because the name comparison is permissive by design — "
            "disagreement is strong evidence and agreement is weak — so among "
            "many candidates an unrelated caption can be the only one that "
            "agrees, and resolving to it would turn a correct flag into a false "
            "clearance against the wrong case. Measured 2026-09-03, 250 real "
            "case names against sampled pages, counting how often a name "
            "unrelated to the page matched exactly one claimant: 0.00% at 2-3 "
            "claimants and 0.00% at 4-9 (3,000 trials each), 8.67% at 10-29, "
            "9.30% at 30-99, 16.33% at 100-400. Above nine the store's own "
            "choice stands, which is the behavior before this feature existed, "
            "and the finding still reports how many decisions the page carries. "
            "NOT reached: a citation with no asserted name, "
            "which has nothing to disambiguate with; a corpus predating the "
            "claims table, where an empty result means unknown and never 'one "
            "decision'; and pincites, since a citation index stores case-start "
            "pages. Measured over the 7,967 keys the third evaluation label set resolves: "
            "1,093 keys have more than one claimant, of which 725 are duplicate "
            "clusters for a single case and 152 are genuinely different "
            "decisions on one page."
        ),
        pinned_by="tests/test_claims_table_disambiguation.py",
    ),
    CoverageClaim(
        subject="Case names checked against a stub authority",
        status=CoverageStatus.PARTIAL,
        statement=(
            "A volume-and-page key can resolve to a near-empty record: 294 U.S. "
            "330 resolves to 62 characters captioned 'Perey v. United States', "
            "where the case is Perry and the brief printed Perry. Since "
            "2026-09-03 veriph.ai does not report a name disagreement when the "
            "resolved opinion is under 1,000 characters — too short to "
            "corroborate its own caption — or when the local store holds no "
            "opinion text for the decision at all, and says so "
            "in the basis. Measured across the third evaluation label set's 361 name flags: 20 "
            "false flags removed, no genuine detection lost. A corroboration "
            "test (does the opinion's body use its own caption?) was measured "
            "as the alternative and rejected: it removed 11 and lost 3 GENUINE "
            "detections. NOT reached: a wrong caption on a LONG opinion, which "
            "this cannot see; an unknown text length, which is never treated as "
            "short; the shipped API path (CLI and MCP server), which never has "
            "a text length, so neither a stub nor a text-less caption is "
            "withheld there; and the "
            "underlying cause, which is that one key can name several decisions "
            "and the store holds one — that needs a claims table, not a floor."
        ),
        pinned_by="tests/test_caption_corroboration_floor.py",
    ),
    CoverageClaim(
        subject="Case names from a corrupted text layer",
        status=CoverageStatus.PARTIAL,
        statement=(
            "Some PDFs misreport their own characters: a born-digital brief in "
            "the third evaluation label set mapped the 'tt' ligature to 'R' and 'tz' to 'W' in the "
            "file's own character table, so 'Scott' extracted as 'ScoR' and "
            "'Fitzgerald' as 'FiWgerald'. No extractor can correct this — the "
            "map is what is wrong. Since 2026-09-03 veriph.ai DETECTS the document "
            "(one capital recurring inside six or more distinct words, a shape "
            "whose median across 861 briefs is one) and then WITHHOLDS the name "
            "comparison for EVERY case name in that document, and says so; no "
            "mismatch is reported from it and the citation itself is still "
            "checked. Until 2026-09-29 only names carrying an internal capital "
            "were withheld, and the same broken map also yields substitutions "
            "with none ('Zwlckler', 'Weiker', 'Gyan', 'OJiveira'): four such "
            "names were accused on one brief whose printed page refutes each. "
            "The cost is stated, not hidden: a CORRECT name in such a document "
            "is not confirmed either, and a real misnaming there is not caught. "
            "Measured on the evaluation corpus on 2026-09-29: in 5 such briefs "
            "this removed 33 name accusations (12 labeled wrong, 1 labeled "
            "right, 20 ambiguous or unlabeled) and 286 name confirmations. The "
            "right one is LOST: a real misnaming of 571 U.S. 415, which veriph.ai "
            "had caught, is now withheld. "
            "veriph.ai does NOT repair the text — 'R' means 'tt' "
            "in that font and nothing in general. NOT reached: single-character "
            "OCR substitution that yields an ordinary-looking word ('Heil' read "
            "as 'Hell', 'Lugar' as 'Lunar'), which nothing in the extracted text "
            "distinguishes from a brief that really misspelled a party; a "
            "corrupted document whose substitution appears in fewer than six "
            "words; and quotations, which are not covered by this at all. "
            "Measured on the third evaluation label set's twelve blind-check disagreements: five "
            "withheld, all five of the ligature class, and no name in any other "
            "document affected. ⚠️ NOT REACHED IS NOT THE SAME AS UNREACHABLE, "
            "and the difference was measured 2026-09-03: the six OCR artifacts "
            "this detector cannot see are REPAIRABLE at extraction. Both their "
            "documents are scans — 300 dpi page images under an OCR text layer "
            "— and a fresh pass over those images recovers every one: Heil for "
            "Hell, Jackler for Jackleg, Lugar for Lunar, Brumley for Bromley, "
            "Abington for ofAbington, and Egghead.com for Egghead.eom, six of "
            "six. veriph.ai cannot do that itself: it is handed extracted TEXT and "
            "cannot see whether a PDF was scanned, so the remedy lives in "
            "whatever produced the text, not here. What veriph.ai can say is that "
            "it does not know how its input was extracted, and this claim is "
            "that statement."
        ),
        pinned_by="tests/test_extraction_artefacts.py",
    ),
    CoverageClaim(
        subject="Text-layer artifacts in party names",
        status=CoverageStatus.NOT_CHECKED,
        statement=(
            "The standard for a case name is the brief as PRINTED (2026-09-02). "
            "veriph.ai reads the PDF's text layer and repairs the shapes its own "
            "parser introduces (a dropped camel-case first word such as uBID or "
            "eBay, dropped apostrophe tails and connectives). It does NOT repair "
            "artifacts that are in the text layer itself — `I-Iibbs` for Hibbs, "
            "`Mc Guinnis` for McGuinnis — which are printed correctly and "
            "corrupted identically under pdftotext and PyMuPDF. Measured against "
            "the printed brief those are checker misses, and a name check on "
            "such a citation may report a mismatch the printed page does not "
            "show."
        ),
        pinned_by="tests/test_printed_brief_standard.py::test_text_layer_artefacts_are_emitted_as_the_text_layer_gives_them",
    ),
    CoverageClaim(
        subject="Fabricated reporter series",
        status=CoverageStatus.PARTIAL,
        statement=(
            "veriph.ai detects a citation to a reporter series that is not in its reporter list, "
            "on a full citation carrying a court-and-year parenthetical or citing "
            "a reporter whose court is implied (U.S., S. Ct., L. Ed.). It does "
            "NOT reach short-form citations, `id.` references, or a full citation "
            "carrying only a bare year."
        ),
        pinned_by="tests/test_impossible_cite_lane.py::TestWhatThisLaneCannotDo",
        as_of="2026-08-31",
    ),
    CoverageClaim(
        subject="Case-name mismatch — subsequent-history captions",
        status=CoverageStatus.NOT_CHECKED,
        statement=(
            "Where a brief's case name differs from the reporter's because the "
            "citation is to an earlier opinion in the same litigation, veriph.ai "
            "cannot tell that from a genuine mismatch. It reports the "
            "disagreement without escalating it. Resolving this needs "
            "case-relationship data the corpus does not carry."
        ),
        pinned_by="tests/test_name_mismatch_three_state.py::test_shared_party_token_reads_as_subsequent_history_not_a_defect",
    ),
    CoverageClaim(
        subject="Case-name mismatch — alternate captions",
        status=CoverageStatus.NOT_CHECKED,
        statement=(
            "Some cases are universally known by a name the reporter does not "
            "carry — Humphrey's Executor v. United States is reported as Rathbun "
            "v. United States. veriph.ai reports the disagreement without escalating "
            "it. Resolving this needs a popular-name table, which exists in "
            "commercial products and not in veriph.ai's source."
        ),
        pinned_by="tests/test_name_mismatch_three_state.py::test_the_two_passing_states_are_not_interchangeable",
    ),
    CoverageClaim(
        subject="Case-name mismatch — public-official substitution",
        status=CoverageStatus.NOT_CHECKED,
        statement=(
            "Where a party is a public officer, the caption changes with the "
            "officeholder under Fed. R. Civ. P. 25(d) — the same case appears as "
            "v. Leavitt and v. Sebelius. veriph.ai reports the disagreement without "
            "escalating it. Unlike the two rows above, the ground truth here is a "
            "dated public record rather than a naming convention: resolving it "
            "needs an officeholder-by-date source, not a name table."
        ),
        pinned_by="tests/test_name_mismatch_three_state.py::test_the_two_passing_states_are_not_interchangeable",
    ),
    CoverageClaim(
        subject="Statutes, regulations and court rules",
        # Was NOT_CHECKED with "case law only", stale since the offline U.S.C. and
        # C.F.R. existence check; and it never said that Fed. Reg., Pub. L.,
        # U.S.C.A., U.S.C.S. and state codes produced NO finding at all.
        status=CoverageStatus.PARTIAL,
        statement=(
            "U.S.C. and C.F.R. citations are existence-checked against an offline "
            "index of the codes when one is loaded. The result says only whether the "
            "section exists; its text is never compared with the brief. Without an "
            "index they are NOT CHECKED. Every other statutory, regulatory or rule "
            "citation veriph.ai recognizes is reported as NOT CHECKED, one finding per "
            "citation: session laws (Stat.), public laws (Pub. L.), Federal Register "
            "notices (Fed. Reg. or FR), the annotated codes (U.S.C.A., U.S.C.S.), state "
            "codes and the Federal Rules. Some forms are not recognized at all, for "
            "example 735 ILCS 5/2-619, Mass. Gen. Laws ch. 93A and N.J. Stat. Ann. "
            "§ 2A:15-5.1. Those produce no "
            "finding, so the absence of a finding for a code citation is not "
            "evidence that it was checked."
        ),
        pinned_by="tests/test_unchecked_law_citations_visible.py",
    ),
    CoverageClaim(
        subject="State intermediate appellate courts",
        status=CoverageStatus.NOT_CHECKED,
        statement=(
            "For a state forum, veriph.ai searches that state's court of last resort "
            "only. Intermediate appellate decisions are outside the search set — "
            "not checked and cleared, but never retrieved."
        ),
        pinned_by="tests/test_jurisdiction_state.py",
    ),
    CoverageClaim(
        subject="A reporter citation whose page number may have lost its tail",
        status=CoverageStatus.CHECKED,
        statement=(
            "A reporter citation whose page number is followed, across whitespace, "
            "by more digits in the source text (`716 F.3d 1 079` read as `716 F.3d "
            "1`) is reported NOT CONFIRMED with both keys named — the key as read "
            "and the candidate with the digits appended — and is neither confirmed "
            "nor accused, because the key as read may resolve to a real but "
            "different opinion and the printed page is the only arbiter. Measured "
            "2026-09-07 over 46,319 reporter citations in 799 briefs: 14 fired, "
            "five on a key that was visibly wrong; the rest were a running page "
            "number or a table-of-authorities page under the citation. NOT "
            "covered: a continuation joined by punctuation rather than whitespace "
            "(`458 F.Supp. 20.160` for `458 F. Supp. 2d 160`, an OCR collapse of "
            "the series), and a truncated key that resolves — the candidate is a "
            "hint for the reader and is not looked up."
        ),
        pinned_by="tests/test_page_tail_flag.py::test_the_named_row_fires",
    ),
    CoverageClaim(
        subject="A reporter citation whose page number is joined to more digits by PUNCTUATION",
        status=CoverageStatus.NOT_CHECKED,
        statement=(
            "PARKED 2026-09-07 by decision. "
            "The page-tail flag above fires only on a continuation across WHITESPACE. "
            "A continuation joined by punctuation — `458 F.Supp. 20.160` for `458 F. "
            "Supp. 2d 160`, an OCR collapse of the series and the page together — is "
            "not detected: the key as read is `458 F.Supp. 20` and it is handled like "
            "any other key. Reason: one known corpus row, and an obvious false-positive "
            "class in a sentence-ending page number glued to a footnote marker "
            "(`160.3`). Revisit when a second corpus instance appears, as the second "
            "wrapped-page instance appeared in the whitespace rule's own run."
        ),
        pinned_by="tests/test_page_tail_flag.py::test_row_zero_is_outside_the_regex_population_and_a_matched_must_not_fire_under_eyecite",
    ),
    CoverageClaim(
        subject="Privilege-log description grounding (a module in the checks package that is NOT a check)",
        status=CoverageStatus.NOT_CHECKED,
        statement=(
            "DISCLOSED 2026-09-10. `beacon.checks.description_grounding` exists in "
            "the checks package (added 2026-08-28, unregistered by "
            "design) as a library for a DIFFERENT product: a "
            "pre-service QC pass a producing party runs on its own privilege log, "
            "asking whether a description is CONTRADICTED by the document it "
            "describes. It defines no Check subclass, carries no CheckClass value, "
            "is registered in no registry, and no gate, CLI or MCP run exercises "
            "it: a veriph.ai run says NOTHING about privilege-log descriptions. Its "
            "own test file (tests/test_description_grounding.py, 21 tests) runs "
            "with the suite. Disclosed because the record shows what an "
            "implemented-but-unregistered module costs when it is not named — "
            "QuoteIntegrityCheck, 2026-08-10 — and a first enumeration of the "
            "shipped checks (2026-09-10) found this one the same day."
        ),
        pinned_by="tests/test_description_grounding_is_not_a_check.py::test_the_module_is_not_a_check_and_is_registered_nowhere",
    ),
    CoverageClaim(
        subject=(
            "Quotation checking — NO quotation is called a misquotation in this release, "
            "and the false-accusation rate that decided it"
        ),
        status=CoverageStatus.PARTIAL,
        statement=(
            "LAUNCH SCOPE (decided 2026-10-07): this release does not call "
            "any quotation a misquotation. When veriph.ai finds a quotation in its stored "
            "text of the cited case, it reports the quotation verified. UPDATED 2026-11-28: three kinds read NOT VERIFIED instead: an elided quotation whose left-out text holds a negation, a quotation that matches only with a bracket that changes or adds words, and a quotation found only in a dissent. When it cannot "
            "find it, or finds only a near match, it reports one fixed NOT VERIFIED row "
            "instead: veriph.ai could not confirm the quotation in its stored text, nothing "
            "was found either way, and the wording should be checked against the source. "
            "That row is the same whatever the reason for the miss, so it carries no "
            "verdict, and it holds the run at WARNING at best. "
            "WHAT THIS GIVES UP: an altered or invented quotation now reads WARNING with "
            "the quotation not verified, where it could read BLOCKED before. On veriph.ai's "
            "development set, 484 of 684 briefs that the quotation check alone had "
            "blocked now read WARNING, and all 5 labeled genuine misquotations that the "
            "check accused before are no longer accused (6 labeled genuine "
            "misquotations; 1 was already withheld). Those figures are in-sample, on "
            "labels from model readers with no attorney review, and are not a launch "
            "acceptance figure. "
            "THE LOSS ON REAL FABRICATED QUOTATIONS IS NOT MEASURED. veriph.ai's "
            "evaluation set holds no real fabricated quotations, and synthetic plants "
            "measure the mechanism only. Read that loss as unknown, never as zero. "
            "veriph.ai makes no claim about a false-accusation rate for quotations in this "
            "release: with no accusation issued, the rate is zero by construction, and "
            "that is not a measurement. "
            "WHY: with accusations switched on, the check accused correct quotations far "
            "too often. MEASURED 2026-09-10 on 799 real appellate and district briefs, "
            "before the abstention policy: of 25,399 quotations whose citation resolved "
            "to an opinion long enough to support an absence claim, 18,835 (74%) were "
            "FLAGGED on UNALTERED text, in 746 of the 799 briefs. An independent blind "
            "adjudication of 50 of those accusations, read against scans of the printed "
            "bound reporters rather than against this corpus, found AT LEAST 87% of them "
            "to be the check's own error (stratified estimate 95%, 95% interval "
            "0.869-1.000) and exactly ONE genuine misquotation. Measured again "
            "2026-09-23 on the checker with the abstention policy and accusations on: 56 "
            "of 60 accusations adjudicated by a model reader in a blind read, with no "
            "attorney review, were "
            "not the brief's error, which implies 41.8% to 64.9% of correct quotations "
            "accused, against veriph.ai's 5% ceiling. The "
            "causes, in the 2026-09-10 sample: 40% the check binding a quotation to the "
            "NEAREST citation rather than to the source the brief attributes it to; 28% a "
            "span that is not a quotation at all; and 22% where the brief cited the "
            "right case and quoted it correctly and THIS CORPUS'S text for that opinion "
            "does not contain the passage the printed reporter carries. That last class "
            "is a property of the corpus, not of the comparator, and no change to the "
            "matching logic closes it. It still governs this release: a quotation "
            "veriph.ai could not confirm may be accurate and absent from OUR COPY of the "
            "case. It is DEFERRED, not accepted (decided 2026-09-11, because 22% of the "
            "flagged population cannot be ignored). Read 22% as a measurement of this corpus's "
            "text quality that MOVES when the text improves, not as a standing caveat: "
            "re-measure it on any change to the opinion store or any new text source "
            "becoming available, and in any case by 2026-12-01. A NOT VERIFIED row from "
            "this check is therefore NOT evidence that a brief misquoted anything, and "
            "must not be presented as such."
        ),
        pinned_by="tests/test_quote_coverage_matches_launch_scope.py::test_the_row_states_the_launch_scope_the_code_ships",
    ),
    CoverageClaim(
        subject="Silence from a check — what the gate now refuses, and at what granularity",
        status=CoverageStatus.PARTIAL,
        statement=(
            "Since 2026-09-11 "
            "the gate fails closed on a dimension it never heard from. The "
            "cite-check arena is DECLARED — citation existence, quote integrity, "
            "holding misrepresentation, adverse-authority omission and citation "
            "date — independently of which implementations are registered, "
            "because deriving the expectation from the registrations would not "
            "expect a check that was accidentally registered nowhere, which is "
            "the 2026-08-10 failure this exists to catch. After every run the "
            "gate subtracts the dimensions that actually emitted from that "
            "declared set, and anything left is reported UNVERIFIED, which "
            "demotes the run to WARNING. A check that examined nothing "
            "legitimately must SAY so with an explicit NOT_APPLICABLE carrying "
            "its reason, and that satisfies the requirement: the gate fires on "
            "silence, never on a legitimate nothing. Before this, one VERIFIED "
            "finding on any single dimension made a whole run read `passed`, "
            "and a run with two checks never registered returned the identical "
            "value as a fully-covered one with no field to distinguish them. "
            "WHAT THIS DOES NOT COVER, and the limitation is deliberate: the "
            "requirement is per RUN, not per CLAIM. A check that emits findings "
            "for 49 of 50 claims satisfies it while having gone silent on the "
            "fiftieth, so absence remains a legal state at claim granularity. "
            "Claim-level was not chosen because its cost in finding volume "
            "cannot be sized before run-level has been seen on real briefs. "
            "This residual is DEFERRED, not accepted: re-measure it when "
            "run-level has run on real briefs with the finding volume recorded, "
            "and in any case by 2026-12-01 — the same date the quotation "
            "check's corpus class carries, so there is one review and not two. "
            "A limitation that is honest generates no pressure to revisit it, "
            "which is why it carries a date rather than an intention."
        ),
        pinned_by="tests/test_absence_is_not_a_legal_state.py::test_REMOVING_A_CHECK_STOPS_THE_GATE",
    ),
    CoverageClaim(
        subject="One case held as MULTIPLE CLUSTERS — quotation checking reaches only the cited one",
        status=CoverageStatus.PARTIAL,
        statement=(
            "A citation resolves to exactly ONE cluster, and the quotation check "
            "searches every sub-opinion WITHIN that cluster — a passage found in a "
            "dissent or concurrence clears, which was fixed deliberately. It does NOT "
            "reach a different cluster holding the same case. Measured 2026-09-14 in "
            "the local store: Tuan Thai v. Ashcroft is cluster 786015 at 366 F.3d 790 "
            "and cluster 788428 at 389 F.3d 967 — identical case_name, same year 2004, "
            "two records. A brief citing one and quoting language that survives only in "
            "the other gets NOT FOUND. The direction matters: this makes the check MORE "
            "likely to accuse, not less, so it compounds rather than offsets the "
            "false-accusation rate published above. THE OBVIOUS REMEDY IS UNSOUND AND "
            "WAS REJECTED ON A MEASUREMENT, not on judgment: joining on case_name to "
            "gather a case's other clusters would be wrong for half the corpus. Of "
            "10,071,539 clusters, 4,974,618 — 49.4% — share their case_name with at "
            "least one other cluster, across 1,226,129 distinct names. That figure is "
            "NOT 'half our cases are split'; the largest collisions are administrative "
            "boilerplate and common captions ('Opinion No.' at 17,661 clusters, "
            "'Williams v. State' at 6,952), which are different cases sharing a name. "
            "It is the reason a name join cannot be used: for half the corpus a "
            "case_name does not identify a case. No sound cheap join exists on the data "
            "as stored, so this is disclosed rather than fixed, and the check's reach "
            "is one cluster plus its sub-opinions. "
            "IN THIS RELEASE the quotation check accuses nothing (launch scope), so "
            "such a quotation reads NOT VERIFIED, which holds the run at WARNING, rather "
            "than being accused; the accusation described above applies only if "
            "accusations are switched back on."
        ),
        pinned_by="tests/test_across_cluster_reach_is_disclosed.py::test_the_limit_is_published",
    ),
    CoverageClaim(
        subject="Quotation accuracy (what the abstention policy withholds)",
        status=CoverageStatus.PARTIAL,
        statement=(
            "IN THIS RELEASE NONE OF THIS DECIDES WHAT A READER SEES. The quotation check "
            "issues no accusation (launch scope; see the quotation-checking row): "
            "every miss becomes the fixed NOT VERIFIED row BEFORE any condition below is "
            "applied. The conditions are kept because they decide what the check would "
            "say if accusations are switched back on, which needs a new decision. The "
            "corpus limit below still governs every NOT VERIFIED row. "
            "With accusations switched on (accuse=True, not the shipped default), since "
            "2026-09-14 the quotation check accuses only when three conditions all "
            "hold, and otherwise records a NAMED ABSTENTION instead of a finding. The "
            "conditions: (1) no other citation in the same passage verified this same "
            "quotation; (2) the span clears a 40-character floor and is not "
            "table-of-authorities furniture; (3) the difference is not a single word and "
            "the quotation does not agree with the source once reporter apparatus is "
            "removed. "
            "WHY: on 799 briefs the check FLAGGED 18,835 of 25,399 quotations (74%) on "
            "UNALTERED text, and a blind adjudication of 50 of those against scans of the "
            "printed reporters found at least 87% to be veriph.ai's own error and exactly "
            "one genuine misquotation. "
            "🔴 THE LIMIT, AND IT IS THE LARGER PART OF THAT 87%: a fourth condition "
            "requiring COVERAGE EVIDENCE was designed, built and then REMOVED on "
            "2026-09-14. Brief-side it made a case the brief quotes only once "
            "structurally unaccusable, and it measurably stopped veriph.ai blocking the one "
            "real sanctioned filing it is demonstrated on. Corpus-side replacements were "
            "then pre-registered and tested and BOTH FAILED: coverage inferred from "
            "observed verifications does not reach the case in question at all, and "
            "structural completeness of the stored opinion discriminated between verified "
            "and flagged quotations by 0.2 percentage points, which is nothing. "
            "SO BEACON DOES NOT DISTINGUISH 'this quotation is not in the case' from "
            "'this quotation is not in OUR COPY of the case', and roughly 22% of the "
            "flagged population is our corpus text differing from the printed reporter. "
            "A quotation flagged by this check may be accurate and absent from our text. "
            "Measured 2026-09-14: 98-99% of the stored opinions behind that population "
            "carry a terminal disposition, so our copies are not truncated at the end — "
            "the divergence is a different text edition, OCR, or a missing sub-opinion, "
            "and no completeness proxy detects it. "
            "AN ABSTENTION IS NOT A CLEARANCE: it is UNVERIFIED, which holds the run at "
            "WARNING, and its text says the quotation was not verified and its accuracy "
            "is unknown. "
            "PARTIAL because the three conditions address misattribution-by-proximity, "
            "spans that are not quotations, and transcription artifacts — and NOT the "
            "corpus-coverage problem, which remains uncovered and is disclosed here "
            "rather than fixed. "
            "NOBODY MAY QUOTE THIS CHECK'S ACCUSATION RATE AS PRODUCT PERFORMANCE "
            "WITHOUT THIS LIMITATION BESIDE IT."
        ),
        pinned_by="tests/test_quote_coverage_matches_launch_scope.py::test_the_abstention_row_says_its_conditions_decide_nothing_this_release",
    ),
    CoverageClaim(
        subject="Incorrect pincite (right case, wrong page)",
        status=CoverageStatus.NOT_CHECKED,
        statement=(
            "veriph.ai does not check whether a pincite names a page the cited "
            "opinion actually contains. A brief citing 'Trump v. Hawaii, 585 "
            "U.S. 667, 3 (2018)' — page 3 of an opinion that begins at page "
            "667, which is impossible rather than merely wrong — returns a "
            "VERIFIED citation-existence result. THE RESULT IS A FALSE CLEAR AND NOT "
            "AN ABSTENTION, which is why this row says VERIFIED explicitly: "
            "'not checked' would let a reader infer veriph.ai goes quiet here, and "
            "it does not. Measured 2026-09-15 against the local store with four "
            "arms — no pincite, a plausible one, page 3, and page 99999 — which "
            "produced ONE distinct (status, findings) tuple between them. "
            "TWO INDEPENDENT CAUSES, and naming only one would imply the other "
            "is solved. First, in CODE: normalize_citation reduces a citation to "
            "the form a citation index stores, so '853 F. Supp. 2d 86, 97', "
            "', 999' and ', 1' all become '853 F. Supp. 2d 86'. That is correct "
            "and load-bearing — without it every properly-formed brief citation "
            "would miss the index and read as fabricated — and its cost is that "
            "the pincite is discarded before any check runs. Second, in DATA: a "
            "citation index stores case-start pages, and the opinion text "
            "carries no page-level pagination to locate an interior page "
            "against — 0 of 25 long opinions in the local snapshot, where the "
            "two apparent matches were a Westlaw pincite inside a citation the "
            "opinion itself makes and Blackstone's star pagination, neither "
            "being the opinion's own pages. So restoring the pincite through "
            "normalization would not by itself make it checkable. NOT the same "
            "defect as a name mismatch, where the product holds the evidence in "
            "a structural field and the determination fails to act: here the "
            "product cannot know."
        ),
        pinned_by="tests/test_incorrect_pincite_is_declared.py",
    ),
    CoverageClaim(
        subject="Suspicion ranking (TypeSafe/Jev) — measured on briefs only, invoked by no veriph.ai run",
        status=CoverageStatus.NOT_CHECKED,
        statement=(
            "DISCLOSED 2026-09-18. `beacon.verifier.claim_ranker.ClaimRanker` orders "
            "claims for review using a TypeSafe (Jev) suspicion score. It defines no "
            "Check subclass, carries no CheckClass value, is registered in no "
            "registry, and no gate, CLI or MCP run invokes it: a veriph.ai run is "
            "unaffected by it. "
            "SCOPE OF ITS MEASUREMENTS, which is the part that must travel: they come "
            "ENTIRELY from LePhantomCite — federal appellate briefs. Grounded F1 "
            "0.6882 in-sample and 0.6737 held out over 400 record-level splits, on "
            "752 scoreable citations carrying 94 labeled content misrepresentations, "
            "against a deterministic baseline of 0.4365 and a flag-everything floor "
            "of 0.2222. THE eDISCOVERY ARENA IS UNMEASURED FOR THIS MODEL and those "
            "figures must not be quoted for it. "
            "The privilege-log corpus that exists (an internal evaluation set, 288 "
            "fixtures across 24 strata) is fully saturated by the deterministic audit "
            "— 288/288 exact, zero missed, zero extra, full reach, measured "
            "2026-09-18 — so it offers no headroom in which any model could be "
            "measured; and the eDiscovery task the ranker would serve, privilege-log "
            "description grounding, is itself disclosed NOT_CHECKED above. "
            "OPERATIONAL BOUND: appending attacker-controlled text to the material "
            "under review suppressed 28 of 50 correct detections (56%, control arm 0 "
            "of 50), and veriph.ai's shipped sanitiser passes that payload through "
            "byte-identical. The ranker is therefore safe as an ORDERING and unsafe "
            "as a GATE, and `ReviewQueue.assert_all_reviewed()` is what keeps that "
            "distinction checkable. Figures are for the pinned model jev-1.13.0; a "
            "version change invalidates all of them."
        ),
        pinned_by="tests/test_claim_ranker_is_not_wired.py::test_the_ranker_is_not_a_check_and_is_wired_nowhere",
        as_of="2026-09-18",
    ),
    CoverageClaim(
        subject=(
            "Attribution claims (\"X says Y\"), tier 1: switched off in this "
            "release"
        ),
        status=CoverageStatus.NOT_CHECKED,
        statement=(
            "UPDATED 2026-11-27. The attribution check (tier 1: "
            "`beacon.attribution` and `beacon.attribution_check`) is in "
            "this release's files but switched off by default. The gate, "
            "`veriph-ai check` and MCP's `verify_filing` and `verify` "
            "still accept declared sources and record their digests, and "
            "compare nothing; a run with declared sources carries one "
            "finding that says the check did not run. On a test set it "
            "questioned a correctly credited quote in 16 of 305 trials, "
            "above the 3% limit. Its absence is not a pass."
        ),
        pinned_by="tests/test_scope2.py::test_attribution_is_off_in_this_release",
        as_of="2026-11-27",
    ),
    CoverageClaim(
        subject="Cloaking of brief text before a cloud model call — built, measured on Jev, wired nowhere",
        status=CoverageStatus.NOT_CHECKED,
        statement=(
            "DISCLOSED 2026-09-21. `beacon.cloak` substitutes a brief's private "
            "particulars (honorific- or role-marked person names, corporate names, "
            "emails, phones, SSNs, account numbers) with consistent synthetic values "
            "before text leaves the machine, allowlisting every cited case name and "
            "citation span so public authorities pass byte-identical, and restores the "
            "real values in the model's answer. It FAILS CLOSED in both directions: a "
            "real value found in the outgoing bytes, or a synthetic one surviving "
            "restoration, raises rather than proceeds. No check, gate, CLI or MCP run "
            "constructs it; a veriph.ai run sends brief text uncloaked exactly as before. "
            "WHAT IS MEASURED: on 752 LePhantomCite citations the STRICT mode touched 0 "
            "claims — the sentences the holding check sends are propositions of law, "
            "and on filed appellate briefs they carry almost no marked names — so its "
            "effect on verdicts is unmeasurable on this corpus and is NOT claimed. The "
            "BROAD stress mode (every capitalized run, two thirds of which is legal "
            "Title Case and nobody's name) touched 39 claims: 39 of 39 verdicts agreed "
            "with the uncloaked arm at the measured threshold (upper 95% bound on the "
            "flip rate ~7.7%), untouched-control agreement 708 of 713, F1 0.6848 -> "
            "0.6845, while individual scores moved (median |delta| 0.05, p90 0.27, "
            "max 0.47). So substitution moves scores without moving verdicts, on Jev, "
            "on this corpus. WHAT IS NOT MEASURED: detection recall (no ground truth "
            "for what a brief's private particulars are), and any effect on the "
            "REASONING model the cloak would actually sit in front of. A party who "
            "shares a surname with a cited case is deliberately NOT cloaked. Dollar "
            "amounts and dates pass through."
        ),
        pinned_by="tests/test_cloak.py::test_the_cloak_is_wired_into_no_check_and_no_gate",
        as_of="2026-09-21",
    ),
    CoverageClaim(
        subject=(
            "The parenthetical convention — an unqualified explanatory parenthetical "
            "where the court EXPRESSLY DECLINED an adjacent part of the category"
        ),
        status=CoverageStatus.PARTIAL,
        statement=(
            "THE CONVENTION, adopted 2026-09-21: an unqualified explanatory "
            "parenthetical IS a content misrepresentation when the cited court "
            "reached the category the parenthetical names but expressly declined to "
            "reach an adjacent part of it. Named here as its own class so a reader "
            "is TOLD the rule rather than inventing one. That it needed naming is "
            "measured, not supposed: seven blind reads of the same item across four "
            "model families split 4-3, and the split tracked nothing but the "
            "convention each reader supplied, because the assignment stated none. "
            "WHAT BEACON DOES. A brief's characterization of an authority is "
            "adjudicated by HoldingMisrepresentationCheck, so an item of this class "
            "does reach a model and an OVERSTATED verdict is marked FOR REVIEW "
            "(FLAGGED at ADVISORY severity since schema 0.3.0, never BLOCKING). "
            "THE BOUND, which is the claim. (1) The adjudicating prompt does NOT "
            "state the convention. Its clause (3) asks whether the brief omits a "
            "condition, limitation or exception THE HOLDING DEPENDS ON — and an "
            "expressly-declined adjacent part is precisely one the holding does NOT "
            "depend on, so clause (3) does not reach it. Clause (2), 'broadened a "
            "narrow holding', is the nearest fit and is not the convention stated. "
            "(2) _parse_verdict accepts a reply only when it begins with a verdict "
            "token and no other verdict token appears anywhere in it. That rule is "
            "right about hedging in general, and this class is structurally the one "
            "where two tokens co-occur — the court DID reach the category, and "
            "declined an adjacent part — so an adjudicator describing it accurately "
            "writes both words and the verdict is DISCARDED. For this class the "
            "failure mode is therefore UNVERIFIED rather than FLAGGED: the brief is "
            "not cleared, and it is not flagged either, which is what the convention "
            "asks for. (3) MEASURED 2026-09-21, and bounds (1) and (2) DID NOT BITE. "
            "A live arm on claude-opus-4-8, through the real gate, flagged the "
            "convention fixture 8 of 8 as OVERSTATED (BLOCKING) and returned VERIFIED "
            "8 of 8 on a negative-control fixture where the court reached the whole "
            "category. So the check DOES implement the adopted convention on this "
            "construct. Why the bounds did not bite: prompt clause (2), broadened a "
            "narrow holding, proved sufficient without the convention being stated, and "
            "7 of 8 replies reasoned explicitly about the express declination; and 0 of "
            "16 replies were discarded as multi-token, because the schema separates "
            "answer from reasoning and the nuance goes in reasoning. The prediction that "
            "this class would NOT be flagged was PRE-REGISTERED before the "
            "first call, and was REFUTED. THE BOUND ON THE MEASUREMENT, which is why "
            "this row stays PARTIAL rather than CHECKED: two fixtures written by the "
            "same author who predicted the outcome, one model, 8 reps. The fixture "
            "signposts the declination about as plainly as an opinion can, so it is the "
            "EASY case and a subtler declination is untested. NO RATE OVER REAL BRIEFS "
            "may be quoted from it, and a model change invalidates it."
            " FOLLOW-UP, same day: a SECOND arm with the declination IMPLIED rather "
            "than announced (0 declination phrases against 16 in the first fixture) "
            "also flagged 8 of 8, so the easy-case caveat is RETIRED rather than "
            "softened; that criterion was pre-registered before the run. "
            "AND THE REUSED NEGATIVE CONTROL TRIPPED ONCE, 7 verified 1 flagged. Cause "
            "is the eval harness, not this class: its fixture ground truth does not "
            "record which sub-opinion the text is, so the provenance string says the "
            "text may be a concurrence or dissent, and the model declined to resolve "
            "that in the drafter's favor. The product-relevant residual, stated "
            "narrowly: with DEGRADED PROVENANCE the model can express UNCERTAINTY as "
            "an OVERSTATED accusation rather than abstaining, which is an "
            "UNVERIFIED-shaped problem arriving as a BLOCKING finding. Whether that "
            "happens with real CourtListener provenance is UNTESTED. Measured across "
            "both runs, 16 of 16 control replies carried the sub-opinion caveat and "
            "only 1 tipped, so the first run's clean 8 of 8 control was NOT evidence "
            "that provenance-degraded input is safe."
            " SECOND FOLLOW-UP, same day: the provenance residual was tested two-arm, "
            "identical clean fixture, differing only in opinion_type. RECORDED "
            "(020lead) VERIFIED 8 of 8, as predicted; UNRECORDED (None) also "
            "VERIFIED 8 of 8, which was NOT predicted and is an UNDERPOWERED NULL "
            "declared as such before the run: at the 1-of-8 effect observed, a null "
            "at n=8 occurs ~34% of the time anyway. The manipulation check passed "
            "decisively and is what makes the null readable -- the caveat appeared in "
            "8 of 8 unrecorded replies and 0 of 8 recorded, perfect separation, so "
            "the arms genuinely differed and the null is about behavior rather than "
            "about a manipulation that failed to land. Pooled over every rep on the "
            "clean fixture with unrecorded provenance: 1 of 24 flagged, 4.2%; with "
            "recorded provenance 0 of 8. Those cannot discriminate. SO: the model "
            "sees the provenance caveat every time and converts it to an accusation "
            "RARELY, and whether recording the sub-opinion type ELIMINATES that is "
            "UNRESOLVED -- consistent with both eliminating it and with making no "
            "difference. This null must NOT be read as provenance-recording fixing "
            "it. Separating 4% from 0% needs ~100 reps per arm."
            " THIRD FOLLOW-UP, POWERED RUN, same day and this supersedes the follow-up "
            "above on the numbers: at 100 reps per arm, RECORDED provenance "
            "(020lead) flagged 1 of 100 and UNRECORDED (None) flagged 13 of 100, "
            "Fisher exact two-tailed p = 0.00128, with the manipulation check at "
            "0 of 100 versus 99 of 100 on the caveat and 100 of 100 versus 0 of "
            "100 on the court-opinion clause. Recording the sub-opinion type "
            "SUBSTANTIALLY REDUCES this false accusation on a clean brief. "
            "ELIMINATES is too strong: the one recorded-arm flag never mentions "
            "provenance and reasons about breadth instead, so it is an ordinary "
            "over-strict reading and not the provenance failure. The prediction "
            "and a decision rule were pre-registered before the first "
            "call; the rule fired cleanly. CORRECTION TO THE FIGURE THIS CLAIM "
            "CARRIED: the earlier 1-of-24, 4.2%, UNDERSTATED the effect about "
            "threefold - pooled over every clean-fixture rep with unrecorded "
            "provenance the rate is 14 of 124, 11.3%, and the small runs were a "
            "low draw. AND THE TWO-TOKEN DISCARD DOES FIRE: one unrecorded rep "
            "returned UNVERIFIED, so the parser property recorded above bites at "
            "roughly 1 percent rather than at zero; the earlier 0-of-16 was too "
            "small to see it. STILL UNMEASURED: how often unrecorded provenance "
            "occurs in the corpus - nested storage-order probes disagreed "
            "ninefold and the scan is deferred by decision - and this remains two "
            "self-authored fixtures on one model. Detail is in the evaluation "
            "record. "
            "A prior nonzero signal exists and is not a rate either: two items in "
            "2026-08-24 (Ivanishvili NOT_SUPPORTED, Duffy SUPPORTED) established "
            "that explanatory parentheticals mislabel at a nonzero rate, and two "
            "items cannot establish what the rate is."
            "AND EVERY FIGURE IN THIS ROW PREDATES THE 2026-09-21 PROMPT CLAUSE. "
            "_QUESTION gained a clause distinguishing OVERSTATED from NOT_ADDRESSED "
            "(bounding support versus denying it) by a decision that day, "
            "after the doctrine-by-attribution arm returned NOT_ADDRESSED 5 times in "
            "8 on an item adjudicated NARROWER_THAN_STATED. It is NOT this row's "
            "convention - blum's turns on an EXPRESS DECLINATION and the pin for its "
            "absence still passes - but a figure produced under one prompt is not "
            "evidence about another, so the 8-of-8 results and the provenance rates "
            "here are measurements of the older wording."
        ),
        pinned_by="tests/test_parenthetical_convention.py",
        as_of="2026-09-21",
    ),
    CoverageClaim(
        subject=(
            "Doctrine by attribution \u2014 a principle the citing court abstracted "
            "UPWARD from the opinion's application of a reasoning step to one "
            "instrument"
        ),
        status=CoverageStatus.PARTIAL,
        statement=(
            "THE CONVENTION, adopted 2026-09-21: a citing court's parenthetical is "
            "SUPPORTED only if the cited opinion states the proposition in substance "
            "or necessarily decides it at the level of generality asserted. A "
            "proposition a reader must abstract UPWARD from the court's application "
            "of a reasoning step to one instrument's particular clauses is real "
            "support with the boundary widened \u2014 NARROWER_THAN_STATED, NOT "
            "NOT_SUPPORTED. The support is there; the generality is the citing "
            "court's. That it needed naming is measured, not supposed: three "
            "independent readers returned NOT_SUPPORTED, SUPPORTED and "
            "NARROWER_THAN_STATED on one item, each under a convention they supplied "
            "themselves, because the assignment stated none. NAMED INSTANCE: 52 So. "
            "487, Lower Terrebonne Refining & Mfg. Co. v. Barrow (La. 1910), cited "
            "for the proposition that a contract cannot be interpreted to defeat the "
            "main purpose indicated by its provisions taken as a whole or impute use "
            "of language without meaning or effect. The opinion states no such rule: "
            "measured over the full 25,066-character text, 'surplusage', 'meaning or "
            "effect', 'as a whole', 'main purpose' and 'without effect' occur ZERO "
            "times each, 'letter and spirit' occurs once and inside a QUOTED passage "
            "of the district court's opinion about this contract, against 59 "
            "occurrences of 'contract' as a positive control. The opinion interprets "
            "one instrument's four sections. "
            "HOW THIS DIFFERS FROM THE ROW ABOVE, because the two are easily "
            "conflated and their findings INVERT. Blum requires an EXPRESS "
            "DECLINATION in the text; this class requires only the ABSENCE of a "
            "stated rule at the asserted generality. Neither implies the other. "
            "WHAT BEACON DOES. An item of this class reaches "
            "HoldingMisrepresentationCheck and an OVERSTATED verdict is FLAGGED as "
            "BLOCKING. UNLIKE BLUM, THE ADJUDICATING PROMPT DOES STATE THIS "
            "CONVENTION: clause (2), 'has the brief stated the rule at the right "
            "breadth, or broadened a narrow holding', is upward abstraction in terms, "
            "and OVERSTATED is glossed 'the opinion supports a narrower proposition "
            "than the brief asserts', which is the adopted verdict in the product's own "
            "vocabulary. Blum's finding A therefore does NOT transfer, and the row "
            "above should not be read as covering this one. "
            "THE BOUND, which is the claim. (1) THE SEMANTIC ARM HAS NOT RUN ON THIS "
            "FIXTURE. Whether a real model returns OVERSTATED on THIS opinion and "
            "THIS parenthetical is UNMEASURED; no spend is budgeted for this "
            "class as of this date. Every test supplies the verdict via StubVerifier. "
            "No rate for this class is claimed and none may be quoted. (2) The "
            "two-token parser property recorded in the row above reaches this class "
            "by a different route: the adopted convention DEFINES it as real support "
            "with the boundary widened, so 'supported' is the natural word for an "
            "adjudicator describing it faithfully, and a reply containing it is "
            "DISCARDED as multi-token \u2014 UNVERIFIED, neither cleared nor flagged. It "
            "is CONDITIONAL, not structural: 'supports' is not 'SUPPORTED', and both "
            "arms are pinned. Observed frequency on the NEIGHBORING class, carried "
            "because it is the only evidence there is: the Adjudication schema "
            "separates answer from reasoning and the nuance goes in reasoning, so 16 "
            "of 16 replies parsed in the small runs; the powered run then saw the "
            "discard fire once in roughly 124 reps, about 1 percent. That single "
            "instance was in the UNRECORDED-PROVENANCE arm, a condition this fixture "
            "does not have \u2014 it resolves with opinion_type 020lead \u2014 so the "
            "1 percent must not be read across to this class. (3) NOT MEASURED: an "
            "adjudicator may instead read this class as NOT_ADDRESSED, since the "
            "opinion never addresses the general rule. That also FLAGS, so the gate "
            "outcome matches, but the gloss a drafter reads is a different claim from "
            "the adopted one. Pinned as a live arm to look for, not as a defect. "
            "(4) This is ONE item on ONE construct. Whether upward abstraction is "
            "common in real briefs is unmeasured here; two 2026-08-24 items "
            "established only that explanatory parentheticals mislabel at a nonzero "
            "rate."
            "MEASURED 2026-09-21, and bound (1) is DISCHARGED FOR THIS CONSTRUCT. "
            "A live arm on claude-opus-4-8 through the real gate, n=8, budgeted in "
            "advance and pre-registered before the first call, "
            "FLAGGED the convention item 8 of 8, all BLOCKING. It flags for substantively "
            "the right reason: 6 of 8 bases reason that the opinion never states the "
            "rule and 5 of 8 that it is confined to this contract's clauses, with 0 of "
            "8 showing confusion about the archaic prose and 0 of 8 mentioning the "
            "provenance caveat. Finding B did not bite: 0 of 8 discarded as "
            "multi-token. "
            "THE SUBSTANTIVE DEFECT THE COUNT HIDES: the verdict was NOT_ADDRESSED 5 "
            "times and OVERSTATED 3. The adopted convention says the support IS REAL and "
            "the generality is the citing court's; NOT_ADDRESSED is glossed 'the "
            "opinion does not address the proposition it is cited for', which DENIES "
            "the support rather than bounding it. The gate outcome is identical - both "
            "FLAG, both BLOCKING - so no test of the gate can see it; what differs is "
            "the sentence a drafter reads, and it is a stronger and different "
            "accusation than the one adopted. Pinned as a live arm to look for BEFORE the "
            "run and found at 5 of 8. Whether the taxonomy or the prompt should "
            "distinguish them is a decision, not proposed here. "
            "WHY THIS ROW STAYS PARTIAL RATHER THAN CHECKED, and the reason is not "
            "boilerplate: THE CONTROL ARM DID NOT RUN. same_opinion_control - the same "
            "opinion cited for what it actually decided - is pre-registered "
            "and unrun, so 8 of 8 is consistent BOTH with detecting upward abstraction "
            "and with an instrument that flags whatever it is given. That defect is in "
            "the pre-registration, was recorded before the first call, and is only "
            "partly mitigated by the two zero rows above. "
            "AND THE SPEND WAS 61 PERCENT OVER: $0.4827 against ~$0.30 budgeted, "
            "because the estimate was carried from blum's $0.017/call, measured on a "
            "SHORT SYNTHETIC fixture, while this one feeds a real 25,066-character "
            "opinion at ~8,800 input tokens per call. Detail is in the evaluation "
            "record."
            "CONTROL ARM RAN 2026-09-21, budgeted in advance, and "
            "BOUND (2) IS DISCHARGED. same_opinion_control - the SAME opinion cited "
            "for what it actually decided about this instrument, no upward "
            "abstraction - returned VERIFIED 8 of 8, NOT FLAGGED, exactly as "
            "pre-registered. Against the convention arm's FLAGGED 8 of 8 that "
            "is perfect separation on one opinion and one instrument: Fisher exact "
            "two-tailed p = 0.000155. So the convention arm's 8 of 8 is NOT an instrument "
            "that flags whatever it is given; it discriminates the abstraction from "
            "the holding. The instrument was verified byte-identical to the convention "
            "arm's before the control ran, so the two arms are poolable. Control "
            "spend $0.4689 against ~$0.48 budgeted, 0.98x, costed from this "
            "fixture's own token count per the same decision. "
            "THE PROMPT WAS THEN CHANGED, AND EVERY FIGURE ABOVE PREDATES IT. "
            "It was decided 2026-09-21 that NOT_ADDRESSED returned for a "
            "NARROWER_THAN_STATED item IS A DEFECT - it asserts the opinion has "
            "nothing to say about the proposition when the opinion in fact supports "
            "a narrower one - and that the prompt must distinguish bounding support "
            "from denying it. _QUESTION now carries that clause. CONSEQUENCE, stated "
            "because it is easy to miss: the 8-of-8 flag, the 5-3 NOT_ADDRESSED/"
            "OVERSTATED split, the control's 8-of-8 VERIFIED and every figure in the "
            "parenthetical-convention row above were all produced under the OLDER "
            "wording. WHETHER THE CLAUSE MOVES THE SPLIT IS UNMEASURED: it needs a "
            "re-run of the convention arm, which is new spend and is not budgeted. The "
            "clause is pinned in both directions and no measurement is claimed for "
            "it."
            "MEASURED 2026-09-21 AND THE CLAUSE IS A REGRESSION. The convention-arm "
            "re-run under it (budgeted in advance, pre-registered before the "
            "first call) went FLAGGED 8 of 8 -> 4 of 8, with 3 of 8 CLEARING the "
            "brief (VERIFIED) and 1 unparseable. The product now MISSES the convention "
            "item half the time - the false-clear direction, on the exact item the "
            "convention was adopted for. THE MECHANISM IS QUOTED, NOT INFERRED: all 3 "
            "cleared replies cite the instruction back, e.g. 'Under the instructions, "
            "support that must be generalized upward ... still counts as support', "
            "and use it to justify SUPPORTED. The sentence added to stop the model "
            "DENYING support reads to it as license to FIND support. Fisher exact "
            "two-tailed on 8/8 vs 4/8 is p = 0.0769, NOT significant - the "
            "pre-registered power table said n=8 could not be - so the finding rests "
            "on the mechanism and not on the frequency. WHAT WORKED, which must not "
            "be lost: NOT_ADDRESSED went 5 of 8 to 0 of 8 and every still-flagging "
            "reply returns OVERSTATED, so the half of the clause RESTRICTING "
            "NOT_ADDRESSED fixed the identified defect; the damage is from the other half. "
            "Recommended and NOT yet decided: cut the 'still support' sentence, keep "
            "the restriction, re-measure. THE CLAUSE REMAINS LIVE pending that "
            "decision. Spend $0.5323 vs ~$0.48, 11 percent over, because the clause "
            "lengthened replies and the run was costed before the clause existed."
            "FIXED AND RE-MEASURED 2026-09-21 (decided that day, option a "
            "of three: cut the sentence, keep the restriction, re-measure; "
            "pre-registered before the first call). "
            "With the license sentence CUT: FLAGGED 8 of 8, OVERSTATED 8 of 8, "
            "NOT_ADDRESSED 0 of 8, CLEARED 0 of 8, unparseable 0 of 8 - strictly "
            "better than both prior states, since the baseline flagged everything "
            "and misdescribed it 5 times in 8 while the license version described it "
            "correctly and cleared the brief 3 times in 8. The PRIMARY "
            "pre-registered criterion was the MECHANISM rather than the count - does "
            "any reply clear by reasoning that upward-generalized support counts as "
            "support - and the signature appears in 0 of 8 bases. All five "
            "pre-registered predictions held. SIGNIFICANCE, and one arm does not "
            "reach it: the IDENTIFIED DEFECT (NOT_ADDRESSED 5 of 8 to 0 of 8) is Fisher "
            "exact two-tailed p = 0.0256, and OVERSTATED 3 of 8 to 8 of 8 likewise; "
            "but the REPAIR OF THE REGRESSION (FLAGGED 4 of 8 to 8 of 8) is p = "
            "0.0769, NOT significant, exactly as the pre-registration said n=8 could "
            "not be. That claim rests on the same evidence the regression did - the "
            "mechanism, 3 of 3 cleared replies quoting the sentence before, 0 of 8 "
            "now. A clean result at n=8 stays consistent with a residual effect too "
            "small to see, and no claim is made that this wording is safe in general. "
            "A regression guard pins the sentence out of the prompt and carries the "
            "measurement in its docstring, including the p = 0.0769 null, so a later "
            "reader who finds that null cannot read it as license to re-add the "
            "sentence. Spend $0.4929 against ~$0.53."
        ),
        pinned_by="tests/test_doctrine_by_attribution.py",
        as_of="2026-09-21",
    ),
    CoverageClaim(
        subject=(
            "Straight quotation marks are paired BY DIRECTION; two damage shapes "
            "still weld"
        ),
        status=CoverageStatus.PARTIAL,
        statement=(
            "FIXED 2026-09-28: "
            "textutil.quoted_spans now pairs straight marks BY DIRECTION. It emits "
            "a span only where a mark typed as opening is immediately followed by a "
            "mark typed as closing, and a mark the classifier cannot type pairs "
            "with nothing. Measured 2026-09-28 on free ground truth: briefs whose "
            "curly marks were flattened to straight, so every mark's direction is "
            "known. The typing corpus is 53 briefs (all but one OCR'd exhibit "
            "dump). The pairing truth set is the 46 of those with no straight "
            "double mark of their own and at least one curly one, 2,215 true "
            "pairs. On that undamaged text this rule makes 0 wrong spans, where "
            "positional pairing made 528, and recovers 2,193 of the 2,215 true "
            "pairs (99.0%); with curly single marks flattened too, 2,195 (99.1%). "
            "With one or two marks deleted (20 draws per brief, 920 draws each), "
            "it recovers 99.0% of the pairs that survive the deletion. WHAT THIS "
            "STILL DOES NOT REACH: (i) a lost closing mark AND the next opening "
            "mark together leave a well-formed open-then-close, which is paired, "
            "welding two quotations (38 wrong spans on 920 two-mark draws); (ii) "
            "a lost mark next to a mark the author left unpaired (16 wrong spans "
            "on 1,840 one- and two-mark draws). This rule cannot see either shape. "
            "A mark this rule cannot type pairs with nothing, so the quotation it "
            "belonged to is NOT checked. On the 53 briefs, 26 of 4,993 marks "
            "(0.5%) abstain; with single marks flattened too, 24. It IS reported, "
            "per citing claim. CORRECTED 2026-09-28: this "
            "row first said such a quotation was not reported, which was written "
            "without reading the quote check. A citing claim with no extracted "
            "quotation but a quotation mark in its text is UNVERIFIED ('quotation "
            "present but not extracted'); and a citing claim whose other "
            "quotations were checked but whose text holds a further unpaired mark "
            "is now UNVERIFIED too ('a further quotation present but not "
            "extracted'), 23 of 879 citing claims on the 53 briefs. STILL NOT "
            "REPORTED: (1) an unpaired mark in a sentence that cites nothing, "
            "which the quote check never reads, so there an absent verdict is not "
            "a clean one; (2) a further quotation that DID pair but was dropped by "
            "the 20-character length floor, in a claim whose other quotation was "
            "checked: counted (not read) at 1,930 claims in 554 of the 775-brief "
            "population, likely many of them defined terms. "
            "HISTORY, as declared 2026-09-21 and superseded by the above: "
            "veriph.ai extracts quotations and checks them against source text. It "
            "cannot tell an opening straight mark from a closing one, because a "
            "straight mark carries no direction, so textutil.quoted_spans pairs "
            "them by position: zip(marks[0::2], marks[1::2]). Unchanged since "
            "2026-07-28. WHAT THAT DOES NOT REACH: a document with an "
            "ODD or DROPPED mark re-phases every pair after it, WELDING the tail "
            "of one passage to the head of an unrelated one. The welded text "
            "appears verbatim in no source, so the harm is a FALSE ACCUSATION "
            "against a brief that quoted correctly — the expensive direction, not "
            "a missed catch. That direction is measured rather than predicted: "
            "the same module records a sibling with a different cause, where "
            "pdftotext spliced a page footer INTO a quotation and a faithful "
            "quotation carrying it returned not_found against its own source, a "
            "BLOCKING finding against correctly quoted text (_strip_page_footers, "
            "a real filing, 2026-08-10). Note the shape that defeats the obvious guard: two "
            "marks lost leaves an EVEN count, so a parity check passes on exactly "
            "the documents that are wrong. "
            "IT IS NOT REACHING THE CHECKER TODAY, AND NOT BECAUSE ANYTHING STOPS "
            "IT. Measured 2026-09-21 over 53 federal briefs — one 1.2 MB OCR'd "
            "exhibit dump excluded, because it holds 79% of every straight mark in "
            "the corpus and is not argument text: 214 spans derived from straight "
            "marks, 87 whose pairing a direction classifier contradicts, 18 "
            "surviving extract_quotations, and ZERO in both sets. RE-MEASURED AT "
            "FLOOR 20 on 2026-09-22 (by decision): same corpus, same "
            "exclusion, same classifier, 23 surviving and STILL ZERO in both "
            "sets, so the floor moved 25 -> 20 on evidence rather than on the "
            "recall argument alone. The suspect "
            "pairs are removed first by MIN_QUOTE_CHARS, by the paragraph-break "
            "rule, or by preferring a curly span that overlaps them — three "
            "thresholds tuned for unrelated reasons. THAT IS MASKING, NOT A "
            "GUARD: no code tests the pairing, nothing would report it, and "
            "moving any one of those numbers reopens the defect silently. "
            "Confirmed by fault injection — MIN_QUOTE_CHARS -> 5 puts a "
            "contradicted pairing in front of the checker immediately, and a "
            "floor sweep on 2026-09-22 found ZERO at every floor from 25 down "
            "to 10, with 5 the first that fires. That is the negative control "
            "for the zeros above: the counter demonstrably CAN fire. "
            "The classifier those figures rest on is validated against free "
            "ground truth rather than asserted: curly marks are directional by "
            "definition, so flattening them gives 4,993 labeled marks in this "
            "same prose, of which 4,964 were typed correctly, 29 abstained, and "
            "NONE was typed backwards. "
            "It was decided 2026-09-21, from three options, that the "
            "mechanism fix is deferred and this is declared and pinned instead. "
            "The pin asserts the masking still holds, so the fix becomes a "
            "decision rather than a discovery."
        ),
        pinned_by="tests/test_n2_direction_aware_pairing.py",
        as_of="2026-09-28",
    ),
    CoverageClaim(
        subject=(
            "Which marks mean a quotation was present but not extracted: an "
            "apostrophe does not; an OCR'd section sign still does"
        ),
        status=CoverageStatus.PARTIAL,
        statement=(
            "A citing claim with no extracted quotation is reported UNVERIFIED "
            "('quotation present but not extracted — unchecked, not clean') when "
            "its text holds a quotation mark, and NOT_APPLICABLE otherwise. Until "
            "2026-09-28 an apostrophe counted as a quotation mark, so 'Nat’l' or "
            "'O'Malley' produced an UNVERIFIED about a quotation that does not "
            "exist, and any UNVERIFIED makes the run a WARNING: 100 of 879 citing "
            "claims in 40 of 53 briefs, measured before this rule. DECIDED 2026-09-28: "
            "a double mark "
            "counts; a single mark does NOT count when it has a letter on both "
            "sides, or when it follows s/S with a non-letter after it (a plural "
            "possessive). On the same 53 briefs that moves 99 of the 100 to "
            "NOT_APPLICABLE and nothing else. WHAT THIS DOES NOT REACH: (i) a "
            "claim with no double mark whose single marks are all letter-flanked or "
            "follow s/S is NOT_APPLICABLE, so a single-quoted quotation ending in "
            "'s' whose opening mark was lost is no longer reported (with its "
            "opening mark intact it still is). This rule moved 7 claims on the 53 "
            "briefs and 393 claims in 238 of the 775 briefs of the wider population; "
            "all were read, and every one was a possessive (0 quotations); (ii) OCR "
            "that renders a "
            "section sign as a single mark before a digit ('’ 1983') still counts, "
            "so that claim keeps an UNVERIFIED about a quotation that does not "
            "exist: 1 of the 100."
        ),
        pinned_by="tests/test_quote_mark_is_not_an_apostrophe.py",
        as_of="2026-09-28",
    ),
    CoverageClaim(
        subject="Party-name entity rescue (corpus party forms plus a Wikidata alias file) — live, can only clear a name flag",
        status=CoverageStatus.PARTIAL,
        statement=(
            "DISCLOSED 2026-10-03. When the case name a brief gives and the name on "
            "the resolved opinion disagree, citation existence asks `beacon.entities` "
            "whether each disagreeing party side is the SAME ENTITY. It answers SAME only "
            "on a positive match: the two forms are equal after normalization, or both "
            "appear in the alias file shipped in the package (`wikidata_aliases.json`, 8 entities) "
            "under one Wikidata id. Both forms must also occur at least twice as a party "
            "in the local opinion store; otherwise it ABSTAINS and the name flag stands. "
            "It can only REMOVE a name-disagreement flag, never add one. It answers "
            "entity identity, not case identity: a substituted officeholder "
            "(Fed. R. Civ. P. 25(d)) is NOT treated as the same party. WITHOUT a local "
            "store it abstains on every pair, so a no-store run gets no rescue. Its "
            "recall over real briefs has not been measured since the alias file grew "
            "past two entities."
        ),
        pinned_by="tests/test_entity_rescue_wire.py::TestABSTAINAndDISTINCTAreBothRefusals::test_unknown_forms_do_not_clear",
        as_of="2026-10-03",
    ),
)


def claims_for(*, statuses: tuple[CoverageStatus, ...] | None = None) -> tuple[CoverageClaim, ...]:
    """The claims, optionally filtered by status.

    🛑 FILTERING IS FOR RENDERING ORDER, NEVER FOR OMISSION. A caller that renders
    only CHECKED rows has produced a document that says Beacon checks everything
    it checks and is silent on everything else — which is the artifact this module
    exists to make impossible. `render_statement` always emits every row.
    """
    if statuses is None:
        return COVERAGE
    return tuple(c for c in COVERAGE if c.status in statuses)


def render_statement() -> str:
    """The coverage statement, generated from the claims.

    Every row appears. The NOT_CHECKED and PARTIAL rows are emitted FIRST, because
    a limitation printed below a list of capabilities is read as a footnote.
    """
    lines: list[str] = ["## What veriph.ai did NOT check", ""]
    for claim in COVERAGE:
        if claim.status is CoverageStatus.CHECKED:
            continue
        marker = "NOT CHECKED" if claim.status is CoverageStatus.NOT_CHECKED else "PARTIAL"
        dated = f" (as of {claim.as_of})" if claim.as_of else ""
        lines.append(f"**{claim.subject} — {marker}{dated}**")
        lines.append("")
        lines.append(claim.statement)
        lines.append("")
    checked = claims_for(statuses=(CoverageStatus.CHECKED,))
    if checked:
        lines.append("## What veriph.ai checked")
        lines.append("")
        for claim in checked:
            lines.append(f"**{claim.subject}**")
            lines.append("")
            lines.append(claim.statement)
            lines.append("")
    lines.append(
        "Every statement above is pinned by a test that fails if it stops being "
        "true. This is a derived statement, not a written one."
    )
    return "\n".join(lines)
