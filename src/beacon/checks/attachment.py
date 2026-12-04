"""Quote-to-citation attachment: which citation in a sentence does a quotation belong to?

The abstention policy's fifth condition. Ported from an earlier research harness, run as variant 4. The plan it was
landed under requires this code to reproduce that harness's moved rows exactly.

A claim that quotes one case and cites three pairs the quotation with all three. The
quotation can then be FLAGGED against a citation it was never attributed to: the quote is
absent from that opinion because it came from another one. This module finds the
quotation's anchor and withholds an accusation against a citation that is not it.

The anchor procedure, in its registered precedence:

- A1: the quotation sits inside a parenthetical chain whose owner is the top-level
  citation immediately before it.
- A2: no citation precedes the quotation at all; the owner is the first top-level
  citation after it.
- Resolve: a full citation is its parallel group; a short form (`123 F.3d at 45`, `X,
  supra`) resolves to a full citation in the sentence by volume and reporter, else by name;
  `Id.` resolves to the immediately preceding top-level token, recursively.

⚠️ VARIANT 4 WITHHOLDS ONLY TWO RESOLUTIONS:

- `group`: the anchor is a case in the same sentence, in a different parallel group from
  the cited one;
- `short_by_name`: the anchor is a short form naming a case whose name does not share its
  first significant word with the cited authority's.

An `Id.` whose antecedent is outside the sentence, and a non-case anchor (a statute, a
record cite, a dictionary), keep today's behavior: the accusation stands. A citation
nested inside the owner's own chain (`(quoting X ...)`) is attached, not withheld.

🛑 IT ONLY WITHHOLDS. It never creates a pair, never touches a VERIFIED or UNVERIFIED
finding, and never adds a flag. Any sentence it cannot parse (no located quotation, no
located citation, no anchor, tokens that disagree with `extract_citations`) keeps today's
behavior.
"""

from __future__ import annotations

import re

#: Non-case anchors: statutes, rules, record cites, secondary sources (the variant 3 set).
_NONCASE_RE = re.compile(
    r"\b\d+\s+U\.\s?S\.\s?C\.?(?:\s?A\.)?|\b(?:Code|Stat\.|Ann\.|Laws|Gen\.\s?Stat\.)\s*(?:Ann\.\s*)?§|"
    r"\bC\.\s?F\.\s?R\.|\bFed\.\s?R\.\s?(?:Civ|App|Evid|Crim|Bankr)\.|"
    r"\bPub\.\s?L\.|\bStat\.\s|Dictionary\b|\bRestatement\b|"
    r"\bECF\b|\bDkt\.|\bDoc\.\s?(?:No\.\s?)?\d|\bJ\.?A\.?\s?\d|\bR\.\s?\d|\bTr\.\s(?:at\s)?\d|\bDecl\.|\bCompl\.|\bMot\.\s|"
    r"\bAppx?\.\s?\d|\bEx\.\s?\d|\bBr\.\s(?:at\s)?\d")
_ID_RE = re.compile(r"(?<![A-Za-z])[Ii]d\.(?=[\s,;)]|$)")
_SHORT_RE = re.compile(
    r"(?:(?P<name>[A-Z][\w.'’&\- ]{0,60}?),\s*)?(?P<vol>\d{1,4})\s+(?P<rep>[A-Z][A-Za-z0-9.' ]{0,24}?)\s+at\s+\*?\d+"
    r"|(?:(?P<name2>[A-Z][\w.'’&\- ]{0,60}?),\s*)?(?P<yr>\d{4})\s+WL\s+(?P<wl>\d+),?\s+at\s+\*\d+"
    r"|(?P<name3>[A-Z][\w.'’&\- ]{0,60}?),\s*supra\b")
_PARALLEL_GAP = re.compile(r"[\s,]*(?:\d[\d\-–—]*(?:\s*n\.\s*\d+)?[\s,]*)?")
_PARALLEL_GAP_PARA = re.compile(
    r"[\s,]*(?:¶+\s*\d+[\d\-–—]*[\s,]*)?(?:\d[\d\-–—]*(?:\s*nn?\.\s*\d+)?[\s,]*)?")
_PARALLEL_GAP_HISTORY = re.compile(
    r"[\s,\d\-–—*]*(?:\([^()]{0,40}\)[\s,]*)?(?:aff['’]d|rev['’]d|vacated|cert\.\s+denied|"
    r"aff['’]d\s+in\s+part|rev['’]d\s+in\s+part|modified|reh['’]g\s+denied)"
    r"(?:\s+(?:in\s+part|on\s+other\s+grounds))?[\s,]*(?:sub\s+nom\.[^,]{0,80},\s*)?")
_PIN_ONLY = re.compile(r"[\s,.\d\-–—*&¶()]*")
_CHAIN_CONTINUES = re.compile(r"(?:[\s,.:\d\-–—*¶]|\bat\b|\bnn?\.)+")


class _Unparsed(Exception):
    """The token scan disagrees with `extract_citations`; keep today's behavior."""


def _full_tokens(sentence: str):
    """Mirror `extract_citations`' matcher loop, keeping each kept match's span.

    The result must equal `extract_citations(sentence)` citation for citation and in
    order, so the spans belong to exactly the authorities the claim carries. If it does
    not, the sentence is not parsed.
    """
    import beacon.extract as X

    matches = sorted(
        [(m, "eyecite") for m in X._eyecite_matches(sentence)]
        + [(m, "reporter") for m in X.CITATION_RE.finditer(sentence)]
        + [(m, "wl") for m in X.WL_CITATION_RE.finditer(sentence)]
        + [(m, "neutral") for m in X.NEUTRAL_CITE_RE.finditer(sentence)],
        key=lambda p: p[0].start(),
    )
    seen, out = set(), []
    for m, kind in matches:
        if kind == "wl":
            cit, end = f"{m.group(1)} WL {m.group(2)}", m.end()
        elif kind == "neutral":
            cit, end = " ".join(m.group(0).split()), m.end()
        elif kind == "eyecite":
            cit = m.citation
            end = m.end if m.end is not None else m.start() + len(cit)
        else:
            cit, end = f"{m.group(1)} {m.group(2)} {m.group(3)}", m.end()
        k = cit.lower().replace(".", "")
        if k in seen:
            continue
        seen.add(k)
        out.append({"kind": "FULL", "start": m.start(), "end": end, "citation": cit})
    authorities = X.extract_citations(sentence)
    if [t["citation"] for t in out] != [a.citation for a in authorities]:
        raise _Unparsed
    return out, {a.citation: a for a in authorities}


def _tokens(sentence: str):
    """Every citation-shaped token OUTSIDE quotation marks, sorted, overlaps resolved (FULL wins)."""
    from beacon.textutil import quoted_spans

    full, auth = _full_tokens(sentence)
    qs = quoted_spans(sentence)

    def inq(i: int) -> bool:
        return any(a <= i < b for a, b, _ in qs)

    toks = [t for t in full if not inq(t["start"])]
    extra = []
    for m in _ID_RE.finditer(sentence):
        extra.append({"kind": "ID", "start": m.start(), "end": m.end()})
    for m in _SHORT_RE.finditer(sentence):
        name = m.group("name") or m.group("name2") or m.group("name3")
        extra.append({
            "kind": "SHORT",
            "start": m.start("vol") if m.group("vol") else m.start(),
            "end": m.end(),
            "name": (name or "").strip(),
            "vol": m.group("vol"),
            "rep": (m.group("rep") or "").strip(),
        })
    for m in _NONCASE_RE.finditer(sentence):
        extra.append({"kind": "NONCASE", "start": m.start(), "end": m.end(), "text": m.group(0)})
    for t in sorted(extra, key=lambda t: t["start"]):
        if inq(t["start"]):
            continue
        if any(u["start"] <= t["start"] < u["end"] or t["start"] <= u["start"] < t["end"] for u in toks):
            continue
        toks.append(t)
    toks.sort(key=lambda t: t["start"])
    # Parallel groups: consecutive FULL tokens separated only by a pin, commas, a
    # paragraph pin or subsequent history are one case.
    gid = 0
    for i, t in enumerate(toks):
        gap = sentence[toks[i - 1]["end"]:t["start"]] if i else ""
        if t["kind"] == "FULL" and i and toks[i - 1]["kind"] == "FULL" and (
            _PARALLEL_GAP.fullmatch(gap)
            or _PARALLEL_GAP_PARA.fullmatch(gap)
            or _PARALLEL_GAP_HISTORY.fullmatch(gap)
        ):
            t["group"] = toks[i - 1]["group"]
        else:
            gid += 1
            t["group"] = gid
    return toks, qs, auth


def _depth_map(sentence: str, qs) -> list[int]:
    """Parenthesis depth at each character, ignoring anything inside quotation marks; floored at 0."""
    inq = [False] * (len(sentence) + 1)
    for a, b, _ in qs:
        for i in range(a, min(b, len(sentence))):
            inq[i] = True
    d, out = 0, []
    for i, ch in enumerate(sentence):
        if not inq[i] and ch == "(":
            d += 1
            out.append(d)
            continue
        if not inq[i] and ch == ")":
            out.append(d)
            d = max(0, d - 1)
            continue
        out.append(d)
    out.append(d)
    return out


def _chain_ok(sentence: str, dm: list[int], a: int, b: int) -> bool:
    """Between a citation's end and a quotation's start: at depth 0 only pins, commas and
    the parens that open the chain; no depth-0 ';' (a new string-cite member) and no prose."""
    depth0 = "".join(ch for i, ch in enumerate(sentence[a:b], a) if dm[i] == 0 or ch in "()")
    depth0 = re.sub(r"\bat\b|\bnn?\.", "", depth0)
    return ";" not in depth0 and bool(_PIN_ONLY.fullmatch(depth0))


def _resolve(t: dict, top: list[dict], hops: int = 0) -> tuple[str, object]:
    if t["kind"] == "FULL":
        return ("group", t["group"])
    if t["kind"] == "NONCASE":
        return ("noncase", t["text"])
    if t["kind"] == "SHORT":
        for u in top:
            if u["kind"] != "FULL":
                continue
            m = re.match(r"(\d+)\s+(.+?)\s+\d+$", u["citation"])
            if m and t["vol"] and m.group(1) == t["vol"] and \
                    m.group(2).replace(" ", "").lower() == t["rep"].replace(" ", "").lower():
                return ("group", u["group"])
        return ("short_by_name", t["name"])
    # Id.: the immediately preceding top-level token IN THE SENTENCE, recursively.
    prev = [u for u in top if u["end"] <= t["start"]]
    if not prev:
        return ("outside", "antecedent_outside_sentence")
    if hops > 20:
        return ("outside", "antecedent_unresolved")
    return _resolve(prev[-1], top, hops + 1)


def _anchor(sentence: str, qstart: int, toks: list[dict], dm: list[int]):
    """Returns (rule, (kind, value, owner)) or (None, None) when there is no anchor."""
    top = [t for t in toks if dm[t["start"]] == 0]
    before = [t for t in top if t["end"] <= qstart]
    owner, rule = None, None
    if dm[qstart] >= 1 and before:                                      # A1
        c = before[-1]
        if _chain_ok(sentence, dm, c["end"], qstart):
            owner, rule = c, "A1"
    if owner is None and not [t for t in toks if t["end"] <= qstart]:   # A2
        after = [t for t in top if t["start"] >= qstart]
        if after:
            owner, rule = after[0], "A2"
    if owner is None:
        return None, None
    return rule, _resolve(owner, top) + (owner,)


def _chain_groups(sentence: str, dm: list[int], toks: list[dict], owner: dict) -> set[int]:
    """FULL groups nested (depth >= 1) inside the owner's parenthetical chain, e.g.
    `(quoting X, ...)`. The chain ends at a depth-0 ';', at depth-0 prose, or at the next
    top-level citation."""
    i, n = owner["end"], len(sentence)
    while i < n:
        if dm[i] == 0 and sentence[i] not in "()":
            if sentence[i] == ";":
                break
            # Match on a slice, not with `pos=`: `\b` at a slice start is a boundary.
            m = _CHAIN_CONTINUES.match(sentence[i:])
            if m and m.end() > 0 and (i + m.end() >= n or sentence[i + m.end()] == "("):
                i += m.end()
                continue
            if not sentence[i].strip():
                i += 1
                continue
            break
        i += 1
    return {
        t["group"] for t in toks
        if owner["end"] <= t["start"] < i and dm[t["start"]] >= 1 and t["kind"] == "FULL"
    }


class Attachment:
    """Per-sentence parse, reused across every pair in one claim."""

    def __init__(self, sentence: str):
        self.sentence = sentence
        try:
            self.toks, self.qs, self.auth = _tokens(sentence)
        except _Unparsed:
            self.toks = None
            return
        self.dm = _depth_map(sentence, self.qs)

    def decide(self, quote: str, citation: str) -> dict:
        """For one FLAGGED pair: {'located', 'moved', 'rule', 'resolved', 'kind'}.

        `moved=False` means today's behavior stands."""
        none = {"located": False, "moved": False, "rule": None, "resolved": None, "kind": None}
        if self.toks is None:
            return none
        sentence, toks, dm = self.sentence, self.toks, self.dm
        starts = [a for a, b, inner in self.qs if inner.strip() == quote.strip()]
        cit = [t for t in toks if t["kind"] == "FULL" and t["citation"] == citation]
        if not starts or not cit:
            return none
        rule, res = _anchor(sentence, starts[0], toks, dm)
        if res is None:
            return {"located": True, "moved": False, "rule": None, "resolved": None, "kind": None}
        kind, val, owner = res
        if cit[0]["group"] in _chain_groups(sentence, dm, toks, owner):
            return {"located": True, "moved": False, "rule": rule, "resolved": [kind, val],
                    "kind": None, "kept_by": "nested_in_chain"}
        if kind == "group":
            moved = cit[0]["group"] != val
        elif kind == "short_by_name":
            # Keep the pair if the cited authority's name shares its first significant
            # word with the short form's name.
            a = self.auth.get(citation)
            nm = (a.case_name or "") if a else ""
            w = re.findall(r"[A-Za-z]{3,}", val)
            moved = not (w and w[0].lower() in nm.lower())
            # ...and, when both sides carry a volume, the volumes agree. A shared generic
            # word (`Cnty.`) does not make two cases one; a different volume does make
            # them two.
            cv = re.match(r"\s*(\d+)\s", citation)
            if not moved and owner.get("vol") and cv and owner["vol"] != cv.group(1):
                moved = True
        else:
            # `outside` and `noncase`: variant 4 keeps today's behavior.
            moved = False
        if rule and kind == "noncase":
            rule += "+A4"
        return {"located": True, "moved": moved, "rule": rule, "resolved": [kind, val],
                "kind": "not_attached" if moved else None, "owner": owner}
