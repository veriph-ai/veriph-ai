"""Native Windows (brief v2, C4 and T6): the console prints UTF-8.

  use_utf8 turns a cp1252 stream into UTF-8, and leaves a UTF-8 stream as it is.
  [W] T6: the CLI's stderr, redirected to a file under the Windows code page, holds the
      UTF-8 bytes of a path with "’ § — … é" in it.
  The MCP server over stdio relies on the mcp package's own UTF-8 wrap of stdin and stdout;
  a test reads mcp's stdio transport and fails if that wrap is gone (then beacon.console
  must reconfigure stdout on stdio too).
"""

from __future__ import annotations

import inspect
import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

from beacon.console import use_utf8

TEXT = "Café’s § 12 — see … é"
SRC = Path(__file__).resolve().parents[1] / "src"


def test_a_cp1252_stream_becomes_utf8():
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252")
    use_utf8(stream)
    stream.write(TEXT)
    stream.flush()
    assert raw.getvalue() == TEXT.encode("utf-8")


def test_control_without_use_utf8_the_bytes_are_cp1252():
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252")
    stream.write(TEXT)
    stream.flush()
    assert raw.getvalue() != TEXT.encode("utf-8")


def test_a_utf8_stream_is_left_as_it_is():
    stream = io.TextIOWrapper(io.BytesIO(), encoding="UTF8", errors="strict")
    use_utf8(stream, None)
    assert stream.errors == "strict"


def test_the_mcp_stdio_transport_wraps_stdout_as_utf8():
    stdio = pytest.importorskip("mcp.server.stdio")
    source = inspect.getsource(stdio.stdio_server)
    assert 'stdout_buffer, encoding="utf-8"' in source, (
        "mcp's stdio transport no longer wraps stdout as UTF-8; beacon.console must "
        "reconfigure stdout on stdio too"
    )


@pytest.mark.skipif(os.name != "nt", reason="the Windows code page; elsewhere the locale is UTF-8")
def test_t6_cli_stderr_redirected_to_a_file_is_utf8(tmp_path):
    doc = tmp_path / f"{TEXT}.txt"
    doc.write_bytes(b"Caf\xe9 v. Birch")  # not UTF-8, so the CLI refuses and names the path
    err = tmp_path / "err.txt"
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONUTF8", "PYTHONIOENCODING") and not k.startswith(("BEACON_", "COURTLISTENER_"))}
    env["PYTHONPATH"] = str(SRC)
    with err.open("wb") as fh:
        p = subprocess.run([sys.executable, "-X", "utf8=0", "-c",
                            "import sys; from beacon.cli import main; sys.exit(main(sys.argv[1:]))",
                            "check", str(doc)], stdout=subprocess.DEVNULL, stderr=fh, env=env, cwd=tmp_path)
    assert p.returncode == 2
    assert TEXT.encode("utf-8") in err.read_bytes()
