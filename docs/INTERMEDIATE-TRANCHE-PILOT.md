# Intermediate-court tranche — method pilot

**2026-08-26.** Method established and stress-tested before committing to 50
states. Schema adopted from the ESI-order corpus rather than invented.

## The method works

**California, as the clean case.** The corpus returns the rule verbatim from the
state's own supreme court — *Auto Equity Sales, Inc. v. Superior Court*,
57 Cal. 2d 450 (1962):

> "Decisions of every division of the District Courts of Appeal are binding upon
> all the justice and municipal courts and upon all the superior courts of this
> state, and this is so whether or not the superior court is acting as a trial
> or appellate court."

**A quotable primary source with a pincite, from the issuing authority's own
text.** That satisfies the sourcing rule: no record enters from a search
summary, a tracker, or a secondary description.

⚠️ **And the same pass caught an unsourced claim I had already shipped.** My
`NOT_COVERED` string asserted *"California districts do not bind each other"*
from memory. Auto Equity establishes that every division binds all trial courts
and that where appellate decisions conflict the inferior court *"can and must
make a choice"* — which **implies** no single district controls and never
states it. Removed rather than left standing.

## 🔴 The awkward states broke the naive approach three ways

**Piloting on the clean case would have shipped all three.**

### 1. CourtListener's `SA` bucket is not a structural signal

| id | filed as | actually |
|---|---|---|
| `oklacrimapp` | `SA` | **a court of LAST RESORT** for criminal matters |
| `delsuperct` | `SA` | **a TRIAL court** (Superior Court of Delaware) |
| `wvactapp` | `SA` | genuinely an intermediate appellate court |

> ### 🔑 The `SA` bucket mixes courts of last resort, intermediate appellate courts, and trial courts. Anything reading it as "the intermediate court" inherits all three.

**Third instance today of the same defect** — after `texcrimapp` as `S` against
`oklacrimapp` as `SA`. **The taxonomy is a field trusted for a structural
question it was never built to answer.** Confirms the split adopted here: state
authority for rules, CourtListener for identifiers only.

### 2. Texas district courts are `in_use=False`

`txctapp1` through `txctapp14` — the district-specific courts of appeals, which
are exactly what a Texas intermediate rule must key on — are all marked not in
use, with a generic `texapp` alongside. **A researched Texas district rule would
have nothing to bind to.** Plumbing gap, distinct from the research.

### 3. West Virginia carries a real effective date

`wvactapp`, `start_date=2022-07-01`. **The state had no intermediate appellate
court before that.** So a WV record needs `effective_date` populated and cannot
be a timeless row — the case that proves the currency fields are load-bearing
rather than decorative.

## Schema — adopted, with the correction that matters

**Two levels (order/requirement → jurisdiction/rule), plus the
subject test: *what is this a property OF?***

| state | property of | home |
|---|---|---|
| rule established, source quoted | the court's rule | the **rule record** |
| **no intermediate appellate court exists** | **the state's judicial structure** | the **jurisdiction record** |
| not established from primary source | **our research** | **coverage level** |

🛑 **The middle one is a DETERMINATE ANSWER, not missing data.** Wyoming and
Montana have no intermediate appellate court; asked whether intermediate
decisions bind, the honest return is *the premise does not apply*, cited to the
state's judicial structure — **never `UNKNOWN`.**

⚠️ **That is "definitional certainty reported as an
uncertainty", and the natural encoding walks straight into it**: these are among
the most certain rows in the set, and filing them with the genuine gaps makes
coverage look *worse* than it is. **The flattering error and the
self-deprecating one are both fixed by the subject test; neither is fixed by
adding a third enum value to one field.**

## 🔴 A design requirement that gates applying any rule

**Whether an intermediate decision binds depends on WHICH court the brief is in.**
NC Court of Appeals binds an NC trial court and does **not** bind the NC Supreme
Court. The current forum convention — `state:nc`, meaning "a court of North
Carolina" — has no level, and is correct today only because the court of last
resort binds every court of the state.

**So the tranche needs a level before any researched rule is applicable:**

- `state:nc` — any court of that state → CoLR only. **Semantics preserved.**
- `state:nc:trial` — → CoLR + intermediate, per the state's rule
- `state:nc:app` — → CoLR + horizontal stare decisis, per the state's rule

⭐ **Keeping `state:nc` as-is means the new capability is opt-in and no existing
caller changes meaning.**

## Fail-closed requirement, carried forward

`_resolve_local` builds an `Authority` with **no** `court` or `jurisdiction`.
A rule keyed on `jurisdiction` sees `None` on that branch and **must abstain,
never fall through to a default forum**. Needs its own positive control:
construct a candidate resolved through the local path and confirm the rule
abstains rather than guessing.

## Re-check trigger — structural, not calendar

A `superseded_by` pointer that resolves, a `status` other than `in_force`, or a
`retrieved_date` older than the most recent amendment to the state's judiciary
article. **A date alone says the record is old; it does not say the world
moved.**

## Status

**Method proven, schema settled, three plumbing gaps identified. No state records
written yet** — the awkward states were run first deliberately, and they changed
the design. Writing records against the pre-pilot design would have produced 50
rows needing migration.

---

## 🛑 The corpus method does NOT reach the structurally-N/A list (2026-08-26)

**Tested, because the structurally-N/A row is the one thing blocking the
published artifact's affirmative claim, and it is the row I refused to write
from recollection.**

**Hypothesis:** if state supreme courts state their own binding rules in their
own opinions — as California does in *Auto Equity* — they may also state their
own structure, giving a primary source for "this state has no intermediate
appellate court."

**Result: 1 hit across 120,000 opinions, and it is a false positive** — SCOTUS
in *Hunt v. Cromartie* discussing the absence of intermediate review of a
district court's findings, which is a procedural posture and not a statement
about any state's judiciary.

### 🔑 Why it fails, and the distinction is the useful part

**A binding rule is the SUBJECT of opinions.** Courts write at length about
whether they are bound, because litigants dispute it. *Auto Equity* exists
because someone argued a trial court could disregard a Court of Appeal decision.

**"This state has no intermediate appellate court" is not the subject of
anything.** It is a constitutional fact nobody litigates, so no court writes an
opinion establishing it. **The absence of an entity does not generate case law.**

> ### ⭐ Two facts of the same apparent kind — both "structural facts about a state's judiciary" — live in completely different sources, and a method that reaches one does not reach the other.

### What this means for the tranche

| question | primary source | reachable from the corpus |
|---|---|---|
| does the intermediate court bind lower courts? | the state's own case law | ✅ **yes, demonstrated** |
| does the state HAVE an intermediate court? | the state constitution's judiciary article, or its court-structure statute | ❌ **no** |

🛑 **So the structurally-N/A list needs a source this repository does not hold.**
CourtListener's court records carry `start_date` and `appeals_to`, which look
like an answer — **and its structural taxonomy is exactly what is already on
record as unreliable for this class of question**, having filed a court of last
resort, a genuine intermediate court and a trial court in one bucket. Using it
here would be substituting a known-bad instrument because it is the one in
reach.

⭐ **Recorded as a stop rather than pushed further.** The list stays unwritten,
the artifact's affirmative row stays unpublished, and both are correct until a
constitutional source is read.
