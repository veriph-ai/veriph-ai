"""The abstention policy — when the quotation check MAY still accuse.

**Pre-registered before any code: an absence claim against our stored text abstains
rather than accuses.**

🔴 **The measurement that forced it.** On 799 real briefs this check FLAGGED 18,835 of
25,399 quotations — 74% — on UNALTERED text. A blind adjudication of 50 of those against
scans of the printed reporters found at least 87% to be this check's own error and
exactly ONE genuine misquotation.

⚠️ **And the risk the policy runs, which is why this file is mostly about the accusation
path still working.** A policy that converts EVERY miss into an abstention makes the
check incapable of finding a real misquotation — a control reporting success while doing
nothing, adopted deliberately, inside the product built to prevent exactly that. So
rule 2 governs here more than anywhere: make the failure mode happen and confirm the
control still sees it.

Each of the conditions (2-5) is shown FIRING and shown NOT firing, and
`test_every_kind_is_reachable` fails if a kind is ever added without a case that
produces it.
"""

from __future__ import annotations

import asyncio

from beacon.checks.attachment import Attachment
from beacon.checks.base import CheckContext
from beacon.checks.quote_integrity import (
    AbstentionKind,
    QuoteIntegrityCheck,
    _condition_4_is_a_transcription_delta,
)
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Claim, Determination, MatterContext

#: Long enough that `can_support_representational_check` licenses an absence claim, so a
#: FLAG here is the policy's decision and not the stub-text guard's.
_FILLER = "The panel reviewed the record and the parties' submissions at length. " * 40

COVERED = "the district court did not abuse its discretion in denying the motion"
OTHER = "we review the denial of a continuance for abuse of discretion"
FABRICATED = "the statute forecloses any inquiry into the defendant's state of mind"

OPINION_A = f"{_FILLER} {COVERED} {_FILLER} {OTHER} {_FILLER}"
OPINION_B = f"{_FILLER} {OTHER} {_FILLER} the appeal is dismissed for want of jurisdiction."
assert COVERED not in OPINION_B, "OPINION_B must not contain COVERED or nothing misses"
assert OTHER in OPINION_B, "OPINION_B must contain OTHER or it cannot supply coverage"


class _Identity:
    def attest(self) -> str:
        return "none/none [test] abstention policy"


class _Verifier:
    identity = _Identity()

    def assert_independent(self) -> None:
        return None


class _Audit:
    def append(self, *a, **k) -> str:
        return "no-audit"


class _Source:
    """Citation -> Resolution. A single-resolution stub cannot express condition 2."""

    name = "test"

    def __init__(self, by_citation: dict[str, str]) -> None:
        self._t = by_citation

    def corpus_version(self):
        return {"snapshot": "test"}

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return Resolution(
            found=True,
            full_text=self._t[citation],
            opinion_type="010combined",
            # VERIFIED requires a grounded authority — the schema guard that stops a
            # check reporting a verification it has no source for. Without it every
            # coverage-evidence fixture here raises instead of verifying, and condition
            # 1 would be untestable.
            authority=Authority(
                citation=citation, case_name="Smith v. Jones", retrieved_from="test"
            ),
        )

    async def search(self, q, *, jurisdiction=None, limit=10):
        return []


def _run(claims: list[Claim], by_citation: dict[str, str]):
    ctx = CheckContext(
        ground_truth=_Source(by_citation),
        verifier=_Verifier(),
        audit=_Audit(),
        correlation_id="t",
        context=MatterContext(jurisdiction="ca9"),
        content_digest="t",
    )
    return asyncio.run(QuoteIntegrityCheck(accuse=True).run(claims, ctx)).findings


def _claim(cid: str, quote: str, citations: list[str], text: str | None = None) -> Claim:
    return Claim(
        claim_id=cid,
        text=text or f'The court held that "{quote}".',
        cited_authorities=[Authority(citation=c) for c in citations],
        quoted_texts=[quote],
    )


def _coverage_claim() -> Claim:
    """A second, DIFFERENT quotation of 111 F.3d 1 that verifies — condition 1's evidence."""
    return _claim("cov", OTHER, ["111 F.3d 1"])


def _sibling_scenario():
    """One claim citing two cases, quoting a passage that is in the FIRST one only.

    222 F.3d 2 has its own coverage evidence (OTHER verifies against it), so condition 1
    passes and condition 2 is the condition that has to do the work. If 222 F.3d 2 had no
    coverage evidence this scenario would abstain for the wrong reason and still look
    green.
    """
    claim = _claim("c1", COVERED, ["111 F.3d 1", "222 F.3d 2"])
    cov = Claim(
        claim_id="cov",
        text=f'Earlier, the panel said "{OTHER}".',
        cited_authorities=[Authority(citation="222 F.3d 2")],
        quoted_texts=[OTHER],
    )
    return [claim, cov], {"111 F.3d 1": OPINION_A, "222 F.3d 2": OPINION_B}


def _kinds(findings) -> set[str]:
    out = set()
    for f in findings:
        if f.determination is Determination.UNVERIFIED and "[" in (f.summary or ""):
            out.add(f.summary.split("[", 1)[1].split("]", 1)[0])
    return out


def _dets(findings):
    return [f.determination for f in findings]


# ─────────────────────────────────────────────────────────────────────────────────────
# THE ACCUSATION PATH. If these fail the policy has disarmed the check, and nothing
# else in this file matters.
# ─────────────────────────────────────────────────────────────────────────────────────
class TestTheCheckStillAccuses:
    def test_all_four_conditions_met_still_flags(self):
        """The acceptance gate in miniature: coverage evidence present, real fabrication."""
        findings = _run(
            [_coverage_claim(), _claim("c1", FABRICATED, ["111 F.3d 1"])],
            {"111 F.3d 1": OPINION_A},
        )
        assert Determination.VERIFIED in _dets(findings), (
            "the coverage quotation no longer verifies — the fixture, not the policy, "
            "is what this test would then be measuring"
        )
        assert Determination.FLAGGED in _dets(findings), (
            "a fabricated quotation with coverage evidence present was NOT accused — "
            "the abstention policy has disarmed the check and must not ship"
        )

    def test_a_correct_quotation_is_still_verified(self):
        findings = _run([_claim("c1", COVERED, ["111 F.3d 1"])], {"111 F.3d 1": OPINION_A})
        assert _dets(findings) == [Determination.VERIFIED]

    def test_a_two_word_change_is_not_a_transcription_delta(self):
        """Condition 4 must not swallow real misquotations — the boundary, not the floor."""
        two_off = COVERED.replace("did not abuse", "plainly abused")
        findings = _run(
            [_coverage_claim(), _claim("c1", two_off, ["111 F.3d 1"])],
            {"111 F.3d 1": OPINION_A},
        )
        assert Determination.FLAGGED in _dets(findings), (
            "a two-word alteration was written off as a transcription artifact"
        )


# ─────────────────────────────────────────────────────────────────────────────────────
# EACH CONDITION, FIRING.
# ─────────────────────────────────────────────────────────────────────────────────────
class TestConditionTwoSiblingVerification:
    def test_a_quotation_verified_against_a_co_cited_case_abstains_on_the_other(self):
        """Misattribution-by-proximity: 40% of the adjudicated causes."""
        claims, texts = _sibling_scenario()
        findings = _run(claims, texts)
        assert Determination.VERIFIED in _dets(findings), (
            "nothing verified — condition 1 would then be what abstained, and this test "
            "would be green without ever reaching condition 2"
        )
        assert Determination.FLAGGED not in _dets(findings)
        assert AbstentionKind.SIBLING_VERIFIED_THIS_QUOTATION in _kinds(findings)


class TestConditionThreeIsAQuotation:
    def test_a_short_fragment_abstains(self):
        findings = _run(
            [_coverage_claim(), _claim("c1", "the court so held", ["111 F.3d 1"])],
            {"111 F.3d 1": OPINION_A},
        )
        assert Determination.FLAGGED not in _dets(findings)
        assert AbstentionKind.NOT_A_QUOTATION in _kinds(findings)

    def test_a_table_of_authorities_entry_abstains(self):
        toa = _claim(
            "c1", FABRICATED, ["111 F.3d 1"],
            text=f'Smith v. Jones, 111 F.3d 1 . . . . . . . 14  "{FABRICATED}"',
        )
        findings = _run([_coverage_claim(), toa], {"111 F.3d 1": OPINION_A})
        assert Determination.FLAGGED not in _dets(findings)
        assert AbstentionKind.NOT_A_QUOTATION in _kinds(findings)


class TestConditionFourTranscriptionDelta:
    def test_a_one_word_difference_abstains(self):
        one_off = COVERED.replace("denying", "granting")
        findings = _run(
            [_coverage_claim(), _claim("c1", one_off, ["111 F.3d 1"])],
            {"111 F.3d 1": OPINION_A},
        )
        assert Determination.FLAGGED not in _dets(findings), (
            "a single-word delta was accused — indistinguishable from an OCR artifact "
            "in our own corpus"
        )
        assert AbstentionKind.TRANSCRIPTION_DELTA in _kinds(findings)

    def test_apparatus_ELSEWHERE_does_not_excuse_a_prose_difference(self):
        """🔴 THE REGRESSION. The first implementation asked whether reporter apparatus
        appeared ANYWHERE in the quotation or the source window. A window is the
        quotation's length again, and a stretch of opinion text that size very often
        carries a bracketed number — so the branch fired on prose.

        Measured 2026-09-14 before the fix: of 286 genuine planted misquotations that
        should draw an accusation, 6 were written off as transcription artifacts,
        including one whose only brackets were the court's own enumerated elements
        `[1] … [3] … [4]` and one carrying no brackets or stars at all.

        ⚠️ The direction is the dangerous one — an accusation withheld from a real
        misquotation, silently, wearing a reason that reads plausible.
        """
        # Brackets are the court's own enumeration, and the alteration is prose.
        enumerated = (
            "[1] that the movant is likely to succeed and [2] that the balance of "
            "equities tips in his favor"
        )
        altered = enumerated.replace(
            "[2] that the balance of equities tips in his favor",
            "[2] that no bond shall be required of any applicant",
        )
        texts = {"111 F.3d 1": f"{_FILLER} {enumerated} {_FILLER} {OTHER} {_FILLER}"}
        findings = _run(
            [_coverage_claim(), _claim("c1", altered, ["111 F.3d 1"])], texts
        )
        assert Determination.FLAGGED in _dets(findings), (
            "a prose alteration was excused because a bracketed number sat nearby"
        )

    def test_embedded_star_pagination_abstains(self):
        # Asked of condition 4 directly. Through the product path this quotation no longer
        # reaches condition 4: chain C′ strips "*1147" before matching (the typography
        # change landed 2026-10-02), so it verifies -- see the next test.
        starred = COVERED.replace("discretion in", "discretion *1147 in")
        verdict = _condition_4_is_a_transcription_delta(starred, f"{COVERED} {_FILLER}")
        assert verdict is not None and verdict[0] is AbstentionKind.TRANSCRIPTION_DELTA

    def test_unspaced_star_pagination_now_verifies_under_c2(self):
        # The typography change landed 2026-10-02: C′ strips "*1147" before matching, so
        # the quotation this test used to send to condition 4 now VERIFIES. It must not
        # regress to an accusation, and it no longer needs the abstention.
        starred = COVERED.replace("discretion in", "discretion *1147 in")
        findings = _run(
            [_coverage_claim(), _claim("c1", starred, ["111 F.3d 1"])],
            {"111 F.3d 1": OPINION_A},
        )
        assert Determination.FLAGGED not in _dets(findings)
        assert not _kinds(findings)
        assert all(f.determination is Determination.VERIFIED for f in findings if f.claim_id == "c1")


def _string_cite_scenario(first: str = "Smith v. Jones, 111 F.3d 1, 5 (9th Cir. 1999)"):
    """One quotation, anchored by its parenthetical to the FIRST member of a string cite,
    absent from both opinions — so both pairs FLAG before condition 5 runs."""
    text = (
        f'See {first} (holding that "{FABRICATED}"); '
        "see also Doe v. Roe, 222 F.3d 2, 9 (9th Cir. 2000)."
    )
    claim = _claim("c1", FABRICATED, ["111 F.3d 1", "222 F.3d 2"], text=text)
    return [_coverage_claim(), claim], {"111 F.3d 1": OPINION_A, "222 F.3d 2": OPINION_B}


def _by_citation(findings, citation):
    return [f for f in findings if citation in (f.summary or "") or citation in (f.basis or "")]


class TestConditionFiveAttachment:
    def test_the_other_member_of_a_string_cite_is_not_accused(self):
        claims, _ = _string_cite_scenario()
        d = Attachment(claims[1].text).decide(FABRICATED, "222 F.3d 2")
        assert d["rule"] == "A1" and d["resolved"][0] == "group", d
        findings = _run(*_string_cite_scenario())
        assert AbstentionKind.NOT_ATTACHED in _kinds(findings)
        other = _by_citation(findings, "222 F.3d 2")
        assert other and all(f.determination is Determination.UNVERIFIED for f in other), (
            "the quotation was accused against a citation the sentence does not attribute it to"
        )

    def test_the_anchored_citation_is_still_accused(self):
        """🔴 The fabrication itself must still be caught on its own citation."""
        findings = _run(*_string_cite_scenario())
        own = _by_citation(findings, "111 F.3d 1")
        assert any(f.determination is Determination.FLAGGED for f in own), (
            "condition 5 withheld the accusation on the quotation's OWN citation"
        )

    def test_a_statute_anchor_keeps_both_accusations(self):
        """Variant 4: a non-case anchor keeps today's behavior — both pairs stay FLAGGED."""
        text = (
            f'The exemption covers "{FABRICATED}", 42 U.S.C. § 9607(i); '
            "see Doe v. Roe, 222 F.3d 2, 9 (9th Cir. 2000)."
        )
        # WHY it passes, checked: the quotation is anchored, and the anchor is the statute.
        # Without this a sentence the attachment cannot parse would pass by abstention.
        d = Attachment(text).decide(FABRICATED, "222 F.3d 2")
        assert d["located"] and d["resolved"][0] == "noncase", d
        claims = [_coverage_claim(), _claim("c1", FABRICATED, ["222 F.3d 2"], text=text)]
        findings = _run(claims, {"111 F.3d 1": OPINION_A, "222 F.3d 2": OPINION_B})
        assert AbstentionKind.NOT_ATTACHED not in _kinds(findings)
        assert Determination.FLAGGED in _dets(findings)


# ─────────────────────────────────────────────────────────────────────────────────────
# THE PROPERTIES THAT MAKE AN ABSTENTION READABLE.
# ─────────────────────────────────────────────────────────────────────────────────────
class TestAnAbstentionIsNotAClearance:
    def test_the_determination_is_unverified_not_verified(self):
        """Uses a SHORT span, which condition 3 withholds. Before 2026-09-14 this used a
        one-quotation document, which condition 1 withheld — and condition 1 is gone."""
        findings = _run(
            [_claim("c1", "too short", ["111 F.3d 1"])], {"111 F.3d 1": OPINION_A}
        )
        assert Determination.VERIFIED not in _dets(findings), (
            "a withheld accusation read as a verified quotation"
        )

    def test_the_basis_says_so_in_terms(self):
        findings = _run([_claim("c1", "too short", ["111 F.3d 1"])], {"111 F.3d 1": OPINION_A})
        basis = " ".join(f.basis for f in findings)
        assert "ABSTENTION, NOT A CLEARANCE" in basis
        assert "whether it is accurate is unknown" in basis

    def test_the_kind_is_in_the_summary(self):
        findings = _run([_claim("c1", "too short", ["111 F.3d 1"])], {"111 F.3d 1": OPINION_A})
        assert _kinds(findings), "no abstention named its kind — it reads as a silence"

    def test_a_single_quotation_document_is_now_ACCUSED(self):
        """🔴 THE BEHAVIOR CHANGE, pinned so it cannot happen silently.

        Until 2026-09-14 condition 1 abstained here: one quotation, no coverage evidence,
        structurally unaccusable. Condition 1 was dropped after both corpus-side
        candidates were tested and rejected. A fabricated quotation from a case cited once
        is now ACCUSED — which is what recovers the Gamez brief and what re-exposes the
        corpus-coverage share of the >=87% false-accusation measurement.
        """
        findings = _run([_claim("c1", FABRICATED, ["111 F.3d 1"])], {"111 F.3d 1": OPINION_A})
        assert Determination.FLAGGED in _dets(findings), (
            "a single-quotation document still abstains — condition 1 was not fully removed"
        )


class TestEveryKindIsReachable:
    """🔑 A kind with no case that produces it is a branch nobody has proven can fire."""

    def test_every_kind_is_reachable(self):
        seen: set[str] = set()
        seen |= _kinds(_run(*_sibling_scenario()))
        seen |= _kinds(
            _run([_coverage_claim(), _claim("c1", "the court so held", ["111 F.3d 1"])],
                 {"111 F.3d 1": OPINION_A})
        )
        seen |= _kinds(
            _run([_coverage_claim(),
                  _claim("c1", COVERED.replace("denying", "granting"), ["111 F.3d 1"])],
                 {"111 F.3d 1": OPINION_A})
        )
        seen |= _kinds(_run(*_string_cite_scenario()))
        assert seen == {k.value for k in AbstentionKind}, (
            f"unreached kinds: {sorted({k.value for k in AbstentionKind} - seen)}"
        )
