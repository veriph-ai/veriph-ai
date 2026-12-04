"""Case-caption comparison — one implementation, shared by every consumer.

Extracted 2026-08-26 from `checks/citation_existence.py` when the comparison
became LOAD-BEARING in the resolve path (the many-to-one
volume-page defect: `430 So.2d 597` resolves to *Behe v. Kirkley* while the
citing text names *Hiatt v. Vaughn* — `citation_map` stores ONE cluster per
key, so a resolve that does not confirm the caption is returning a guess with
the confidence of a lookup).

The rules are inherited unchanged, with their history:

- Loose about abbreviation: reporters write "State Farm Mutual Automobile
  Insurance" where a brief writes "State Farm Auto. Ins. Co."
- Agreement must hold on BOTH sides of the "v." — a single shared first-party
  token used to pass, and "Williams v. State" is 6,952 clusters.
- An initialism matches its expansion ("EEOC" vs "Equal Employment
  Opportunity Commission") — the per-side rule alone accused a correctly-named
  brief on `EEOC v. Great Steaks` (found 2026-08-22 by the confusion matrix).
"""

from __future__ import annotations

import re

#: Signal words that lead a citation but are not part of the party name.
_SIGNALS = frozenset({"see", "accord", "cf", "but", "also", "generally", "eg"})

#: " v. ", " v ", " vs. " — the party separator, however the reporter wrote it.
_V_RE = re.compile(r"\s+vs?\.?\s+", re.IGNORECASE)

_NOISE = {
    "v", "vs", "the", "of", "in", "re", "et", "al", "inc", "llc", "co",
} | _SIGNALS


#: `U.S.` / `US` / `U.S.A.` name the same party as `United States`.
_UNITED_STATES = {"us", "usa"}
_DASHES = re.compile(r"[-–—]")


def _tokens_and_expansions(name: str) -> tuple[set[str], set[str]]:
    """(stems, table expansions of the stems that were abbreviations in the text).

    Kept apart on purpose: the intersection test may use both, the initialism
    test may use only the stems. Adding `corporation` beside `corp` made
    `Federal Deposit Insurance Corp.` five words against `FDIC`'s four letters
    and un-cleared a correct citation (eval corpus, 2026-09-02).
    """
    from beacon.case_name_abbreviations import ABBREVIATIONS, abbreviation_stem, is_abbreviation

    stems: set[str] = set()
    expansions: set[str] = set()
    for raw in _DASHES.sub(" ", name.replace(",", " ")).split():
        marked = raw.strip(",;:()[]\"“”")  # keeps a trailing period: the abbreviation mark
        bare = marked.strip(".")
        if not bare:
            continue
        stem = abbreviation_stem(bare)
        if not stem:
            continue
        if stem in _UNITED_STATES:
            stems.update({"united", "states"})
            continue
        if len(stem) <= 2 or stem in _NOISE:
            continue
        stems.add(stem)
        if is_abbreviation(marked):
            key = stem if stem in ABBREVIATIONS else (stem[:-1] if stem.endswith("s") and stem[:-1] in ABBREVIATIONS else None)
            if key is not None:
                for expansion in ABBREVIATIONS[key]:
                    expansions.update(w for w in expansion.split() if len(w) > 2 and w not in _NOISE)
    return stems, expansions


def party_tokens(name: str) -> set[str]:
    """The comparable tokens of one party — the STEMS only; see `names_agree`
    for where the table expansions enter.

    🔴 WIDENED 2026-09-02. An earlier measurement found that 71–88 of 277 name
    false flags were normalization the labeler had and this did not:
    `Dep't of Def.` against *Department of Defense*, `F.T.C.` against *Federal
    Trade Commission*, `Coca–Cola` against *Coca-Cola*, `U.S.` against *United
    States*. Each is handled by SHAPE, never by list:

      * apostrophes and periods inside a token are dropped (`Dep't` -> `dept`,
        `F.T.C.` -> `ftc`), so initialisms compare as letters;
      * dashes split (`Coca–Cola` -> `coca`, `cola`);
      * `U.S.` and `USA` become {united, states};
      * a token that was an ABBREVIATION in the text — ended with a period or
        carried an apostrophe — is expanded through the case-name abbreviation table
        (`case_name_abbreviations.py`, sourced to The Indigo Book) for the intersection test in
        `names_agree`, so `Dep't` meets *Department*. A bare word is never
        expanded: `Found` stays `found`; only `Found.` reaches *foundation*.
        That rule is what keeps the expansion from
        manufacturing agreement out of ordinary words.

    Measured after the change (in tests/test_name_comparison_widening.py):
    the 13 MUST-NOT-MATCH pairs unchanged; every error confirmed in the
    earlier measurement that the check caught is still caught; the pinned
    entity flips re-adjudicated.
    """
    return _tokens_and_expansions(name)[0]


def initialism_matches(a: set[str], b: set[str]) -> bool:
    """Is one side an acronym of the other?"""
    for short, long in ((a, b), (b, a)):
        for tok in short:
            if len(tok) < 2 or not tok.isalpha():
                continue
            initials = "".join(w[0] for w in sorted(long)) if long else ""
            # order-independent: compare letter multisets, since token sets
            # carry no ordering
            if sorted(tok) == sorted(initials) and len(tok) == len(long):
                return True
    return False


def names_agree(asserted: str, resolved: str) -> bool:
    """Loose party-name comparison, required to hold on BOTH sides of the v.

    Permissive by design: disagreement here is a strong signal, agreement is
    weak. Callers must treat False as "these are different cases (or a badly
    wrong caption)" and True as "not shown to differ" — never as identity.
    """
    a_parts = _V_RE.split(asserted, maxsplit=1)
    b_parts = _V_RE.split(resolved, maxsplit=1)

    # No "v." on one side — nothing to compare per-side, so fall back to the
    # older overall rule rather than inventing a stricter answer than the
    # input supports.
    if len(a_parts) != 2 or len(b_parts) != 2:
        a, b = party_tokens(asserted), party_tokens(resolved)
        return bool(a & b) if (a and b) else True

    for a_side, b_side in zip(a_parts, b_parts, strict=True):
        (a, a_x), (b, b_x) = _tokens_and_expansions(a_side), _tokens_and_expansions(b_side)
        if not a or not b:
            continue  # a side we cannot read is not evidence of disagreement
        # intersection may use the table expansions; the initialism test may not
        if not ((a | a_x) & (b | b_x)) and not initialism_matches(a, b):
            return False
    return True


def separator_is_unambiguous(name: str) -> bool:
    """Is there exactly ONE place this caption could split into two parties?

    🔑 `_V_RE` matches a bare `v` as a word, so a MIDDLE INITIAL is
    indistinguishable from the party separator: `Linda V. Hill v. Norfolk
    Southern Railway Co.` offers two candidate splits and `maxsplit=1` silently
    takes the first, making the first party `Linda`.

    ⚠️ MEASURED 2026-09-01: 20,730 of 10,021,076 corpus captions (0.21%) carry
    more than one candidate separator.

    🛑 AND THE OBVIOUS HEURISTIC IS WRONG, which is why this ABSTAINS instead of
    choosing. "A single-token left side means the split was wrong" flags 4,066
    captions, and its false positives are immediate: `Castro v. Angela V Morales
    Est` and `Snook v. Jan v. Popiel, Inc.` both split CORRECTLY at the first
    match. Meanwhile `Siddiq Asad v. James v. Crosby` — a middle initial in the
    SECOND party — is also correct at the first match and the rule does not flag
    it. The signal is not in the token count; separating them needs to know that
    `V.` is an initial rather than a verb, which is name knowledge this module
    does not have and should not pretend to.

    ⭐ So this reports AMBIGUITY rather than resolving it. A caption that could
    split two ways has not been split — the same three-state discipline the rest
    of this codebase applies to its verdicts, applied to its parsing.

    Cost, measured on the eval corpus: ONE of 571 resolved pairs (0.18%) loses a
    confirmation it currently has, and it loses only the power to ACCUSE. Its
    text is kept and a found quotation still verifies.
    """
    return len(_V_RE.findall(name or "")) == 1


def both_sides_readable(asserted: str, resolved: str) -> bool:
    """Did BOTH sides of the "v." carry comparable tokens?

    ⭐ A PURE PREDICATE. It states a fact about the two strings and takes no
    position on what a caller should do about it: the policy lives at each
    consumer, because the two consumers of `names_agree` have opposite hazard
    directions and the same tightening is safe at one and harmful at the other.

    🔑 WHY IT EXISTS. `names_agree` SKIPS a side it cannot read, so a caption the
    extractor half-read clears on its other half with one party never compared.
    Measured 2026-09-01: 21 of 485 clears on the eval corpus (4.3%) were decided
    by a single side, one of them on a party shared by 762,569 corpus captions.

    ⚠️ False here does NOT mean the captions disagree. It means the comparison
    could not be completed, which is a third state a boolean cannot carry — the
    same shape as `NameMismatch`, and the reason `beacon.caption_grade` exists.
    """
    # An ambiguous separator means the caption was never reliably split, so
    # whatever the two sides compare is not established to be the two parties.
    # ⚠️ This is NOT covered by the token check below: a mis-split yields two
    # perfectly READABLE sides — `Linda` and `Hill v. Norfolk Southern Railway
    # Co.` — which is exactly why it needs its own test.
    if not (separator_is_unambiguous(asserted) and separator_is_unambiguous(resolved)):
        return False
    a_parts = _V_RE.split(asserted, maxsplit=1)
    b_parts = _V_RE.split(resolved, maxsplit=1)
    if len(a_parts) != 2 or len(b_parts) != 2:
        return False
    return all(
        bool(party_tokens(x)) and bool(party_tokens(y))
        for x, y in zip(a_parts, b_parts, strict=True)
    )
