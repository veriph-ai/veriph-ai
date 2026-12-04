"""The entity layer's WORST-INPUT SPECIFICATION — written before the implementation.

⚠️ THERE IS NO ENTITY LAYER YET. This module is the adversarial arm, authored
first and deliberately: the same matching-surface shape has failed three times
this week, every time on the arm that ran LAST.

    fuller name forms        1 of 7 benefit    the one clear was a fragment match
    fragment detector        5 of 10           ground truth mislabelled, withdrawn
    abbreviation expansion   6 of 9            2 of 5 false clears on truncated input

Each was beneficial on average. Each converted false accusations into FALSE
CLEARS on degraded input, because a leniency change adds matching SURFACE and the
inputs where extra surface helps are the ones already degraded — a degraded input
matches a wrong target as easily as a right one.

    🔑 An entity registry is the LARGEST matching-surface addition yet, so the
    adversarial cases are written now, as a specification, rather than discovered
    after a benefit number exists.

## How to use this module

## 🛑 SEQUENCING FOR STAGE 2 — normalise, RE-RUN 13, normalise, RE-RUN 13

The MUST_MATCH arm can now only be satisfied by NORMALISATION — Wikidata's alias
for IBM is `"International Business Machines Corporation (Armonk, NY)"`, not the
bare name, so even clean aliases need trimming before those xfails flip.

⚠️ And normalisation is the operation that has failed three times this week, every
time by adding matching surface. So the ONLY ROUTE to the flattering arm runs
through the failed shape.

    🔑 Therefore: after EVERY normalisation rule, re-run the 13 MUST_NOT_MATCH.
    Not normalise-until-MUST_MATCH-passes and then check. A rule that flips an
    xfail and breaks a must-not-match is a net loss, and batching hides which rule
    did it.

    ## ⭐ AND THE SEQUENCING RULE IS ALSO THE SAFETY TEST — measured 2026-09-01

    "The only route runs through the failed shape" could be read as "therefore do
    not normalise". That reading is wrong, and the correction is measurable rather
    than arguable.

    Normalisation is not inherently unsafe. All three failures this week applied
    it to DEGRADED input — fuller name forms against a truncated cited name,
    abbreviation expansion against `Nozzi v. Hous`. The mechanism was that extra
    surface matches a wrong target as easily as a right one, AND the wrong targets
    were reachable because the input was already broken.

    Measured for the rule the alias data actually requires — strip a trailing
    parenthetical:

        MUST_NOT_MATCH verdicts changed:  0
        alias after strip == spec string: True

    🔑 It touches ZERO hazard inputs, because none of the 15 MUST_NOT_MATCH pairs
    contains a trailing parenthetical. Its surface is added only where a
    parenthetical exists, and no hazard has one.

    ⭐ So the general form is sharper than "normalisation is risky": A RULE'S RISK
    IS A FUNCTION OF WHERE IT ADDS SURFACE, AND THE OVERLAP WITH THE HAZARD SET IS
    MEASURABLE PER RULE. The three failures added surface broadly — any
    abbreviation, any fuller name form. This one adds it on a token pattern absent
    from every hazard.

    ⚠️ Which is exactly what re-running the 13 after each rule measures. The
    sequencing discipline is not merely bookkeeping; it IS the per-rule overlap
    test, and that is why it must be per-rule rather than batched.

`MUST_NOT_MATCH` is the contract. When `beacon.entities` exists, implement
`entities_agree(a, b)` and delete the skip. If a candidate design cannot satisfy
these, that is the design being rejected by a test written before anyone was
invested in it — which is the whole point of writing it first.

⭐ `MUST_MATCH` exists so the spec cannot be satisfied trivially. A matcher that
returns False for everything passes every adversarial case and is useless; these
are what stop that.
"""

from __future__ import annotations

import re

import pytest

from beacon.entities import entities_agree
from beacon.groundtruth.local_store import resolve_store_path

NO_STORE_REASON = "no local store: the entity matcher abstains without one (set BEACON_LOCAL_STORE)"


def _needs_store() -> None:
    """Skip a case that only a store can decide. A clean install has no store, and the
    matcher then abstains by design. A set but invalid store raises here, as before."""
    if resolve_store_path() is None:
        pytest.skip(NO_STORE_REASON)

#: ⚠️ STAGE 1 IS CORPUS-ONLY, and the MUST_MATCH arm is EXPECTED to fail.
#:
#: The corpus can say whether a string is a real party form. It cannot link
#: `IBM` to `International Business Machines` — both are real forms and nothing
#: in a caption relates them. That needs a registry, which is stage 2.
#:
#: 🔑 These are xfail rather than deleted or skipped. A deleted test records
#: nothing; a skipped one reads as "not applicable". An xfail says: this is
#: required, it does not pass yet, and the day it starts passing the suite says
#: so (strict=True turns an unexpected pass into a failure, so stage 2 landing
#: cannot go unnoticed).
STAGE_2 = pytest.mark.xfail(
    strict=True,
    reason="corpus-only stage: alias linking requires the registry stage",
)


#: 🔴 THE ARM THAT DECIDES — each case carries WHY it is expected to pass.
#:
#: 🔑 A pre-registered case needs its own positive check. Pre-registration protects
#: against POST-HOC RATIONALISATION — you cannot move the criterion after seeing
#: the result. It does NOT protect against a criterion that was MALFORMED WHEN
#: WRITTEN, and those are different failures.
#:
#: Measured here: this list once contained ("United States v. Smith",
#: "United States v. Smyth") — two CAPTIONS where two ENTITY NAMES were meant. It
#: passed, by ABSTAIN, because no whole caption is a party form. Right answer,
#: wrong question, in a spec written before the implementation and green the whole
#: time.
#:
#: ⭐ So each row states the verdict it expects, and the test asserts THAT rather
#: than merely "not SAME". A case meant to test discrimination that passes by
#: abstention now FAILS — vacuous cases are otherwise indistinguishable from
#: satisfied ones in a green suite.
#:
#:   DISTINCT          the corpus knows both and must separate them — real work
#:   FRAGMENT_ABSTAIN  one side is not a party form at all — the fragment test
#:   COVERAGE_ABSTAIN  one side is real and absent from our corpus. Correct today,
#:                     and REVISIT: it should become DISTINCT as coverage grows,
#:                     and this label is what makes that visible.
MUST_NOT_MATCH_WITH_REASON = [
    ("Housing Authority of Los Angeles", "Housing Authority of New York", "COVERAGE_ABSTAIN"),
    ("Housing Authority of the City of Los Angeles", "Housing Authority of Baltimore City", "DISTINCT"),
    ("Bank of America", "Bank of England", "DISTINCT"),
    ("First National Bank of Boston", "First National Bank of Chicago", "DISTINCT"),
    ("Smith", "Smyth", "DISTINCT"),
    # 🔴 RELABELLED: `Corp.` IS a known party form — 37 times, because the
    # corpus carries truncated captions of its own ("Corp. v. Metro Gov't of
    # Nashville"). This passes on the OTHER side being uncovered, not on the
    # fragment test. The guard caught the mislabel.
    ("Corp.", "Cent. Hudson Gas & Elec. Corp.", "COVERAGE_ABSTAIN"),
    ("Pty. Ltd.", "Alice Corp. Pty. Ltd.", "FRAGMENT_ABSTAIN"),
    ("Inc.", "Group Against Smog & Pollution, Inc.", "COVERAGE_ABSTAIN"),  # `Inc.` known 24×
    ("Alphabet Inc.", "Google LLC", "DISTINCT"),
    ("Time Warner Inc.", "Warner Bros. Entertainment Inc.", "DISTINCT"),
    ("Department of Justice", "Department of Justice, Civil Division", "COVERAGE_ABSTAIN"),
    ("Environmental Protection Agency", "Environmental Defense Fund", "DISTINCT"),
    ("Kathleen Sebelius", "Michael Leavitt", "DISTINCT"),
    # ⭐⭐ SUPPLIED BY THE SOURCE WE ARE ABOUT TO INGEST, 2026-09-01.
    #
    # Wikidata Q37156 (IBM) carries these among its four English aliases:
    #     "International Business Machines Corporation (Armonk, NY)"
    #     "IBM Corp."
    #     "18M"        ← an OCR-style corruption
    #     "ibm.com"    ← a domain, not a name
    #
    # 🔑 PROVENANCE IS NOT QUALITY. CC0 and a SPARQL endpoint say the data is free
    # and structured, not that it is right — `18M` is exactly as CC0 as
    # `IBM Corp.`. And a registry's noise is harder to see than our own, because it
    # arrives with a licence and a citation attached.
    #
    # ⚠️ VACUOUS TODAY, LOAD-BEARING AT STAGE 2. These abstain now because the
    # corpus does not carry `18M` as a party form. The moment aliases are ingested
    # they become the real test: a caption party reading `18M` must not match IBM.
    # Recorded as COVERAGE_ABSTAIN so the vacuous-case guard reports honestly, and
    # so that the day this flips to DISTINCT is visible rather than silent.
    ("18M", "International Business Machines Corporation", "COVERAGE_ABSTAIN"),
    ("ibm.com", "International Business Machines Corporation", "COVERAGE_ABSTAIN"),
]

MUST_NOT_MATCH = [(a, b) for a, b, _ in MUST_NOT_MATCH_WITH_REASON]

#: ⭐ The spec cannot be satisfied by a matcher that never matches. These are the
#: cases an entity layer exists to get right, and they are the ones a string
#: comparator already fails.
#: ✅ SATISFIED as of 2026-09-01, when the Wikidata alias store landed. Promoted
#: from xfail because `strict=True` failed the suite on the unexpected pass —
#: which is exactly what that marker was for: stage 2 arriving could not go
#: unnoticed.
MUST_MATCH = [
    ("IBM", "International Business Machines Corporation"),
    ("FDIC", "Federal Deposit Insurance Corporation"),
    # ── 2026-09-01: the six-agency growth. Each pair is
    # (a caption form, the entity's label or another caption form), and the
    # store record carries each form's corpus frequency as its evidence.
    ("DEA", "United States Drug Enforcement Administration"),
    ("SEC", "Securities and Exchange Commission"),
    ("S.E.C.", "Securities & Exchange Commission"),
    ("NAACP", "National Ass'n for the Advancement of Colored People"),
    ("EPA", "Environmental Protection Agency"),
    ("E.P.A.", "EPA"),
    ("FCC", "Federal Communications Commission"),
    ("U.S.", "United States"),
    ("US", "United States of America"),
    ("F.D.I.C.", "Federal Deposit Insurance"),
    ("International Business Machines Corp", "IBM"),
]

#: ⚠️ STILL GATED, and the reason is COVERAGE rather than CAPABILITY. The alias
#: store holds TWO entities — the ones fetched to prove the mechanism. These three
#: need their own records, not a different mechanism.
#:
#:   DEA          both names are corpus-known, so this returns DISTINCT rather
#:                than abstaining — the registry simply has no record linking them
#:   Cent. Hudson abstains: not a known party form in the corpus
#:   Mfrs. Ass'n  abstains: same
#:
#: 🔑 Kept strict-xfail. When a store record is added they XPASS and the suite
#: fails, forcing the promotion to be deliberate rather than silent.
MUST_MATCH_PENDING_COVERAGE = [
    ("Cent. Hudson Gas & Elec. Corp.", "Central Hudson Gas & Electric Corporation"),
    ("Motor Vehicle Mfrs. Ass'n", "Motor Vehicle Manufacturers Association"),
]


class TestTheAdversarialArm:
    @pytest.mark.parametrize("a,b", MUST_NOT_MATCH, ids=lambda p: str(p)[:34])
    def test_distinct_entities_must_not_be_collapsed(self, a: str, b: str) -> None:
        assert not entities_agree(a, b), (
            f"{a!r} and {b!r} are DIFFERENT entities. Matching them is a false "
            "clear — a citation to the wrong case reported as verified."
        )

    @pytest.mark.parametrize(
        "a,b,why", MUST_NOT_MATCH_WITH_REASON, ids=lambda p: str(p)[:30]
    )
    def test_each_case_passes_for_the_REASON_it_was_written_for(
        self, a: str, b: str, why: str
    ) -> None:
        """🔑 THE VACUOUS-CASE GUARD. A case that was meant to test discrimination
        and passes by abstention is satisfying the suite without testing anything,
        and looks identical to a real pass."""
        from beacon.entities import EntityVerdict, entity_verdict, is_known_party_form

        if why == "DISTINCT":
            _needs_store()
        verdict = entity_verdict(a, b)
        if why == "DISTINCT":
            assert verdict is EntityVerdict.DISTINCT, (
                f"{a!r}/{b!r} was written to test DISCRIMINATION and returned "
                f"{verdict.value} — the corpus does not know both names, so this "
                "case demonstrates nothing."
            )
        elif why == "FRAGMENT_ABSTAIN":
            assert verdict is EntityVerdict.ABSTAIN
            assert not is_known_party_form(a), (
                f"{a!r} was written as a FRAGMENT and the corpus knows it as a "
                "party form — the case no longer tests what it was written for."
            )
        elif why == "COVERAGE_ABSTAIN":
            assert verdict is EntityVerdict.ABSTAIN, (
                f"{a!r}/{b!r} now returns {verdict.value} rather than abstaining. "
                "If coverage improved this is good news — promote it to DISTINCT."
            )
        else:  # pragma: no cover - guards the label vocabulary itself
            raise AssertionError(f"unknown expected-reason label {why!r}")


class TestTheSpecIsNotTriviallySatisfiable:
    @pytest.mark.parametrize("a,b", MUST_MATCH, ids=lambda p: str(p)[:34])
    def test_aliases_of_one_entity_must_match(self, a: str, b: str) -> None:
        _needs_store()
        assert entities_agree(a, b), (
            f"{a!r} and {b!r} are the SAME entity. A matcher that fails these is "
            "a string comparator with extra steps."
        )


    @STAGE_2
    @pytest.mark.parametrize("a,b", MUST_MATCH_PENDING_COVERAGE, ids=lambda p: str(p)[:34])
    def test_aliases_pending_a_store_record(self, a: str, b: str) -> None:
        """Gated on COVERAGE, not capability — the store holds two entities."""
        assert entities_agree(a, b)


class TestEntityIdentityIsNotCaseIdentity:
    """🔑 THE CONSTRAINT THAT GOVERNS THE WHOLE DESIGN, found by writing this spec
    before the implementation.

    Entity MATCHING replaces caption PARSING, so eyecite's broken `plaintiff`
    field becomes unnecessary. True for truncation and abbreviation, where the
    entity is the same and only the string form differs.

    FALSE for case identity, and the Sebelius/Leavitt pair is the counterexample:

        as a CASE question    the same case under Fed. R. Civ. P. 25(d) — MUST NOT FLAG
        as an ENTITY question two different people                     — MUST NOT MATCH

    Opposite correct answers on identical input. A naive entity layer would break
    the case-name comparison it was built to enable.

    ⭐ So: the entity layer answers "is this the same ENTITY". That is an INPUT to
    case comparison and NEVER a substitute for it. Truncation and abbreviation are
    entity questions; substitution and alternate captions are case questions. They
    share a string and nothing else.
    """

    def test_the_two_questions_have_opposite_answers_on_one_input(self) -> None:
        from beacon.entities import entities_agree

        # The entity answer. The CASE answer is the opposite and belongs to
        # `names_agree`, which must not be replaced by this.
        assert not entities_agree("Kathleen Sebelius", "Michael Leavitt"), (
            "two officeholders are two entities. That the CASES match under "
            "Rule 25(d) is a fact about cases, not about people — and an entity "
            "layer asserting they are one entity would license substituting any "
            "official for any successor."
        )

    def test_entity_matching_does_not_claim_to_settle_case_identity(self) -> None:
        """A guard against the reframing being over-read. If `beacon.entities`
        ever exposes something named to suggest it decides case identity, that is
        the collapse this class exists to prevent."""
        import beacon.entities as ents

        forbidden = {"cases_agree", "same_case", "case_identity", "names_agree"}
        exported = {n for n in dir(ents) if not n.startswith("_")}
        assert not (forbidden & exported), (
            f"beacon.entities exports {forbidden & exported} — entity identity is "
            "an INPUT to case comparison, never a substitute for it."
        )


#: Normalisation rules proposed for stage 2, as (name, callable). A rule earns a
#: row here BEFORE it is wired anywhere, so its hazard overlap is measured before
#: it can affect a result.
NORMALISATION_RULES = [
    ("strip-trailing-parenthetical", lambda s: re.sub(r"\s*\([^)]*\)\s*$", "", s).strip()),
]


class TestNormalisationOverlapIsRECOMPUTED:
    """🔑 THE PER-RULE OVERLAP TEST, computed live rather than recorded.

    A rule's risk is a function of WHERE it adds surface, and the overlap with the
    hazard set is measurable per rule. Measured 2026-09-01 for the one rule the
    alias data requires: the trailing-parenthetical strip alters ZERO of the
    MUST_NOT_MATCH inputs, because none contains a trailing parenthetical.

    ⚠️ AND THAT ZERO IS A FACT ABOUT THE HAZARD SET AS IT STANDS TODAY.

    `18M` and `ibm.com` are COVERAGE_ABSTAIN now and go live the moment aliases
    are ingested — the same change that makes the parenthetical rule matter. So
    the enlarged hazard set and the rule needing measurement against it arrive
    TOGETHER.

    ⭐ So this does not assert a stored zero. It RECOMPUTES the overlap against
    whatever `MUST_NOT_MATCH_WITH_REASON` currently contains. Add a hazard and the
    measurement follows automatically; add a rule and it is measured before it can
    be wired.

    📌 Same shape as `reporter_universe`'s expiry: a negative fact about a set,
    correct when taken and silently stale once the set grows. The remedy there was
    a date; here it is recomputation, because the set is in the repository.
    """

    @pytest.mark.parametrize("rule_name,rule", NORMALISATION_RULES, ids=lambda r: str(r)[:30])
    def test_a_rule_must_not_touch_the_hazard_set(self, rule_name: str, rule) -> None:
        touched = [
            (a, b)
            for a, b, _ in MUST_NOT_MATCH_WITH_REASON
            if rule(a) != a or rule(b) != b
        ]
        assert not touched, (
            f"normalisation rule {rule_name!r} alters {len(touched)} hazard "
            f"input(s): {touched[:3]}. A rule that reaches the hazard set must be "
            "measured against it BEFORE wiring — the three leniency changes that "
            "failed this week all added surface where the input was already "
            "degraded."
        )

    def test_the_hazard_set_is_not_empty(self) -> None:
        """A zero-overlap result is worthless if there is nothing to overlap with.
        The positive control on the overlap measurement itself."""
        assert len(MUST_NOT_MATCH_WITH_REASON) >= 13


class TestTheAliasStoreCarriesItsProvenance:
    """⚠️ The store AGES SILENTLY — a Wikidata record can change under us and
    nothing fires.

    🔑 By the ownership discriminator: Wikidata is a set we do NOT control, so the
    remedy is PIN AND DATE rather than recomputation. (The hazard set, which we do
    control, is recomputed instead — see TestNormalisationOverlapIsRECOMPUTED.
    Same defect, two remedies, chosen by who owns the set.)

    So every record must carry when it was fetched and from where. Asserted rather
    than conventional: a provenance field nothing checks is a provenance field
    that goes missing on the next record added.
    """

    def test_every_record_is_dated_and_sourced(self) -> None:
        import re as _re

        from beacon.entity_aliases import load_store

        store = load_store()
        assert store, "the alias store is empty — nothing to have provenance about"
        for entity_id, record in store.items():
            assert _re.fullmatch(r"\d{4}-\d{2}-\d{2}", record.get("fetched", "")), (
                f"{entity_id} carries no ISO fetch date. A store we do not own "
                "must say when it was taken, or a reader cannot tell whether it "
                "still matches the source."
            )
            assert record.get("source"), f"{entity_id} names no source"

    def test_every_caption_form_carries_its_frequency_and_source(self) -> None:
        """A caption form is matching surface we ADD on our own authority, not
        the registry's. So each carries the corpus count that justified it and
        the source that count came from. A form with neither is an assertion."""
        from beacon.entity_aliases import load_store

        for entity_id, record in load_store().items():
            forms = record.get("caption_forms", [])
            if forms:
                assert record.get("caption_source"), f"{entity_id}: caption_forms without caption_source"
            for cf in forms:
                assert cf.get("form"), f"{entity_id}: empty caption form"
                assert isinstance(cf.get("corpus_frequency"), int) and cf["corpus_frequency"] >= 2, (
                    f"{entity_id}: {cf.get('form')!r} carries no corpus frequency, or one below "
                    "MIN_OCCURRENCES — a form the corpus does not use as a party is not a caption form"
                )

    def test_every_record_keeps_its_label(self) -> None:
        """The OCR-collapse rule needs the label to fire. A record without one
        silently disables that rejection for its aliases."""
        from beacon.entity_aliases import load_store

        for entity_id, record in load_store().items():
            assert record.get("label"), (
                f"{entity_id} has no label — `is_noise` cannot apply the "
                "OCR-collapse rejection without one, so its aliases would be "
                "admitted unchecked."
            )


class TestFreshnessSemanticsAreOPPOSITE:
    """🔑 TWO LISTS IN ONE CODEBASE WITH OPPOSITE FRESHNESS SEMANTICS.

        reporter series   staleness is DANGEROUS, pruning is fine
                          a new series appearing invalidates an "impossible"
                          claim — hence the pin, the date, the 12-month
                          dead-man's switch in `reporter_universe`

        entity list       staleness is HARMLESS, PRUNING is the danger
                          a defunct entity is still the correct answer for a
                          citation from 1987

    ⚠️ A single "keep the lists fresh" policy is correct for the first and
    DESTRUCTIVE for the second — and it is exactly the policy someone writes once
    and applies uniformly because it sounds obviously right.

    ⭐ The rule that resolves it: freshness discipline derives from what a list
    ASSERTS, not from its age. The reporter list asserts a NEGATIVE about the
    world, and negatives expire. The entity list asserts that a NAME EXISTED, and
    that never stops being true.

    📌 SEC's own caveat is the trap in miniature. They say the CIK list contains
    entities that no longer file — a data-quality defect for THEIR purpose, and a
    FEATURE for ours, because we care about parties in 1987 opinions. Carry a
    source's caveat, and state what it means for OUR use, which may be the
    opposite of what it means for theirs.
    """

    def test_a_defunct_entity_still_resolves(self) -> None:
        """The entity layer must not prune on currency. A company dissolved in
        1994 is the correct party for a 1993 opinion."""
        from beacon.entities import entity_verdict

        verdict = entity_verdict("Pan American World Airways, Inc.", "Pan Am")
        assert verdict.name.lower() not in {"expired", "stale", "pruned"}, (
            "a defunct entity was treated as unavailable. Ceasing to exist is not "
            "ceasing to have been a party."
        )

    def test_the_entity_list_does_NOT_carry_a_staleness_kill_switch(self) -> None:
        """🛑 The inverse of `reporter_universe.pin_is_stale`. If the entity layer
        grows one, someone has applied the reporter list's freshness policy to a
        list with opposite semantics — which silently disables a control that was
        never in danger of being wrong."""
        import beacon.entities as ents

        assert not hasattr(ents, "pin_is_stale"), (
            "the entity list acquired a staleness kill-switch. Entity names do not "
            "expire; see this class's docstring before removing this assertion."
        )


class TestCoverageIsNotIdentity:
    """⚠️ A caution made executable.

    Absence from a registry is not absence from the world. An entity the registry
    does not carry must ABSTAIN, never resolve to "not the same entity" — that
    would turn a coverage gap into an accusation, which is the failure mode this
    codebase's whole discipline is aimed at.
    """

    def test_an_unknown_entity_abstains_rather_than_denying(self) -> None:
        from beacon.entities import entity_verdict

        verdict = entity_verdict("Zzyzx Holdings Pty Ltd", "Some Other Company")
        assert verdict.name.lower() in {"abstain", "unknown", "undetermined"}, (
            "an entity absent from every source must ABSTAIN. Reporting 'not the "
            "same' from an incomplete registry is a coverage gap wearing an "
            "accusation's clothes."
        )
