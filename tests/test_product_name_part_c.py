"""Product name, part C (1.2): what an MCP client reads says veriph.ai.

That is the server instructions, each tool's title, description and input schema, the
command-line help for the server, and the pydantic Field descriptions published in the
JSON schema. Docstrings are not published and are left as they are.
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import re

import beacon.mcp_server as m
from test_product_name_part_b import old_name_strings

ROOT = pathlib.Path(__file__).resolve().parents[1]
OLD_NAME = re.compile(r"\bBeacon\b")

PART_C = (
    "src/beacon/mcp_server.py",
    "src/beacon/schema.py",
    "src/beacon/verifier/base.py",
)


def _surface() -> dict[str, str]:
    """Every text an MCP client is sent when it lists the server and its tools."""
    out = {"instructions": m._mcp.instructions or ""}
    for t in asyncio.run(m._mcp.list_tools()):
        out[f"{t.name} title"] = t.title or ""
        out[f"{t.name} description"] = t.description or ""
        out[f"{t.name} input schema"] = json.dumps(t.inputSchema if hasattr(t, "inputSchema")
                                                   else t.input_schema)
    return out


def _named(surface: dict[str, str]) -> list[str]:
    return sorted(k for k, v in surface.items() if OLD_NAME.search(v))


def test_the_check_finds_the_old_name_when_it_is_there():
    surface = _surface()
    assert len(surface) > 8, "the server listed no tools"
    planted = dict(surface, instructions=surface["instructions"] + " Beacon checks it.")
    assert _named(planted) == ["instructions"]


def test_no_text_a_client_is_sent_says_the_old_name():
    assert _named(_surface()) == []


def test_the_instructions_and_a_title_name_the_product():
    surface = _surface()
    assert surface["instructions"].startswith("veriph.ai independently verifies")
    assert surface["lookup_citations title"] == "Look up citation keys in veriph.ai's corpus (no opinion text)"


def test_no_printed_string_in_part_c_says_the_old_name():
    found = {rel: hits for rel in PART_C
             if (hits := old_name_strings((ROOT / rel).read_text(encoding="utf-8")))}
    assert found == {}
