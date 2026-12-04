"""Wikidata alias store — stage 2, capability B.

## What this is and is not

`beacon.entities` answers "is this string a real party form" from the corpus. It
CANNOT link `IBM` to `International Business Machines Corporation`: both are real
forms and nothing in a caption relates them. This supplies that link.

    🔑 It is capability B only. Capability A — officeholder-by-date, which reaches
    the Fed. R. Civ. P. 25(d) class — belongs to CASE comparison beside
    `names_agree`, NOT here. Wiring it into entity matching would assert that two
    officeholders are one entity.

## License

Wikidata's STRUCTURED DATA is CC0 — verified 2026-08-31 — covering the main,
property and lexeme namespaces, no attribution required, commercial use and
redistribution permitted.

⚠️ Text in OTHER namespaces is CC BY-SA 4.0. Only entity labels and `skos:altLabel`
aliases are ingested here; no prose, no descriptions from other namespaces.
This avoids acquiring a share-alike obligation by accident.

## 🔴 PROVENANCE IS NOT QUALITY

CC0 and a SPARQL endpoint say the data is free and structured, not that it is
right. `Q37156` (IBM) publishes four English aliases and TWO ARE NOISE:

    "IBM Corp."                                            ✅ a real short form
    "International Business Machines Corporation (Armonk, NY)"  ✅ real, parenthesised
    "18M"                                                  🔴 an OCR-style corruption
    "ibm.com"                                              🔴 a domain, not a name

⚠️ This is matching surface we IMPORT, arriving pre-legitimised by a license and a
citation. We spent a week auditing surface we wrote ourselves; this is harder to
see precisely because it comes from a maintained source.

`18M` and `ibm.com` are MUST_NOT_MATCH cases in the spec, supplied by the very
data being ingested — a real hazard rather than an imagined one.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

#: Ingested alias records, keyed by Wikidata entity id. Committed rather than
#: fetched at runtime: the store is EVIDENCE, and a store rebuilt on each run
#: cannot be audited against the measurement that cleared it. It lives INSIDE the
#: package so an installed wheel carries it; outside the package, an install had no
#: aliases and matched none, silently.
STORE_PATH = Path(__file__).resolve().parent / "data" / "wikidata_aliases.json"

_WS_RE = re.compile(r"\s+")


def _norm(name: str) -> str:
    return _WS_RE.sub(" ", (name or "").strip().strip(",.").lower())


# ── Normalization rules, applied in order, each measured for hazard overlap ──
#
# 🔑 Per-rule sequencing, not batched. Each rule is measured against the whole
# MUST_NOT_MATCH set BEFORE the next is added — batching measures the union of
# overlaps and cannot attribute a break to the rule that caused it.
# See `tests/test_entity_matching_spec.py::TestNormalisationOverlapIsRECOMPUTED`.

_TRAILING_PAREN = re.compile(r"\s*\([^)]*\)\s*$")


def strip_trailing_parenthetical(form: str) -> str:
    """`"… Corporation (Armonk, NY)"` → `"… Corporation"`.

    Measured 2026-09-01: alters ZERO MUST_NOT_MATCH inputs, because no hazard
    carries a trailing parenthetical. Its surface is added only where one exists.
    """
    return _TRAILING_PAREN.sub("", form).strip()


#: A form that is a bare domain is not a party name. `ibm.com` is published as an
#: IBM alias and would otherwise match any caption party reading `ibm.com`.
#: ⭐ This REMOVES surface rather than adding it — the safe direction — and it is
#: still measured, because a rejection rule can over-reject.
_DOMAIN = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+$", re.I)


#: Glyph confusions an OCR pass makes. `18M` is published as an IBM alias and is
#: `IBM` with 1→I and 8→B — a scanning artifact that entered the registry, not a
#: name anyone uses.
_OCR_CONFUSIONS = str.maketrans({"1": "i", "0": "o", "5": "s", "8": "b", "2": "z"})


def _ocr_collapses_to(form: str, label: str) -> bool:
    """Is `form` the label with digits substituted for letters?

    ⭐ NARROW BY CONSTRUCTION. It rejects an alias only when it collapses onto THE
    ENTITY'S OWN LABEL — so it cannot reject a genuine alias that merely contains
    digits (`3M`, `7-Eleven`, `Section 8 Housing`), because those do not collapse
    onto their label. The rule needs the label to fire at all.
    """
    a = _norm(form).translate(_OCR_CONFUSIONS)
    b = _norm(label).translate(_OCR_CONFUSIONS)
    return bool(a) and a == b and _norm(form) != _norm(label)




def alias_key(form: str) -> str:
    """The one normalization both the index and the query share: `_norm`.

    🔴 A period-stripping rule (`U.S.` -> `US`) lived here for one commit on
    2026-09-01 and was REMOVED THE SAME DAY as redundant. The store's
    `caption_forms` carry every dotted variant the corpus uses as a party —
    `U.S.` 343, `F.D.I.C.` 148, `E.P.A.` 18, `S.E.C.` 49, `F.C.C.` 84 — each
    with its frequency as evidence. A mutation run with the rule disabled left
    every dotted MUST_MATCH row passing, which is the definition of dead code.
    Data with provenance beats a heuristic that adds surface for forms nobody
    has measured.
    """
    return _norm(form)

def is_noise(form: str, label: str = "") -> bool:
    """Aliases that are not names. REJECTION — it removes surface rather than
    adding it, which is the safe direction — and still measured per rule.
    """
    bare = form.strip()
    if not bare:
        return True
    if _DOMAIN.match(bare):
        return True
    if label and _ocr_collapses_to(bare, label):
        return True
    return False


def load_store() -> dict[str, dict]:
    """The shipped alias records. A missing file is a broken install and RAISES:
    an empty store would match no alias while the record says the file ships."""
    if not STORE_PATH.exists():
        raise FileNotFoundError(f"the alias file is missing from this install: {STORE_PATH.name}")
    return json.loads(STORE_PATH.read_text(encoding="utf-8"))


def alias_index() -> dict[str, str]:
    """normalized form → entity id, for every ingested form that is not noise.

    ⚠️ The index INCLUDES forms the source publishes and we consider wrong, unless
    `is_noise` rejects them. `18M` and `ibm.com` are both rejected as of
    2026-09-01 — measured, not assumed, and both remain spec cases so a future
    rule change that readmits them fails loudly.
    """
    index: dict[str, str] = {}
    for entity_id, record in load_store().items():
        # 🔑 TWO SOURCES, KEPT SEPARATE IN THE RECORD. `aliases` are Wikidata's,
        # verbatim, auditable against the registry. `caption_forms` are the
        # CORPUS's — the forms captions actually use, each carrying its
        # complete-party frequency as evidence. Measured 2026-09-01: Wikidata
        # publishes ZERO aliases for the EPA, no bare `SEC` or `U.S.`, and none
        # of the abbreviated forms (`Ass'n`, `Corp`) that dominate captions. The
        # registry supplies the LINK; the corpus supplies the FORMS.
        forms = (
            [record.get("label", "")]
            + list(record.get("aliases", []))
            + [cf.get("form", "") for cf in record.get("caption_forms", [])]
        )
        for form in forms:
            if not form or is_noise(form, record.get("label", "")):
                continue
            for candidate in {form, strip_trailing_parenthetical(form)}:
                key = alias_key(candidate)
                if key:
                    index.setdefault(key, entity_id)
    return index
