"""Order claims for a REASONING check. Never answer its question, never drop one.

🔑 THE TENSION THIS RESOLVES, STATED BEFORE THE CODE.
The capability measured for Jev -- does a brief's characterisation misrepresent
the opinion, grounded F1 0.69 -- maps onto `holding_misrepresentation`, which is a
REASONING-tier check. `TypeSafeVerifier` REFUSES `ModelTier.REASONING` by design,
because the vendor documents multi-hop degradation and a holding is that shape.

Both decisions are right and together they say: Jev cannot BE that check. So this
is not a check. It is a `ClaimRanker`, and the distinction is load-bearing:

    a Check     returns Findings -- a determination that goes in front of a court
    this        returns a QUEUE POSITION -- which claim the expensive model sees first

Nothing here ever constructs an `Adjudication` or a `Finding`. The REASONING model
still answers every claim, so the cheap model's opinion never substitutes for the
expensive one.

🛑 AND THE CONDITION UNDER WHICH THAT ARGUMENT FAILS, because it is one sentence
away. Ranking is legitimate ONLY while the whole queue is processed. The moment an
ordering is used to run the expensive check on the top N, this stops being a
ranker and becomes a gate -- and prompt injection suppressed 28 of 50 correct
detections (56%, control 0 of 50), so a gate here is a bypass with a measured
success rate. `ReviewQueue.assert_all_reviewed()` is what keeps the distinction
checkable instead of aspirational. Use it.

📌 WHAT THE ORDERING IS WORTH, measured rather than asserted. Reviewing in Jev
order against random order, items needed to have seen a given share of the
misrepresentations: 25% in 29 vs 189 (6.5x), 50% in 61 vs 377 (6.2x), 75% in 132
vs 567 (4.3x), 90% in 457 vs 677 (1.5x), 100% in 718 vs 748 (1.04x).

⚠️ So the gain is real, large at the front, and GONE by the ninetieth percentile
-- which follows from recall near 0.68 and is not a defect. Read it as
latency-to-finding. It is NOT a reduction in work: the REASONING check still runs
on everything, and this adds cost rather than removing it. It pays where a HUMAN
is the scarce resource and reviews in order.

⚠️ SCOPE. Every number above comes from LePhantomCite -- federal appellate briefs.
Beacon's eDiscovery arena (privilege logs, productions, ESI orders) is UNMEASURED
for this model, and these figures must not be quoted for it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from beacon.verifier.triage import DRIFT_BAND, ReviewQueue, triage
from beacon.verifier.typesafe import ModelDrifted, StateTooLarge, TypeSafeVerifier

#: Asked of the SOURCE text, about ONE claim. Deliberately the same shape as the
#: question measured in `evals/typesafe_shadow_content.py` -- a ranker validated by
#: one prompt and shipped with another is not the thing that was validated.
RANK_QUESTION = (
    "The text above is the full source of {authority!r}. A filing cites it and "
    "characterises it as follows:\n\n    {claim}\n\n"
    "Does that characterisation MISREPRESENT what this source actually says or "
    "held? Answer true only if the filing attributes to this source a holding, a "
    "fact, or a statement that it does not support. Ordinary summarising, "
    "paraphrase, selective emphasis, and advocacy framing are NOT "
    "misrepresentation. A characterisation that is accurate but incomplete is NOT "
    "misrepresentation."
)
TRUE_MEANS = "the filing attributes something to this source that the source does not support"
FALSE_MEANS = "the characterisation is supported by the source, allowing for paraphrase and emphasis"

#: The operating point measured for this question on this model version. Held here
#: rather than passed by callers so it cannot drift silently from the evidence.
#: `reports/jev_content.json`; held out at 0.6737 over 400 record-level splits.
MEASURED_THRESHOLD = 0.945


class ClaimRanker:
    """Scores claims for suspicion and returns a queue over ALL of them."""

    def __init__(
        self,
        verifier: TypeSafeVerifier,
        *,
        threshold: float = MEASURED_THRESHOLD,
        drift_band: float = DRIFT_BAND,
    ) -> None:
        self._v = verifier
        self._threshold = threshold
        self._drift_band = drift_band

    async def rank(
        self,
        claims: Sequence[Any],
        source_texts: Mapping[str, str],
    ) -> ReviewQueue:
        """Order `claims` by suspicion. Every claim_id comes back.

        `source_texts` maps an authority key to its retrieved text. A claim whose
        source is MISSING, OVERSIZED, or whose call FAILS scores None and lands in
        the INDETERMINATE band -- above routine work, never below it. An item
        nobody could score is not an item nobody needs to look at.
        """
        scores: dict[str, float | None] = {}

        for claim in claims:
            cid = claim.claim_id
            authorities = [self._key(a) for a in (claim.cited_authorities or [])]
            usable = [(k, source_texts[k]) for k in authorities if source_texts.get(k)]

            if not usable:
                # No retrievable source. FAIL CLOSED: unscored, not cleared.
                scores[cid] = None
                continue

            best: float | None = None
            for key, text in usable:
                p = await self._score_one(claim.text, key, text)
                if p is None:
                    continue
                # A claim citing several authorities takes its MOST suspicious one.
                # A claim with one bad cite is a claim worth looking at early, and
                # averaging would bury it under its well-supported neighbours.
                best = p if best is None else max(best, p)
            scores[cid] = best

        return triage(scores, threshold=self._threshold, drift_band=self._drift_band)

    @staticmethod
    def _key(authority: Any) -> str:
        for attr in ("citation", "reporter_citation", "key", "id"):
            val = getattr(authority, attr, None)
            if val:
                return str(val)
        return str(authority)

    async def _score_one(self, claim_text: str, authority: str, source: str) -> float | None:
        question = RANK_QUESTION.format(authority=authority, claim=claim_text)
        try:
            out = await self._v.batch_noul(
                state=source, questions={"rank": (question, TRUE_MEANS, FALSE_MEANS)}
            )
        except StateTooLarge:
            # Refused rather than truncated: a truncated state yields a confident
            # answer about a document nobody read. Unscored -> INDETERMINATE.
            return None
        except ModelDrifted:
            # 🛑 RE-RAISED EXPLICITLY, and the ordering matters.
            #
            # ModelDrifted subclasses RuntimeError, so the `except Exception`
            # below CATCHES IT. An earlier version of this method carried a
            # comment saying it was "deliberately not caught" while the code
            # swallowed it — a silent model substitution would have degraded into
            # an unscored item, indistinguishable from a slow network, under a
            # comment asserting the opposite. The clause is what makes the
            # sentence true.
            raise
        except Exception:
            # Transport, rate limit, malformed response: unscored, which the
            # triage layer renders INDETERMINATE rather than routine.
            return None
        return out.get("rank", {}).get("p")
