"""State jurisdiction coverage — v1: courts of last resort only.

🔑 WHAT v1 CLAIMS AND WHAT IT REFUSES. A state's court of last resort binds all
courts of that state. Intermediate appellate courts, split courts of last
resort, SCOTUS over state fora, and federal courts applying state law are all
NOT_COVERED, each with a written reason.

⚠️ The honest claim, which must not be separated from the capability: state
courts of last resort are covered and intermediate appellate courts are not,
and on a mechanically drawn realistic sample the intermediate courts were 7 of
11 — a MINORITY of real state authority is checked.
"""

from __future__ import annotations

import pytest

from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.jurisdiction import Coverage, binding_courts
from beacon.schema import Claim, MatterContext

from adverse_authority_ctx import GARNER, _ctx

pytestmark = pytest.mark.anyio


# --- the type refuses the two-state collapse -------------------------------

def test_coverage_has_no_truth_value():
    """🔑 `if coverage:` would read NOT_COVERED as falsy and an empty court set
    as the same thing. A bool cannot carry three states, which is the defect
    `is_current() -> bool` had. The type refuses rather than trusting callers."""
    with pytest.raises(TypeError, match="no truth value"):
        bool(binding_courts("state:nc"))


# --- covered -----------------------------------------------------------------

def test_a_state_forum_resolves_to_its_court_of_last_resort():
    c = binding_courts("state:nc")
    assert c.covered and c.courts == ("nc",)


def test_full_state_name_resolves_identically():
    assert binding_courts("North Carolina").courts == binding_courts("state:nc").courts


def test_sibling_states_do_not_share_a_court():
    """Adjacent input: the neighbouring state must not inherit this one's CoLR."""
    assert binding_courts("state:nc").courts != binding_courts("state:sc").courts


# --- the disclosure that rides along with a COVERED result -------------------

def test_a_covered_state_result_still_discloses_what_it_did_not_search():
    """🔴 A partial answer presented as a complete one is the defect this module
    exists to avoid. Covering the CoLR and saying nothing about intermediate
    courts would assert more than the search established."""
    c = binding_courts("state:nc")
    assert c.covered
    joined = " ".join(c.limitations).lower()
    assert "intermediate appellate" in joined and "north carolina" in joined
    assert "supreme court of the united states" in joined


def test_a_federal_forum_discloses_the_erie_gap():
    """🔴 THIS TEST REPLACES ONE THAT ASSERTED THE OPPOSITE. The original said
    federal fora carry no limitation, reasoning that a warning firing everywhere
    trains the reader to ignore it. That locked in a real silence: a federal
    binding set is federal-only, so a diversity matter's controlling STATE
    authority is never searched and nothing said so.

    🔑 A test written against current behaviour cannot report that the behaviour
    is wrong. An independent reader of the coverage draft found this, not the
    suite. Kept verbose because the deleted test looked perfectly reasonable."""
    for forum in ("ca9", "cand", "ndd"):
        joined = " ".join(binding_courts(forum).limitations).lower()
        assert "state law" in joined and "not searched" in joined, forum


def test_scotus_itself_carries_no_erie_limitation():
    """The over-firing guard the deleted test was reaching for, aimed correctly:
    SCOTUS is not sitting in diversity, so the warning must not fire there."""
    assert binding_courts("scotus").limitations == ()


# --- not covered, each with a reason ----------------------------------------

@pytest.mark.parametrize("forum,court_a,court_b", [
    ("state:tx", "tex", "texcrimapp"),
    ("state:ok", "okla", "oklacrimapp"),
])
def test_split_courts_of_last_resort_refuse_and_name_both(forum, court_a, court_b):
    """🔴 Oklahoma is here because DOMAIN KNOWLEDGE caught it, not the derivation.
    CourtListener files `texcrimapp` as jurisdiction 'S' and `oklacrimapp` as
    'SA' — structurally identical courts, classified differently. Deriving the
    split list from the 'S' filter catches Texas and SILENTLY MISSES Oklahoma,
    putting the civil supreme court on a criminal brief."""
    c = binding_courts(forum)
    assert not c.covered and c.courts == ()
    assert court_a in c.reason and court_b in c.reason
    assert "matter type" in c.reason


def test_an_unmodelled_forum_refuses_rather_than_searching_nothing():
    c = binding_courts("atlantis")
    assert not c.covered and c.courts == () and c.reason


# --- the collision that forced the prefix convention ------------------------

def test_bare_nd_is_not_silently_a_state_court():
    """🔴 REGRESSION. CourtListener's `nd` is the NORTH DAKOTA SUPREME COURT;
    the federal district is `ndd`. `_DISTRICT_CIRCUIT` mapped "nd" to ca8, so a
    federal North Dakota forum searched a STATE court while the check believed
    it was searching a federal district — and the correct id fell through to
    NOT COVERED. Found by validating every key against the courts API."""
    assert binding_courts("ndd").courts == ("ndd", "ca8", "scotus")
    assert not binding_courts("nd").covered


def test_state_nd_is_the_state_supreme_court():
    assert binding_courts("state:nd").courts == ("nd",)


# --- the costly direction, recorded so nobody adds it by analogy ------------

def test_a_federal_circuit_never_binds_a_state_forum():
    """🔴 Circuit precedent does NOT bind state courts. It is the error most
    likely to be added by analogy — "the Ninth Circuit binds California" reads
    as obviously true and is wrong — and it produces the false-accusation
    direction that gates shipping."""
    for forum in ("state:ca", "state:ny", "state:wa"):
        courts = binding_courts(forum).courts
        assert not any(c.startswith("ca") and c[2:].isdigit() for c in courts), courts
        assert "scotus" not in courts, (
            "SCOTUS binds state courts only on federal questions, which this "
            "layer cannot determine; it must be disclosed, not asserted"
        )


# --- the check is not done until it has fired -------------------------------

async def test_a_state_forum_flags_binding_adverse_authority(tmp_path):
    """POSITIVE STRATUM. Every other test here asserts a refusal or a shape.
    None of them would notice if the check never flagged anything on a state
    forum — a large negative stratum arrives free and reads as coverage."""
    ctx = _ctx(tmp_path, candidates=[GARNER], adversity="ADVERSE")
    ctx.context = MatterContext(jurisdiction="state:nc")
    claim = Claim(
        claim_id="c1",
        text=(
            "An officer may use deadly force against any fleeing felony suspect "
            "regardless of the threat posed."
        ),
    )
    result = await AdverseAuthorityOmissionCheck().run([claim], ctx)
    flagged = [f for f in result.findings if f.determination.name == "FLAGGED"]
    assert flagged, [f"{f.determination.name}: {f.summary}" for f in result.findings]


async def test_a_state_run_that_flags_still_carries_the_limitation(tmp_path):
    """The disclosure must survive the interesting path, not only the empty one."""
    ctx = _ctx(tmp_path, candidates=[GARNER], adversity="ADVERSE")
    ctx.context = MatterContext(jurisdiction="state:nc")
    claim = Claim(claim_id="c1", text="Deadly force against any fleeing suspect is permitted.")
    result = await AdverseAuthorityOmissionCheck().run([claim], ctx)
    text = " ".join(f"{f.summary} {f.basis}" for f in result.findings).lower()
    assert "intermediate appellate" in text


async def test_a_state_forum_does_not_flag_non_adverse_authority(tmp_path):
    """NEGATIVE. False accusations gate shipping, so the not-adverse direction
    needs its own assertion rather than inheriting one."""
    ctx = _ctx(tmp_path, candidates=[GARNER], adversity="NOT_ADVERSE")
    ctx.context = MatterContext(jurisdiction="state:nc")
    claim = Claim(claim_id="c1", text="Deadly force requires a threat of serious harm.")
    result = await AdverseAuthorityOmissionCheck().run([claim], ctx)
    assert not [f for f in result.findings if f.determination.name == "FLAGGED"]


# --- §2 of the published artifact quotes these verbatim --------------------

#: 🔑 §3 WAS PINNED AND §2 WAS NOT, and the gap was invisible: the artifact's
#: frontmatter scopes the claim correctly to "§3's quoted strings", and every
#: restatement of it dropped the qualifier. A partial landing of the §2 strings
#: would have left the document quoting text the runtime no longer emits, with
#: the whole suite green.
#:
#: ⚠️ THE PLACEHOLDER IS THE HAZARD. The document quotes the TEMPLATE form
#: (`{state}`) and the runtime emits it INTERPOLATED. Compared naively the two
#: never match, and a comparison that can never match reports PASS forever —
#: which is the defect class this repository exists to catch, arriving inside
#: the control built to catch it. Hence the mutation proof below.
import pathlib as _pathlib
import re as _re

import beacon.jurisdiction as _j

_ARTIFACT = _pathlib.Path(__file__).resolve().parents[1] / "docs" / "beacon-jurisdictional-coverage.md"


def _section_2_quotes() -> list[str]:
    """Every `*"..."*` runtime quotation in §2, ellipses stripped."""
    text = _ARTIFACT.read_text(encoding="utf-8")
    section = text.split("## 2. What is NOT searched")[1].split("## 3.")[0]
    out = []
    for raw in _re.findall(r'\*"(.+?)"\*', section, _re.S):
        cleaned = " ".join(raw.split()).strip("…").strip()
        out.append(cleaned)
    return out


async def _live_runtime_strings(tmp_path) -> str:
    """Everything §2 could legitimately be quoting, as the product emits it."""
    from beacon.checks.base import CheckContext
    from beacon.provenance import AuditLog

    class _NoSearch:
        name = "probe"
        supports_search = False

    async def basis(forum: str) -> str:
        ctx = CheckContext(
            ground_truth=_NoSearch(), verifier=None,
            audit=AuditLog(tmp_path / f"{forum.replace(':', '_')}.jsonl"),
            correlation_id="pin", context=MatterContext(jurisdiction=forum),
            content_digest="sha256:0",
        )
        result = await AdverseAuthorityOmissionCheck().run(
            [Claim(claim_id="c1", text="A rule.")], ctx
        )
        return " ".join(f.basis or "" for f in result.findings)

    return " ".join([
        _j._STATE_LIMITATION,          # template form, as the document quotes it
        # The three-homes split (2026-08-26): §2 also quotes the NO-intermediate
        # template verbatim, so it must be in the corpus the quotes are checked
        # against — added in the same change that landed the constant, and
        # mutation-proven in both directions before merge.
        _j._STATE_NO_INTERMEDIATE_LIMITATION,
        _j._ERIE_LIMITATION,
        _j._SCOTUS_LIMITATION,
        " ".join(_j.NOT_COVERED),
        await basis("state:tx"),       # a recognised-but-refused forum
        await basis("state:zz"),       # an unmodelled one
    ])


async def test_the_live_strings_are_actually_collected(tmp_path):
    """POSITIVE CONTROL for the comparison below.

    🔑 If `_live_runtime_strings` returned little or nothing, every quote would
    fail — loudly, which is safe. The dangerous direction is the corpus being
    large and the QUOTES being empty, so assert both ends are populated before
    trusting a pass.
    """
    live = await _live_runtime_strings(tmp_path)
    quotes = _section_2_quotes()
    assert len(live) > 800, len(live)
    assert len(quotes) >= 4, quotes
    assert all(len(q) > 60 for q in quotes), [len(q) for q in quotes]


async def test_section_2_quotes_what_the_runtime_actually_emits(tmp_path):
    """The §2 half of the artifact/runtime coupling.

    If this fails, the published document and the runtime disagree: either a
    runtime string was reworded, or the document was. Bring them back into
    agreement in the same commit — a filing artifact that quotes text the
    product no longer emits is the one failure it exists to prevent.
    """
    live = await _live_runtime_strings(tmp_path)
    for quote in _section_2_quotes():
        assert quote in live, (
            "docs/beacon-jurisdictional-coverage.md §2 quotes a string the "
            f"runtime does not emit:\n  {quote!r}"
        )


# --- forum levels, and the seam intermediate rules will attach to ----------

#: 🔑 SPECIFICATION. Whether an intermediate appellate decision binds depends on
#: WHICH court the brief is filed in — NC's Court of Appeals binds an NC trial
#: court and does not bind the NC Supreme Court. The bare form `state:nc` means
#: "a court of North Carolina" and returns the court of last resort, correct for
#: every court of the state. Levels exist so a researched rule has something to
#: attach to, and so today's incompleteness is stated where it actually bites.

from beacon.jurisdiction import (            # noqa: E402
    INTERMEDIATE_NOT_DETERMINABLE, INTERMEDIATE_NOT_MODELLED, intermediate_binds,
)


def test_the_bare_state_form_is_unchanged_by_the_level_work():
    """REGRESSION. Existing callers pass `state:nc` and must keep their meaning;
    a level is opt-in, never inferred."""
    assert binding_courts("state:nc").courts == ("nc",)
    assert binding_courts("North Carolina").courts == ("nc",)


@pytest.mark.parametrize("level", ["trial", "app", "colr"])
def test_each_level_resolves_to_the_court_of_last_resort_today(level):
    assert binding_courts(f"state:nc:{level}").courts == ("nc",)


def test_an_unrecognised_level_is_refused_not_ignored():
    """🔴 The over-permissive direction. Silently dropping an unknown level
    would answer a question the caller did not ask, and `state:nc:bogus` would
    quietly become `state:nc`."""
    assert not binding_courts("state:nc:bogus").covered


def test_a_trial_forum_says_where_the_gap_actually_bites():
    """A level-agnostic warning understates a trial forum: in most states the
    intermediate court binds trial courts DIRECTLY, so that is the level where
    the unmodelled rule costs most."""
    text = " ".join(binding_courts("state:nc:trial").limitations).lower()
    assert "trial court" in text and "binds the trial courts" in text
    assert "incomplete" in text


def test_an_appellate_forum_names_horizontal_stare_decisis_instead():
    """ADJACENT INPUT — a different question at a different level. The trial
    warning would be wrong here, and reusing it would misdescribe the gap."""
    text = " ".join(binding_courts("state:nc:app").limitations).lower()
    assert "horizontal stare decisis" in text
    assert "binds the trial courts" not in text


def test_a_state_with_no_intermediate_court_is_complete_at_every_level():
    """⭐ The nine primary-sourced states have no intermediate court, so the
    court of last resort IS the whole binding chain. Naming a level must not
    manufacture a gap that does not exist — the certainty-reported-as-a-gap
    defect, which this module already committed once."""
    for level in ("", ":trial", ":app", ":colr"):
        text = " ".join(binding_courts(f"state:de{level}").limitations).lower()
        assert "no intermediate appellate court" in text, level
        assert "complete state-court coverage" in text, level
        assert "incomplete" not in text, level


def test_the_intermediate_seam_fails_closed_on_an_unknown_court():
    """🔴 PREREQUISITE 2. `_resolve_local` builds an Authority with no `court`,
    so a candidate resolved from the local store carries None. A rule keyed on
    that field seeing None and quietly not applying is a control that reports
    success while doing nothing."""
    for missing in (None, ""):
        outcome, reason = intermediate_binds("state:nc:trial", missing)
        assert outcome is INTERMEDIATE_NOT_DETERMINABLE or outcome == INTERMEDIATE_NOT_DETERMINABLE
        assert "not a finding that it does not bind" in reason


def test_the_seam_never_asserts_that_a_candidate_binds():
    """The seam can only decline. Until a researched rule exists there is no
    input for which it may answer yes, and a positive answer added later must
    arrive with its citation rather than as a default."""
    for forum, court in [("state:nc:trial", "ncctapp"), ("state:ca:trial", "calctapp"),
                         ("ca9", "ca9"), ("state:de:trial", "del")]:
        outcome, _ = intermediate_binds(forum, court)
        assert outcome in (INTERMEDIATE_NOT_MODELLED, INTERMEDIATE_NOT_DETERMINABLE)
