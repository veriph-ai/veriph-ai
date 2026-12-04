"""Documents whose TEXT LAYER lies, and the names that inherit the lie.

🔴 THE DEFECT (`toolkit` reading the printed page against the extraction):
`appellate_483614852` is BORN-DIGITAL and its embedded font subset
maps the `tt` ligature to `R` and `tz` to `W` in the PDF's OWN ToUnicode table.
So *Scott* extracts as `ScoR`, *Cutter* as `CuRer`, *Brunetti* as `BruneRi`,
*Bellotti* as `BelloRi`, *Fitzgerald* as `FiWgerald` — and all five were
labeled CONFIRMED_ERROR against briefs that print the names correctly.

⚠️ **NO EXTRACTOR CAN FIX THIS.** *Measured 2026-09-03: `pdftotext`, `pdftotext
-raw` and the file's own character map all agree, because the map is the thing
that is wrong. `pdffonts` shows subsetted Palatino with builtin encodings; the
`beginbfchar` entries claim U+0052 for the ligature glyph.* **A detector is the
only available answer, which is what `toolkit` said.**

## Why the obvious detector does not work, with the number

*"A capital inside an otherwise-lowercase word is not English orthography" is
true of `ScoR` and also of `McNamee`, `SunTrust`, `TikTok`, `DktEntry` and
`WhatsApp`.* 🔴 **686 of 861 briefs contain the shape.** *A name-level rule on it
would abstain across most of the corpus.*

## What actually separates them: ONE letter, MANY words

**A broken glyph is ONE substitution, so the same capital recurs across
unrelated words. Real names vary theirs** — `McNamee`, `McClure`, `McHugh` differ
at exactly the letter a font failure would hold constant.

*Measured across 861 briefs, counting DISTINCT words per internal capital,
excluding name particles (`Mc`, `De`, `La`, …) and single-letter camel case
(`eBay`):*

| | |
|---|---|
| median document | **1** |
| 90th percentile | 2 |
| 99th percentile | 6 |
| `appellate_483614852` | **8 on `R`** — 5th of 861 |

⭐ **So the gate is a DOCUMENT-level fact, and the remedy is name-level.**

## Two tiers, and the second one is what makes it catch the `tz` glyph

1. **Establish the document.** A letter in ≥ `DOMINANT_WORDS` distinct words is
   not a coincidence of naming. *9 of 861 briefs qualify.*
2. **Then distrust every internal capital in that document.** *`W` appears in
   ONE word there (`FiWgerald`) and would never clear tier one on its own — but
   a font with one broken ligature has no claim to the rest being sound.*

**Measured cost of tier two, stated because it is not free:** *it reaches 3
further names in a second corrupted document (`appellate_489889445`, which
prints `TransporTation` and `proTibited`), of which one was a false flag and two
were correct CLEARs that become abstentions.* 🔑 **The direction is right — a
withheld confirmation costs coverage, an accusation from a lie costs a filer.**

## What this is NOT

🛑 **It does not repair.** *`R` → `tt` is this font's mapping, not a fact about
the letter R, and a repair that happened to reproduce the record's caption would
be manufacturing agreement out of the answer.* **The name is marked unusable and
the ACCUSATION is withheld** — the same three-state discipline `names_agree` and
`both_sides_readable` already apply, one layer earlier.

⚠️ **It does not reach single-character OCR substitution** *(`Heil`→`Hell`,
`Lugar`→`Lunar`, `Jackler`→`Jackleg` in `appellate_472790504`)*: those produce
ordinary-looking words with no capital, and nothing in the extracted text
distinguishes them from a brief that really misspelled a party. **Declared in
`beacon.coverage`; it is a different class needing different evidence.**
"""

from __future__ import annotations

import re
from collections import defaultdict

#: Distinct words sharing one internal capital before a document is called
#: corrupted. 6 sits above the 99th percentile (median 1, p90 2, p99 6) and
#: below the known ligature document's 8.
DOMINANT_WORDS = 6

#: A word carrying an internal capital: `ScoR`, `McNamee`, `SunTrust`.
_INTERNAL_CAP = re.compile(r"\b[A-Za-z][a-z]+[A-Z][a-z]*\b")

#: Name particles whose internal capital is ordinary orthography.
_PARTICLE = re.compile(r"^(Mc|Mac|De|Del|Di|Du|La|Le|Van|Von|O|Fitz|St)[A-Z]")

#: `eBay`, `iRobot`, `uBID` — a single lowercase letter before the capital is a
#: brand convention, not a substitution.
_MIN_HEAD = 2


def _internal_capital(word: str) -> str | None:
    """The capital inside `word`, or None if it carries none that counts."""
    if _PARTICLE.match(word):
        return None
    match = re.search(r"[a-z]([A-Z])", word)
    if match is None or match.start() + 1 < _MIN_HEAD:
        return None
    return match.group(1)


def internal_capital_words(text: str) -> dict[str, set[str]]:
    """Distinct words per internal capital — the evidence, not the verdict."""
    per: dict[str, set[str]] = defaultdict(set)
    for match in _INTERNAL_CAP.finditer(text or ""):
        letter = _internal_capital(match.group(0))
        if letter:
            per[letter].add(match.group(0))
    return dict(per)


def extraction_is_corrupted(text: str) -> bool:
    """Does this document's text layer show a systematic character substitution?

    Tier one: one capital recurring across `DOMINANT_WORDS` distinct words. That
    is a property of the DOCUMENT and it is what licenses distrusting names in
    it; no single name is evidence of it.
    """
    return any(len(words) >= DOMINANT_WORDS for words in internal_capital_words(text).values())


def suspect_name(name: str | None, *, document_is_corrupted: bool) -> str | None:
    """The word that makes `name` unusable, or None.

    Tier two: inside an established-corrupted document, ANY internal capital is
    suspect — the second broken glyph will not clear tier one by itself.
    Outside one, nothing is: the shape alone occurs in 686 of 861 briefs.
    """
    if not name or not document_is_corrupted:
        return None
    for match in _INTERNAL_CAP.finditer(name):
        if _internal_capital(match.group(0)):
            return match.group(0)
    return None
