# Dogfooding findings — Article 10 v4, 2026-07-28

Two independent runs against the same document: Fable's (citation extraction →
`check`) and this session's (quotation integrity → `verify_article`). They found
different halves of the same thing.

---

## FIXED

### D1 — quotation pairing manufactured a phantom finding

`verify_article._QUOTE_RE` searched for *opening mark → content → closing mark*.
On a straight-quoted draft that pairs the **closing** mark of one quotation with
the **opening** mark of the next, reporting the connecting prose as a quotation.

On the passage that surfaced it, both real quotations (`"highly relevant"`,
`"contrary to"`) were under the 25-char floor, so the phantom was the **only**
entry in the report. A tool whose job is catching fabricated quotations produced
one.

Fixed by pairing positionally instead of by search: typographic marks are
directional and matched as a pair; straight marks are counted off first-with-second.
Added a paragraph-break guard (a "quotation" spanning a blank line is a mis-pair)
and an explicit ceiling. Pinned in `tests/test_verify_article_quote_pairing.py`.

---

## OPEN — ranked by how much they distort a verdict

### D2 — findings are emitted per occurrence *(Fable #1)*

A citation repeated in a document produces duplicate FLAGGED entries.

**Recommendation: an occurrence count, not dedup.** Collapsing to one finding
throws away severity signal — for the brief gate, a mischaracterised authority
relied on in five places is a materially worse problem than one relied on once,
and the report should say so. One finding per distinct (claim, authority) pair,
carrying `occurrences: list[location]`.

Touches `Finding` in `schema.py`, so it is a contract change, not a cosmetic one.

### D3 — no notion of editorial, quoted, or meta context *(Fable #2)*

Changelog notes, retraction text, and the article's own *examples of bad
citations* are extracted and verified as though asserted.

**Independently confirmed the same day from the quotation side:** the full-file
`verify_article` run was dominated by the article quoting its own changelog —
`"did not hold for that clause.] - [x] **🔴 McCormack quotation FIXED …"` and
similar. Both extractors have the defect; neither knows what part of a document
is a *claim*.

**Fable's framing is the right one and should be preserved: this is a mode, not
a bug.** For the brief gate, over-checking is the correct failure direction. For
"check my article/memo," it is noise that buries real findings. So: a document
mode with a context filter (fenced blocks, blockquotes, struck text, changelog
and appendix sections), default off for the gate and on for prose.

### D4 — an article-shaped document is barely covered at all *(Fable #3, and the more important finding)*

Fable: an essay-form document yielded **zero** body citations; reporter-format
extraction hardly touches commentary prose.

This session, from the other side: the two changed passages of Article 10 v4
yielded **zero** verifiable quotations. The real quotations were sub-floor; the
load-bearing claim (*"its tooling, Fox says, performs at the level of a strong
senior associate"*) carries **no quotation marks at all** and is therefore
invisible to `quote_integrity`.

**Together: on this document Beacon covered approximately none of the actual
risk surface.** The three defects worth blocking publication over were an
attribution the source does not support, a passage describing a superseded
product generation, and an internal contradiction with Beacon's own
corpus-coverage conclusion. Beacon caught **none of the three.** All three came
from manual verification against primary sources.

Two consequences:

1. **"I ran it through Beacon" is currently a much weaker sentence than it
   sounds** for anything that is not a brief. Any public description of what the
   tool did to an article must say so — overstating it in an article *about
   verification overclaiming* would be the exact failure the article is about.
2. **The missing check class is attribution, and it is the one that keeps
   biting.** Quote integrity checks *wording*. Nothing checks *who a claim is
   attributed to*. The McCormack failure was this shape; the Fox line is this
   shape; the tool would not have caught either. `ATTRIBUTION_INTEGRITY` — given
   a claim of the form "X says/said/wrote Y," confirm the source attributes Y to
   X — is a real check class, it is squarely in the general-source arena, and
   nothing on the market runs it.

---

## CONFIRMED WORKING

### D5 — the coverage-gap remediation behaves correctly in the wild *(Fable #4)*

Pincite flags demonstrate the corrected understanding: absence of an interior
page is what a complete case-start index looks like, and the post-audit caveat
language ("strong but not conclusive… confirm before relying") did its job. This
is the first observation of the remediated behaviour *running*, rather than
asserted in a doc.

**Connect it to the open limit, though.** Pincite absence is the *benign* form of
the coverage problem — visible, explicable, correctly caveated. The malign form
is a genuinely adverse case simply missing from the index, which produces no flag
and no signal at all.
A complete corpus and an incomplete one both return zero candidates. D5 shows the
caveat working where the gap is *observable*. It says nothing about the case where
it is not.

---

# Round 2 — adverse-authority fixtures (Fable, 2026-07-28)

**3/3 BLOCKED for the right reason.** Every fixture came back on *Controlling
adverse authority not cited*, every flagged case is genuinely binding SCOTUS
authority against the brief's position, and fixture C caught **Loper Bright by
name** — the dispositive overruling case — with an adjudication that anticipated
the rebuttal (Skidmore respect / express delegation). A and B surfaced equivalent
binding authority rather than the planted case, which the answer keys score as a
pass.

**This is the first measured evidence the signature check works.** Log it as
such. Two things it does *not* establish, both of which matter more than the
result.

## R2.1 — the adjudication violates Property 2 *(Fable caveat 1 — the load-bearing one)*

`_classify` sends only caption, court and year. Several adjudications say so
outright: *"the retrieved material provides only the caption… I am relying on the
well-known content of the opinion."*

**That is parametric memory, which is precisely what Property 2 forbids:**
*"checked against an actual cached or retrieved copy of that source — not against
any model's recollection or description."* The result is real; the mechanism is
the one the architecture rules out. On landmark doctrine the model's memory is
excellent. On the obscure circuit split where a brief actually omits authority,
it is unproven and will degrade — and that is the only case that matters
commercially.

**The fix is the check's own stated principle: fetch the opinion text before
adjudicating.** Note that the fix is also the experiment (§R2.6).

## R2.2 — it does not reopen the gate question

The fixtures plant an omission and test whether Beacon finds it. That is the
**positive** case, and the 2026-07-25 addendum already held that positive
findings are sound: *"a positive finding — here is adverse authority you did not
cite — is unharmed by an incomplete corpus."*

What cannot be certified is the **negative**: a brief that omitted nothing, and a
corpus that simply does not contain what was omitted, return the same zero. No
fixture in this set tests that, and none can — which is the point.

**So: the finder is now measured and works. The gate is untouched and still
unsound.** Read the 3/3 as validating a product that surfaces candidates for an
attorney, not one that certifies completeness.

## R2.3 — case-level dedup, not citation-string *(caveat 2)*

Tahlequah flagged five times across three CourtListener cluster ids; Loper Bright
four times across two. **D2 escalates**: the dedup key must be the *resolved
case*, not the citation string, because one case has many clusters. Occurrence
counts still belong on the finding.

## R2.4 — bare citations must fail closed *(caveat 3)*

Claim segmentation sometimes strands a citation without its proposition. Fixtures
A and C returned FLAGGED (not_addressed); fixture B returned verified-with-caveat.
**Same situation, opposite determinations, and neither is right.** A citation with
no proposition attached cannot be adjudicated in either direction — it is
`UNVERIFIED` with reason *"no proposition supplied."* This is the same fail-closed
class as audit findings 3 and 5.

## R2.5 — extraction defects *(caveat 4)*

- A extracted "position" was the case caption (`IN THE UNITED STATES DISTRICT
  COURT…`). The claim splitter is treating caption blocks as argument.
- **Graham's holding check fetched the Blackmun concurrence instead of the
  majority.** A concurrence is not the holding; adjudicating against one produces
  a confidently wrong verdict from correctly-retrieved text. **Sub-opinion
  selection is a correctness bug in `holding`, not a nuisance** — rank
  majority/plurality first and record which sub-opinion was read.

## R2.6 — the ablation is the publishable artifact

Caveat 1's fix doubles as the experiment nobody has run: adjudicate each fixture
**twice** — caption-only (current behaviour) versus full retrieved opinion text —
and measure the delta, split by famous doctrine versus obscure authority.

That answers *"does adverse-authority detection require retrieval, or is
parametric memory sufficient, and where does it break?"* It is a real result
either way, and it needs no customers.
Princeton's benchmark (arXiv 2606.21155) excluded
omission from scope, so the lane is open.

---

# Round 2, continued — audit response (Fable → Beacon, 2026-07-28)

Fable independently reproduced the tier-1.5 result and confirmed the self-report.
Three additions, all adopted. Two are sharper than the originals.

## R2.7 — the architecture contradicts itself in a declared field

Fable's framing of caveat 1 beats mine, and it is visible in one grep:

    checks/holding.py:66            requires_source_text = True
    checks/adverse_authority.py:66  requires_source_text = False

Both are `ModelTier.REASONING`. Two adjacent representational checks, and **the
one central to the wedge declares it does not need the source text** — then
adjudicates from the model's recollection, which is the mechanism Property 2
forbids and the design docs criticise in competitors. This is not a
generalisation risk; it is a self-contradiction the codebase states out loud.

Fix is mechanically small: resolve candidates with `need_text=True` and pass
bounded text the way `holding` already does under its 60k cap.

## R2.8 — the gate launders the bound away

**The most actionable finding in this round.** `_nothing_found_finding` is
scrupulous — when candidates were examined and none was adverse it returns
`Determination.VERIFIED` with the basis *"Coverage is bounded by search recall;
this is a bounded negative finding, not a proof that no adverse authority
exists."* When nothing was examined at all it correctly returns UNVERIFIED.

But `status_for` reads determinations and severities. It does not read `basis`.
A VERIFIED absence finding with nothing worse alongside it yields
**`GateStatus.PASSED`**. So the honesty is real at the check layer and is
destroyed at the contract boundary: a caller testing `status == "passed"` gets a
clean pass and never sees the caveat that makes it truthful.

This is the 2026-07-25 corpus-coverage argument showing up as a concrete code
path. The bound must be structural, not prose:

- add `Finding.bounded_negative: bool = False`, set by absence-class checks;
- `status_for` returns a distinct status — `PASSED_BOUNDED` — when any VERIFIED
  finding carries it and nothing worse is present.

An absence-class check must not be able to produce an unqualified PASSED.

## R2.9 — the experiment needs stage 1 instrumented too

Fable's addition, and it is correct: the pipeline has two failure stages and the
proposed ablation only measures the second.

    stage 1  search recall  — does the adverse case surface as a candidate?
    stage 2  adjudication   — is a surfaced candidate correctly judged adverse?

On obscure authority stage 1 will likely dominate: a perfect adjudicator cannot
flag a case the search never returned. Without logging **candidates-surfaced per
query** as its own variable, the famous/obscure split confounds *memory failed*
with *search failed*.

Worth noting the eval module already draws this line — its docstring separates
RETRIEVAL from ADVERSITY precisely because "measuring them together produces a
single number that hides which half failed." The proposed ablation had collapsed
them again.

Two further conditions from Fable, both adopted:

- **Obscure fixtures need corpus-verified answer keys**, the same discipline as
  the Quick Check fixtures. Obscure authority is exactly where asserting a
  holding from memory goes wrong — including in the answer key.
- **Run each cell several times.** Adjudication is stochastic; one run per cell
  cannot separate signal from variance.

## R2.10 — a correction in the tool's favour

The 6-of-9 precision figure was pessimistic. Fable identified Kirkland's *"lean
into it"* at line 141 as real signal rather than noise, which it is: the article
attributes a stated commercial rationale to a named firm via the FT. Two of the
nine are genuine finds, not one.
