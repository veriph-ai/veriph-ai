"""A citation with no proposition attached, and a caption that isn't an argument.

Fixture runs on 2026-07-28 exposed both. Claim segmentation sometimes stranded a
citation without the sentence it supported, and the holding check adjudicated it
anyway: fixtures A and C returned FLAGGED (not_addressed), fixture B returned
verified-with-caveat — the same situation, opposite determinations, and neither
right. "Does this opinion support '580 U.S. 73'?" has no truth value; a verifier
asked it answers arbitrarily.

Separately, a case caption was carried into the adverse-authority check as a
position, because `_looks_like_legal_position` matched the word "court" in
"IN THE UNITED STATES DISTRICT COURT FOR THE DISTRICT OF FRANKLIN".

Existence checking still applies to a bare citation — the case either exists or
it does not. Only the representational checks need something asserted.
"""

from __future__ import annotations

from beacon.extract import extract_claims
from beacon.schema import Authority, Claim

WHITE = Authority(citation="580 U.S. 73", case_name="White v. Pauly")


# --- what counts as a proposition -------------------------------------------


def test_a_bare_citation_carries_no_proposition():
    claim = Claim(
        claim_id="c1", text="White v. Pauly, 580 U.S. 73 (2017).", cited_authorities=[WHITE]
    )
    assert not claim.has_proposition


def test_a_signal_and_a_citation_carry_no_proposition():
    claim = Claim(claim_id="c1", text="See 580 U.S. 73.", cited_authorities=[WHITE])
    assert not claim.has_proposition


def test_a_string_cite_carries_no_proposition():
    claim = Claim(
        claim_id="c1",
        text="580 U.S. 73; 457 U.S. 800; 571 U.S. 277.",
        cited_authorities=[
            WHITE,
            Authority(citation="457 U.S. 800"),
            Authority(citation="571 U.S. 277"),
        ],
    )
    assert not claim.has_proposition


def test_an_argument_with_a_citation_does_carry_one():
    claim = Claim(
        claim_id="c1",
        text=(
            "Clearly established law may not be defined at a high level of "
            "generality. White v. Pauly, 580 U.S. 73."
        ),
        cited_authorities=[WHITE],
    )
    assert claim.has_proposition
    assert "high level of generality" in claim.proposition_text


# --- captions ----------------------------------------------------------------


def test_a_caption_is_not_carried_as_a_position():
    text = (
        "IN THE UNITED STATES DISTRICT COURT FOR THE DISTRICT OF FRANKLIN. "
        "The officer is entitled to qualified immunity because the right was "
        "not clearly established."
    )
    positions = [c.text for c in extract_claims(text)]
    assert not any("DISTRICT COURT FOR THE DISTRICT" in p for p in positions)
    assert any("qualified immunity" in p for p in positions)


def test_an_ordinary_sentence_mentioning_a_court_survives():
    """The guard keys on block capitals, not on the word 'court'."""
    text = (
        "The court held that the standard is objective and that the officer's "
        "subjective intent is irrelevant to the inquiry."
    )
    assert len(extract_claims(text)) == 1


def test_a_short_capitalised_fragment_is_not_treated_as_a_caption():
    text = "The FBI and the SEC must both be served under the applicable rule."
    assert len(extract_claims(text)) == 1


# --- what the checks do with it ---------------------------------------------


async def test_holding_reports_undetermined_rather_than_adjudicating(tmp_path):
    from beacon.checks.base import CheckContext
    from beacon.checks.holding import HoldingMisrepresentationCheck
    from beacon.groundtruth.courtlistener import CourtListenerSource
    from beacon.provenance import AuditLog
    from beacon.schema import Determination, MatterContext
    from beacon.verifier.base import Adjudication, StubVerifier

    ctx = CheckContext(
        ground_truth=CourtListenerSource(),
        verifier=StubVerifier(default=Adjudication(answer="SUPPORTED", reasoning="r")),
        audit=AuditLog(tmp_path / "a.jsonl"),
        correlation_id="corr",
        context=MatterContext(jurisdiction="ca9"),
        content_digest="sha256:0",
    )
    claim = Claim(
        claim_id="c1", text="See 580 U.S. 73.", cited_authorities=[WHITE]
    )

    result = await HoldingMisrepresentationCheck().run([claim], ctx)

    (finding,) = result.findings
    # NOT_APPLICABLE rather than UNVERIFIED, changed 2026-08-22 with the
    # per-dimension CLEAR contract. The two are both "undetermined" but they
    # differ where it matters: an UNEXAMINED dimension blocks CLEAR because the
    # system has not established it, while an INAPPLICABLE one does not, because
    # there was nothing to establish. Reporting a bare citation's holding as
    # unexamined made every correctly-cited authority abstain.
    assert finding.determination is Determination.NOT_APPLICABLE
    # 🔴 Wording changed 2026-09-11, and the
    # assertion is STRONGER rather than merely different. The old basis read "cited
    # without a proposition", which is a claim about the BRIEF that the code never
    # established. What is measured is what SURVIVES framing removal and whether the
    # residue reaches MIN_PROPOSITION_CHARS — so the finding must now report THAT.
    #
    # Measured the same day: the outcome splits on the trailing boilerplate alone, and
    # the residue that PASSES the test ("the present dispute") is itself contentless.
    basis = finding.basis.lower()
    assert "no proposition could be identified" in basis
    assert "reported as measured" in basis, "the finding must report the measurable, not the inference"
    assert "15 or more characters" in basis, "name the threshold, so a reader can check it"
    assert "reads the same way here" in basis, "it must admit what it CANNOT distinguish"
    assert "without a proposition" not in basis, (
        "the retired wording asserted a fact about the brief that the code did not establish"
    )
    # Unchanged, and the point of the test: the verifier was never asked a
    # question with no truth value.
    assert ctx.verifier.calls == []


def test_adverse_authority_does_not_spend_a_position_on_a_caption():
    from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck

    caption = Claim(
        claim_id="c1",
        text="IN THE UNITED STATES DISTRICT COURT FOR THE DISTRICT OF FRANKLIN",
    )
    argument = Claim(
        claim_id="c2",
        text="Deadly force is unreasonable against a suspect who poses no threat.",
    )

    selected = AdverseAuthorityOmissionCheck()._select_positions([caption, argument])

    assert [c.claim_id for c in selected] == ["c2"]


def test_positions_rank_on_the_proposition_not_the_citation_padding():
    from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck

    padded = Claim(
        claim_id="c1",
        text="It follows. " + "White v. Pauly, 580 U.S. 73 (2017); " * 6,
        cited_authorities=[WHITE],
    )
    argued = Claim(
        claim_id="c2",
        text=(
            "Clearly established law may not be stated at a high level of "
            "generality when the officer's conduct is judged."
        ),
    )

    selected = AdverseAuthorityOmissionCheck()._select_positions([padded, argued])

    assert selected[0].claim_id == "c2"
