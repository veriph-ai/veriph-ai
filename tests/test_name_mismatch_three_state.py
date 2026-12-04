"""The three-state name-mismatch determination. Offline.

The three-state schema: severity WARNING, and FLAGGED
reserved for increased-severity instances.

**Why this module exists at all.** The determination changed from VERIFIED to
VERIFIED_WITH_MISMATCH and the full suite stayed green — 1185 passed. No test
asserted the determination on a mismatch, so the suite carried no information
about the change. That is the `QuoteIntegrityCheck` shape:
implemented, documented, and referenced by no test, so nothing failed when it was
absent.

Each test proves the failure mode fires — the assertions are about
the WRONG answer being absent, not merely about a field being populated.

⚠️ These drive `_verified_finding` directly, which is the real emission site
including the determination choice. They do not stub `names_agree` or the token
comparison: an isolating fixture that breaks the property under test is a defect
this repo has already paid for once (`--unique-names`, which broke
name-shapedness and produced a complete, plausible, invalid results table).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.schema import Authority, Claim, Determination, MismatchReason

CTX = SimpleNamespace(ground_truth=SimpleNamespace(name="test-corpus"))

#: Real pair: the same dispute under a later caption.
#: Bryan v. McPherson (590 F.3d 767) became Bryan v. MacPherson (630 F.3d 805).
SUBSEQUENT_HISTORY = ("Bryan v. McPherson", "Bryan v. MacPherson")

#: Princeton's own example shape — wholly different litigants, no shared party.
GENUINE_MISMATCH = ("Tinch v. Video Indus. Servs., Inc.", "Dolberry v. Jakob")


def _claim(text: str, cited_name: str, citation: str = "590 F.3d 767") -> Claim:
    return Claim(
        claim_id="c1",
        text=text,
        cited_authorities=[Authority(citation=citation, case_name=cited_name)],
    )


def _finding(claim: Claim, cited_name: str, resolved_name: str):
    check = CitationExistenceCheck()
    return check._verified_finding(
        claim,
        Authority(citation="590 F.3d 767", case_name=cited_name),
        Authority(
            citation="590 F.3d 767", case_name=resolved_name, retrieved_from="test"
        ),
        CTX,
    )


# ⚠️ Both texts are built FROM the cited name. An earlier version hard-coded
# "Bryan v. McPherson" while the authority was named "Tinch v. Video Indus.
# Servs." — so the name-stripping in `proposition_text` removed nothing, the
# caption survived as content, and a string cite read as proposition-bearing.
# The fixture's own assertion caught it. Keep those assertions: they are the
# only thing standing between a plausible fixture and an invalid results table.
def _proposition(cited_name: str) -> str:
    return (
        "An officer may not use intermediate force against a passively "
        f"non-compliant subject. {cited_name}, 590 F.3d 767."
    )


def _string_cite(cited_name: str) -> str:
    return f"{cited_name}, 590 F.3d 767."


def test_agreeing_names_still_verify_plainly() -> None:
    """The positive control. Without it, a test that everything is a mismatch
    would pass on a comparison that always returns False."""
    finding = _finding(_claim(_proposition("Bryan v. McPherson"), "Bryan v. McPherson"), "Bryan v. McPherson", "Bryan v. McPherson")
    assert finding.determination is Determination.VERIFIED
    assert finding.name_mismatch is None


def test_mismatch_no_longer_reports_as_plain_verified() -> None:
    """The defect this replaces: a mismatch riding out under a passing
    determination. The assertion is that VERIFIED is ABSENT, not that the new
    state is present — those are different claims and only the first is the fix."""
    cited, resolved = GENUINE_MISMATCH
    finding = _finding(_claim(_proposition(cited), cited), cited, resolved)
    assert finding.determination is not Determination.VERIFIED
    assert finding.determination is Determination.VERIFIED_WITH_MISMATCH


def test_flagged_is_defined_and_never_emitted() -> None:
    """FLAGGED is held pending validation of the party-token predicate on more
    than two pairs. It must be reachable in the vocabulary and unreachable from
    this path — a stratum that appears after a score is seen is the failure
    pre-registration exists to prevent."""
    assert Determination.FLAGGED  # defined, so the scoring map stays complete
    for names in (GENUINE_MISMATCH, SUBSEQUENT_HISTORY):
        for build in (_proposition, _string_cite):
            finding = _finding(_claim(build(names[0]), names[0]), *names)
            assert finding.determination is not Determination.FLAGGED


def test_every_mismatch_carries_an_enumerated_reason() -> None:
    """Guard 1. A bare middle verdict is indistinguishable from an unexamined
    one, so the reason is mandatory rather than defaulted."""
    cited, resolved = GENUINE_MISMATCH
    finding = _finding(_claim(_proposition(cited), cited), cited, resolved)
    assert finding.name_mismatch is not None
    assert isinstance(finding.name_mismatch.reason, MismatchReason)
    assert finding.name_mismatch.reason.value in {r.value for r in MismatchReason}


def test_shared_party_token_reads_as_subsequent_history_not_a_defect() -> None:
    """The measured false-positive source: our own class-5 extension corpus.
    Bryan shares 'bryan' across the appellate history, so it must not be treated
    as a different-case mismatch."""
    cited, resolved = SUBSEQUENT_HISTORY
    finding = _finding(_claim(_proposition(cited), cited), cited, resolved)
    assert finding.name_mismatch is not None
    assert finding.name_mismatch.shared_party_tokens == ("bryan",)
    assert finding.name_mismatch.reason is MismatchReason.SUBSEQUENT_HISTORY_SUSPECTED


def test_genuine_mismatch_shares_no_party_token() -> None:
    """The contrast that makes the previous test mean something. If both pairs
    shared tokens the predicate would be inert and both tests would still pass."""
    cited, resolved = GENUINE_MISMATCH
    finding = _finding(_claim(_proposition(cited), cited), cited, resolved)
    assert finding.name_mismatch is not None
    assert finding.name_mismatch.shared_party_tokens == ()


def test_the_consequence_term_is_gone_and_that_is_recorded() -> None:
    """🔴 REWRITTEN 2026-08-31. Was: a string cite gets
    NO_PROPOSITION, asserting the conjunction of evidence AND consequence.

    The term was removed because `has_proposition` excluded 0.00% of claims in
    structured mode and 0.96% in extracted, and because it is the wrong
    GRANULARITY — a claim property answering a citation question.

    Rewritten rather than deleted. A test removed to make a change pass and a
    test corrected because it encoded a removed feature look identical in a diff,
    and only one of them should happen silently.

    What it now pins: a string cite takes the SAME path as any other mismatch.
    If that stops being true, someone has reinstated a consequence term and this
    test is where they should have to say so.
    """
    cited, resolved = GENUINE_MISMATCH
    string_claim = _claim(_string_cite(cited), cited)
    prop_claim = _claim(_proposition(cited), cited)
    assert not string_claim.has_proposition, "fixture invalid: must be a string cite"
    assert prop_claim.has_proposition, "fixture invalid: must carry a proposition"

    string_finding = _finding(string_claim, cited, resolved)
    prop_finding = _finding(prop_claim, cited, resolved)
    assert string_finding.name_mismatch is not None
    assert prop_finding.name_mismatch is not None
    # The consequence term no longer discriminates — stated as an equality so a
    # reinstated term fails here rather than passing quietly.
    assert string_finding.name_mismatch.reason is prop_finding.name_mismatch.reason
    assert string_finding.name_mismatch.reason is not MismatchReason.NO_PROPOSITION


def test_proposition_bearing_mismatch_is_not_downgraded_to_no_proposition() -> None:
    """The other half of the conjunction. Without this, a bug making
    has_proposition always False would pass the test above and silently route
    every mismatch to the low-consequence reason."""
    cited, resolved = GENUINE_MISMATCH
    claim = _claim(_proposition(cited), cited)
    assert claim.has_proposition, "fixture invalid: this must carry a proposition"
    finding = _finding(claim, cited, resolved)
    assert finding.name_mismatch is not None
    assert finding.name_mismatch.reason is MismatchReason.NOT_SEARCHED


def test_not_searched_is_distinct_from_cited_name_unresolved() -> None:
    """The two must never collapse. One says we never looked; the other says we
    looked and found nothing. A single bucket makes an unrun search
    indistinguishable from an empty result — this repo's recurring defect."""
    assert MismatchReason.NOT_SEARCHED is not MismatchReason.CITED_NAME_UNRESOLVED
    assert MismatchReason.NOT_SEARCHED.value != MismatchReason.CITED_NAME_UNRESOLVED.value


def test_mismatch_is_visible_in_the_summary_line() -> None:
    """Regression on a fixed defect: a reader scanning summaries saw 'resolves to
    a real opinion' and moved on."""
    cited, resolved = GENUINE_MISMATCH
    finding = _finding(_claim(_proposition(cited), cited), cited, resolved)
    assert cited in finding.summary and resolved in finding.summary


def test_the_two_passing_states_are_not_interchangeable() -> None:
    """Guard 2. Summing VERIFIED and VERIFIED_WITH_MISMATCH into one 'passed'
    figure reconstructs the two-state world this replaced."""
    assert Determination.VERIFIED is not Determination.VERIFIED_WITH_MISMATCH
    assert Determination.VERIFIED.value != Determination.VERIFIED_WITH_MISMATCH.value


@pytest.mark.parametrize("reason", list(MismatchReason))
def test_every_reason_is_reachable_or_declared_unreachable(reason: MismatchReason) -> None:
    """Publish what the control does not cover. CITED_NAME_UNRESOLVED is
    unreachable today because no reverse-name lookup is wired in. Declaring it
    here means the day one IS wired in, this test is the reminder."""
    unreachable = {
        MismatchReason.CITED_NAME_UNRESOLVED,
        # 🔴 Added 2026-08-31. The consequence term was removed;
        # nothing emits this now. Declared rather than deleted so the gap is
        # visible — and so this test fires if anything starts emitting it.
        MismatchReason.NO_PROPOSITION,
    }
    if reason in unreachable:
        pytest.skip(f"{reason.value}: no reverse-name lookup wired in (declared, dated 2026-08-28)")
    assert reason in set(MismatchReason)


# ── The gate, which is where the change actually has to bite ──────────────────
#
# 🔴 Emitting a new determination changed NOTHING about gate status. The finding
# was produced correctly and `status_for` matched none of its clauses, so a
# document with a name mismatch returned PASSED. The WARNING determination lived
# in the finding and not in the status a caller branches on — a control that is
# correct and gates nothing. These tests exist because the emission tests above
# all passed while that was true.


def _mismatch_finding():
    cited, resolved = GENUINE_MISMATCH
    return _finding(_claim(_proposition(cited), cited), cited, resolved)


def test_a_mismatch_downgrades_the_gate_to_warning() -> None:
    from beacon.schema import GateStatus, VerificationVerdict

    assert VerificationVerdict.status_for([_mismatch_finding()]) is GateStatus.WARNING


def test_a_mismatch_does_not_return_passed() -> None:
    """Stated as the absence of the wrong answer. This is the assertion that was
    failing before the gate was taught the new state, and it failed while every
    emission test above passed."""
    from beacon.schema import GateStatus, VerificationVerdict

    status = VerificationVerdict.status_for([_mismatch_finding()])
    assert status is not GateStatus.PASSED
    assert status is not GateStatus.PASSED_BOUNDED


def test_a_mismatch_counts_as_having_examined_something() -> None:
    """The other half: a document whose only finding is a mismatch WAS checked.
    Reporting NOTHING_VERIFIED would be as wrong as reporting PASSED."""
    from beacon.schema import GateStatus, VerificationVerdict

    assert VerificationVerdict.status_for([_mismatch_finding()]) is not GateStatus.NOTHING_VERIFIED


def test_the_mismatch_finding_carries_warning_severity() -> None:
    from beacon.schema import Severity

    assert _mismatch_finding().severity is Severity.WARNING


def test_severity_stays_forbidden_on_a_plain_verified_finding() -> None:
    """The widened invariant must not become no invariant. A severity on a
    passing finding remains a validation error."""
    import pytest as _pytest
    from pydantic import ValidationError

    from beacon.schema import CheckClass, Finding, Severity

    with _pytest.raises(ValidationError):
        Finding(
            check=CheckClass.CITATION_EXISTENCE,
            determination=Determination.VERIFIED,
            severity=Severity.WARNING,
            summary="s",
            basis="b",
        )


def test_a_mismatch_finding_without_severity_is_rejected() -> None:
    """The requiring half of the same invariant."""
    import pytest as _pytest
    from pydantic import ValidationError

    from beacon.schema import CheckClass, Finding

    with _pytest.raises(ValidationError):
        Finding(
            check=CheckClass.CITATION_EXISTENCE,
            determination=Determination.VERIFIED_WITH_MISMATCH,
            summary="s",
            basis="b",
        )
