"""The modes of the files and folders Beacon creates for what it keeps.

On macOS and Linux, a file Beacon creates for a log, a record, an audit trail, a
lock, a cache, a ledger or extracted text is created with mode 0600, and a folder
it creates for them with mode 0700, under any umask: the mode is set on the new
file or folder after it is made, so a umask cannot widen or narrow it.

What already exists is not changed. A file that is appended to keeps its mode. A
file that is replaced (a temporary file, then a rename) keeps the mode it had
before; `keep_mode` gives the temporary file that mode. Beacon never changes the
mode of a file or folder it did not create.

On Windows nothing here sets a mode: each helper does what the plain call did.
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path
from typing import IO, Any

FILE_MODE = 0o600
DIR_MODE = 0o700

_OPEN_MODES = ("a", "w", "x", "ab", "wb", "xb")


def _posix() -> bool:
    return os.name != "nt"


def make_dirs(path: str | os.PathLike[str]) -> None:
    """Create `path` and any missing parents, as `mkdir(parents=True, exist_ok=True)`.

    Each folder this call creates gets mode 0700. A folder that already exists
    keeps its mode. A `path` that exists and is not a folder raises
    `FileExistsError`, as `Path.mkdir` does.
    """
    p = Path(path)
    if not _posix():
        p.mkdir(parents=True, exist_ok=True)
        return
    missing: list[Path] = []
    here = p
    while not here.exists() and not here.is_symlink():
        missing.append(here)
        if here.parent == here:
            break
        here = here.parent
    for folder in reversed(missing):
        try:
            os.mkdir(folder, DIR_MODE)
        except FileExistsError:
            # Made by someone else in the meantime: theirs, so its mode stays.
            continue
        os.chmod(folder, DIR_MODE)
    if not p.is_dir():
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(p))


def open_private(
    path: str | os.PathLike[str],
    mode: str = "a",
    *,
    encoding: str | None = None,
    newline: str | None = None,
) -> IO[Any]:
    """Open `path` to append (`a`, `ab`), to write (`w`, `wb`) or to create (`x`, `xb`).

    A file this call creates gets mode 0600. An existing file keeps its mode;
    with `w` it is truncated, and with `x` it raises `FileExistsError`, as `open`
    does.

    A text mode needs an `encoding`: with none, Python would use the locale's,
    which on Windows is not UTF-8. A text mode with `encoding=None` raises
    `ValueError` on every platform, before anything is opened. A text mode
    writes LF line ends on every platform: `newline` defaults to `"\\n"`, so
    Windows does not turn each line end into CRLF.
    """
    if mode not in _OPEN_MODES:
        raise ValueError(f"open_private takes one of {_OPEN_MODES}, not {mode!r}")
    binary = "b" in mode
    if not binary and encoding is None:
        raise ValueError(f"open_private needs an encoding for the text mode {mode!r}")
    if binary and newline is not None:
        raise ValueError("open_private takes no newline for a binary mode")
    if not binary and newline is None:
        newline = "\n"
    if not _posix():
        return open(path, mode, encoding=encoding, newline=newline)
    flags = os.O_WRONLY | (os.O_APPEND if mode.startswith("a") else 0)
    try:
        fd = os.open(path, flags | os.O_CREAT | os.O_EXCL, FILE_MODE)
    except FileExistsError:
        if mode.startswith("x"):
            raise
        fd = os.open(path, flags | (os.O_TRUNC if mode.startswith("w") else 0))
    else:
        try:
            os.fchmod(fd, FILE_MODE)
        except BaseException:
            os.close(fd)
            raise
    try:
        return os.fdopen(fd, mode.replace("x", "w"), encoding=encoding, newline=newline)
    except BaseException:
        os.close(fd)
        raise


def keep_mode(tmp: str | os.PathLike[str], dest: str | os.PathLike[str]) -> None:
    """Before `tmp` replaces `dest`: give `tmp` the mode of `dest`, or 0600 if none.

    `tmp` is Beacon's own new file, so setting its mode changes nothing that
    already existed.
    """
    if not _posix():
        return
    try:
        wanted = stat.S_IMODE(os.stat(dest).st_mode)
    except FileNotFoundError:
        wanted = FILE_MODE
    os.chmod(tmp, wanted)
