"""Native Windows (brief v2, C9 and W3): the README states what Windows users get.

W3: on Windows Beacon sets no file permissions of its own, and the README must say so
plainly, naming Administrators and SYSTEM. The test fails if that paragraph loses either
word, or if the README still says Beacon does not run on Windows.
"""

from __future__ import annotations

from pathlib import Path

README = Path(__file__).resolve().parents[1] / "README.md"


def _paragraph(text: str, start: str) -> str:
    lines = text.splitlines()
    i = next(n for n, line in enumerate(lines) if start in line)
    out = [lines[i]]
    for line in lines[i + 1:]:
        if not line.startswith("  "):
            break
        out.append(line)
    return " ".join(out)


def test_w3_the_windows_permissions_sentence_names_administrators_and_system():
    para = _paragraph(README.read_text(encoding="utf-8"), "On Windows, veriph.ai sets no permissions")
    assert "Administrators" in para and "SYSTEM" in para, para
    assert "weaker than the 0600 and 0700 modes" in para, para


def test_the_readme_no_longer_says_beacon_does_not_run_on_windows():
    assert "does not run on Windows" not in README.read_text(encoding="utf-8")


def test_windows_claims_only_the_cli_and_the_mcp_server():
    """Ruled 2026-12-01: the Windows grade and windows.yml install no `api`
    extra, so the README must not let the tested-platforms line cover the web server."""
    text = README.read_text(encoding="utf-8")
    assert ("the command line and the MCP server. The web server libraries (the `api` "
            "extra) are not tested on Windows.") in text
