"""Which courts BIND a forum — the set a contrary-authority search must cover.

🔴 Written 2026-08-25 after an independent review found the adverse-authority
check was a silent zero-candidate generator, in two separate ways:

  1. `MatterContext.jurisdiction` documents its format as "us-ca-9th". That
     string was passed STRAIGHT THROUGH to CourtListener's `court` parameter,
     which expects "ca9". Live-confirmed: "us-ca-9th" returns n=0, with NO
     ERROR. A caller following the schema's own documentation got an empty
     search and a check that reported it had found nothing adverse.

  2. Worse, and true even with a valid id: a search scoped to "ca9" returns
     ZERO SCOTUS results — measured, not assumed. So the authority most likely
     to be binding and adverse on a Ninth Circuit question could never surface.
     For a district forum, neither its circuit nor SCOTUS was included.

⚠️ Why no measurement caught it: the eval pilot passed "scotus", a value that
works. A measurement that exercises the CORRECT configuration cannot discover
that the DOCUMENTED one is broken.

🔑 Binding authority is a SET, not a string. A district court is bound by its
own circuit and by SCOTUS; a circuit is bound by SCOTUS. Searching one id can
only ever find part of what binds the forum.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SCOTUS = "scotus"

_CIRCUITS = (
    "ca1", "ca2", "ca3", "ca4", "ca5", "ca6", "ca7", "ca8", "ca9", "ca10",
    "ca11", "cadc", "cafc",
)

#: District court id -> the circuit that binds it. CourtListener district ids
#: are of the form "cand", "nysd", "txnd". Only the districts we can state
#: confidently are here; anything else is reported as uncovered rather than
#: guessed, because a WRONG circuit is worse than a declared gap.
_DISTRICT_CIRCUIT = {
    "mad": "ca1", "med": "ca1", "nhd": "ca1", "rid": "ca1", "prd": "ca1",
    "nysd": "ca2", "nyed": "ca2", "nynd": "ca2", "nywd": "ca2",
    "ctd": "ca2", "vtd": "ca2",
    "njd": "ca3", "paed": "ca3", "pamd": "ca3", "pawd": "ca3", "ded": "ca3",
    "mdd": "ca4", "vaed": "ca4", "vawd": "ca4", "ncwd": "ca4", "nced": "ca4",
    "ncmd": "ca4", "scd": "ca4", "wvsd": "ca4", "wvnd": "ca4",
    "txnd": "ca5", "txsd": "ca5", "txed": "ca5", "txwd": "ca5",
    "laed": "ca5", "lamd": "ca5", "lawd": "ca5", "msnd": "ca5", "mssd": "ca5",
    "mied": "ca6", "miwd": "ca6", "ohnd": "ca6", "ohsd": "ca6",
    "kyed": "ca6", "kywd": "ca6", "tned": "ca6", "tnmd": "ca6", "tnwd": "ca6",
    "ilnd": "ca7", "ilcd": "ca7", "ilsd": "ca7", "innd": "ca7", "insd": "ca7",
    "wied": "ca7", "wiwd": "ca7",
    # 🔴 "nd" WAS HERE and was wrong. CourtListener's `nd` is the NORTH DAKOTA
    # SUPREME COURT (jurisdiction 'S'); the federal district is `ndd`. A forum
    # of "nd" therefore searched a STATE court while the check believed it was
    # searching a federal district, and the correct id `ndd` fell through to
    # NOT COVERED. Found 2026-08-26 by validating every key in this map against
    # CourtListener's own courts API rather than by fixing the one that bit.
    "moed": "ca8", "mowd": "ca8", "mnd": "ca8", "iand": "ca8", "iasd": "ca8",
    "ared": "ca8", "arwd": "ca8", "ned": "ca8", "ndd": "ca8", "sdd": "ca8",
    "cand": "ca9", "cacd": "ca9", "caed": "ca9", "casd": "ca9",
    "waed": "ca9", "wawd": "ca9", "ord": "ca9", "azd": "ca9", "nvd": "ca9",
    "idd": "ca9", "mtd": "ca9", "hid": "ca9", "akd": "ca9",
    "cod": "ca10", "ksd": "ca10", "nmd": "ca10", "okwd": "ca10", "oked": "ca10",
    "oknd": "ca10", "utd": "ca10", "wyd": "ca10",
    "flsd": "ca11", "flmd": "ca11", "flnd": "ca11", "gand": "ca11",
    "gamd": "ca11", "gasd": "ca11", "alnd": "ca11", "almd": "ca11", "alsd": "ca11",
    "dcd": "cadc",
}

#: 📌 Recorded as DATA rather than left as silence. A jurisdiction here is one
#: we deliberately do not resolve — state courts, territorial courts, and
#: specialized fora whose binding chain this module does not model.
NOT_COVERED = (
    # ⚠️ The parenthetical here once asserted "California districts do not bind
    # each other; several states bind statewide" — written from memory. Checked
    # against Auto Equity Sales v. Superior Court, 57 Cal. 2d 450 (1962), the
    # governing source: it establishes that every division binds all trial
    # courts, and that where appellate decisions CONFLICT the inferior court
    # "can and must make a choice" — which IMPLIES no single district controls
    # but never states it. An unsourced legal proposition in user-facing text is
    # the thing this module exists to avoid, so it is gone until a record cites
    # it. State-specific rules belong in sourced records, not in this string.
    "state INTERMEDIATE appellate courts — their binding scope varies by state "
    "and is not derivable from structure, so no binding relationship is "
    "asserted. State courts of last resort ARE covered — see _STATE_COLR",
    "states with SPLIT courts of last resort (Texas, Oklahoma) — which court "
    "binds depends on whether the matter is civil or criminal, which this layer "
    "does not know",
    "the Supreme Court of the United States over STATE fora — it binds them on "
    "questions of federal law, and whether a matter presents one is a judgment "
    "this layer does not make",
    "federal circuit courts over STATE fora — they do NOT bind state courts, "
    "recorded explicitly so the relationship is never added by analogy",
    "federal courts applying state law under Erie",
    "territorial and tribal courts",
    "bankruptcy, tax, and other specialized fora",
)

#: State postal code -> (CourtListener id of that state's court of last resort,
#: state name). DERIVED from CourtListener's own courts API on 2026-08-26 with
#: jurisdiction=S, in_use=True, no end_date — not typed from memory.
#:
#: 🔴 TX and OK are ABSENT DELIBERATELY. Both run separate civil and criminal
#: courts of last resort, so which one binds depends on the matter type, which
#: this layer does not know. See _SPLIT_COLR.
_STATE_COLR: dict[str, tuple[str, str]] = {
    "al": ("ala", "Alabama"),
    "ak": ("alaska", "Alaska"),
    "az": ("ariz", "Arizona"),
    "ar": ("ark", "Arkansas"),
    "ca": ("cal", "California"),
    "co": ("colo", "Colorado"),
    "ct": ("conn", "Connecticut"),
    "de": ("del", "Delaware"),
    "dc": ("dc", "District of Columbia"),
    "fl": ("fla", "Florida"),
    "ga": ("ga", "Georgia"),
    "hi": ("haw", "Hawaii"),
    "id": ("idaho", "Idaho"),
    "il": ("ill", "Illinois"),
    "in": ("ind", "Indiana"),
    "ia": ("iowa", "Iowa"),
    "ks": ("kan", "Kansas"),
    "ky": ("ky", "Kentucky"),
    "la": ("la", "Louisiana"),
    "me": ("me", "Maine"),
    "md": ("md", "Maryland"),
    "ma": ("mass", "Massachusetts"),
    "mi": ("mich", "Michigan"),
    "mn": ("minn", "Minnesota"),
    "ms": ("miss", "Mississippi"),
    "mo": ("mo", "Missouri"),
    "mt": ("mont", "Montana"),
    "ne": ("neb", "Nebraska"),
    "nv": ("nev", "Nevada"),
    "nh": ("nh", "New Hampshire"),
    "nj": ("nj", "New Jersey"),
    "nm": ("nm", "New Mexico"),
    "ny": ("ny", "New York"),
    "nc": ("nc", "North Carolina"),
    "nd": ("nd", "North Dakota"),
    "oh": ("ohio", "Ohio"),
    "or": ("or", "Oregon"),
    "pa": ("pa", "Pennsylvania"),
    "ri": ("ri", "Rhode Island"),
    "sc": ("sc", "South Carolina"),
    "sd": ("sd", "South Dakota"),
    "tn": ("tenn", "Tennessee"),
    "ut": ("utah", "Utah"),
    "vt": ("vt", "Vermont"),
    "va": ("va", "Virginia"),
    "wa": ("wash", "Washington"),
    "wv": ("wva", "West Virginia"),
    "wi": ("wis", "Wisconsin"),
    "wy": ("wyo", "Wyoming"),
}

#: 🔴 Split courts of last resort. NOT a coverage gap in the data — a real
#: structural fact that makes "the court of last resort" ambiguous without
#: knowing whether the matter is civil or criminal.
#:
#: ⚠️ FOUND BY DOMAIN KNOWLEDGE, NOT BY THE DERIVATION. CourtListener classifies
#: `texcrimapp` as jurisdiction 'S' and `oklacrimapp` as 'SA' — two structurally
#: identical courts, filed differently. A derivation trusting the 'S' filter
#: catches Texas and SILENTLY MISSES Oklahoma, putting the civil supreme court
#: on a criminal brief. The instrument reflected the source's classification,
#: not the constitutional structure.
_SPLIT_COLR: dict[str, tuple[str, ...]] = {
    "tx": ("tex", "texcrimapp"),
    "ok": ("okla", "oklacrimapp"),
}

#: Why a state forum is only partly answerable even when it IS covered. This
#: rides along with a COVERED result — a partial answer presented as a complete
#: one is the defect this module exists to avoid.
#:
#: 🔴 SPLIT 2026-08-26 into the three-homes form. The per-state list now
#: EXISTS, established from primary instruments (each state's constitution or
#: court-structure statute; 40 YES, 9 NO, 0 unsourced, positive control run
#: first). YES states get this form —
#: intermediate courts exist and were not searched. The nine NO states get
#: `_STATE_NO_INTERMEDIATE_LIMITATION`: for them, court-of-last-resort
#: coverage IS complete state-court coverage, with the citation.
#:
#: ⚠️ Alaska, North Dakota and West Virginia take THIS form deliberately —
#: the over-warning direction: Alaska's court is
#: criminal-only, North Dakota's is temporary (through 2034-01-01), West
#: Virginia's exists only since July 2022. Their qualifiers live in the
#: published artifact and the research record, not in special-cased runtime
#: logic — date- and matter-conditional wording carries its own correctness
#: burden and is explicitly NOT built.
_STATE_LIMITATION = (
    "the intermediate appellate court(s) of {state} were NOT searched. What "
    "their decisions bind is not modeled here — so their absence from this "
    "result is not a statement that no such authority exists, nor that it "
    "does not"
)

#: The nine covered jurisdictions with NO intermediate appellate court, each
#: sourced to its primary instrument and dual-checked (constitutional
#: enumeration + judiciary-title absence, independently re-verified from raw
#: primary text). For these, the court of last resort is the WHOLE state
#: appellate system: nothing is unsearched by structure.
_STATE_NO_INTERMEDIATE: dict[str, str] = {
    "dc": "D.C. Code § 11-101",
    "de": "Del. Const. art. IV, § 1; 10 Del. C. Part I",
    "me": "Me. Const. art. VI, § 1; 4 M.R.S.",
    "mt": "Mont. Const. art. VII, § 1; MCA Title 3",
    "nh": "N.H. Const. pt. 2, art. 72-a; RSA Title LI",
    "ri": "R.I. Const. art. X, §§ 1-2; R.I. Gen. Laws Title 8",
    "sd": "S.D. Const. art. V, § 1; SDCL Title 16",
    "vt": "Vt. Const. ch. II, § 4; 4 V.S.A.",
    "wy": "Wyo. Const. art. 5, § 1; Wyo. Stat. Title 5",
}

_STATE_NO_INTERMEDIATE_LIMITATION = (
    "{state} has NO intermediate appellate court ({citation}; verified from "
    "the primary instrument 2026-08-26). Court-of-last-resort coverage is "
    "therefore complete state-court coverage for {state}: no state appellate "
    "court went unsearched"
)

#: 🔴 THE ERIE DIRECTION, and it is the mirror of _SCOTUS_LIMITATION. A federal
#: forum's binding set is federal-only. A federal court sitting in diversity
#: applies state substantive law, and on those questions the relevant state's
#: court of last resort binds — and is NOT in the set, so it is never searched.
#:
#: ⚠️ Phrased CONDITIONALLY on purpose. Most federal matters raise no state-law
#: question, and a warning that fires on every federal run trains the reader to
#: ignore it. Whether this matter presents one is the same class of judgment
#: this layer declines to make about federal questions in state fora.
#:
#: 📌 Found by an independent reader of the published-coverage draft, not here.
#: The asymmetry was invisible from inside because a test asserted it: an
#: earlier `test_federal_fora_carry_no_state_limitation` LOCKED IN the silence
#: as expected behavior. A test written against current behavior cannot
#: report that the behavior is wrong.
_ERIE_LIMITATION = (
    "if this matter presents questions of STATE law — a federal court sitting "
    "in diversity applies them — the relevant state's court of last resort was "
    "NOT searched. Only federal courts are in this forum's binding set, and "
    "whether state law is at issue is a judgment this layer does not make"
)

_SCOTUS_LIMITATION = (
    "decisions of the Supreme Court of the United States were NOT searched. "
    "They bind state courts on questions of federal law, and whether this "
    "matter presents one is a judgment this layer does not make"
)


@dataclass(frozen=True)
class Coverage:
    """What binds a forum, or why that could not be established.

    🔑 A bare `tuple | None` cannot carry three states, and this module needs
    three: COVERED with a court set, COVERED-BUT-PARTIAL, and NOT COVERED with
    a reason. `None` collapses "out of scope" into "something went wrong", and
    an empty tuple reads as "nothing binds this forum" — which would license
    exactly the clearance no search established.
    """

    covered: bool
    courts: tuple[str, ...] = ()
    reason: str = ""
    limitations: tuple[str, ...] = ()

    def __bool__(self) -> bool:  # pragma: no cover - guard, not convenience
        raise TypeError(
            "Coverage has no truth value: `if coverage:` would read a "
            "NOT_COVERED result as falsy and an empty court set as the same "
            "thing. Test `coverage.covered` explicitly."
        )


_US_STYLE = re.compile(r"^us-ca-(\d{1,2})(?:th|st|nd|rd)?$", re.I)


def normalise(jurisdiction: str) -> str | None:
    """Map a jurisdiction string to a CourtListener court id, or None.

    Accepts the schema's documented "us-ca-9th" form as well as CourtListener's
    own "ca9" — the two were silently incompatible, and returning None for an
    unrecognised value is what lets the caller report UNVERIFIED instead of
    running a search that cannot match.
    """
    if not jurisdiction:
        return None
    j = jurisdiction.strip().lower()
    if j in {"scotus", "us", "supreme court"}:
        return SCOTUS
    m = _US_STYLE.match(j)
    if m:
        j = f"ca{int(m.group(1))}"
    j = j.replace("-", "")
    if j in _CIRCUITS or j in _DISTRICT_CIRCUIT:
        return j
    return None


#: 🔑 A STATE FORUM MAY NAME ITS LEVEL, added 2026-08-26. Whether an
#: intermediate appellate decision binds depends on WHICH court the brief is
#: filed in: North Carolina's Court of Appeals binds an NC trial court and does
#: NOT bind the NC Supreme Court.
#:
#: The bare form `state:nc` means "a court of North Carolina" and is UNCHANGED —
#: it returns the court of last resort, which is correct for every court of the
#: state. The levels exist so a researched intermediate rule has something to
#: attach to, and so that today's incompleteness can be stated where it bites.
_STATE_STYLE = re.compile(
    r"^(?:state[:\-]|us-)([a-z]{2})(?::(trial|app|colr))?$", re.I
)
_LEVELS = ("trial", "app", "colr")
_STATE_NAMES = {name.lower(): p for p, (_cid, name) in _STATE_COLR.items()}


def _state_key(jurisdiction: str) -> tuple[str | None, str | None]:
    """(postal code, level) for a STATE forum; (None, None) if not a state form.

    🔴 A bare two-letter code is NOT accepted. `nd` is both North Dakota's
    Supreme Court and the federal District of North Dakota — the one genuine
    collision between the state and federal id spaces. Requiring `state:nd`
    makes the ambiguity impossible rather than resolved by precedence.
    """
    if not jurisdiction:
        return None, None
    j = jurisdiction.strip().lower()
    m = _STATE_STYLE.match(j)
    if m:
        return m.group(1), m.group(2)
    named = _STATE_NAMES.get(j)
    if named:
        return named, None
    if j in _SPLIT_COLR and len(j) == 2:
        return j, None
    return None, None


#: Outcomes of the intermediate-binding question. Three, not two — the same
#: reason `Coverage` is not a bool: "no rule is modeled for this state" and
#: "the candidate's court is unknown" are different facts and only one of them
#: is fixable by research.
INTERMEDIATE_NOT_MODELLED = "NOT_MODELLED"
INTERMEDIATE_NOT_DETERMINABLE = "NOT_DETERMINABLE"


def intermediate_binds(
    forum: str, candidate_court_id: str | None
) -> tuple[str, str]:
    """Does a candidate's intermediate-court decision bind this forum?

    🔴 THE SEAM EXISTS BEFORE THE RULES DO, DELIBERATELY. Per-state intermediate
    binding rules are researched one citable proposition at a time. Building the
    refusal first means each rule attaches to something that already fails
    closed, rather than being added beside a default that silently permits.

    ⚠️ `candidate_court_id` is `None` on a real product path: `_resolve_local`
    builds an `Authority` without `court` or `jurisdiction`, so a candidate
    resolved from the local store carries no court. A rule keyed on that field
    seeing `None` and quietly not applying is a control that reports success
    while doing nothing — in a module that ships a published coverage claim.

    Returns `(outcome, reason)`. **No outcome of this function ever asserts that
    a candidate binds.** It can only decline, and say why.
    """
    if not candidate_court_id:
        return INTERMEDIATE_NOT_DETERMINABLE, (
            "the candidate's deciding court is unknown, so whether it binds this "
            "forum could not be determined. This is not a finding that it does "
            "not bind — no determination was made"
        )
    key, _level = _state_key(forum)
    state = _STATE_COLR.get(key or "", (None, None))[1]
    return INTERMEDIATE_NOT_MODELLED, (
        f"no intermediate-court binding rule is modeled for "
        f"{state or forum!r}, so whether {candidate_court_id!r} binds this forum "
        "was not determined"
    )


def binding_courts(jurisdiction: str) -> Coverage:
    """Every court whose decisions bind this forum, forum first.

    Returns a `Coverage`. A NOT-covered result means no search was performed
    and the caller must report UNVERIFIED — it is never a finding that no
    adverse authority exists.
    """
    key, level = _state_key(jurisdiction)
    if key is not None:
        if key in _SPLIT_COLR:
            return Coverage(
                covered=False,
                reason=(
                    f"{jurisdiction!r} has SEPARATE civil and criminal courts of "
                    f"last resort ({', '.join(_SPLIT_COLR[key])}). Which one binds "
                    "depends on the matter type, which this layer does not know, "
                    "so no binding set is asserted"
                ),
            )
        entry = _STATE_COLR.get(key)
        if entry is None:
            return Coverage(
                covered=False,
                reason=f"{jurisdiction!r} is not a state this module models",
            )
        court_id, state_name = entry
        if key in _STATE_NO_INTERMEDIATE:
            # ⭐ A state with NO intermediate appellate court is COMPLETE at
            # every level. The court of last resort is the whole binding chain,
            # so naming a level changes nothing and must not imply a gap.
            intermediate = _STATE_NO_INTERMEDIATE_LIMITATION.format(
                state=state_name, citation=_STATE_NO_INTERMEDIATE[key]
            )
        elif level == "trial":
            # 🔴 A trial forum is where the unmodeled rule bites HARDEST: in
            # most states the intermediate court binds the trial courts
            # directly. Saying only "not modeled here" understates it for this
            # level, and a level-agnostic warning is the silent-partial-coverage
            # defect wearing a more specific label.
            intermediate = (
                f"this forum is a TRIAL court of {state_name}, and in most states "
                f"the intermediate appellate court binds the trial courts "
                f"directly. That rule is not modeled here, so for this forum the "
                f"binding set is incomplete in the direction that matters most — "
                f"only {state_name}'s court of last resort was searched"
            )
        elif level == "app":
            intermediate = (
                f"this forum is an intermediate appellate court of {state_name}. "
                f"Whether its own prior decisions, or those of a coordinate "
                f"division, bind it is a horizontal stare decisis question this "
                f"layer does not model — only {state_name}'s court of last resort "
                f"was searched"
            )
        else:
            intermediate = _STATE_LIMITATION.format(state=state_name)
        return Coverage(
            covered=True,
            courts=(court_id,),
            limitations=(
                intermediate,
                _SCOTUS_LIMITATION,
            ),
        )

    court = normalise(jurisdiction)
    if court is None:
        return Coverage(
            covered=False,
            reason=(
                f"{jurisdiction!r} was not recognized as a federal or state "
                "forum. Not covered: " + "; ".join(NOT_COVERED)
            ),
        )
    if court == SCOTUS:
        return Coverage(covered=True, courts=(SCOTUS,))
    if court in _CIRCUITS:
        return Coverage(
            covered=True, courts=(court, SCOTUS),
            limitations=(_ERIE_LIMITATION,),
        )
    circuit = _DISTRICT_CIRCUIT[court]
    return Coverage(
        covered=True, courts=(court, circuit, SCOTUS),
        limitations=(_ERIE_LIMITATION,),
    )
