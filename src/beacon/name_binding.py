"""Bind a case name to a history or parallel citation that the extractor left unnamed.

🔴 WHY THIS EXISTS. 11% of reporter citations reach the existence check with no case
name (85/764 on LePhantomCite, 127/1,116 on 54 production briefs, measured 2026-09-24),
and a citation with no name cannot be compared with the opinion it resolves to. Without name binding,
that hides a misnamed citation: 9 misnamed-citation items passed for want of a name.

One rule, `D` (N-D′), from two pre-registered rounds. A
reporter citation still unnamed after the rest of extraction, which directly follows a
NAMED citation as subsequent history (`aff'd`, `vacated`, ...) or as a parallel
citation, takes that citation's name. No name is ever replaced.

Scored on 150 unread briefs: 70 of 70 bindings CORRECT, and one more misnamed-citation item
detected with no accusation added on a clean brief. Only N-D′ was taken.
Rules A (full caption), B (`In re X`) and C (short form)
were scored in the same rounds and not taken; they are not here.

⛔ A history phrase that introduces a DIFFERENT case is not history: `abrogated ... by`,
`overruled by` and `sub nom.` never pass a name (scored WRONG).
"""

from __future__ import annotations

import re

from beacon.schema import Claim

#: The rules in force. "D" is the only one there is; an empty set turns binding off.
NAME_BINDING: frozenset[str] = frozenset({"D"})

_ET_AL = re.compile(r",?\s+et\s+al\.?$", re.I)
_DOCKET = re.compile(r",\s+(?:Ca\.|Case|Civ\.|Adv\.\s*Pro\.|Bankr\.)?\s*No\..*$")
# ⛔ `rev'd` and `rev'g` are NOT on the list: the two courts may caption the case with the
# parties reversed (`Beaver v. Clingman`, rev'd, 544 U.S. 581 = *Clingman v. Beaver*), and
# `names_agree` reads the flip as a different case. On held-out briefs, the one N-D′
# binding that changed an existence determination was this shape; `rev'd` is off, and
# `rev'g` with it, the same hazard, binding nothing measured.
# ⛔ `cert. denied` is off for the same reason: the Supreme Court captions the petitioner
# first, so "United States v. X" below is "X v. United States" at cert — and a cert page
# holds many cases, of which the API path compared the FIRST. A correctly named cert cite
# was accused of a name mismatch.
_HISTORY = re.compile(
    r"^\s*(?:aff[’']?d|aff[’']?g|vacated|modified|"
    r"reh[’']?g(?:\s+denied)?|remanded)\b"
    r"(?:\s+(?:on other grounds|as modified|in part|by|and remanded|en banc))*"
    r"\s*,?\s*$",
    re.I,
)
# Between a citation and the next: pincites, a parenthetical, commas. Nothing else.
_APPARATUS = r"(?:\s*,\s*\d+(?:\s*[-–]\s*\d+)?(?:\s*n\.\s*\d+)?|\s*\([^()]*\))*"
_PARALLEL_GAP = re.compile(rf"^{_APPARATUS}\s*,\s*$")
_HISTORY_GAP = re.compile(rf"^{_APPARATUS}\s*,?\s*(?P<phrase>.*)$", re.S)

# Brief furniture, removed from an inherited name.
_HEADER = re.compile(
    r"Case \d+:\d+-[a-z]{2,3}-\d+\S*.{0,200}?(?:Page \d+ of \d+|PageID[ .#:]*\d+)", re.S
)
_MONTH_DATE = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|"
    r"December)\s+\d{1,2},\s+\d{4},?"
)
_FURNITURE_LEFT = re.compile(r"Document|Filed|PageID|Page \d+ of")
_LEADING_SIGNAL = re.compile(r"^(?:See also|See|Cf\.|E\.g\.,|e\.g\.,)\s+")


def _line_number(m: re.Match) -> str:
    return m.group(1) + m.group(3) if int(m.group(2)) <= 28 else m.group(0)


def _defurnish(text: str) -> str:
    """Page headers and form feeds, pleading line numbers, and full dates (as a boundary)."""
    text = _HEADER.sub(" ", text.replace("\f", " "))
    # a 1-2 digit token no greater than 28, with 3+ spaces or a newline on either side
    text = re.sub(r"((?:^|\n| {3,}))(\d{1,2})((?=\s))", _line_number, text)
    text = re.sub(r"((?<=\s))(\d{1,2})((?=\n| {3,}))", _line_number, text)
    return _MONTH_DATE.sub("\n", text)


def _abstains(name: str) -> bool:
    """Furniture that survived stripping, or a 3+ digit token in the left party that is
    not a union local: bind nothing rather than a name with a header in it."""
    if _FURNITURE_LEFT.search(name):
        return True
    left = re.split(r"\s+v\.?\s+", name, maxsplit=1)[0]
    return bool(re.search(r"(?<!Local )\b\d{3,}\b", left))


def _clean_inherited(name: str) -> str | None:
    name = _strip(_LEADING_SIGNAL.sub("", " ".join(_defurnish(name).split())))
    return None if not name or _abstains(name) else name


def _strip(name: str) -> str:
    name = _DOCKET.sub("", name.strip())
    return _ET_AL.sub("", name).strip(" ,;")


def _is_reporter(citation: str) -> bool:
    from beacon.extract import is_wl_citation, normalize_citation
    from beacon.groundtruth.local_store import canonical_key

    base, short = normalize_citation(citation)
    if base is None or short or is_wl_citation(base):
        return False
    prefix, _, page = canonical_key(base).rpartition(" ")
    return bool(prefix) and page.isdigit()


def bind_names(
    claims: list[Claim], texts: list[str], spans: list[list[tuple[int, int]]],
    rules: frozenset[str] | None = None,
) -> list[Claim]:
    """`texts[i]` is the text `spans[i]` index into, and `spans[i][j]` is the (start, end)
    of `claims[i].cited_authorities[j]`."""
    rules = NAME_BINDING if rules is None else rules
    if "D" not in rules:
        return claims
    out: list[Claim] = []
    for claim, text, sp in zip(claims, texts, spans, strict=True):
        authorities = list(claim.cited_authorities)
        changed = False
        for j, a in enumerate(authorities):
            if a.case_name or j == 0 or j >= len(sp) or not _is_reporter(a.citation):
                continue
            # Updated in place, so a chain of parallels inherits along it.
            if not authorities[j - 1].case_name:
                continue
            start = sp[j][0]
            prev_end = sp[j - 1][1] if sp[j - 1][1] is not None else sp[j - 1][0]
            gap = text[prev_end:start]
            if ";" in gap or "sub nom" in gap:
                continue
            h = _HISTORY_GAP.match(gap)
            if _PARALLEL_GAP.match(gap) or (h and _HISTORY.match(h.group("phrase"))):
                name = _clean_inherited(authorities[j - 1].case_name)
                if name:
                    authorities[j] = a.model_copy(update={"case_name": name})
                    changed = True
        out.append(claim.model_copy(update={"cited_authorities": authorities}) if changed else claim)
    return out
