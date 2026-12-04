"""The normalisation rescue (N1-N3) and the local page rule (R-P), pinned.

Pre-registered, with its negatives drawn from the pre-registered negatives file.
R-P, N1, N2 and N3 are landed; N5 is held; N4 was dropped under the drop rule.

Every rule carries its target AND its negatives, because the rescue can only
remove a flag and a rule that clears its own negative removes a true one.
"""

from __future__ import annotations

import asyncio

import pytest
from test_entity_matching_spec import MUST_NOT_MATCH
from test_page_tail_flag import _Audit, _Verifier

from beacon import names
from beacon.checks import citation_existence as ce
from beacon.checks.base import CheckContext
from beacon.checks.citation_existence import CitationExistenceCheck
from beacon.groundtruth.courtlistener import CourtListenerSource
from beacon.groundtruth.local_store import LocalOpinionStore
from beacon.schema import Authority, Claim, MatterContext

C = CitationExistenceCheck


def _base(a: str, b: str) -> bool:
    return names.names_agree(a, b) or C._entity_rescue(a, b)


# --- per rule: the target clears, by THAT rule and not by base ------------------

TARGETS = [
    ("N1", "Colon v. Blades", "Colón v. Blades"),
    ("N1", "Pena v. Garland", "Peña v. Garland"),
    ("N2", "HomeAway v. Santa Monica", "homeaway.com, Inc. v. City of Santa Monica"),
    ("N3", "AFL-CIO v. Chao", "American Federation of Labor & Congress of Industrial Organizations v. Chao"),
    ("N3", "HHS v. Doe", "Department of Health and Human Services v. Doe"),
    # F1: parse-fix rows 7 and 10, and a state.
    ("F1", "Iowa Sch. Task Force v. Reynolds", "GLBT Youth in IA Schools, etc. v. Kimberly Reynolds"),
    ("F1", "Tatneft v. Ukr.", "PAO Tatneft v. Ukraine"),
    ("F1", "Smith v. Fla. Dep't of Corr.", "Smith v. Florida"),
]

NEGATIVES = [
    ("N1", "Muller v. Acme Corp.", "Müller v. Beta Industries"),
    ("N1", "Pena v. Garland", "Peña v. Holder"),
    ("N1", "Nunez v. State", "Núñez v. City of Chicago"),
    ("N2", "ibm.com v. Doe", "International Business Machines Corporation v. Doe"),
    ("N2", "Amazon.com, Inc. v. Doe", "Amazon Logistics, Inc. v. Doe"),
    ("N2", "Match.com v. Roe", "Tinder, Inc. v. Roe"),
    ("N3", "ACLU v. Doe", "American Civil Liberties Union of New Jersey v. Doe"),
    ("N3", "AFL-CIO v. Chao", "American Federation of Teachers v. Chao"),
    ("N3", "EPA v. Doe", "Environmental Defense Fund v. Doe"),
    # F1: the period is required and the expansion must be the WHOLE word.
    ("F1", "Com. v. Smith", "Comcast Corp. v. Smith"),
    ("F1", "Smith v. Mass.", "Smith v. Massey"),
    ("F1", "Jones v. Cal.", "Jones v. Calhoun"),
    ("F1", "Doe v. Bos.", "Doe v. Bosworth"),
    # Added after the result was seen.
    # A test expected a collision to catch a dropped period requirement; none does,
    # because the whole-word match already rejects them. An UNDOTTED key token is a
    # name, not an abbreviation, and only the period test stops it.
    ("F1", "Cal Ripken v. Smith", "California v. Smith"),
    ("F1", "Tex Johnson v. Doe", "Texas v. Doe"),
    # parse-fix row 1 stays flagging: `comm` has two expansion words.
    ("F1", "Geiger v. Commissioner", "Bennett Geiger v. Comm. Internal Revenue"),
]


@pytest.mark.parametrize("rule,a,b", TARGETS)
def test_each_rule_clears_its_target_and_base_does_not(rule, a, b) -> None:
    assert not _base(a, b), "vacuous: base already clears it, so the rule is untested here"
    assert ce._normalisation_rescue(a, b, ce._RULES_WITH_F1) == rule
    assert C._names_agree(a, b, f1=True)
    if rule == "F1":
        # F1 v2: only the mismatch decision (f1=True) reaches F1; every other caller gets base.
        assert ce._normalisation_rescue(a, b) is None
        assert not C._names_agree(a, b)
    else:
        assert ce._normalisation_rescue(a, b) == rule
        assert C._names_agree(a, b)


@pytest.mark.parametrize("rule,a,b", NEGATIVES)
def test_no_rule_clears_a_negative(rule, a, b) -> None:
    assert not _base(a, b), "vacuous: base already clears it, so it guards nothing"
    assert ce._normalisation_rescue(a, b, ce._RULES_WITH_F1) is None
    assert not C._names_agree(a, b, f1=True)
    assert not C._names_agree(a, b)


def test_every_landed_rule_has_a_target_and_a_negative() -> None:
    landed = {n for n, _ in ce._RULES_WITH_F1}
    assert landed == {"N1", "N2", "N3", "F1"}
    assert {n for n, _ in ce._RULES} == {"N1", "N2", "N3"}, "F1 v2: F1 is not in the default rules"
    assert landed <= {r for r, _, _ in TARGETS} and landed <= {r for r, _, _ in NEGATIVES}


def test_n4_and_n5_are_not_shipped() -> None:
    """N4 failed its negatives; N5 is held, untested by fixture (names_agree already
    clears every N5 pair). A rule that reappears here needs its own pre-registered
    cases."""
    assert not {"N4", "N5"} & {n for n, _ in ce._RULES_WITH_F1}


@pytest.mark.parametrize("a,b", MUST_NOT_MATCH, ids=lambda p: str(p)[:30])
def test_the_rescue_clears_no_must_not_match_pair_in_any_position(a, b) -> None:
    """Four positions, because a rule can reach a pair from the other side."""
    for x, y in (
        (f"{a} v. Doe", f"{b} v. Doe"),
        (f"Doe v. {a}", f"Doe v. {b}"),
        (f"{a} v. Doe", f"Doe v. {b}"),
        (f"Doe v. {a}", f"{b} v. Doe"),
    ):
        assert C._names_agree(x, y) == _base(x, y), (x, y)


def test_a_half_read_caption_is_never_rescued() -> None:
    assert ce._normalisation_rescue("Colon", "Colón v. Blades") is None


# --- R-P: the page rule runs on the local path ------------------------------

KEY, CITATION = "172 f3d 867", "172 F.3d 867"
PAGE = [(16778, "Ayers v. Hilliard"), (16769, "Ford v. Shaw")]
TEXT = "The court considered the question at length. " * 40


@pytest.fixture
def page_store(tmp_path):
    s = LocalOpinionStore(tmp_path / "claims.sqlite")
    s.ensure_claims_table()
    for cid, name in PAGE:
        s._db.execute("INSERT INTO clusters VALUES (?, ?, ?, ?, ?)", (cid, name, 1999, "Published", 1))
        s._db.execute("INSERT INTO opinion_texts VALUES (?, ?, ?, ?, ?)", (cid, cid, TEXT, "010combined", 3))
        s._db.execute("INSERT INTO opinion_text VALUES (?, ?, ?, ?)", (cid, TEXT, "010combined", 1))
        s._db.execute("INSERT INTO citation_claims VALUES (?, ?)", (KEY, cid))
    s._db.execute("INSERT INTO citation_map VALUES (?, ?)", (KEY, PAGE[0][0]))
    s._db.commit()
    yield s
    s.close()


def _existence(store, brief_name: str):
    ctx = CheckContext(
        ground_truth=CourtListenerSource(api_token="stub-token", local_store=store, local_authoritative=True),
        verifier=_Verifier(),
        audit=_Audit(),
        correlation_id="t",
        context=MatterContext(jurisdiction="ca8"),
        content_digest="t",
    )
    claim = Claim(
        claim_id="c1",
        text=f"The court so held. {brief_name}, {CITATION}.",
        cited_authorities=[Authority(citation=CITATION, case_name=brief_name)],
        locator="p. 1",
    )
    (finding,) = asyncio.run(CitationExistenceCheck().run([claim], ctx)).findings
    return finding


def test_rp_r1_the_brief_names_the_other_decision_on_the_page(page_store) -> None:
    """The map holds Ayers; the brief cites Ford, which is on the same page."""
    finding = _existence(page_store, "Ford v. Shaw")
    assert finding.name_mismatch is None
    assert "checked instead" in finding.basis


def test_rp_r4_no_decision_on_the_page_carries_the_name(page_store) -> None:
    finding = _existence(page_store, "Smith v. Jones")
    assert finding.name_mismatch is not None
    assert "carries 2 decisions and none of them is named that" in finding.basis


def test_rp_control_the_mapped_decision_agrees(page_store) -> None:
    finding = _existence(page_store, "Ayers v. Hilliard")
    assert finding.name_mismatch is None
    assert "checked instead" not in finding.basis


# --- F1: single expansion only, so it never widens base's multi-expansion ambiguity --

def _multi_expansion_negatives():
    from beacon.case_name_abbreviations import ABBREVIATIONS
    for k, v in sorted(ABBREVIATIONS.items()):
        words = sorted({w for e in v for w in e.split() if len(w) > 2})
        # A key held out of F1 by the 2026-10-13 narrowing is a negative too: F1 must not
        # fire on it, although it now has one expansion.
        if len(k) < 3 or (len(words) < 2 and k not in ce._F1_NOT_ADMITTED_BY_NARROWING):
            continue
        for w in words:
            for suf in ("", "s", "es"):
                yield f"Smith v. {k.capitalize()}.", f"Smith v. {(w + suf).capitalize()} to Elect Jones"


def test_f1_never_fires_on_a_multi_expansion_key() -> None:
    """F1 adds nothing to base on any multi-expansion key, or on a key held out by
    the 2026-10-13 narrowing (252 pairs then; 324 multi-expansion pairs before it).
    Base itself clears most singular forms (`Comm.` / Committee) — that is the
    separate base hazard, out of F1's scope, so this asserts treat == base rather than a flag."""
    pairs = list(_multi_expansion_negatives())
    assert len(pairs) >= 250, "vacuous: the negative set did not build"
    for a, b in pairs:
        # F1 runs only after base said no; it must never be the reason a pair agrees.
        assert _base(a, b) or ce._normalisation_rescue(a, b, ce._RULES_WITH_F1) is None, (a, b)


def test_f1_table_is_single_expansion_and_recalled_entries_do_not_collide() -> None:
    from beacon.case_name_abbreviations import ABBREVIATIONS
    assert "comm" not in ce._F1_ABBREV
    assert not set(ce._F1_GEOGRAPHIC) & set(ABBREVIATIONS)
    assert len(ce._F1_GEOGRAPHIC) == 41
    # The hold-out set is load-bearing: every key in it is single-expansion now, so the
    # derivation alone would admit it.
    for k in ce._F1_NOT_ADMITTED_BY_NARROWING:
        assert k in ABBREVIATIONS and ce._single_expansion(ABBREVIATIONS[k]), k
        assert k not in ce._F1_ABBREV, k
    for k, w in ce._F1_ABBREV.items():
        assert len(k) >= 3 and " " not in w


# --- F1 v2: F1 applies ONLY to the
# mismatch decision. v1 gave it to every caller of `_names_agree`, and R-P's sibling choice then
# checked a different decision on a shared page (629 F.2d 1307, via `wash`).

F1_ONLY = ("Smith v. Fla.", "Smith v. Florida")


def test_f1v2_the_predicate_reaches_f1_only_when_asked() -> None:
    a, b = F1_ONLY
    assert not _base(a, b), "vacuous: base already agrees"
    assert not C._names_agree(a, b), "the default must be base, so a new caller cannot clear a flag"
    assert C._names_agree(a, b, f1=True)


def _store(tmp_path, key, rows, mapped, text):
    s = LocalOpinionStore(tmp_path / "claims.sqlite")
    s.ensure_claims_table()
    for cid, name in rows:
        s._db.execute("INSERT INTO clusters VALUES (?, ?, ?, ?, ?)", (cid, name, 1999, "Published", 1))
        s._db.execute("INSERT INTO opinion_texts VALUES (?, ?, ?, ?, ?)", (cid, cid, text, "010combined", 3))
        s._db.execute("INSERT INTO opinion_text VALUES (?, ?, ?, ?)", (cid, text, "010combined", 1))
        s._db.execute("INSERT INTO citation_claims VALUES (?, ?)", (key, cid))
    s._db.execute("INSERT INTO citation_map VALUES (?, ?)", (key, mapped))
    s._db.commit()
    return s


def test_f1v2_rp_does_not_choose_a_sibling_that_agrees_only_under_f1(tmp_path) -> None:
    """The Seattle shape. The map holds Ayers; the page also carries `Smith v. Florida`, which the
    brief's `Smith v. Fla.` matches only under F1. v2's page rule runs on base, so no sibling agrees:
    R4 accuses the mapped decision, exactly as base does. v1 checked the sibling instead."""
    s = _store(tmp_path, KEY, [(16778, "Ayers v. Hilliard"), (16769, F1_ONLY[1])], 16778, TEXT)
    try:
        finding = _existence(s, F1_ONLY[0])
    finally:
        s.close()
    assert "checked instead" not in finding.basis
    assert finding.name_mismatch is not None
    assert finding.name_mismatch.resolved_name == "Ayers v. Hilliard"
    assert "carries 2 decisions and none of them is named that" in finding.basis


def test_f1v2_caption_floor_stays_base(tmp_path) -> None:
    """A caption too short to corroborate, agreeing with the brief only under F1: v2 takes the floor
    branch (compared withheld, as base does) rather than clearing at the mismatch decision."""
    s = _store(tmp_path, KEY, [(16769, F1_ONLY[1])], 16769, "Short.")
    try:
        finding = _existence(s, F1_ONLY[0])
    finally:
        s.close()
    assert finding.name_mismatch is None
    assert "was NOT compared against" in finding.basis


@pytest.mark.parametrize("a,b", [
    ("Iowa Sch. Task Force v. Reynolds", "GLBT Youth in IA Schools, etc. v. Kimberly Reynolds"),  # row 7
    ("Tatneft v. Ukr.", "PAO Tatneft v. Ukraine"),                                                # row 10
])
def test_f1v2_the_mismatch_decision_clears_end_to_end(tmp_path, a, b) -> None:
    assert not _base(a, b), "vacuous: base already agrees"
    s = _store(tmp_path, KEY, [(16769, b)], 16769, TEXT)
    try:
        finding = _existence(s, a)
    finally:
        s.close()
    assert finding.name_mismatch is None
    assert "was NOT compared" not in finding.basis
