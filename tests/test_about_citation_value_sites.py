"""The VALUE of `about_citation` at fourteen sites that set it.

`tests/test_about_citation_per_citation.py`, `tests/test_about_citation_explicit.py`
and `tests/test_about_citation_every_site.py` exercise other places that set the
field. This file covers fourteen more, listed in the brief: each is reached with a
claim citing two authorities, where the finding made at the place under test is
about the SECOND. A test selects that finding (by determination and summary, and
where two places share a summary, by the basis line that distinguishes them),
asserts it exists exactly once, and then asserts its `about_citation` is the
second citation and is not the first. A wrong citation at any of these places
would therefore fail here rather than pass silently.

Fixtures are built offline, as in `tests/test_about_citation_every_site.py`: a stub
ground truth returns a `Resolution` per citation and a stub verifier answers the
holding question. Nothing under `src/` is imported beyond the public check and
schema types.

Deliberate choices, recorded because the fixtures are otherwise opaque:

- The first citation always resolves to an ordinary long opinion and, on the
  holding path, earns SUPPORTED from the verifier. That keeps the first citation's
  finding out of the way of the one under test.
- Where the quote check's launch-scope choke point (`accuse=False`) would turn a
  miss into an UNVERIFIED row before the site under test is reached, the test
  passes `accuse=True`. That is required for the sites that live inside
  `_finding_for`'s NOT_FOUND branch and for the short-source absence branch.
- The `identity_ambiguous`, `name_confirmed=None` and `name_confirmed=False`
  variants produce the SAME summary text. Each test additionally pins the basis
  sentence that belongs to its branch, so a test cannot pass by selecting a
  sibling branch.
- The second citation's text is shaped per site: a short stub for the
  source-insufficiency sites, a real passage for the bracket and mid-word sites,
  and a long ordinary opinion for the sites about identity and for the verified
  site.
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

#: Over the 2,000-character holding floor and carrying reasoning markers, so the
#: holding check adjudicates against it instead of reporting the source insufficient.
OPINION_A = (
    "Because the statute reaches every common carrier, we hold that the duty "
    "applies to all of them. "
) * 60
OPINION_B = (
    "The question presented is whether the contract permits recovery, and we "
    "conclude that it does. "
) * 60

#: Under the 2,000-character holding floor and the 1,000-character absence floor:
#: this text cannot support a holding question or a negative quotation claim.
SHORT = "Affirmed. " * 18

#: Absent from both opinions, long enough to count as a quotation.
ABSENT = (
    "the equitable doctrine of laches bars stale claims only where the defendant "
    "shows prejudice from the long delay"
)

#: Reaches BRACKETED_UNDER_GUARD: every unbracketed word places in the source, but
#: only five words sit outside the brackets (and the longest run is 8 characters).
#: One bracket replaces "attaches", so NORMALISED cannot absorb it.
BRACKETED_QUOTE = "the duty [applies] to all [common] carriers"
BRACKETED_SOURCE = (
    "the duty attaches to all common carriers, and therefore the panel concluded"
)

#: Reaches EDGE_INSIDE_WORD: "constitutional as applied challenge" is found only
#: inside the source's "unconstitutional as applied challenge".
EDGE_QUOTE = "constitutional as applied challenge"
EDGE_SOURCE = (
    "the court considered the unconstitutional as applied challenge and rejected it"
)

#: Present verbatim in OPINION_B only.
QUOTE_IN_B = "the contract permits recovery"

CLAIM_TEXT = "The statute applies to all carriers."


class _Identity:
    @staticmethod
    def model() -> str:
        return "stub"


class _Verifier:
    """SUPPORTED for the first citation; CONTRADICTED for the second, unless a
    custom answer is supplied for the second (the non-verdict site)."""

    identity = _Identity()

    def __init__(self, second_answer: str | None = None) -> None:
        self._second_answer = second_answer

    def assert_independent(self) -> None:
        return None

    async def adjudicate(self, **kwargs):
        claim = kwargs.get("claim", "")
        if CITE_B in claim:
            if self._second_answer is not None:
                return Adjudication(answer=self._second_answer, reasoning="stub")
            return Adjudication(answer="CONTRADICTED", reasoning="it says the opposite")
        return Adjudication(answer="SUPPORTED", reasoning="the opinion says so")


class _Audit:
    def append(self, *a, **k) -> str:
        return "no-audit"


class _Source:
    """Return the `Resolution` built for each citation."""

    name = "test"

    def __init__(self, resolutions: dict[str, Resolution]) -> None:
        self._resolutions = resolutions

    def corpus_version(self):
        return {"snapshot": "test"}

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return self._resolutions[citation]

    async def search(self, q, *, jurisdiction=None, limit=10):
        return []


def _resolved(citation: str, text: str | None = OPINION_A, **fields) -> Resolution:
    """A found resolution carrying `text` (or none) and the given identity fields."""
    return Resolution(
        found=True,
        authority=Authority(citation=citation, retrieved_from="test"),
        full_text=text,
        opinion_type=fields.pop("opinion_type", "010combined"),
        **fields,
    )


def _context(resolutions: dict[str, Resolution], verifier: _Verifier) -> CheckContext:
    return CheckContext(
        ground_truth=_Source(resolutions),
        verifier=verifier,
        audit=_Audit(),
        correlation_id="t",
        context=MatterContext(jurisdiction="ca2"),
        content_digest="t",
    )


def _claim(quoted: list[str] | None = None) -> Claim:
    return Claim(
        claim_id="c1",
        text=CLAIM_TEXT,
        cited_authorities=[
            Authority(citation=CITE_A),
            Authority(citation=CITE_B),
        ],
        quoted_texts=quoted or [],
    )


def _holdings(resolutions: dict[str, Resolution], verifier: _Verifier):
    return asyncio.run(
        HoldingMisrepresentationCheck().run(
            [_claim()], _context(resolutions, verifier)
        )
    ).findings


def _quotes(
    resolutions: dict[str, Resolution], quoted: list[str], *, accuse: bool
):
    return asyncio.run(
        QuoteIntegrityCheck(accuse=accuse).run(
            [_claim(quoted=quoted)], _context(resolutions, _Verifier())
        )
    ).findings


def _one(
    findings,
    *,
    determination: Determination,
    summary: str | None = None,
    prefix: str | None = None,
    basis_contains: str | None = None,
):
    """The single finding matching this determination and summary, exactly once.

    `basis_contains` separates the three identity-withholding branches, which share
    one summary string, so a test cannot pass by selecting a sibling branch.
    """
    hits = [
        f
        for f in findings
        if f.determination is determination
        and (
            (summary is not None and f.summary == summary)
            or (prefix is not None and (f.summary or "").startswith(prefix))
        )
        and (basis_contains is None or basis_contains in (f.basis or ""))
    ]
    assert len(hits) == 1, [
        (str(f.determination), f.about_citation, f.summary) for f in findings
    ]
    return hits[0]


def _assert_second(finding) -> None:
    assert finding.about_citation == CITE_B
    assert finding.about_citation != CITE_A


def _normal() -> dict[str, Resolution]:
    return {
        CITE_A: _resolved(CITE_A, OPINION_A),
        CITE_B: _resolved(CITE_B, OPINION_B),
    }


def _with_b(**fields) -> dict[str, Resolution]:
    resolutions = _normal()
    resolutions[CITE_B] = _resolved(CITE_B, **fields)
    return resolutions


# ─────────────────────────────────────────────────────────────────────────────────────
# holding.py — seven sites that set `about_citation=cited.citation`.
# ─────────────────────────────────────────────────────────────────────────────────────


def test_holding_unresolved_citation_names_the_second_citation():
    """holding.py:284 — the citation did not resolve."""
    resolutions = _normal()
    resolutions[CITE_B] = Resolution(
        found=False, unavailable_reason="no cluster at this citation"
    )
    finding = _one(
        _holdings(resolutions, _Verifier()),
        determination=Determination.UNVERIFIED,
        summary=f"Characterization of {CITE_B} unverified",
    )
    _assert_second(finding)
    assert "did not resolve" in finding.basis


def test_holding_insufficient_source_names_the_second_citation():
    """holding.py:307 — the citation resolved, but its text cannot support a
    holding question."""
    finding = _one(
        _holdings(_with_b(text=SHORT), _Verifier()),
        determination=Determination.UNVERIFIED,
        summary=f"{CITE_B} exists; characterization NOT verified (source text insufficient)",
    )
    _assert_second(finding)


def test_holding_unretrievable_text_names_the_second_citation():
    """holding.py:327 — the citation resolved, but its opinion text could not be
    retrieved."""
    finding = _one(
        _holdings(
            _with_b(text=None, sub_opinions=[(OPINION_B, "010combined")]),
            _Verifier(),
        ),
        determination=Determination.UNVERIFIED,
        summary=f"{CITE_B} exists; characterization NOT verified",
    )
    _assert_second(finding)
    assert "text could not be retrieved" in finding.basis


def test_holding_unreadable_verdict_names_the_second_citation():
    """holding.py:399 — the verifier's answer could not be read as a verdict."""
    finding = _one(
        _holdings(_normal(), _Verifier(second_answer="Hmm.")),
        determination=Determination.UNVERIFIED,
        summary=f"Characterization of {CITE_B} unresolved",
    )
    _assert_second(finding)


def test_holding_ambiguous_identity_withholds_about_the_second_citation():
    """holding.py:455 — an adverse verdict withheld: no case name, and more than one
    decision may sit at the citation."""
    finding = _one(
        _holdings(_with_b(identity_ambiguous=True), _Verifier()),
        determination=Determination.UNVERIFIED,
        summary=f"{CITE_B} could not be adjudicated: the case identity is not confirmed",
        basis_contains="GIVES NO CASE NAME and more than one decision may sit at",
    )
    _assert_second(finding)


def test_holding_uncompared_name_withholds_about_the_second_citation():
    """holding.py:482 — an adverse verdict withheld: no case name could be compared."""
    finding = _one(
        _holdings(_with_b(name_confirmed=None), _Verifier()),
        determination=Determination.UNVERIFIED,
        summary=f"{CITE_B} could not be adjudicated: the case identity is not confirmed",
        basis_contains="NO CASE NAME COULD BE COMPARED",
    )
    _assert_second(finding)


def test_holding_one_party_caption_withholds_about_the_second_citation():
    """holding.py:505 — an adverse verdict withheld: only one party of the caption
    could be compared."""
    finding = _one(
        _holdings(_with_b(name_confirmed=False), _Verifier()),
        determination=Determination.UNVERIFIED,
        summary=f"{CITE_B} could not be adjudicated: the case identity is not confirmed",
        basis_contains="ONLY ONE PARTY OF THE CAPTION COULD BE COMPARED",
    )
    _assert_second(finding)


# ─────────────────────────────────────────────────────────────────────────────────────
# quote_integrity.py — seven sites that set `about_citation=cited.citation`.
# ─────────────────────────────────────────────────────────────────────────────────────


def test_quote_unretrievable_text_names_the_second_citation():
    """quote_integrity.py:1935 — the cited text could not support a quotation check."""
    finding = _one(
        _quotes(
            _with_b(text=None, sub_opinions=[(OPINION_B, "010combined")]),
            [ABSENT],
            accuse=False,
        ),
        determination=Determination.UNVERIFIED,
        summary=f"Quotation from {CITE_B} not verified",
    )
    _assert_second(finding)
    assert "was not checked" in finding.basis


def test_quote_short_source_absence_withheld_names_the_second_citation():
    """quote_integrity.py:2005 — a quotation not found, withheld: the cited text is
    too short to support a claim that the quotation is absent."""
    finding = _one(
        _quotes(_with_b(text=SHORT), [ABSENT], accuse=True),
        determination=Determination.UNVERIFIED,
        summary=(
            f"Quotation from {CITE_B} not verified "
            "(source text insufficient for an absence claim)"
        ),
    )
    _assert_second(finding)


def test_quote_bracket_guard_names_the_second_citation():
    """quote_integrity.py:2160 — the quotation's brackets stop it being verified."""
    finding = _one(
        _quotes(
            _with_b(text=f"{BRACKETED_SOURCE} {OPINION_B}"),
            [BRACKETED_QUOTE],
            accuse=False,
        ),
        determination=Determination.UNVERIFIED,
        summary=(
            f"Quotation from {CITE_B} not verified "
            "(too little unbracketed text to verify)"
        ),
    )
    _assert_second(finding)


def test_quote_edge_inside_word_names_the_second_citation():
    """quote_integrity.py:2186 — the quotation begins or ends inside a longer source
    word."""
    finding = _one(
        _quotes(
            _with_b(text=f"{EDGE_SOURCE} {OPINION_B}"),
            [EDGE_QUOTE],
            accuse=False,
        ),
        determination=Determination.UNVERIFIED,
        summary=(
            f"Quotation from {CITE_B} not verified "
            "(it begins or ends inside a source word)"
        ),
    )
    _assert_second(finding)


def test_quote_ambiguous_identity_withholds_about_the_second_citation():
    """quote_integrity.py:2239 — a quotation not found, withheld: no case name, and
    more than one decision may sit at the citation."""
    finding = _one(
        _quotes(_with_b(identity_ambiguous=True), [ABSENT], accuse=True),
        determination=Determination.UNVERIFIED,
        summary=(
            f"Quotation could not be checked against {CITE_B}: "
            "the case identity is not confirmed"
        ),
        basis_contains="GIVES NO CASE NAME and more than one decision may sit at",
    )
    _assert_second(finding)


def test_quote_one_party_caption_withholds_about_the_second_citation():
    """quote_integrity.py:2261 — a quotation not found, withheld: only one party of
    the caption could be compared."""
    finding = _one(
        _quotes(_with_b(name_confirmed=False), [ABSENT], accuse=True),
        determination=Determination.UNVERIFIED,
        summary=(
            f"Quotation could not be checked against {CITE_B}: "
            "the case identity is not confirmed"
        ),
        basis_contains="ONLY ONE PARTY OF THE CAPTION COULD BE COMPARED",
    )
    _assert_second(finding)


def test_quote_found_names_the_second_citation():
    """quote_integrity.py:2313 — the quotation was found in the cited text."""
    finding = _one(
        _quotes(_normal(), [QUOTE_IN_B], accuse=True),
        determination=Determination.VERIFIED,
        prefix=f"Quotation confirmed in {CITE_B}",
    )
    _assert_second(finding)
