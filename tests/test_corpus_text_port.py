"""The intake clean-up is the corpus clean-up, byte for byte.

`beacon.corpus_text` holds a verbatim port of `doc_text.py`. The pin below
is the sha256 of the text between its markers. That text is the source's `_PP_LINE` line, two blank
lines, then source lines `_PP_LEAD` through `clean_text`, with a final newline. When the source is
mounted, the port is also compared to it.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from beacon import corpus_text as C

PORT_SEGMENT_SHA256 = "4b75f45ed283e531efe52fe36287677c07d3e359760b0edc9d77db86f50bd6e4"
VAULT_SOURCE = os.environ.get("BEACON_PORT_SOURCE")
BEGIN, END = "# --- BEGIN VERBATIM doc_text.py ---\n", "# --- END VERBATIM doc_text.py ---"


def _port_segment() -> str:
    src = Path(C.__file__).read_text(encoding="utf-8")
    assert src.count(BEGIN) == 1 and src.count(END) == 1
    return src.split(BEGIN, 1)[1].split(END, 1)[0]


def _source_segment(src: str) -> str:
    lines = src.split("\n")
    a = [i for i, l in enumerate(lines) if l.startswith("_PP_LINE =")]
    b = [i for i, l in enumerate(lines) if l.startswith("_PP_LEAD =")]
    c = [i for i, l in enumerate(lines) if l.startswith("def clean_text")]
    assert len(a) == len(b) == len(c) == 1
    return lines[a[0]] + "\n\n\n" + "\n".join(lines[b[0]:c[0] + 2]) + "\n"


def test_port_is_pinned():
    assert hashlib.sha256(_port_segment().encode("utf-8")).hexdigest() == PORT_SEGMENT_SHA256


def test_port_equals_the_vault_source():
    if not VAULT_SOURCE:
        pytest.skip("$BEACON_PORT_SOURCE is not set; the pin above still holds the port")
    source = Path(VAULT_SOURCE)
    if not source.exists():
        pytest.skip(f"the source {source} is not mounted here; the pin above still holds the port")
    src = source.read_text(encoding="utf-8")
    assert hashlib.sha256(src.encode("utf-8")).hexdigest() == C.SOURCE_SHA256, \
        "doc_text.py has changed since the port: re-port it and re-pin, never edit the port alone"
    assert _source_segment(src) == _port_segment()


def test_pleading_line_numbers_are_stripped_on_a_numbered_page():
    page = "\n".join(f"{i}  The court held line {i}." for i in range(1, 15))
    out = C.clean_text(page)
    assert "The court held line 1." in out and not any(l[:1].isdigit() for l in out.split("\n"))


def test_a_page_without_a_number_sequence_is_unchanged():
    page = "1 Introduction\nWe affirm.\n2 Argument\nSee 10 F.4th 117."
    assert C.clean_text(page) == page


def test_roman_page_prefix_is_split_from_the_next_word():
    assert C.clean_text("-xiiCases\f-viiStatutes") == "Cases\fStatutes"


def test_form_feeds_survive_so_page_counts_do():
    text = "a\fb\fc\f"
    assert C.clean_text(text).count("\f") == 3
