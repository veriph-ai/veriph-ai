"""The corpus text clean-up, ported VERBATIM so intake gives `check` the text the measurements were made on.

Source: doc_text.py in an unpublished research tree, file sha256
9f6c823f7c36d0bd5a4152fa3fe7b6c5399dad78a9293e7434883596b24d42fe (last changed 2026-09-05). The
quote population's manifest pins the same file, and the measurement runs
read text through it. It was ported here.

Ported: `_PP_LINE` (source line 64) and source lines 76-133 (`_PP_LEAD` through `clean_text`). NOT
ported: OCR overrides and repaired copies. Those are per-document corpus repairs, keyed by a corpus
doc_id, and a third party's filing never has one.

Between the two markers below, the text is byte-identical to the source.
tests/test_corpus_text_port.py pins its sha256 and compares it to the source file when that is
mounted. Do not edit inside the markers: a fix belongs in the source first, then a re-port with
a new pin.

Intake does not run the port as it is. It runs `clean_intake_text`, below the markers: the port with
one guard widened, so a statute or reporter volume of 1 to 28 is kept. Its record names the
amendment. On a page without such a citation the two give the same text.
"""

from __future__ import annotations

import re

#: The source file this port was taken from (sha256), recorded in every intake record.
SOURCE_SHA256 = "9f6c823f7c36d0bd5a4152fa3fe7b6c5399dad78a9293e7434883596b24d42fe"

# --- BEGIN VERBATIM doc_text.py ---
_PP_LINE = re.compile(r"^\s*(?:[1-9]|1\d|2[0-8])\s*$", re.M)


_PP_LEAD = re.compile(r"^([1-9]|1\d|2[0-8])[ \t]+(?=\S)")


def _strip_page(page: str) -> str:
    """Strip a page's pleading-paper line numbers when the page itself carries a sequence of them (r3 addendum 15:
    the r2/§14(e) form read page 1 only, and a caption page carries none — so numbered pages went unstripped)."""
    lines = page.split("\n"); seq, last = 0, None
    for line in lines:                                   # detect: how many numbers continue a 1..28 sequence on THIS page
        m = _PP_LINE.match(line) or _PP_LEAD.match(line)
        if not m: continue
        v = int(line.strip()) if _PP_LINE.match(line) else int(m.group(1))
        if last is None or v == last + 1 or v == 1: seq += 1
        last = v
    if seq < 10: return page
    out, last = [], None
    for line in lines:
        m = _PP_LINE.match(line)
        if m:
            v = int(line.strip())
            if last is None or v == last + 1 or v == 1: last = v; continue
            out.append(line); continue
        m = _PP_LEAD.match(line)
        if m:
            v = int(m.group(1))
            if last is None or v == last + 1 or v == 1:
                last = v; out.append(line[m.end():]); continue
        out.append(line)
    return "\n".join(out)


#: a number is NOT a stray line number when a reporter citation follows it — "10 F.4th 117", "17 U.S. 316".
#: The reporter may itself contain digits (F.4th, F. Supp. 3d), which the first form of this guard did not allow.
_REPORTER_AHEAD = re.compile(r"[A-Z][A-Za-z.]{0,6}\.?\s*\d")


def _clean_page(page: str) -> str:
    """Interposed line numbers and volume rejoining apply ONLY to a page whose line numbers were stripped
    (r3 addendum 19). v5 ran both over every document, and the interposed rule then ate the volume of any
    citation 1–28 whose reporter carries a digit: 962 rows left the corpus across 183 documents."""
    stripped = _strip_page(page)
    if stripped == page: return page
    out = re.sub(r"(?<=[a-z.,;])\s(?:[1-9]|1\d|2[0-8])\s(?=[A-Z])(?!" + _REPORTER_AHEAD.pattern + ")", " ", stripped)
    return re.sub(r"(\d)\n(?=[A-Z][A-Za-z.]{0,10}\.?\s*\d)", r"\1 ", out)


#: r5 addendum 6, Rule 2 — a roman-numeral PAGE-NUMBER line (`-x-`) loses its trailing hyphen and newline and fuses with
#: the next line's first word: `-xSapuppo`, `-viiCases`, `-xiiiStatutes`. A leading `-` plus roman numeral immediately
#: followed by a capital is a shape no real word takes. The line follows a FORM FEED as often as a newline — an
#: `^`-anchored pattern missed the known document (appellate_491283001) entirely; the page boundary is part of the rule.
_ROMAN_PREFIX = re.compile(r"(?m)(?:^|(?<=\f))-(?:[ivxl]{1,5})(?=[A-Z])")


def strip_roman_prefix(text: str) -> str:
    return _ROMAN_PREFIX.sub("", text)


def clean_text(text: str) -> str:
    return "\f".join(_clean_page(p) for p in strip_roman_prefix(text).split("\f"))
# --- END VERBATIM doc_text.py ---


# --- After the port: intake's amendment, not in the source ----------------------------------------
#
# The port's guard keeps a number 1 to 28 only before a one-word reporter ("10 F.4th 117"). Before a
# statute ("28 U.S.C. § 1331", "17 C.F.R. § 240.10b-5") or a reporter of more than one word
# ("18 F. Supp. 3d 999", "20 S. Ct. 100", "10 L. Ed. 2d 50", "15 F. App'x 100") it fails, so on a
# pleading-paper page that number was deleted as a stray line number and the citation was never
# read, real or made up. The source is a measurement tool and is not changed here; intake runs this
# amended copy instead, and its record says so.

#: The port's guard, widened: after the first word, up to three more words of a reporter (an
#: abbreviation ending in a period, "App'x", or a series such as "2d" or "4th"), then an optional
#: section sign, then a digit. With no extra word and no section sign it is the port's guard, so
#: this keeps every number the port keeps and deletes only numbers the port deletes.
CITATION_AHEAD = re.compile(
    r"[A-Z][A-Za-z.]{0,6}\.?"
    r"(?:\s(?:[A-Z][A-Za-z]{0,5}\.|App['’]x|\d(?:d|th|st|nd|rd)))" r"{0,3}"
    r"\s*(?:§{1,2}\s*)?\d")

#: The record's name for the clean-up intake runs.
INTAKE_CLEANING_NAME = "clean_text, amended to keep a statute or reporter volume"
INTAKE_AMENDMENT = ("a number 1 to 28 before a statute or a reporter of more than one word is kept, "
                    "not deleted as a stray line number")


def _clean_page_keeping_volumes(page: str) -> str:
    """`_clean_page` with `CITATION_AHEAD` in place of `_REPORTER_AHEAD`; nothing else differs."""
    stripped = _strip_page(page)
    if stripped == page:
        return page
    out = re.sub(r"(?<=[a-z.,;])\s(?:[1-9]|1\d|2[0-8])\s(?=[A-Z])(?!" + CITATION_AHEAD.pattern + ")", " ", stripped)
    return re.sub(r"(\d)\n(?=[A-Z][A-Za-z.]{0,10}\.?\s*\d)", r"\1 ", out)


def clean_intake_text(text: str) -> str:
    """What intake runs: `clean_text` with the amended guard."""
    return "\f".join(_clean_page_keeping_volumes(p) for p in strip_roman_prefix(text).split("\f"))
