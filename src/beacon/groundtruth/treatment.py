"""A negative-treatment signal derived from the corpus itself.

🛑 **EXPERIMENTAL — DO NOT USE AS A FILTER.** *Measured 2026-08-22 on a holdout of
six cases it had never seen: **precision 2/3, recall 2/3**, and it reported
**Gideon v. Wainwright** as bad law. On the six cases it was tuned against it
scores 6/6. That gap IS the result: five rounds of fix-and-measure produced a
detector that fits its tuning set and does not generalise.*

**Kept for the record and for the corpus-build lane, where a large labelled control
set and an offline pass could make it viable. Not wired into any check.**

**There is no citator in `beacon.sqlite`.** The schema is `citation_map`,
`clusters`, `opinion_text`, `opinion_texts` — no Shepard's, no KeyCite, and
`TreatmentStatus` is permanently `UNKNOWN`. §11 lists bad-law defects as out of
scope partly for that reason.

But later opinions say so in words. *Payne v. Tennessee* is in the corpus and it
writes "the Court overruled Booth v. Maryland, 482 U.S. 496 (1987)". That is a
signal, and it is derivable.

🔴 **DIRECTION IS THE WHOLE PROBLEM.** A proximity search for a citation near
"overrul*" returns *Brown v. Board*, 347 U.S. 483, because Brown is described as
"a direct rejection and overruling of Gong Lum v. Rice". Brown is the SUBJECT of
that sentence, not its object. A naive detector reports the most famous still-good
case in American law as bad law, confidently.

So the citation must be the TARGET of the negative verb, and this module exists to
make that distinction explicit and measurable rather than assumed.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

#: Verbs that unseat a holding. Deliberately narrow — "questioned", "criticised"
#: and "distinguished" are NOT here, because a case can be criticised for decades
#: and remain binding. Precision over recall: a false "bad law" is an accusation.
_NEG = r"overrul\w+|abrogat\w+|supersed\w+"

#: ⚠️ NO REGEX SPAN between the verb and the citation. Three attempts failed:
#:   `[^.;]`  could not cross the "v." in "overruled Plessy v. Ferguson" — missed
#:            two of three real overrulings
#:   `[^;]`   crossed SENTENCES — "overrule Monroe . Griffin simply enforced the
#:            landmark case" flagged Brown v. Board as bad law
#:   lookahead for `\.\s+[A-Z]` blocked "v. Maryland", which is identical in shape
#:            to a sentence boundary and cannot be told from one by a regex
#:
#: `beacon.extract.split_sentences` already knows legal abbreviations, was fixed
#: and tested earlier today, and is the right tool. Work sentence-wise and let it
#: decide where sentences end.
_NEG_RE = re.compile(_NEG, re.I)
_PASSIVE = re.compile(r"\b(?:was|were|been|is|has been)\s+$", re.I)

#: 🔴 "Overrule" is POLYSEMOUS and the other sense is procedural. Courts overrule
#: MOTIONS and OBJECTIONS constantly, and it says nothing about any case's
#: standing. Measured: "the Court erred: (1) in overruling the motion of the
#: appellants to dismiss the petition" reported *Brown v. Board* as bad law — the
#: fourth distinct way this module found to condemn Brown.
_PROCEDURAL_OBJECT = re.compile(
    r"\b(?:the\s+|a\s+|an\s+|appellants?'?\s+|defendants?'?\s+|plaintiffs?'?\s+)*"
    r"(?:motions?|objections?|demurrers?|exceptions?|pleas?|assignments?"
    r"|contentions?|arguments?)\b", re.I)


def _sentence_verdict(sentence: str, citation: str) -> str | None:
    """Within ONE sentence: is this citation the target of a negative verb?

    Returns the matched verb when the citation is the TARGET, else None.
    """
    at = sentence.lower().find(citation.lower())
    if at < 0:
        return None
    for m in _NEG_RE.finditer(sentence):
        if m.start() < at:
            # "overruled ... <CITE>" — but "overruled ... BY <CITE>" inverts it:
            # the citation after "by" did the overruling. That optional group
            # reported Iqbal and Twombly, two of the most-cited cases in federal
            # practice, as bad law.
            between = sentence[m.end():at]
            if re.search(r"\bby\b", between, re.I):
                continue
            # "overruling the motion to dismiss" is a ruling on a filing, not on a
            # case. Only the text immediately after the verb decides the sense.
            if _PROCEDURAL_OBJECT.match(between.lstrip()):
                continue
            # 🔑 The NEAREST citation is the object. Legal sentences run long and
            # carry several: "…in convoking three-judge courts in the second flag
            # salute case, Barnette v. West Virginia … overruling … 347 U.S. 483"
            # put a real overruling of ANOTHER case in the same sentence as Brown,
            # and sentence scope alone reported Brown as bad law. If another
            # citation stands between the verb and ours, that one is the target.
            from beacon.extract import extract_citations
            if any(a.citation.lower() != citation.lower()
                   for a in extract_citations(between)):
                continue
            return m.group(0)
        # "<CITE> ... was overruled" — passive, so the citation is the target.
        # "<CITE> ... overruling Gong Lum" is active and makes it the source.
        if _PASSIVE.search(sentence[at:m.start()]):
            return m.group(0)
    return None


@dataclass
class TreatmentEvidence:
    citation: str
    negative: bool
    hits: list[tuple[str, str]] = field(default_factory=list)
    windows_examined: int = 0
    scanned_opinions: int = 0
    #: True when the scan hit its bound — absence of evidence is then not
    #: evidence of absence, which is the neighbourhood rule one more time.
    bounded: bool = False

    @property
    def supports_bad_law_claim(self) -> str | None:
        """Why this evidence cannot carry a NEGATIVE claim, or None if it can."""
        if self.negative:
            return None
        if self.bounded:
            return (
                f"scan stopped at {self.scanned_opinions} opinions — no negative "
                "treatment found, but the corpus was not exhausted")
        return None


def negative_treatment(
    db_path: str, citation: str, *, limit: int = 1500, max_hits: int = 3,
) -> TreatmentEvidence:
    """Look for later opinions saying this citation was overruled or abrogated."""
    ev = TreatmentEvidence(citation=citation, negative=False)
    from beacon.extract import split_sentences

    from beacon.groundtruth.local_store import read_only_uri

    # Read-only and creating nothing (2026-10-12 ruling), as every store open.
    db = sqlite3.connect(read_only_uri(db_path), uri=True)
    try:
        cur = db.cursor()
        cur.execute(
            "SELECT plain_text FROM opinion_texts WHERE plain_text LIKE ? LIMIT ?",
            (f"%{citation}%", limit),
        )
        for (txt,) in cur:
            ev.scanned_opinions += 1
            flat = " ".join((txt or "").split())
            for sentence in split_sentences(flat):
                if citation.lower() not in sentence.lower():
                    continue
                ev.windows_examined += 1
                verb = _sentence_verdict(sentence, citation)
                if verb:
                    ev.negative = True
                    ev.hits.append((verb, sentence[:240]))
                    if len(ev.hits) >= max_hits:
                        return ev
        ev.bounded = ev.scanned_opinions >= limit
    finally:
        db.close()
    return ev
