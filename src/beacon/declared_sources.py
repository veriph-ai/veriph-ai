"""Read the sources a document declares, for the gate to check attributions against.

This is the only module in the attribution path that touches the filesystem. The
gate performs no source reads and no fetches: a caller that wants the attribution
check to run against a document's declared sources reads them here and hands the
text in on the request.

Nothing here opens a network connection. A URL is a source that could not be
read; this release fetches nothing.

The boundary is the checked document's folder followed by the folders the caller
passes as source roots. Every folder is resolved once before any entry is read,
and a candidate is read only when its real path is at or below one of them. That
stops `../` entries and symlinks inside a folder from reaching outside it.

A source is read from its real path with `O_NOFOLLOW`, so the descriptor cannot
be redirected between the boundary check and the read by a symlink at the final
component. Windows has no `O_NOFOLLOW`: there the path is resolved again after the
open, and the open file must be the file that path now names, inside the folders
(`_reached_inside`), or the entry is not read. On every platform the folder test
ignores letter case where the platform does (`os.path.normcase`). The size and regular-file checks are made on the descriptor, and the
read is capped, so a directory, a FIFO or a large file is reported rather than
read.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from beacon.groundtruth.documents import parse_manifest
from beacon.schema import MAX_DECLARED_SOURCES, DeclaredSourceText
from beacon.textutil import to_plain_text

#: The largest source this reader will take, in bytes. A source over it is
#: reported as `too large` rather than read: the check compares quotations, and
#: a multi-megabyte source adds no matching power worth an unbounded read.
MAX_SOURCE_BYTES = 5_000_000

#: The most files and folders one wikilink entry's search may visit, counted
#: across every folder it searches. The figure was chosen, not measured: a
#: document kept in a large folder (a home folder, for example) must not make
#: each wikilink walk all of it, and a search past this bound is reported as
#: not searched in full rather than as not found. Read at call time, so a
#: caller can lower it.
MAX_WIKILINK_WALK_ENTRIES = 20_000

_URL_REASON = "not fetched (this release fetches no URL)"
_PROSE_REASON = "a descriptive entry, not a source veriph.ai can read"
_OUTSIDE_REASON = "outside the source folders"
_NOT_FOUND_REASON = "not found"
_NOT_REGULAR_REASON = "not a regular file"
_TOO_LARGE_REASON = "too large"
_NOT_TEXT_NUL_REASON = "not text (NUL byte)"
_NOT_TEXT_UTF8_REASON = "not text (not UTF-8)"


def read_declared_sources(
    document: str, *, document_dir: Path, roots: list[Path]
) -> tuple[list[DeclaredSourceText] | None, list[str]]:
    """Read every source `document` declares.

    Returns `(None, [])` when the document has no `sources:` manifest, so a
    caller can tell "nothing declared" from "declared but unreadable". Otherwise
    returns one entry per manifest entry, in manifest order, plus one line per
    entry that could not be read, of the form `<ref>: <reason>`.

    A repeated entry is read and counted each time: the document declared it
    that many times.
    """
    refs = parse_manifest(document)
    if not refs:
        return None, []
    # Refuse before opening anything: a long list is a caller passing a folder,
    # not the sources this document declares.
    if len(refs) > MAX_DECLARED_SOURCES:
        raise ValueError(
            f"the document declares {len(refs)} sources; "
            f"at most {MAX_DECLARED_SOURCES} are accepted"
        )

    # Resolved once, in the stated order: document folder first, then roots.
    # A root replaced after this resolution is not covered.
    folders = [_realpath(document_dir), *(_realpath(root) for root in roots)]

    sources: list[DeclaredSourceText] = []
    reasons: list[str] = []
    for ref in refs:
        text, reason = _read_entry(ref, folders)
        sources.append(DeclaredSourceText(ref=ref.raw, text=text))
        if text is None:
            reasons.append(f"{ref.raw}: {reason}")
    return sources, reasons


def _realpath(path: str | os.PathLike[str]) -> str:
    return os.path.realpath(os.fspath(path))


def _plain(path: str) -> str:
    """Windows only: the same path without the extended-length prefix. `realpath` keeps
    `\\\\?\\` when the input had it, and `commonpath` of `\\\\?\\C:\\x` and `C:\\x` raises as if
    the drives differed, so a file inside a folder was refused (Windows run 2, T8c)."""
    if os.path.sep != "\\":
        return path
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\"):
        return path[4:]
    return path


def _inside_boundary(real: str, folders: list[str]) -> bool:
    # normcase on both sides: on Windows a path that differs from a folder only in
    # letter case is the same folder. On POSIX normcase is the identity.
    real = os.path.normcase(_plain(real))
    for folder in folders:
        folder = os.path.normcase(_plain(folder))
        try:
            if os.path.commonpath((real, folder)) == folder:
                return True
        except ValueError:
            # Different drives on Windows; not the same folder there either.
            continue
    return False


def _read_entry(ref, folders: list[str]) -> tuple[str | None, str | None]:
    """Read one manifest entry. Returns `(text, None)` or `(None, reason)`."""
    if ref.kind == "url":
        return None, _URL_REASON
    if ref.kind == "prose":
        return None, _PROSE_REASON
    if ref.kind == "wikilink":
        candidate, reason = _wikilink_candidate(ref.target, folders)
    else:
        candidate, reason = _file_candidate(ref.target, folders)
    if candidate is None:
        return None, reason
    return _read_candidate(candidate, folders)


def _file_candidate(target: str, folders: list[str]) -> tuple[str | None, str | None]:
    if target.startswith("~/"):
        target = os.path.expanduser(target)

    if os.path.isabs(target):
        real = _realpath(target)
        if not _inside_boundary(real, folders):
            return None, _OUTSIDE_REASON
        return real, None

    for folder in folders:
        candidate = os.path.join(folder, target)
        if os.path.exists(candidate):
            real = _realpath(candidate)
            if not _inside_boundary(real, folders):
                return None, _OUTSIDE_REASON
            return real, None
    return None, _NOT_FOUND_REASON


def _walk_bound_reason(limit: int) -> str:
    return f"not searched in full (more than {limit} entries)"


def _wikilink_candidate(
    target: str, folders: list[str]
) -> tuple[str | None, str | None]:
    stem = target.split("|")[0].split("#")[0].strip()

    # Real paths are counted once: the same note reached by a direct path and by
    # the walk is one file, not two.
    found: list[str] = []
    seen: set[str] = set()
    # Read here, not at import: a caller that lowers the bound gets it lowered.
    limit = MAX_WIKILINK_WALK_ENTRIES
    visited = 0
    for folder in folders:
        direct = os.path.join(folder, f"{stem}.md")
        if os.path.isfile(direct):
            real = _realpath(direct)
            if real not in seen:
                seen.add(real)
                found.append(real)
        # os.walk with followlinks=False does not descend into a symlink to a
        # folder on any supported Python version, so a loop ends and a folder
        # reached only through a symlink is not searched. A symlinked file is
        # still listed here, and the boundary check below still applies to it.
        # The folder the walk starts in and every name each folder lists are
        # counted once, across every folder, and the walk stops when the count
        # passes the bound: the answer is then not a complete one, and is not
        # reported as `not found` or as a match count.
        visited += 1
        if visited > limit:
            return None, _walk_bound_reason(limit)
        for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
            for name in [*dirnames, *filenames]:
                visited += 1
                if visited > limit:
                    return None, _walk_bound_reason(limit)
            for name in filenames:
                if not name.endswith(".md") or name[:-3] != stem:
                    continue
                real = _realpath(os.path.join(dirpath, name))
                if real not in seen:
                    seen.add(real)
                    found.append(real)

    if not found:
        return None, _NOT_FOUND_REASON
    if len(found) > 1:
        return None, f"matches {len(found)} files"
    if not _inside_boundary(found[0], folders):
        return None, _OUTSIDE_REASON
    return found[0], None


#: The refusal when the file an open reached is not the checked one. It is the reason a
#: POSIX open with O_NOFOLLOW gives for a symlink swapped in at the final component.
_REACHED_ELSEWHERE_REASON = "could not be read (OSError)"


def _reached_inside(fd: int, real: str, folders: list[str]) -> bool:
    """True when the file `fd` reached is the file `real` resolves to now, inside the folders.

    Windows has no O_NOFOLLOW, so a symlink or junction swapped in after the boundary
    check would be followed by the open. The path is resolved again after the open; it
    must still be inside the folders, and the open file must be that same file (same
    device and file index, `os.path.samestat`). A swap that is undone before this check
    still fails it, because the open file is then not the file the path names. Standard
    library only: `realpath` and `fstat`, not `GetFinalPathNameByHandleW` through ctypes.
    """
    try:
        now = _realpath(real)
        if not _inside_boundary(now, folders):
            return False
        return os.path.samestat(os.fstat(fd), os.stat(now))
    except OSError:
        return False


def _read_candidate(real: str, folders: list[str]) -> tuple[str | None, str | None]:
    """Read one file by its real path, bounded by the declared size limit."""
    fd: int | None = None
    try:
        fd = os.open(
            real,
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0),
        )
        if os.name == "nt" and not _reached_inside(fd, real, folders):
            return None, _REACHED_ELSEWHERE_REASON
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None, _NOT_REGULAR_REASON
        if info.st_size > MAX_SOURCE_BYTES:
            return None, _TOO_LARGE_REASON

        remaining = MAX_SOURCE_BYTES + 1
        chunks: list[bytes] = []
        while remaining > 0:
            chunk = os.read(fd, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        if len(data) > MAX_SOURCE_BYTES:
            return None, _TOO_LARGE_REASON
        if b"\x00" in data:
            return None, _NOT_TEXT_NUL_REASON
        try:
            decoded = data.decode("utf-8")
        except UnicodeDecodeError:
            return None, _NOT_TEXT_UTF8_REASON
        return to_plain_text(decoded), None
    except OSError as exc:
        # Windows refuses to open a folder (PermissionError), where POSIX opens it and
        # fstat says it is not a regular file: give the same, true reason (run 2).
        if isinstance(exc, PermissionError) and os.path.isdir(real):
            return None, _NOT_REGULAR_REASON
        return None, f"could not be read ({type(exc).__name__})"
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
