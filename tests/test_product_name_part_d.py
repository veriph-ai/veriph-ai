"""Product name, part D (1.2): the record uses the neutral name "Verification Record v2".

The heading, the format line and the fixed skeleton text, the reliance paragraph included,
name no product. The internal summary follows as "Internal Summary v2". The sections, the chain
and the verification procedure are unchanged, so a v1 record is verified the same way.
"""

from __future__ import annotations

import pathlib
import re

import beacon.internal_summary as summary
import beacon.verification_record as record
from test_verification_record_export import _render, _verify_chain_block

ROOT = pathlib.Path(__file__).resolve().parents[1]
PRODUCT = re.compile(r"\bBeacon\b|\bBEACON\b|veriph\.ai")


def _skeleton(module) -> dict[str, str]:
    return {k: v for k, v in vars(module).items() if k.startswith("SKELETON") and isinstance(v, str)}


def _named(texts: dict[str, str]) -> list[str]:
    return sorted(k for k, v in texts.items() if PRODUCT.search(v))


def test_the_check_finds_a_product_name_in_the_skeleton():
    texts = _skeleton(record)
    assert "SKELETON_RELIANCE" in texts and len(texts) > 5
    planted = dict(texts, SKELETON_RELIANCE=texts["SKELETON_RELIANCE"] + " Ask Beacon.")
    assert _named(planted) == ["SKELETON_RELIANCE"]
    assert _named({"x": "a veriph.ai result"}) == ["x"]


def test_no_fixed_text_names_a_product():
    assert _named(_skeleton(record)) == []
    assert _named(_skeleton(summary)) == []


def test_the_names_and_versions():
    assert record.FORMAT_VERSION == "Verification Record v2"
    assert summary.INTERNAL_FORMAT_VERSION == "Internal Summary v2"


def test_a_rendered_record_has_the_neutral_heading_format_line_and_reliance(tmp_path):
    rendered = _render(tmp_path)
    lines = rendered.splitlines()
    assert lines[0] == "# VERIFICATION RECORD"
    assert "**Format:** Verification Record v2" in lines
    assert record.SKELETON_RELIANCE in rendered
    head = "\n".join(lines[: lines.index("**Format:** Verification Record v2") + 1])
    assert not PRODUCT.search(head), head


def test_a_v1_record_verifies_the_same_way(tmp_path):
    rendered = _render(tmp_path)
    as_v1 = rendered.replace("# VERIFICATION RECORD", "# BEACON VERIFICATION RECORD", 1).replace(
        "**Format:** Verification Record v2", "**Format:** Beacon Verification Record v1", 1)
    assert as_v1 != rendered
    assert _verify_chain_block(as_v1) == _verify_chain_block(rendered) > 0


def test_the_format_document_names_both_versions():
    doc = (ROOT / "docs" / "beacon-verification-record-format.md").read_text(encoding="utf-8")
    assert doc.splitlines()[0] == "# Verification Record — Format v2"
    assert "| Verification Record v2 | 1.2 |" in doc
    assert "| Beacon Verification Record v1 | 1.0 and 1.1 |" in doc
