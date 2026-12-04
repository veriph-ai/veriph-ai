"""A quotation absence claim needs stronger evidence than a match does.

⚠️ **`QuoteIntegrityCheck` could FLAG a correctly-quoting brief.** Reported
2026-08-20 (multi-opinion cases: *Thai v.
Ashcroft* exists at 366 F.3d 790 and 389 F.3d 967). Investigating it found the
defect is broader than reported, and structural:

1. **`opinion_text` holds ONE row per cluster** (`cluster_id PRIMARY KEY`), and the
   loader's upsert keeps the lowest `type_rank`. Dissent is rank 9, concurrence 8,
   majority 0–4 — so **a cluster's dissent text is discarded at load.** A brief
   quoting a dissent is quoting the case correctly and had no way to match.
2. **17.6% of a 200,000-row sample store under 500 characters** — orders and
   summaries, not opinions. `can_support_representational_check` is
   `found and bool(full_text)`, so every one of them licensed an absence claim.

**Measured on the delivery document itself:** `841 F.2d 398`, one of the eight
citations in the Gamez brief Beacon actually ran, stores **187 characters**. The
amended *Thai* stores 516. Destfino stores 22,790 and Monell 95,343 — which is why
the real detection survives the fix.

**This inverts the standing recall-over-precision constraint, deliberately.** The
output here is an accusation, and a tool that accuses a correctly-quoting brief is
worse than one that abstains.
"""

from __future__ import annotations

import asyncio

import pytest

from beacon.checks.base import CheckContext
from beacon.checks.quote_integrity import QuoteIntegrityCheck
from beacon.groundtruth.courtlistener import MIN_TEXT_FOR_ABSENCE_CLAIM, Resolution
from beacon.schema import Authority, Claim, Determination, MatterContext

QUOTE = "the defendants could not tell which claims applied to them"
#: Long enough to clear the floor, and does NOT contain QUOTE.
FULL_OPINION = ("The court considered the pleading at length. " * 40)


class _Identity:
    def attest(self) -> str:
        return "none/none [test] test direct"


class _Verifier:
    identity = _Identity()

    def assert_independent(self) -> None:
        return None


class _Audit:
    def append(self, *a, **k) -> str:
        return "no-audit"


class _Source:
    name = "test"

    def __init__(self, resolution: Resolution) -> None:
        self._r = resolution

    def corpus_version(self):
        return {"snapshot": "test"}

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return self._r

    async def search(self, q, *, jurisdiction=None, limit=10):
        return []


def _run(resolution: Resolution, quote: str = QUOTE):
    ctx = CheckContext(
        ground_truth=_Source(resolution),
        verifier=_Verifier(),
        audit=_Audit(),
        correlation_id="t",
        context=MatterContext(jurisdiction="ca9"),
        content_digest="t",
    )
    claim = Claim(
        claim_id="c1",
        text=f'The court said "{quote}" in Destfino.',
        cited_authorities=[Authority(citation="630 F.3d 952")],
        quoted_texts=[quote],
    )
    return asyncio.run(QuoteIntegrityCheck(accuse=True).run([claim], ctx)).findings


def _determinations(findings):
    return [f.determination for f in findings]


#: Present in FULL_OPINION, 42 characters, so it clears the abstention policy's
#: 40-character floor and can serve as coverage evidence.
COVERING = "The court considered the pleading at length"


def _run_with_coverage(resolution: Resolution, quote: str = QUOTE):
    """As `_run`, plus a SECOND quotation of the same citation that matches.

    🔑 Added 2026-09-14. The abstention policy's condition 1 accuses only where the
    document itself shows our text covers that opinion. Every test below that asserts an
    accusation is a ONE-QUOTATION document, so without this they abstain for a reason
    unrelated to what they test — and `test_a_real_absence_..._still_flags`, the rule-2
    control for THIS file, would have been the thing that broke.

    ⚠️ Deliberately a separate helper rather than a change to `_run`: most fixtures here
    hold stub or dissent-only text with no passage that could verify, and forcing coverage
    into them would be manufacturing evidence the fixture does not have.
    """
    ctx = CheckContext(
        ground_truth=_Source(resolution),
        verifier=_Verifier(),
        audit=_Audit(),
        correlation_id="t",
        context=MatterContext(jurisdiction="ca9"),
        content_digest="t",
    )
    claim = Claim(
        claim_id="c1",
        text=f'The court said "{quote}" in Destfino.',
        cited_authorities=[Authority(citation="630 F.3d 952")],
        quoted_texts=[quote],
    )
    covering = Claim(
        claim_id="coverage",
        text=f'It had already said "{COVERING}".',
        cited_authorities=[Authority(citation="630 F.3d 952")],
        quoted_texts=[COVERING],
    )
    findings = asyncio.run(QuoteIntegrityCheck(accuse=True).run([claim, covering], ctx)).findings
    assert any(
        f.claim_id == "coverage" and f.determination is Determination.VERIFIED
        for f in findings
    ), "the covering quotation did not verify — this fixture supplies NO coverage evidence"
    return [f for f in findings if f.claim_id == "c1"]


class TestInsufficientTextCannotAccuse:
    """The false-FLAG path. Each of these previously produced BLOCKING."""

    def test_a_stub_opinion_yields_unverified_not_flag(self):
        """`841 F.2d 398` in the Gamez brief stores 187 characters."""
        r = Resolution(
            found=True, full_text="Affirmed." * 20, opinion_type="010combined"
        )
        assert len(r.full_text) < MIN_TEXT_FOR_ABSENCE_CLAIM
        d = _determinations(_run(r))
        assert Determination.FLAGGED not in d, "a stub produced an accusation"
        assert Determination.UNVERIFIED in d

    def test_an_unrecorded_sub_opinion_yields_unverified_not_flag(self):
        """The corpus never recorded which opinion it holds."""
        r = Resolution(found=True, full_text=FULL_OPINION, opinion_type=None)
        d = _determinations(_run(r))
        assert Determination.FLAGGED not in d
        assert Determination.UNVERIFIED in d

    def test_a_dissent_yields_unverified_not_flag(self):
        """A quotation from the majority is missing from a dissent innocently."""
        r = Resolution(found=True, full_text=FULL_OPINION, opinion_type="040dissent")
        d = _determinations(_run(r))
        assert Determination.FLAGGED not in d
        assert Determination.UNVERIFIED in d

    def test_the_finding_says_it_is_not_an_absence_claim(self):
        r = Resolution(found=True, full_text="Affirmed." * 20, opinion_type="010combined")
        basis = " ".join(f.basis for f in _run(r))
        assert "NOT a finding that the quotation is absent" in basis, (
            "a reader could take the abstention for a clean result"
        )


class TestTheFailureModeStillFires:
    """🔑 Rule 2 — otherwise the fix could be 'never flag' and the suite would pass."""

    def test_a_real_absence_against_a_full_court_opinion_still_flags(self):
        r = Resolution(
            found=True,
            full_text=FULL_OPINION,
            opinion_type="010combined",
            # Needed since 2026-09-14: the covering quotation must VERIFY to supply
            # coverage evidence, and VERIFIED requires a grounded authority.
            authority=Authority(
                citation="630 F.3d 952",
                case_name="Destfino v. Reiswig",
                retrieved_from="test",
            ),
        )
        assert len(r.full_text) >= MIN_TEXT_FOR_ABSENCE_CLAIM
        d = _determinations(_run_with_coverage(r))
        assert Determination.FLAGGED in d, (
            "the check no longer accuses anything — the fix disarmed it"
        )

    def test_a_genuine_quotation_is_verified(self):
        """The control: matching still works, so the FLAG above means something."""
        r = Resolution(
            found=True,
            full_text=FULL_OPINION + " " + QUOTE + " and so it held.",
            opinion_type="010combined",
            # VERIFIED requires a grounded authority — the schema guard that
            # caught this fixture is the same one that stops a check reporting
            # a verification it has no source for.
            authority=Authority(
                citation="630 F.3d 952",
                case_name="Destfino v. Reiswig",
                retrieved_from="test",
            ),
        )
        d = _determinations(_run(r))
        assert Determination.FLAGGED not in d
        assert Determination.VERIFIED in d


class TestUnretrievableSourceIsUnverified:
    def test_no_text_at_all_yields_unverified(self):
        r = Resolution(found=True, full_text=None, unavailable_reason="text unavailable")
        d = _determinations(_run(r))
        assert Determination.FLAGGED not in d
        assert Determination.UNVERIFIED in d


class TestTheThresholdMatchesTheMeasuredCorpus:
    @pytest.mark.parametrize(
        "chars,supportable",
        [(187, False), (516, False), (999, False), (22790, True), (95343, True)],
    )
    def test_real_measured_lengths(self, chars, supportable):
        """187 = Lowe (Gamez), 516 = amended Thai, 22790 = Destfino, 95343 = Monell."""
        r = Resolution(found=True, full_text="x" * chars, opinion_type="010combined")
        assert (r.absence_claim_support is None) is supportable


class TestTheWholeCaseIsConsulted:
    """A quotation is absent only if it is absent from EVERY sub-opinion.

    ⭐ Measured on the amended *Thai v. Ashcroft* (389 F.3d 967) after the
    2026-08-20 reload. That cluster holds:

        020lead        516 chars   <- what `full_text` is, by type rank
        010combined 22,550 chars
        040dissent  21,445 chars

    **Type rank prefers `020lead` (1) over `010combined` (3), and length breaks
    ties only WITHIN a type — so a placeholder outranked the opinion.** A brief
    quoting that case correctly could match none of the 516 characters the check
    could see.
    """

    def _resolution(self, subs, opinion_type="020lead"):
        from beacon.schema import Authority

        return Resolution(
            found=True,
            full_text=subs[0][0],
            opinion_type=opinion_type,
            sub_opinions=subs,
            authority=Authority(
                citation="630 F.3d 952", case_name="Test", retrieved_from="test"
            ),
        )

    def test_a_quote_only_in_the_dissent_is_verified_not_flagged(self):
        subs = [
            ("Affirmed." * 20, "020lead"),
            (FULL_OPINION, "010combined"),
            (FULL_OPINION + " " + QUOTE + " so the dissent said.", "040dissent"),
        ]
        findings = _run(self._resolution(subs))
        d = _determinations(findings)
        assert Determination.FLAGGED not in d, (
            "a quotation present in the case was reported as absent"
        )
        # Scope 3, Rule C: found only in a dissent reads unverified, never flagged.
        assert Determination.UNVERIFIED in d and Determination.VERIFIED not in d

    def test_the_finding_names_which_opinion_matched(self):
        """A quotation confirmed in a dissent is confirmed — and the reader
        needs to know it was the dissent."""
        subs = [
            ("Affirmed." * 20, "020lead"),
            (FULL_OPINION + " " + QUOTE + " so held.", "040dissent"),
        ]
        basis = " ".join(f.basis for f in _run(self._resolution(subs)))
        # Scope 3, Rule C: the row says the wording was found only in a dissent.
        assert "The wording was found only in a dissent" in basis, basis

    def test_a_stub_beside_a_full_opinion_can_now_support_an_absence_claim(self):
        """Sufficiency is a property of the SET, not of the preferred opinion."""
        r = self._resolution(
            [("Affirmed." * 20, "020lead"), (FULL_OPINION, "010combined")]
        )
        assert r.absence_claim_support is None

    def test_absent_from_every_sub_opinion_still_flags(self):
        """🔑 Rule 2 — consulting more text must not mean never accusing."""
        subs = [(FULL_OPINION, "010combined"), (FULL_OPINION, "040dissent")]
        d = _determinations(_run_with_coverage(self._resolution(subs, "010combined")))
        assert Determination.FLAGGED in d, (
            "the check no longer accuses anything — reading more text disarmed it"
        )

    def test_a_stub_only_cluster_still_abstains(self):
        """The pre-reload case: one short opinion and nothing else."""
        r = self._resolution([("Affirmed." * 20, "020lead")])
        assert r.absence_claim_support is not None
        assert Determination.FLAGGED not in _determinations(_run(r))


class TestAMatchIsNotAnAbsenceClaim:
    """🛑 Only a MISS is withheld against text that cannot carry an absence claim.

    The condition was `tier is not EXACT`, so NORMALISED and ELIDED — matches — were
    withheld too, and on the shipped path (no sub-opinion recorded, so absence is always
    blocked) a quotation verified only if it was byte-exact. Measured 2026-09-24 on the
    varied VERBATIM set, 54 of 54. The defect was fixed.

    Each test asserts the tier it exercises, so a fixture that drifts to another tier
    fails here rather than passing for a different reason.
    """

    _AUTH = Authority(citation="630 F.3d 952", case_name="Destfino v. Reiswig", retrieved_from="test")

    def _stub(self, text: str) -> Resolution:
        r = Resolution(found=True, full_text=text, opinion_type="010combined", authority=self._AUTH)
        assert r.absence_claim_support, "the fixture must block absence claims"
        return r

    def test_a_normalised_match_against_a_stub_verifies(self):
        from beacon.checks.quote_integrity import MatchTier, match_quote

        stub = self._stub("Held: " + QUOTE.upper() + ".")
        assert match_quote(QUOTE, stub.full_text)[0] is MatchTier.NORMALISED
        assert _determinations(_run(stub)) == [Determination.VERIFIED]

    def test_an_elided_match_against_a_stub_verifies(self):
        from beacon.checks.quote_integrity import MatchTier, match_quote

        stub = self._stub("Held: " + QUOTE + ".")
        elided = "the defendants could not tell . . . applied to them"
        assert match_quote(elided, stub.full_text)[0] is MatchTier.ELIDED
        assert _determinations(_run(stub, elided)) == [Determination.VERIFIED]

    def test_a_normalised_match_against_an_unrecorded_sub_opinion_verifies(self):
        from beacon.checks.quote_integrity import MatchTier, match_quote

        r = Resolution(found=True, full_text=FULL_OPINION + QUOTE.upper(), opinion_type=None,
                       authority=self._AUTH)
        assert r.absence_claim_support
        assert match_quote(QUOTE, r.full_text)[0] is MatchTier.NORMALISED
        assert _determinations(_run(r)) == [Determination.VERIFIED]

    def test_a_near_miss_against_a_stub_is_still_withheld(self):
        """The other direction: a MISS against a stub still neither verifies nor accuses."""
        from beacon.checks.quote_integrity import MatchTier, match_quote

        stub = self._stub("Held: " + QUOTE + ".")
        misquote = QUOTE.replace("claims", "counts")
        assert match_quote(misquote, stub.full_text)[0] is MatchTier.NEAR_MISS
        assert _determinations(_run(stub, misquote)) == [Determination.UNVERIFIED]
