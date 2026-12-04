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


def decided_year_from_texts(texts: Iterable[str | None]) -> int | None:
    """One distinct anchored year across the heads of these texts, else None."""
    years: set[int] = set()
    for t in texts:
        head = (t or "")[:_HEAD]
        for m in _DECIDED.finditer(head):
            years.add(int(m.group(1)))
        for m in _FILED_CAPS.finditer(head):
            years.add(int(m.group(1)))
        m2 = _US_CITE_YEAR.search(head[:300])
        if m2:
            years.add(int(m2.group(3)))
    return years.pop() if len(years) == 1 else None
