"""Native Windows (brief v2): the lock, the replace, the encoding rule and the import rule.

Tests marked [W] run only on Windows. The others run everywhere: they test the POSIX path,
or the Windows logic of `replace_with_retry` with `os.replace` faked.

  T2   two processes append 500 audit records each; the chain holds 1,000 with no break.
       Control: the same run with the cross-process lock removed must break the chain, or the
       test fails as INCONCLUSIVE (a race that did not happen proves nothing).
  T3   [W] a second process reads and verifies the log 50 times while the first appends:
       no PermissionError (the lock is on `<log>.lock`, not on the log).
  T5   replace_with_retry: succeeds once `dest` is released ([W] with a real open handle;
       everywhere with a fake), and raises ReplaceBlocked at the bound when it never is.
  T10  no module in `src/beacon` (the parts release 1 leaves out excepted) imports fcntl,
       msvcrt, resource, termios, pwd or grp at module level, and after importing the CLI and
       the MCP server no beacon module holds one of them as a global.
  T11  open_private refuses a text mode with no encoding, and takes a binary mode without one.
  T12  [W] a lock held elsewhere past LOCK_WAIT_SECONDS raises FileLockTimeout, and nothing is
       written to the audit log.
"""

from __future__ import annotations

import ast
import json
import os
import pathlib
import subprocess
import sys
import textwrap
import time

import pytest

from beacon import file_lock
from beacon import private_files as pf
from beacon.provenance import AuditLog, EventType

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
WINDOWS = os.name == "nt"
windows_only = pytest.mark.skipif(not WINDOWS, reason="Windows locking and replace; tested on Windows")

#: The parts release 1 leaves out (release/LEAVE-OUT.txt); not shipped, so not in this rule.
LEFT_OUT = ("beacon/filings.py", "beacon/production/")
POSIX_ONLY = {"fcntl", "msvcrt", "resource", "termios", "pwd", "grp"}


def _child(code: str, *args: str) -> subprocess.Popen:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.Popen(
        [sys.executable, "-B", "-c", textwrap.dedent(code), *args],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
    )


# --- T2 -----------------------------------------------------------------------------------

_APPENDER = """
import contextlib, os, sys, time
import beacon.provenance as P
path, n, start, unlocked = sys.argv[1], int(sys.argv[2]), float(sys.argv[3]), sys.argv[4] == "1"
if unlocked:
    P.exclusive = lambda p: contextlib.nullcontext()
log = P.AuditLog(path)
while time.time() < start:
    time.sleep(0.001)
for i in range(n):
    log.append(P.EventType.CHECK_EXECUTED, f"{os.getpid()}-{i}")
"""


def _two_appenders(path: pathlib.Path, n: int, *, unlocked: bool) -> int:
    """Runs two appenders; returns how many unlocked ones stopped on a half-written last line."""
    start = time.time() + 1.0
    procs = [_child(_APPENDER, str(path), str(n), repr(start), "1" if unlocked else "0") for _ in range(2)]
    torn = 0
    for p in procs:
        _, err = p.communicate(timeout=300)
        if unlocked and p.returncode != 0 and "AuditLogUnreadable" in err:
            torn += 1  # without the lock, a writer read another's half-written line: a collision
            continue
        assert p.returncode == 0, err[-2000:]
    return torn


def test_t2_two_processes_extend_one_chain(tmp_path):
    log = tmp_path / "audit.jsonl"
    _two_appenders(log, 500, unlocked=False)
    assert AuditLog(log).verify_chain() == []
    assert len(list(AuditLog(log))) == 1000
    assert (tmp_path / "audit.jsonl.lock").exists(), "the lock is a separate file"


def test_t2_control_without_the_lock_the_chain_breaks(tmp_path):
    log = tmp_path / "audit.jsonl"
    torn = _two_appenders(log, 500, unlocked=True)
    broke = torn > 0 or AuditLog(log).verify_chain() != [] or len(list(AuditLog(log))) != 1000
    if not broke:
        pytest.fail("INCONCLUSIVE: with the lock removed the chain still held, so T2's pass shows nothing")


# --- T3 [W] -------------------------------------------------------------------------------

_READER = """
import sys
import beacon.provenance as P
log = P.AuditLog(sys.argv[1])
for _ in range(50):
    log.verify_chain()
    log.records_for("reader")
print("ok")
"""


@windows_only
def test_t3_a_reader_is_not_blocked_by_an_appender(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    log.append(EventType.CHECK_EXECUTED, "first")
    reader = _child(_READER, str(path))
    while reader.poll() is None:
        log.append(EventType.CHECK_EXECUTED, "writer")
    out, err = reader.communicate()
    assert reader.returncode == 0 and out.strip() == "ok", err[-2000:]
    assert log.verify_chain() == []


# --- T5 -----------------------------------------------------------------------------------

_HOLDER = """
import sys, time
with open(sys.argv[1], "rb"):
    print("held", flush=True)
    time.sleep(float(sys.argv[2]))
"""


@windows_only
def test_t5_replace_waits_for_a_real_open_handle(tmp_path):
    dest, tmp = tmp_path / "dest.json", tmp_path / "dest.json.tmp"
    dest.write_text("old", encoding="utf-8")
    tmp.write_text("new", encoding="utf-8")
    holder = _child(_HOLDER, str(dest), "1.0")
    assert holder.stdout.readline().strip() == "held"
    file_lock.replace_with_retry(tmp, dest)
    holder.communicate()
    assert dest.read_text(encoding="utf-8") == "new"


def test_t5_replace_retries_then_succeeds(tmp_path, monkeypatch):
    calls = []
    real = os.replace

    def flaky(a, b):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(13, "in use")
        real(a, b)

    monkeypatch.setattr(file_lock, "_windows", lambda: True)
    monkeypatch.setattr(file_lock.os, "replace", flaky)
    monkeypatch.setattr(file_lock, "REPLACE_POLL_SECONDS", 0.0)
    (tmp_path / "t").write_text("new", encoding="utf-8")
    file_lock.replace_with_retry(tmp_path / "t", tmp_path / "d")
    assert len(calls) == 3 and (tmp_path / "d").read_text(encoding="utf-8") == "new"


def test_t5_replace_never_released_raises_at_the_bound(tmp_path, monkeypatch):
    def never(a, b):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(file_lock, "_windows", lambda: True)
    monkeypatch.setattr(file_lock.os, "replace", never)
    monkeypatch.setattr(file_lock, "REPLACE_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(file_lock, "REPLACE_POLL_SECONDS", 0.01)
    with pytest.raises(file_lock.ReplaceBlocked) as ex:
        file_lock.replace_with_retry(tmp_path / "t", tmp_path / "d")
    assert str(tmp_path / "d") in str(ex.value)


def test_t5_posix_replace_is_plain_os_replace(tmp_path, monkeypatch):
    monkeypatch.setattr(file_lock, "_windows", lambda: False)

    def never(a, b):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(file_lock.os, "replace", never)
    with pytest.raises(PermissionError) as ex:
        file_lock.replace_with_retry(tmp_path / "t", tmp_path / "d")
    assert not isinstance(ex.value, file_lock.ReplaceBlocked), "POSIX does not retry"


# --- T10 ----------------------------------------------------------------------------------

def _shipped_modules():
    for path in sorted((SRC / "beacon").rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        if not any(rel == x or rel.startswith(x) for x in LEFT_OUT):
            yield rel, path


def test_t10_no_module_level_posix_only_import():
    found = []
    for rel, path in _shipped_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                names = [node.module.split(".")[0]]
            else:
                continue
            found += [f"{rel}:{node.lineno} {n}" for n in names if n in POSIX_ONLY]
    assert found == [], found


_IMPORTS = """
import json, sys
import beacon.cli, beacon.mcp_server
bad = sorted(f"{name}.{g}" for name, mod in list(sys.modules.items())
             if name.startswith("beacon") and mod is not None
             for g in ("fcntl", "msvcrt", "resource", "termios", "pwd", "grp") if g in vars(mod))
print(json.dumps(bad))
"""


def test_t10_cli_and_mcp_server_hold_no_posix_only_module():
    p = _child(_IMPORTS)
    out, err = p.communicate(timeout=120)
    assert p.returncode == 0, err[-2000:]
    assert json.loads(out) == []


# --- T11 ----------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["a", "w", "x"])
def test_t11_a_text_mode_needs_an_encoding(tmp_path, mode):
    path = tmp_path / "f"
    with pytest.raises(ValueError):
        pf.open_private(path, mode)
    assert not path.exists(), "nothing is created before the refusal"


@pytest.mark.parametrize("mode", ["ab", "wb", "xb"])
def test_t11_a_binary_mode_needs_none(tmp_path, mode):
    with pf.open_private(tmp_path / "f", mode) as fh:
        fh.write(b"z")


def test_t11_newline_writes_lf(tmp_path):
    with pf.open_private(tmp_path / "f", "w", encoding="utf-8", newline="\n") as fh:
        fh.write("a\nb\n")
    assert (tmp_path / "f").read_bytes() == b"a\nb\n"


# --- T12 [W] ------------------------------------------------------------------------------

_LOCKER = """
import sys, time
from beacon.file_lock import exclusive
with exclusive(sys.argv[1]):
    print("locked", flush=True)
    time.sleep(float(sys.argv[2]))
"""


@windows_only
def test_t12_a_lock_held_past_the_bound_raises_and_writes_nothing(tmp_path, monkeypatch):
    path = tmp_path / "audit.jsonl"
    locker = _child(_LOCKER, str(path) + ".lock", "5")
    assert locker.stdout.readline().strip() == "locked"
    monkeypatch.setattr(file_lock, "LOCK_WAIT_SECONDS", 0.5)
    with pytest.raises(file_lock.FileLockTimeout):
        AuditLog(path).append(EventType.CHECK_EXECUTED, "blocked")
    assert not path.exists() or path.read_bytes() == b""
    locker.communicate()


# --- C3: every text open in the shipped code names its encoding ----------------------------

_NOT_FILES = {"os", "gzip", "bz2", "tarfile", "zipfile", "io", "webbrowser", "sqlite3", "Image",
              "tempfile", "wave"}


def _mode(call: ast.Call, index: int) -> object:
    for k in call.keywords:
        if k.arg == "mode":
            return k.value.value if isinstance(k.value, ast.Constant) else None
    if len(call.args) > index and isinstance(call.args[index], ast.Constant):
        return call.args[index].value
    return "r" if len(call.args) <= index else None


def test_c3_every_text_open_names_an_encoding():
    """ruff's PLW1514 sees `Path(...).read_text()` but not `p.read_text()` on a variable;
    this walks every call. A mode it cannot read is reported, not passed."""
    found = []
    for rel, path in _shipped_modules():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            kw = {k.arg for k in node.keywords}
            f = node.func
            if isinstance(f, ast.Attribute) and f.attr in ("read_text", "write_text"):
                bad = "encoding" not in kw
            elif isinstance(f, ast.Attribute) and f.attr == "open" and not (
                    isinstance(f.value, ast.Name) and f.value.id in _NOT_FILES):
                mode = _mode(node, 0)
                bad = "encoding" not in kw and not (isinstance(mode, str) and "b" in mode)
            elif isinstance(f, ast.Name) and f.id == "open":
                mode = _mode(node, 1)
                bad = "encoding" not in kw and not (isinstance(mode, str) and "b" in mode)
            else:
                continue
            if bad:
                found.append(f"{rel}:{node.lineno}")
    assert found == [], found
