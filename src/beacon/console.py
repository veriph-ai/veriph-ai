"""UTF-8 on the console, on every platform.

On Windows the console streams use the code page (often cp1252) unless Python runs in
UTF-8 mode, so a case name with "§", "’" or "é" could fail to print, or print wrongly
into a redirected file. `use_utf8` switches a stream to UTF-8 when it is not UTF-8
already. With a UTF-8 locale (macOS and Linux, normally) it changes nothing.

`errors="replace"` keeps a character a console cannot show from stopping the run; the
bytes written to a file or a pipe are UTF-8.

The MCP server over stdio leaves stdout alone: the `mcp` package's stdio transport
re-wraps stdin and stdout as UTF-8 itself (mcp 2.3.0, `mcp/server/stdio.py`;
tests/test_windows_console.py fails if that stops being true).
"""

from __future__ import annotations

import codecs
from typing import TextIO


def _is_utf8(stream: TextIO) -> bool:
    name = getattr(stream, "encoding", None)
    if not name:
        return False
    try:
        return codecs.lookup(name).name == "utf-8"
    except LookupError:
        return False


def use_utf8(*streams: TextIO | None) -> None:
    """Reconfigure each stream to UTF-8 unless it is UTF-8 already or cannot be."""
    for stream in streams:
        if stream is None or _is_utf8(stream):
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
