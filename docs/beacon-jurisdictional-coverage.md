---
status: PUBLISHED — approved 2026-08-26. This repository copy is the published document and owns truth; an internal scratch copy is the drafting record (v1→v3 provenance). Code-derived and cross-checked by the module owner from the code; one marked drafter-read note (Oregon reporter form, §4)
drafted_by: Fable
date: 2026-08-26
as_of: beacon-core, same repository — §2's and §3's quoted strings are pinned by test (tests/test_jurisdiction_state.py, tests/test_currency_coverage_statement.py) and cannot drift from the runtime without failing the build
re: "Published jurisdictional coverage — the filing artefact"
---

# veriph.ai — Jurisdictional Coverage Statement

**As of 2026-08-26. Coverage changes; a version of this document without a
date, or with an old one, should not be relied on.**

This document states which courts veriph.ai's adverse-authority check searches,
which it does not, and why — so that a lawyer deciding whether to rely on a
veriph.ai result under Rule 11 knows exactly what was and was not examined.
Every statement below was read from the product's code and cross-checked by
the module's owner answering from the code, not from design documents. Where
the product cannot answer, it says so at run time in the report itself; this
document is the before-you-buy version of those same disclosures, and the
two must never disagree.

**The honest summary, first:** federal courts are covered through their full
binding chain. State coverage reaches each state's court of last resort and
stops there — **intermediate appellate courts are not searched, and they are
the majority of the state authority an ordinary brief cites.** Subsequent
history (whether a case is still good law) is not checked at all — and
every veriph.ai report now says so itself, on every run. If any of those
sentences is a problem for your filing, this product does not yet do what
you need.

---

## 1. What IS searched

"Covered" means: for a stated forum, the check searches every court in that
forum's modelled binding chain for contrary authority. A covered forum with
no findings means those courts were searched and nothing binding and adverse
surfaced — never more than that.

| forum you state | courts searched | source |
|---|---|---|
| Supreme Court of the United States | SCOTUS | `jurisdiction.py` `binding_courts` |
| a federal court of appeals (all 13: 1st–11th, D.C., Federal Circuits) | that circuit + SCOTUS | same |
| a federal district court (91 of the 94 current districts modelled) | that district + its circuit + SCOTUS | `_DISTRICT_CIRCUIT` |
| a state court, stated explicitly (49 jurisdictions: 48 states + D.C.) | that state's **court of last resort only** | `_STATE_COLR` |

Notes a reader needs:

- **A citation from a state intermediate court is never retrieved** — not
  "checked and cleared," not "skipped": the search is scoped to the binding
  set, which for a state forum contains only the court of last resort, so
  intermediate opinions are outside the search entirely. Every completed
  state run says so in its own limitations text (§2).
- **District courts:** 91 of the 94 current federal districts are modelled;
  the three territorial districts (Guam, Northern Mariana Islands, Virgin
  Islands) are not, and fall under the territorial exclusion in §2. (A
  further set of defunct historical district ids is also unmapped; defunct
  courts are not forums.) The district→circuit map was validated against
  CourtListener's own courts API after one wrong entry was found exactly
  that way — `nd` is North Dakota's *Supreme Court*, not its federal
  district, and the map briefly searched a state court while believing it
  federal. Every key is now API-validated.
- **State forums must be stated explicitly** (`state:nc`, `us-nc`, or the
  state's name). A bare two-letter code is rejected: `nd` is both North
  Dakota's Supreme Court and the federal District of North Dakota — the one
  genuine collision between the id spaces, made impossible rather than
  resolved by precedence.
- The state court-of-last-resort table was derived from CourtListener's
  courts API on 2026-08-26, not typed from memory.

## 2. What is NOT searched, and why — the load-bearing half

An exception without a reason is indistinguishable from an oversight. Every
exclusion below is the product's own stated refusal, and each covered run
carries its applicable limitations in the report itself.

| not covered | why (the product's own reason) | runtime disclosure |
|---|---|---|
| **State intermediate appellate courts — in states that have them** | "their binding scope varies by state and is not derivable from structure, so no binding relationship is asserted. State courts of last resort ARE covered." **In such states this is the largest single exclusion: intermediate courts are the majority of the state authority an ordinary brief cites** (seven of eleven in a mechanical draw). | per-state split, verbatim — states WITH an intermediate court: *"the intermediate appellate court(s) of {state} were NOT searched. What their decisions bind is not modeled here — so their absence from this result is not a statement that no such authority exists, nor that it does not"*; the nine states WITHOUT: *"{state} has NO intermediate appellate court ({citation}; verified from the primary instrument 2026-08-26). Court-of-last-resort coverage is therefore complete state-court coverage for {state}: no state appellate court went unsearched"* |
| **Which states HAVE intermediate appellate courts** | **modelled since 2026-08-26, per-state, primary-sourced.** Every covered jurisdiction carries a YES/NO sourced to its constitution or court-structure statute (research record kept internally; 40 YES, 9 NO, 0 unsourced; positive control ran first). The NINE with no intermediate appellate court — **DC, DE, ME, MT, NH, RI, SD, VT, WY** — are jurisdictions where court-of-last-resort coverage is complete state-court coverage, each dual-checked (constitutional enumeration + judiciary-title absence, independently re-verified from raw primary text). Three rows carry their qualifier IN the row: **Alaska** (YES, but the court is CRIMINAL-ONLY, AS 22.07.020 — no civil-completeness claim is made, because this layer does not know matter type, the same reason TX/OK are refused); **North Dakota** (YES, temporary court, in force through **2034-01-01** — the claim expires with its statute); **West Virginia** (YES only since **July 2022** — the boolean is a property of (state, year); recorded as fact, deliberately NOT built into date-conditional runtime logic — that is an available refinement with its own correctness burden, not a side effect of this research). Method history preserved: the case-law corpus cannot hold this category (tested 2026-08-26, 120,000-opinion scan, one hit, a false positive) — and a taxonomy or text-search route is worse than nothing: no-intermediate-court states' codes DO contain "court of appeals" strings, every one a FEDERAL court in a certified-question provision (Delaware, Maine both), so a text search returns a wrong YES with a real quotation attached. Primary instruments were the only separator. The v2 reasoning stands verbatim and must survive this rewrite: "A binding *rule* appears in opinions because litigants dispute it — that is why California's is quotable from *Auto Equity Sales*. A constitutional *structure* fact is disputed by nobody, so no opinion corpus contains it. This is not a gap in the corpus; it is a category the corpus cannot hold." | per-state split, verbatim: YES states carry the intermediate-courts-exist-and-were-not-searched form; the nine NO states carry the no-intermediate-court-exists form with the citation — see `_STATE_LIMITATION` / `_STATE_NO_INTERMEDIATE_LIMITATION` |
| **Texas and Oklahoma** | both run **separate civil and criminal courts of last resort**; "which court binds depends on whether the matter is civil or criminal, which this layer does not know." Recognised, and still refused — the run reports UNVERIFIED with exactly that reason rather than putting the civil supreme court on a criminal brief. | live example, verbatim: *"Jurisdiction 'state:tx' is not covered, so the courts binding this forum could not be determined and NO SEARCH WAS PERFORMED. This is not a finding that no adverse authority exists. 'state:tx' has SEPARATE civil and criminal courts of last resort (tex, texcrimapp)…"* |
| **SCOTUS over state-court matters** | it binds state courts on questions of federal law, "and whether a matter presents one is a judgment this layer does not make." | every completed state run carries the SCOTUS-not-searched limitation |
| **Federal circuit courts over state fora** | they do **not** bind state courts — "recorded explicitly so the relationship is never added by analogy." A reader should not expect circuit law in a state-forum result, and that absence is by law, not by gap. | encoded in the NOT_COVERED record |
| **Federal courts applying state law (Erie postures)** | a federal forum's search set is federal only. On state-law claims in federal court, the relevant state court of last resort is not searched. | every district and circuit run now carries, verbatim: *"if this matter presents questions of STATE law — a federal court sitting in diversity applies them — the relevant state's court of last resort was NOT searched. Only federal courts are in this forum's binding set, and whether state law is at issue is a judgment this layer does not make"* |
| **Territorial and tribal courts** | binding chains not modelled | NOT_COVERED record |
| **Bankruptcy, tax, and other specialised federal fora** | binding chains not modelled | NOT_COVERED record |
| **Any forum string the product does not recognise** | no search is performed | *"…is not covered, so the courts binding this forum could not be determined and NO SEARCH WAS PERFORMED. This is not a finding that no adverse authority exists"*, followed by the full seven-entry exclusion list. (Recognised-but-refused forums — a split state, an unmodelled state — render their specific reason instead of the list.) |

## 3. Currency is not checked at all — and every report says so

**veriph.ai does not check subsequent history**, and as of 2026-08-26 that
refusal is a named statement on **every** report the product produces —
including reports with no citations at all. Verbatim, as it ships:

> **Subsequent history was NOT checked — no citation in this report was
> examined for whether it is still good law**
>
> veriph.ai does not check currency. It does not determine whether a cited
> decision has been reversed, overruled, abrogated, superseded, vacated, or
> limited by later authority, and it performs no citator function. A veriph.ai
> result is consistent with every cited case being good law and with none
> of them being. This is a statement that the check was not performed. It
> is not a finding that the citations are current.

Three facts a careful reader should know about that statement:

- **It appears on passing reports too, deliberately.** The statement is
  status-neutral: a report whose checks all PASSED still carries it,
  because the alternative — marking every report a warning — would drain
  the warning status of meaning. A PASSED veriph.ai report means the
  registered checks passed; it never means the citations are current.
- **It never varies, because the underlying fact is unconditional.** This
  is a coverage statement, not a case-specific warning: no citation in any
  report has had its subsequent history checked, so the sentence is
  identical everywhere. (Contrast the state-court limitation in §2, which
  is conditional on the forum and says only what is true of it.)
- **The refusal is guarded in code.** An experimental corpus-derived
  treatment detector exists in the repository and is deliberately wired
  into no product path — on a six-case holdout it scored 2/3 precision and
  reported *Gideon v. Wainwright* as bad law. A test now fails if anyone
  wires it in, so this section cannot silently become false.

Currency verification requires a citator this product does not have.

## 4. Citation-format and corpus limits that ride along

Coverage of a *forum* does not mean every *citation form* or every *volume*
is reachable:

- **Oregon is now extracted — this limitation was REMOVED 2026-08-28.**
  Previously "Or." was deliberately excluded because it collides with the
  English word, and a pattern-alternation extractor cannot tell them apart;
  Oregon citations in official form were not seen at all. The extractor now
  uses eyecite (Free Law Project), which parses with context: measured on
  adoption, "310 Or. 205" extracts from a citation and five prose sentences
  of the form "30 or 60 days" and "5 or 10 documents" yield nothing. **A
  reader relying on an earlier version of this document should note that its
  Oregon limitation UNDERSTATED coverage rather than overstating it.**
- **The corpus has known volume gaps in recent U.S. Reports**: volumes 573
  and 574 are entirely absent (measured — *Riley v. California* does not
  resolve). The gap is systematic, sitting in recent volumes, so results on
  recent Supreme Court authority are weaker than on older authority.
- **No federal/state reporter-coverage split is published, deliberately**: a
  classification attempt left 78.8% of four million corpus citations
  unclassified by reporter series, so any split quoted from that attempt
  would be an artefact of the classifier, not a fact about the corpus.

## 5. How this document relates to what you see at run time

The run-time report is the authority on any individual document: an
uncovered forum produces an UNVERIFIED result naming its specific reason,
and every covered run carries its limitation text in the result itself.
This document is the standing version of those disclosures.

**For §3 the two cannot disagree.** This document now lives in the same
repository as the code it describes, and the currency statement quoted in §3
is pinned by a test: if anyone edits the shipped wording, the build fails and
names this file. A published version of this document cannot be stale against
the runtime strings it quotes in §3.

For everything else, the run-time report remains the authority on any
individual document — if this document and a report disagree, the report
reflects behaviour and this document is stale. Check the date, and ask for the
current version.

---

*v3 note: the three-homes correction (covered / structurally-N/A /
rule-not-established) exposed the mirror of this project's usual defect — a
CERTAINTY reported as a gap. v2's intermediate-appellate row, and the
runtime's own limitation text, both presupposed every state has intermediate
courts; for a state with none, both warned about courts that do not exist
and understated complete coverage. The runtime was fixed to the
structure-agnostic wording quoted above, and this document now matches it. The
affirmative structurally-N/A row was deliberately NOT added: no reliable
derived source for state court structure exists, and this document does not
publish a claim ahead of its evidence — the row lands when the per-state
primary-source research does. A separately-found text-intake defect
(mid-sentence ECF stamps surviving into extracted text) is deliberately
outside this document, which makes no text-intake claims; it is recorded
with the module owner. Final revision: the currency refusal was approved by
the owner and landed same-day; §3 quotes the shipped runtime text
verbatim, and the disclosure gap v2 stated against itself is closed.*

*v4 note (2026-08-26): the condition v3 left open is met. The per-state
primary-source research completed 2026-08-26 (record kept internally —
all 49 covered
jurisdictions sourced to their constitutions or court-structure statutes;
40 YES, 9 NO, 0 unsourced), and the structurally-N/A row lands with this
revision together with the split runtime limitation strings. The v3
statement that "no reliable derived source … exists" stands unamended and
remains true — and to foreclose the misreading directly: that finding is
about DERIVED sources (the court-metadata taxonomy it names), which remain
unreliable and remain unused; the new table is PRIMARY-sourced, from each
state's constitution or court-structure statute. "We have no derived
source" and "we have forty-nine primary sources" are not in tension — the
first is why the second was required.*

*Drafting provenance: v1 was read from `beacon-core` by a reviewer
who did not write the jurisdiction module; the module owner then answered
the same questions from the code independently. The cross-check surfaced —
and same-day fixed — two defects v1 flagged: a stale runtime
exclusion string (found convergently by both parties within minutes,
neither seeing the other's work) and an undisclosed Erie limitation, which
had been locked in by a test asserting the silence as expected behaviour.
It also corrected v1's own overstatement: v1 called currency "out of scope
in code," but no product path imports the treatment module and the runtime
says nothing — §3 now states the gap against ourselves rather than claiming
a disclosure that does not reach users. Every quoted runtime string in this
version was verified against the code as it then stood. Outstanding: the Oregon reporter
note awaits owner verification; a search-results data-quality observation
(a candidate returned with an empty citation) is recorded with the module
owner and does not affect this document's claims.*


*Relocation note, 2026-08-26: moved from the internal drafting scratch into
`beacon-core/docs/` on the owner's instruction, so the artefact and the code it
describes share a repository and a commit history. The move surfaced one stale
quotation — §2 quoted an earlier form of the intermediate-court exclusion that
included a parenthetical about California districts binding each other. That
parenthetical was an unsourced legal proposition and was removed from the
shipped string; the quotation here now matches what ships. It was
found by verifying every quoted runtime string against the code at relocation,
which is the check the relocation exists to make possible.*

Drafted by Fable; relocation and verification by Opus (AI models).
