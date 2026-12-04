"""The suite opens no network connection.

A test that reached the live CourtListener service hung a full run for six hours on 2026-10-16,
and its calls spent quota nobody counted. Every connect and name lookup to anything but this
machine is recorded here, and the session fails if any was attempted. Recording, not only
raising: the code under test catches connection errors, so a raised error alone would be
swallowed and the run would look clean.

Limits: this covers the pytest process only. A subprocess or a worker process is not guarded.
"""

from __future__ import annotations

import os
import socket

import pytest

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", ""}
ATTEMPTS: list[str] = []
_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_real_getaddrinfo = socket.getaddrinfo


class NetworkBlocked(OSError):
    pass


def _is_local(sock: socket.socket, address) -> bool:
    if sock.family == getattr(socket, "AF_UNIX", None):
        return True
    host = address[0] if isinstance(address, tuple) else address
    return str(host) in _LOCAL_HOSTS or str(host).startswith("127.")


def _blocked(what: str):
    ATTEMPTS.append(what)
    return NetworkBlocked(f"the test suite opens no network connection: {what}")


def _connect(self, address):
    if not _is_local(self, address):
        raise _blocked(f"connect {address!r}")
    return _real_connect(self, address)


def _connect_ex(self, address):
    if not _is_local(self, address):
        raise _blocked(f"connect {address!r}")
    return _real_connect_ex(self, address)


def _getaddrinfo(host, *args, **kwargs):
    h = host.decode() if isinstance(host, bytes) else host
    if h is not None and str(h) not in _LOCAL_HOSTS and not str(h).startswith("127."):
        raise _blocked(f"name lookup {h!r}")
    return _real_getaddrinfo(host, *args, **kwargs)


socket.socket.connect = _connect
socket.socket.connect_ex = _connect_ex
socket.getaddrinfo = _getaddrinfo


def allow_socketpair(monkeypatch) -> None:
    """Let `socket.socketpair()` through a test's own refusing connect guard, and only it.

    On Windows CPython builds socketpair from a TCP connect to 127.0.0.1 (the fallback
    in socket.py), and asyncio calls it for its event loop's self-pipe, so a guard on
    `socket.socket.connect` refused the loop itself (Windows run 2). During the
    socketpair call only, connect is this file's session guard, which still refuses
    anything not local; every other connect, loopback included, still reaches the
    test's guard. Call it after the test installs its guard.
    """
    real_pair = socket.socketpair

    def socketpair(*args, **kwargs):
        guard = socket.socket.connect
        socket.socket.connect = _connect
        try:
            return real_pair(*args, **kwargs)
        finally:
            socket.socket.connect = guard

    monkeypatch.setattr(socket, "socketpair", socketpair)


@pytest.fixture(autouse=True)
def _call_log_in_a_temporary_directory(tmp_path, monkeypatch):
    """No test run writes call records into the repository.

    Every tool call now writes one record. The service reads `BEACON_CALL_LOG`
    at each write, so pointing it at this test's temporary folder keeps the
    tree clean (and keeps tests from sharing a file).
    """
    monkeypatch.setenv("BEACON_CALL_LOG", str(tmp_path / "beacon-call-log"))


@pytest.fixture(autouse=True)
def _user_settings_in_a_temporary_directory(tmp_path, monkeypatch):
    """No test reads or writes the developer's own veriph.ai settings (W-TOKEN).

    `veriph-ai token` saves a token and a lookups answer that the CLI, doctor and the MCP
    server read when the environment is silent, and the MCP server's default audit log is
    in the per-user data folder. A saved "lookups on" would otherwise turn the network on
    in tests that expect it off. A test that sets these itself overrides this.
    """
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "user-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "user-data"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user-localappdata"))


#: The folder the run started in. `check` writes its audit log in the folder it runs in, so a test
#: that runs it without changing into its own folder leaves the log here.
_START_DIR = os.getcwd()
_AUDIT_FILES = ("beacon-audit.jsonl", "beacon-audit.jsonl.lock")


@pytest.fixture(autouse=True)
def _no_audit_log_left_in_the_start_folder():
    """A test that creates the audit log in the folder the run started in fails, by name.

    Before this, one test ran `check` there and every full run left the log and its lock in
    the tree root. Only creation is counted, so a log already there before a test blames no one.
    """
    before = {n for n in _AUDIT_FILES if os.path.exists(os.path.join(_START_DIR, n))}
    yield
    made = [n for n in _AUDIT_FILES
            if n not in before and os.path.exists(os.path.join(_START_DIR, n))]
    if made:
        pytest.fail(f"left {made} in {_START_DIR}; run the command in tmp_path (monkeypatch.chdir)")


_SYMLINK_PROBE: list[str | None] = []


def _symlinks_refused() -> str | None:
    """Why this account cannot create symlinks, or None when it can. Measured once per run.

    Windows lets a user create a symlink only with a privilege (an elevated shell, or Developer
    Mode); without it the call fails with WinError 1314. The probe makes a file link and a folder
    link in a new temp folder, so the answer is measured, not assumed from the platform.
    """
    if not _SYMLINK_PROBE:
        import tempfile

        why = None
        with tempfile.TemporaryDirectory(prefix="beacon-symlink-probe-") as d:
            target = os.path.join(d, "target")
            os.mkdir(target)
            try:
                os.symlink(target, os.path.join(d, "folder-link"), target_is_directory=True)
                os.symlink(os.path.join(target, "f"), os.path.join(d, "file-link"))
            except OSError as e:
                why = f"this account cannot create symlinks ({type(e).__name__}: {e})"
        _SYMLINK_PROBE.append(why)
    return _SYMLINK_PROBE[0]


@pytest.fixture
def symlinks_allowed():
    """Skips a test that creates symlinks when the probe finds this account cannot, naming why."""
    why = _symlinks_refused()
    if why is not None:
        pytest.skip(why)


def pytest_sessionfinish(session, exitstatus):
    if ATTEMPTS:
        session.config.pluginmanager.get_plugin("terminalreporter").write_line(
            f"NETWORK: {len(ATTEMPTS)} connection attempt(s) blocked: {sorted(set(ATTEMPTS))[:5]}", red=True)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
