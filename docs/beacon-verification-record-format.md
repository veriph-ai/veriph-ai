# Verification Record — Format v2

**Published 2026-08-26. This document is the normative format for the
portable verification record — the object a filer attaches to a filing and
a court or opposing counsel can verify with no software, account, or
network access. This page is pinned to the implementation by test: the
worked example below is verified by the test suite using a verifier written
from this page's procedure, and the reference implementation printed here is
executed against it. If either drifts, the build fails.**

## 1. Purpose and the bounded-claim rule

A verification record converts a vague assurance into specific, falsifiable
claims. It states which checks ran, against which corpus, on which date,
and what they found — and its verdict language is **bounded by coverage**:
the record says "searched this population, on this date, and found these,"
never "verified complete."

**The formatter-not-author rule (normative):** every sentence of verdict or
limitation language in a rendered record MUST be the verbatim text of a
finding produced by the checks, or part of this format's fixed skeleton.
A renderer that composes, paraphrases, or "improves" verdict language does
not conform. This rule is enforced by test against the reference exporter.

## 2. Required sections

| # | section | content |
|---|---|---|
| — | Header | record ID (the run's correlation id), production time UTC, format version |
| — | Document verified | filing identity as supplied; **document digest** (`sha256:` over the exact verified bytes); forum stated for binding-authority analysis; corpus snapshot identifier; coverage statement edition date |
| 1 | What this record is — and is not | fixed skeleton text (Appendix B) |
| 2 | Results | one row per check class: counts, and for search-shaped checks the population bound — rendered from finding text |
| 3 | Per-citation detail | citation, determination, basis (finding text verbatim, abridgement by truncation only) |
| 4 | What was NOT checked | the subsequent-history statement and every limitation finding of the run, verbatim |
| 5 | Search population | the document-scoped population findings of the adverse-authority search — scope, caps, retrieval ceilings — verbatim; per-candidate detail renders in §3, and a finding kept out of this section must still appear there (relocated, never dropped) |
| 6 | Integrity | the COMPLETE hash chain for the run (never summarised — a chain you do not have cannot be checked), the verification procedure, and the reference implementation |
| 7 | Reliance | fixed skeleton text: who can verify, requiring nothing but the document |
| — | Coverage statement | the full text of the Jurisdictional Coverage Statement edition named in the header, attached — a citation would depend on the future; the attachment does not |

## 3. Chain record schema

Each chain record is one JSON object per line (JSONL), fields:

| field | meaning |
|---|---|
| `event_id` | UUID of this record |
| `event_type` | e.g. `verification.requested`, `check.executed`, `verification.completed` |
| `recorded_at` | ISO-8601 UTC timestamp |
| `correlation_id` | ties every record of one verification together; equals the record ID in the header |
| `content_digest` | `sha256:` digest of the verified document |
| `payload` | event-specific data (counts, check names, snapshot ids) |
| `prev_hash` | the previous record's `record_hash`; sixty-four zeros for the first record |
| `record_hash` | SHA-256 over this record's other fields (below) |

**Hash computation:** `record_hash` = SHA-256 of the UTF-8 bytes of the
JSON serialisation of all fields except `record_hash` itself, with **keys
sorted** and **compact separators** (`,` and `:`). An edit, a reordering,
or a deletion before the last row breaks the chain unless the hashes are
recomputed. Rows dropped from the end are not detected. The chain is
tamper-APPARENT, not tamper-proof: it exposes an edit that does not
recompute the chain. It has no key, so it does not prove that the record
was not altered, and it does not prove that the producing run was honest —
a claim this format therefore never makes.

## 4. Verification procedure (normative)

1. Parse each line as JSON; remove `record_hash`.
2. Serialise the remaining object with sorted keys and compact separators;
   SHA-256 the UTF-8 bytes.
3. The digest must equal the removed `record_hash`, and each line's
   `prev_hash` must equal the previous line's `record_hash` (first line:
   sixty-four zeros).

Reference implementation (complete; Python standard library only):

```python
import hashlib, json, sys
prev = "0" * 64
for line in open(sys.argv[1]):
    r = json.loads(line)
    claimed = r.pop("record_hash")
    digest = hashlib.sha256(json.dumps(r, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()
    assert digest == claimed and r["prev_hash"] == prev, "CHAIN BROKEN"
    prev = claimed
print("INTACT")
```

## 5. Worked example (genuine — the test suite verifies these three records)

```jsonl
{"content_digest":"sha256:935b77479040e335dd15c903b01270345d58fe853dcdcc23fadb43e17367610d","correlation_id":"b7e2a1c4-5f03-4d8e-9a67-2f41c0d8e5b9","event_id":"f47ac10b-58cc-4372-a567-0e02b2c3d479","event_type":"verification.requested","payload":{"checks":["citation_existence","quote_integrity","holding_misrepresentation","adverse_authority_omission"],"jurisdiction":"wawd"},"prev_hash":"0000000000000000000000000000000000000000000000000000000000000000","record_hash":"bfc0d747076848a3abcc21a9790dc2edd57970becd57e46e3cf9ee08b8067fc8","recorded_at":"2026-08-26T18:12:04.118209+00:00"}
{"content_digest":"sha256:935b77479040e335dd15c903b01270345d58fe853dcdcc23fadb43e17367610d","correlation_id":"b7e2a1c4-5f03-4d8e-9a67-2f41c0d8e5b9","event_id":"9c5b94b1-35ad-49bb-b118-8e8fc24abf80","event_type":"ground_truth.retrieved","payload":{"citations_resolved":8,"citations_unresolved":1,"snapshot":"a9e8bb2cfc0be99d","source":"courtlistener-local"},"prev_hash":"bfc0d747076848a3abcc21a9790dc2edd57970becd57e46e3cf9ee08b8067fc8","record_hash":"1d088c2d40922dd7dbbda3409e370149179e4facc5883a49b87e5d8696c76f6d","recorded_at":"2026-08-26T18:12:09.442871+00:00"}
{"content_digest":"sha256:935b77479040e335dd15c903b01270345d58fe853dcdcc23fadb43e17367610d","correlation_id":"b7e2a1c4-5f03-4d8e-9a67-2f41c0d8e5b9","event_id":"2c1743a3-9d0f-4e1a-8b3c-6f2d5e884c1a","event_type":"check.executed","payload":{"check":"citation_existence","examined":9,"flagged":0,"unverified":2,"verified":7},"prev_hash":"1d088c2d40922dd7dbbda3409e370149179e4facc5883a49b87e5d8696c76f6d","record_hash":"9a5a39559b559abeb24ae096f1fecb0601289fe6eb67811b3b368dd44eb2a0bb","recorded_at":"2026-08-26T18:12:31.905513+00:00"}
```

## 6. Rendering constraints

- **The chain must survive as selectable, byte-exact text in every rendered
  form.** The hash input uses compact separators and sorted keys; a
  rendering pipeline that re-wraps lines, substitutes typographic
  characters, or rasterises the block breaks every hash while looking
  perfect — a false alarm on an honest record, in the one artefact whose
  value is that it verifies. Any PDF or print pipeline must carry a test:
  render, extract text, re-run the verifier, assert INTACT.
- The complete chain is always embedded. "Full record available on
  request" fails the portability constraint the moment "available" means
  asking the producer.

## Appendix A — versions

| version | release | what changed |
|---|---|---|
| Verification Record v2 | 1.2 | The heading reads "VERIFICATION RECORD" and the format line "Verification Record v2". The fixed skeleton text names no product. |
| Beacon Verification Record v1 | 1.0 and 1.1 | The first published format. |

Sections 2 to 6 are the same in both versions: the required sections, the chain record schema, the hash computation and the verification procedure. A v1 record is verified exactly as a v2 record is, and the reference implementation above reads either.

## Appendix B — fixed skeleton text

The invariant paragraphs (sections 1 and 7) are defined by the reference
exporter's `SKELETON` constant and pinned by the format test. They assert
nothing about any particular run.
