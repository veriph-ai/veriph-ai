# Design — `ATTRIBUTION_INTEGRITY`

**Status:** scoped, not built. 2026-07-28.
**Arena:** general-source (OSS layer) — *not* one of the two closed check-classes.
**Motivating defect:** `docs/dogfooding-findings.md` D4.

---

## 1. What it checks

> Quote integrity asks whether a passage **exists** in the source.
> Attribution integrity asks whether the source says **this person produced it**.

A sentence of the form *"X said/says/wrote/argued Y"* is a factual claim about a
named person. Nothing in Beacon checks it today, and nothing found on the market
checks it against a user's declared sources (§3).

## 2. The motivating corpus — five documented failures, all from this project

This check is not speculative. Every one of these happened in this vault, was
caught by hand, and is dated. They are also, conveniently, a labelled test set.

| # | Case | What went wrong | Class |
|---|---|---|---|
| 1 | **McCormack** (2026-07) | Undiarized ASR completed Klapper's interrupted *"You can show –"*; the merged text was attributed to McCormack. He never said it | **Wrong speaker** |
| 2 | **Ramanathan** (2026-07-24) | A quotation attributed to the TR president had **zero occurrences** in the transcript. Retracted | **Content absent** |
| 3 | **Weinberg** (2026-07-24) | Wiki carried *"the productivity layer **is not** going to get commoditized"*; he said the opposite | **Content inverted** |
| 4 | **Levy** (2026-07-24) | A paraphrase ("NBA draft") presented as verbatim | **Form overclaim** |
| 5 | **Fox** (2026-07-28) | *"its tooling, **Fox says**, performs at the level of a strong senior associate."* The WSJ presents this as the reporter's characterization, not a Fox quotation — and *"trained to be about as smart as"* became *"performs at the level of"* | **Unattributed in source** + form |

Note what the set demonstrates: **the same document (Article 10) was hit twice,
three months apart, by two different sub-classes** — and Beacon caught neither.
Case 5 also shows the failure surviving a full audit remediation cycle.

## 3. Market check

Run before scoping, per the standing rule.

**What exists:**

- **Journalism practice has the standard and the taxonomy already.** The
  fact-checking literature defines misattribution as: *the wording is real but
  assigned to the wrong person; paraphrase is presented as exact wording; or
  missing context changes the meaning.* That maps almost exactly onto cases 1, 4
  and 3 above. **Adopt this vocabulary rather than invent one** — and cite it.
  The prescribed method is manual: *"direct reference to the primary source is
  the gold standard."*
- **The ML literature has automated the adjacent problem, not this one.**
  CiteGuard, CiteAudit, GhostCite (Xu et al. 2026), AgentHallu, ReFACT all target
  **citation** attribution — does the cited *paper* exist and support the claim.
  The field's own term, "Attribution Hallucination (ATR)," is defined as
  *"citations of non-existent or misrepresented publications."* Document-to-claim,
  not utterance-to-person.
- **NewsQuote** (arXiv 2305.04825) is the nearest academic object: quote
  extraction *and attribution* from news articles — but built for expert
  recommendation, not for verifying a draft. **Potentially a ready-made external
  test corpus.**
- ⚠ **Unchecked:** a consumer web tool, "Lie Library Quote Checker — Verify Quote
  Attribution." Probably a database of famously misattributed quotations rather
  than verification against declared sources. **Check before publishing any
  novelty claim.**

**Honest position, which is narrower than "nothing exists":** the *problem* is
well-articulated and the *manual method* is standard practice. What is not
automated anywhere found is verifying a draft's attributions **against the
author's own declared sources**. Claim that, not novelty of the idea.

## 4. The decomposition

An attribution claim has three parts, and they fail independently:

| Part | Question | Fails as |
|---|---|---|
| **SPEAKER** | Does the source credit this to *this person*? | cases 1, 5 |
| **CONTENT** | Does the source contain this, and unaltered? | cases 2, 3 |
| **FORM** | Verbatim, paraphrase, or reported speech — and does the source support the form claimed? | case 4 |

CONTENT is `quote_integrity`, already built. **`ATTRIBUTION_INTEGRITY` composes it
rather than replacing it**, and adds SPEAKER and FORM. Stating the relationship
that way keeps the two checks honest about what each establishes.

## 5. Source capability — the part that is actually original

**Attribution verifiability is a property of the source *format*, not only of its
content.** This is the direct lesson of case 1 and I have not found it stated
anywhere in the literature.

An undiarized ASR transcript has **no speaker labels**. It is structurally
incapable of supporting *any* attribution claim. A verifier that checks an
attribution against one and returns VERIFIED is not merely wrong — it is
generating false assurance from a source that cannot carry it. Worse, under
crosstalk ASR invents fluent text and silently merges speakers, so the transcript
is not neutral: it actively manufactures plausible misattributions.

So every declared source carries a capability declaration:

| Source kind | Attribution checkable? |
|---|---|
| Diarized transcript (speaker labels + timestamps + overlap flags) | **Yes** |
| Undiarized ASR | **No — always UNVERIFIED.** Never VERIFIED, never FLAGGED |
| Article / reported document | **Yes**, by parsing attribution verbs around the passage |
| Primary text authored by the speaker (filing, post, letter) | **Yes**, trivially — the document *is* the utterance |
| Secondary transcription of a source (e.g. a wiki page quoting a PDF) | **Degraded** — verifies transcription fidelity, not source fidelity. Report the distinction |

For a `primary_text` source, add `speaker: <name>` to its gloss to say whose own words it holds. Without it, veriph.ai does not search that source for reported speech.

That last row matters immediately: the Fox check ran against a wiki page
transcribing a WSJ PDF, because the tool globs `*.md` and the source is a PDF
(D4/T3). The report must not let a secondary transcription pass as the source.

**This is the same fail-closed discipline as the corpus-coverage bound**:
know what
the substrate can and cannot support, and say so in the output rather than
returning a verdict the data cannot carry.

## 6. Determinations

| Determination | Severity | Condition | Case |
|---|---|---|---|
| `VERIFIED` | — | Source attributes this content to this speaker, in the form claimed | — |
| `FLAGGED` **speaker_mismatch** | **BLOCKING** | Source attributes the passage to someone else | 1 |
| `FLAGGED` **content_altered** | **BLOCKING** | Passage present and attributed, but materially changed — negation, hedge-stripping, ellipsis-splice | 3, 5 |
| `FLAGGED` **unattributed_in_source** | WARNING | Content present; the source does **not** credit it to the named person (it is the author's/reporter's own voice) | 5 |
| `FLAGGED` **content_not_found** | WARNING | Not located in any declared source | 2 |
| `FLAGGED` **form_overclaim** | WARNING | Presented as verbatim; source supports only paraphrase or a near-miss | 4 |
| `UNVERIFIED` | — | Sources unavailable, **or the source kind cannot carry attribution** (§5) | — |
| `NOT_APPLICABLE` | — | No attribution claim in the span | — |

**`content_not_found` must never assert fabrication.** Same discipline as the
coverage-gap correction: the wording is *"not found in the declared sources,"*
which is also what an out-of-corpus source looks like. The author resolves it.

## 7. Tiers, and what each actually catches

| Tier | `ModelTier` | Extraction | Catches |
|---|---|---|---|
| **1 — anchored** | `FIXED_FORM` | Quoted span with adjacent attribution: `"…" X said`, `X said "…"`, `— X` after a blockquote, `In X's words, "…"` | **Cases 1, 2, 3, 4.** Content span is unambiguous because it is the quotation |
| **2 — reported speech** | `REASONING` | Unquoted: *"X says the tooling performs at…"*, *"according to X…"*, mid-sentence parentheticals | **Case 5.** Needs a reasoning verifier to delimit the claim *and* judge whether the source attributes it |

**Be honest about the staging: Tier 1 would not have caught the Fox line**, which
is the defect that motivated this. It has no quotation marks. Tier 1 catches the
more *severe* class (wrong speaker, altered content); Tier 2 catches the more
*common* one.

### Tier 1.5 — the inventory, and the highest near-term value

Before adjudicating anything, the check can **enumerate**: detect attribution
verbs (`said`, `says`, `wrote`, `told`, `argued`, `noted`, `observed`, `claimed`,
`described`, `according to`, `in X's words`) adjacent to a named entity, and
report:

> *This document makes 7 attribution claims to 4 named people. 3 are anchored to
> quotations and were checked. 4 are reported speech and were not. Here they are.*

That is deterministic, cheap, needs no verifier, and **would have surfaced the Fox
line for human attention** even without adjudicating it. It converts an invisible
risk surface into a finite list — the same known-denominator move that runs
through the redaction-completeness and log-reconciliation work.

**Build order: 1.5, then 1, then 2.**

## 8. Contract changes

- `CheckClass.ATTRIBUTION_INTEGRITY` — new member, general-source group.
- `Finding` needs a **speaker** field, or a typed `attribution` sub-record
  (`speaker`, `form_claimed`, `form_supported`, `source_kind`). Without it a
  finding cannot say *who* the claim was about, which is the whole point.
- `Source` / declared-source resolution needs a **`kind`** and a derived
  `supports_attribution: bool` (§5).
- Interacts with **D2** (occurrence counts) — the same speaker quoted five times
  is one attribution subject with five occurrences.

## 9. Test corpus

1. **The five vault cases**, with primary sources: the human-verified McCormack
   transcript, the diarized episode at 46:08 for Ramanathan, the Weinberg
   inversion, the Levy paraphrase, the Fox WSJ PDF. Real, dated, adversarial, and
   already resolved — a labelled set with known-correct answers.
2. **Synthetic fixtures** for each determination in §6, built the way the Quick
   Check fixtures were.
3. **NewsQuote** as an external set, if licensing permits.

A check class motivated by five real failures and validated against them is a
publishable artifact, which is the visibility track the pivot preserved.

## 10. Scope boundary

**OSS.** This is general-source verification — verifying prose against declared
sources — not `ADVERSE_AUTHORITY_OMISSION` or `HOLDING_MISREPRESENTATION`, both of
which stay closed. It belongs in the same released layer as quote integrity,
declared-source resolution, and drift.

It also reaches past legal: journalism, academic writing, and any LLM-generated
prose that says *"According to X…"* — which is a checkable factual claim about X
that currently nobody checks.

## 11. What it does not do

- It does not judge whether the attributed statement is **true** — only whether
  the source attributes it to that person, unaltered, in the form claimed.
- It does not resolve identity. Two people named Fox are one string.
- It cannot certify that an attribution is absent from *all* sources — only from
  the declared ones. The §5 corpus bound applies here exactly as elsewhere.
