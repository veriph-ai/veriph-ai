"""One exclusive lock and one file replace that work on macOS, Linux and Windows.

`exclusive(lock_path)` holds a lock on a separate lock file for the length of a
`with` block. It is exclusive across processes on this host, and across two
`open`s in one process: each call opens the lock file anew, so a second call
waits exactly as another process would. A holder that dies releases it, because
the operating system drops the lock with the handle.

  POSIX     `fcntl.flock(LOCK_EX)`, which waits until the lock is free.
  Windows   `msvcrt.locking(LK_NBLCK)` on byte 0 of the lock file, tried again
            every LOCK_POLL_SECONDS until LOCK_WAIT_SECONDS have passed. Then it
            raises `FileLockTimeout`. It never goes on without the lock.

The lock is taken on a SEPARATE file, never on the file it protects. On Windows a
byte-range lock is mandatory: a lock on the audit log itself would stop every
other handle from reading it, so a second process could not verify the chain
while the first appended.

`replace_with_retry(tmp, dest)` is `os.replace` on POSIX. On Windows a replace
fails with `PermissionError` while another handle has `dest` open (a reader, a
virus scanner, an indexer); it is tried again until REPLACE_WAIT_SECONDS have
passed, and then `ReplaceBlocked` names `dest`. A write is never skipped.

The replace helper is here and not in `private_files` because both helpers answer
the same question, what another handle on the same file does to this one, and
`private_files` is about modes.

`fcntl` and `msvcrt` are imported inside the branch that uses them, so importing
this module works on every platform.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from beacon.private_files import open_private

#: How long a Windows lock waits before it raises FileLockTimeout. POSIX waits without a bound,
#: as `flock` always has here.
LOCK_WAIT_SECONDS = 30.0
#: How often a Windows lock is tried again while it waits.
LOCK_POLL_SECONDS = 0.05
#: How long a Windows replace is tried again before it raises ReplaceBlocked.
REPLACE_WAIT_SECONDS = 10.0
#: How often a Windows replace is tried again while it waits.
REPLACE_POLL_SECONDS = 0.05


class FileLockTimeout(TimeoutError):
    """The lock was still held elsewhere when the wait ended. Nothing was done under it."""


class ReplaceBlocked(PermissionError):
    """The destination stayed open elsewhere until the wait ended. It was not replaced."""


def _windows() -> bool:
    return os.name == "nt"


@contextmanager
def exclusive(lock_path: str | os.PathLike[str]) -> Iterator[None]:
    """Hold an exclusive lock on `lock_path` for the `with` block.

    The lock file is created with `open_private` (mode 0600 on POSIX when it is new).
    """
    path = Path(lock_path)
    with open_private(path, "ab") as handle:
        fd = handle.fileno()
        if _windows():
            import msvcrt

            deadline = time.monotonic() + LOCK_WAIT_SECONDS
            while True:
                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise FileLockTimeout(
                            f"the lock {path} was still held after {LOCK_WAIT_SECONDS:g}s; "
                            "nothing was done"
                        ) from None
                    time.sleep(LOCK_POLL_SECONDS)
            try:
                yield
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)


def replace_with_retry(tmp: str | os.PathLike[str], dest: str | os.PathLike[str]) -> None:
    """`os.replace(tmp, dest)`; on Windows, tried again while `dest` is open elsewhere."""
    if not _windows():
        os.replace(tmp, dest)
        return
    deadline = time.monotonic() + REPLACE_WAIT_SECONDS
    while True:
        try:
            os.replace(tmp, dest)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise ReplaceBlocked(
                    f"{dest} stayed open elsewhere for {REPLACE_WAIT_SECONDS:g}s; it was not replaced"
                ) from None
            time.sleep(REPLACE_POLL_SECONDS)
