"""The opinion's OWN decision year, read from its head — the third date source.

Copied 2026-09-02 from the unpublished labeler (`label_pipeline.py`,
`record_text_facts`) so the checker and the answer key read the
same anchors with the same regexes; a shared source, declared as such in the
preregistration. Every sub-opinion's head is scanned (the header often lives in
the combined text), and the result is ONE distinct anchored year or nothing —
two different anchored years is not evidence, it is a disagreement.

The three date sources:
    D  this — the Decided / Filed line of the opinion text
    F  `clusters.year` — CourtListener's date_filed
    K  `cluster_year_evidence.key_year` — the year in the cluster's own
       Westlaw / Lexis key, when all such keys agree
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_HEAD = 4000

_DECIDED = re.compile(
    r"(?:Decided|Argued and Decided|Submitted and Decided|Filed)[:\s]+"
    r"(?:[A-Z][a-z]+\.?\s+\d{1,2},?\s+)?((?:18|19|20)\d{2})"
)
_FILED_CAPS = re.compile(
    r"FILED(?:\s+FOR\s+PUBLICATION)?\s+[A-Z]{3,9}\.?\s+\d{1,2},?\s+((?:18|19|20)\d{2})"
)
_US_CITE_YEAR = re.compile(r"\b(\d{1,4})\s+U\.?\s?S\.?\s+(\d{1,5})\s*\(((?:18|19|20)\d{2})\)")

#: 🔴 Grok 2 = AG 1.12a (outside audit, 2026-12-12): the first U.S. cite in the head
#: was taken as the opinion's own, so "Applying Ashcroft v. Iqbal, 556 U.S. 662
#: (2009), we affirm." gave 2009, and a slip opinion headed "FILED March 15, 2019"
#: that cites Brown gave 1954. D governs the year grade, so the precedent's year
#: VERIFIED and the true year was FLAGGED. Two narrowing rules, each giving None
#: where the head cannot settle it:
#:   1. the cite must close its line (only spaces or a period after it): a header
#:      line, not a sentence;
#:   2. a Filed or Decided word that neither anchored reader parsed means the head
#:      has a date line this module cannot read, so the cite year is not used.
#: Cost: an opinion's own header cite that shares its line with other text, or sits
#: beside an unparsed Filed/Decided word, no longer gives D. Incidence not measured.
#: This module is no longer identical to the labeler copy it was taken from.
#: The line may end in CR LF: without the CR, an opinion head with CRLF line ends gave no
#: year at all where the same head with LF gave its own year. A lone CR is not a line end.
_CITE_CLOSES_LINE = re.compile(r"[ \t.]*(?:\r?\n|$)")
_DATE_WORD = re.compile(r"\b(?:FILED|Filed|DECIDED|Decided)\b")


def decided_year_from_texts(texts: Iterable[str | None]) -> int | None:
    """One distinct anchored year across the heads of these texts, else None."""
    years: set[int] = set()
    for t in texts:
        head = (t or "")[:_HEAD]
        parsed: list[tuple[int, int]] = []
        for m in _DECIDED.finditer(head):
            years.add(int(m.group(1)))
            parsed.append(m.span())
        for m in _FILED_CAPS.finditer(head):
            years.add(int(m.group(1)))
            parsed.append(m.span())
        unparsed_date_word = any(
            not any(a <= w.start() < b for a, b in parsed)
            for w in _DATE_WORD.finditer(head)
        )
        m2 = _US_CITE_YEAR.search(head[:300])
        if (
            m2
            and not unparsed_date_word
            and _CITE_CLOSES_LINE.match(head, m2.end())
        ):
            years.add(int(m2.group(3)))
    return years.pop() if len(years) == 1 else None
