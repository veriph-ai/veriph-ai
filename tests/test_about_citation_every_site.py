"""The `about_citation` field at every site that sets it, not only the ones reached.

`tests/test_about_citation_per_citation.py` runs a two-citation claim through each
check and asserts the findings a VERIFIED quotation or holding produce. That leaves
several sites unexercised: the four claim-wide findings (which name the claim's first
citation only when it is the sole one), the FLAGGED findings on a string cite, and the
abstention policy's replacement finding. A wrong `about_citation` at any of those
places would pass every test the previous job added.

Each test below builds its claim offline, the way the per-citation file does: a stub
ground truth resolves each citation to its own text and a stub verifier answers the
holding question. Findings are selected by determination and summary, and the test
asserts the finding it means exists before asserting what it carries.

Two deliberate choices, noted here because the fixtures are otherwise invisible:

- The quote-check tests that need a real accusation pass `accuse=True`. The shipped
  default (`accuse=False`, the launch scope) reports every miss as one UNVERIFIED row,
  so no FLAGGED finding exists to inspect.
- The quote fixtures that expect a FLAGGED finding are built so no abstention condition
  can rewrite it. In particular the quotation is verified against NO citation of the
  claim, because condition 2 would otherwise abstain a miss that a co-cited case
  verified — which is exactly the trap the brief warns about.
"""

from __future__ import annotations

import asyncio

from beacon.checks.base import CheckContext
from beacon.checks.holding import HoldingMisrepresentationCheck
from beacon.checks.quote_integrity import QuoteIntegrityCheck
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import (
    Authority,
    Claim,
    Determination,
    MatterContext,
)
from beacon.verifier.base import Adjudication

CITE_A = "111 F.3d 1"
CITE_B = "222 F.3d 2"

#: Over the 2,000-character holding floor and carrying a reasoning marker, so the
#: holding check adjudicates rather than reporting the source insufficient.
OPINION_A = (
    "Because the statute reaches every common carrier, we hold that the duty "
    "applies to all of them. "
) * 60
OPINION_B = (
    "The question presented is whether the contract permits recovery, and we "
    "conclude that it does. "
) * 60

#: Present in A only. Used where a quotation must verify somewhere and miss elsewhere.
QUOTE_IN_A = "the duty applies to all of them"

#: Filler long enough that `absence_claim_support` licenses an absence claim.
_FILLER = "The panel reviewed the record and the parties' submissions at length. " * 40

#: A long passage with two content words altered in the quotation below, so the match
#: is NEAR_MISS (a misquotation) rather than NOT_FOUND, and condition 4 sees two
#: changes and does not write it off as a transcription artifact.
PASSAGE = (
    "a party seeking a continuance must show that the delay was necessary to secure "
    "evidence material to the defense and that diligent efforts to obtain that "
    "evidence were made before the scheduled trial date"
)
MISQUOTE = PASSAGE.replace("diligent", "reasonable").replace(
    "necessary", "essential"
)

#: Under the 1,000-character absence floor: a miss against it is UNVERIFIED rather than
#: FLAGGED, so the tests below have exactly ONE flagged finding — the second citation's.
STUB_A = "Affirmed." * 20

#: Absent from both opinions, long enough to be a quotation, with no shared anchor.
ABSENT = (
    "the equitable doctrine of laches bars stale claims only where the defendant "
    "shows prejudice from the long delay"
)

#: Under the 40-character floor at which a span is treated as a quotation, so
#: condition 3 abstains. Absent from both opinions.
SHORT = "the panel so held"


class _Verifier:
    """Answers the holding question per citation: A is supported, B is contradicted."""

    class identity:
        @staticmethod
        def model() -> str:
            return "stub"

    def assert_independent(self) -> None:
        return None

    async def adjudicate(self, **kwargs):
        claim = kwargs.get("claim", "")
        if CITE_B in claim:
            return Adjudication(answer="CONTRADICTED", reasoning="it says the opposite")
        return Adjudication(answer="SUPPORTED", reasoning="the opinion says so")


class _Audit:
    def append(self, *a, **k) -> str:
        return "no-audit"


class _ResolvingSource:
    """Resolve each citation to its own text, as the per-citation file's stub does."""

    name = "test"

    def __init__(self, texts: dict[str, str]) -> None:
        self._texts = texts

    def corpus_version(self):
        return {"snapshot": "test"}

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return Resolution(
            found=True,
            authority=Authority(citation=citation, retrieved_from="test"),
            full_text=self._texts[citation],
            opinion_type="010combined",
            # True so the holding check's adverse path reaches FLAGGED instead of
            # withholding for an unconfirmed caption.
            name_confirmed=True,
        )

    async def search(self, q, *, jurisdiction=None, limit=10):
        return []


def _ctx(texts: dict[str, str] | None = None) -> CheckContext:
    return CheckContext(
        ground_truth=_ResolvingSource(
            texts or {CITE_A: OPINION_A, CITE_B: OPINION_B}
        ),
        verifier=_Verifier(),
        audit=_Audit(),
        correlation_id="t",
        context=MatterContext(jurisdiction="ca2"),
        content_digest="t",
    )


def _claim(text: str, cites: list[str], quoted: list[str] | None = None) -> Claim:
    return Claim(
        claim_id="c1",
        text=text,
        cited_authorities=[Authority(citation=c) for c in cites],
        quoted_texts=quoted or [],
    )


def _holdings(claim: Claim, texts: dict[str, str] | None = None):
    return asyncio.run(
        HoldingMisrepresentationCheck().run([claim], _ctx(texts))
    ).findings


def _quotes(claim: Claim, texts: dict[str, str] | None = None, *, accuse: bool = False):
    return asyncio.run(
        QuoteIntegrityCheck(accuse=accuse).run([claim], _ctx(texts))
    ).findings


def _one(findings, *, determination: Determination, prefix: str):
    """The single finding with this determination whose summary begins `prefix`."""
    hits = [
        f
        for f in findings
        if f.determination is determination and (f.summary or "").startswith(prefix)
    ]
    assert len(hits) == 1, [
        (str(f.determination), f.about_citation, f.summary) for f in findings
    ]
    return hits[0]


# ─────────────────────────────────────────────────────────────────────────────────────
# 1. The four claim-wide findings. Each names its first citation only when the claim
#    has exactly one, and None when it has more.
# ─────────────────────────────────────────────────────────────────────────────────────


def test_holding_no_proposition_is_claim_wide_on_a_string_cite():
    claim = _claim("111 F.3d 1; 222 F.3d 2.", [CITE_A, CITE_B])
    finding = _one(
        _holdings(claim),
        determination=Determination.NOT_APPLICABLE,
        prefix="Not applicable: No proposition could be identified for",
    )
    assert finding.about_citation is None


def test_holding_no_proposition_names_a_sole_citation():
    claim = _claim("111 F.3d 1.", [CITE_A])
    finding = _one(
        _holdings(claim),
        determination=Determination.NOT_APPLICABLE,
        prefix="Not applicable: No proposition could be identified for",
    )
    assert finding.about_citation == CITE_A


_EXTRACTED_TEXT = "The panel said “the duty applies to all of them” in its opening line."
_NOT_QUOTED_TEXT = "The statute applies to all carriers."
_UNPAIRED_TEXT = (
    'The panel held that "the duty applies to all of them" and, later, '
    '"the statute reaches every carrier.'
)


def test_quotation_present_but_not_extracted_is_claim_wide_on_a_string_cite():
    claim = _claim(_EXTRACTED_TEXT, [CITE_A, CITE_B])
    finding = _one(
        _quotes(claim),
        determination=Determination.UNVERIFIED,
        prefix=f"{CITE_A}: quotation present but not extracted",
    )
    assert finding.about_citation is None


def test_quotation_present_but_not_extracted_names_a_sole_citation():
    claim = _claim(_EXTRACTED_TEXT, [CITE_A])
    finding = _one(
        _quotes(claim),
        determination=Determination.UNVERIFIED,
        prefix=f"{CITE_A}: quotation present but not extracted",
    )
    assert finding.about_citation == CITE_A


def test_cited_without_a_quotation_is_claim_wide_on_a_string_cite():
    claim = _claim(_NOT_QUOTED_TEXT, [CITE_A, CITE_B])
    finding = _one(
        _quotes(claim),
        determination=Determination.NOT_APPLICABLE,
        prefix=f"Not applicable: {CITE_A} is cited without a quotation",
    )
    assert finding.about_citation is None


def test_cited_without_a_quotation_names_a_sole_citation():
    claim = _claim(_NOT_QUOTED_TEXT, [CITE_A])
    finding = _one(
        _quotes(claim),
        determination=Determination.NOT_APPLICABLE,
        prefix=f"Not applicable: {CITE_A} is cited without a quotation",
    )
    assert finding.about_citation == CITE_A


def test_further_unpaired_quotation_is_claim_wide_on_a_string_cite():
    claim = _claim(_UNPAIRED_TEXT, [CITE_A, CITE_B], quoted=[QUOTE_IN_A])
    finding = _one(
        _quotes(claim),
        determination=Determination.UNVERIFIED,
        prefix=f"{CITE_A}: a further quotation present but not extracted",
    )
    assert finding.about_citation is None


def test_further_unpaired_quotation_names_a_sole_citation():
    claim = _claim(_UNPAIRED_TEXT, [CITE_A], quoted=[QUOTE_IN_A])
    finding = _one(
        _quotes(claim),
        determination=Determination.UNVERIFIED,
        prefix=f"{CITE_A}: a further quotation present but not extracted",
    )
    assert finding.about_citation == CITE_A


# ─────────────────────────────────────────────────────────────────────────────────────
# 2. A FLAGGED finding about the SECOND citation of a string cite names the second.
# ─────────────────────────────────────────────────────────────────────────────────────


def test_holding_flagged_second_citation_names_the_second():
    claim = _claim("The statute applies to all carriers.", [CITE_A, CITE_B])
    findings = _holdings(claim)

    flagged = [f for f in findings if f.determination is Determination.FLAGGED]
    assert len(flagged) == 1, [
        (str(f.determination), f.about_citation, f.summary) for f in findings
    ]
    finding = flagged[0]
    assert finding.about_citation == CITE_B
    assert finding.about_citation != CITE_A
    assert CITE_B in finding.summary and CITE_A not in finding.summary


def test_quote_misquote_of_second_citation_names_the_second():
    texts = {CITE_A: STUB_A, CITE_B: f"{_FILLER} {PASSAGE} {_FILLER}"}
    claim = _claim(f'The panel held that "{MISQUOTE}".', [CITE_A, CITE_B], quoted=[MISQUOTE])
    findings = _quotes(claim, texts, accuse=True)

    flagged = [f for f in findings if f.determination is Determination.FLAGGED]
    assert len(flagged) == 1, [
        (str(f.determination), f.about_citation, f.summary) for f in findings
    ]
    finding = flagged[0]
    assert finding.summary.startswith(f"Quotation misquotes {CITE_B}")
    assert finding.about_citation == CITE_B
    assert finding.about_citation != CITE_A
    assert CITE_A not in finding.summary

    # The FIRST citation resolves to a stub under the absence floor, so its miss is
    # an UNVERIFIED finding. It must name the first citation, not the second.
    insufficient = [
        f
        for f in findings
        if f.determination is Determination.UNVERIFIED
        and (f.summary or "").startswith(f"Quotation from {CITE_A}")
        and (f.summary or "").endswith("(source text insufficient for an absence claim)")
    ]
    assert len(insufficient) == 1, [
        (str(f.determination), f.about_citation, f.summary) for f in findings
    ]
    assert insufficient[0].about_citation == CITE_A
    assert insufficient[0].about_citation != CITE_B


def test_quote_not_found_in_second_citation_names_the_second():
    texts = {CITE_A: STUB_A, CITE_B: f"{_FILLER} {OPINION_B}"}
    claim = _claim(f'The panel held that "{ABSENT}".', [CITE_A, CITE_B], quoted=[ABSENT])
    findings = _quotes(claim, texts, accuse=True)

    flagged = [f for f in findings if f.determination is Determination.FLAGGED]
    assert len(flagged) == 1, [
        (str(f.determination), f.about_citation, f.summary) for f in findings
    ]
    finding = flagged[0]
    assert finding.summary.startswith(f"Quotation not found in {CITE_B}")
    assert finding.about_citation == CITE_B
    assert finding.about_citation != CITE_A
    assert CITE_A not in finding.summary

    # The FIRST citation resolves to a stub under the absence floor, so its miss is
    # an UNVERIFIED finding. It must name the first citation, not the second.
    insufficient = [
        f
        for f in findings
        if f.determination is Determination.UNVERIFIED
        and (f.summary or "").startswith(f"Quotation from {CITE_A}")
        and (f.summary or "").endswith("(source text insufficient for an absence claim)")
    ]
    assert len(insufficient) == 1, [
        (str(f.determination), f.about_citation, f.summary) for f in findings
    ]
    assert insufficient[0].about_citation == CITE_A
    assert insufficient[0].about_citation != CITE_B


# ─────────────────────────────────────────────────────────────────────────────────────
# 3. The abstention replacement keeps the citation of the accusation it replaces.
# ─────────────────────────────────────────────────────────────────────────────────────


def test_abstention_replacement_names_the_second_citation():
    texts = {CITE_A: STUB_A, CITE_B: f"{_FILLER} {OPINION_B}"}
    claim = _claim(
        f'The panel stated "{SHORT}" without more.', [CITE_A, CITE_B], quoted=[SHORT]
    )
    findings = _quotes(claim, texts, accuse=True)

    # No accusation survives: the short span is withheld by condition 3.
    assert Determination.FLAGGED not in {f.determination for f in findings}, [
        (str(f.determination), f.about_citation, f.summary) for f in findings
    ]
    hits = [
        f
        for f in findings
        if f.determination is Determination.UNVERIFIED
        and f"Quotation from {CITE_B} NOT VERIFIED and not accused" in (f.summary or "")
    ]
    assert len(hits) == 1, [
        (str(f.determination), f.about_citation, f.summary) for f in findings
    ]
    finding = hits[0]
    assert "not_a_quotation" in finding.summary
    assert finding.about_citation == CITE_B
    assert finding.about_citation != CITE_A

    # The FIRST citation resolves to a stub under the absence floor, so its miss is
    # an UNVERIFIED finding. It must name the first citation, not the second.
    insufficient = [
        f
        for f in findings
        if f.determination is Determination.UNVERIFIED
        and (f.summary or "").startswith(f"Quotation from {CITE_A}")
        and (f.summary or "").endswith("(source text insufficient for an absence claim)")
    ]
    assert len(insufficient) == 1, [
        (str(f.determination), f.about_citation, f.summary) for f in findings
    ]
    assert insufficient[0].about_citation == CITE_A
    assert insufficient[0].about_citation != CITE_B
