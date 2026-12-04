"""The positive control for tests/conftest.py: the guard must fire, and must record."""

from __future__ import annotations

import socket

import pytest

import conftest


def test_a_connection_to_another_host_is_blocked_and_recorded():
    before = len(conftest.ATTEMPTS)
    with pytest.raises(conftest.NetworkBlocked):
        socket.create_connection(("192.0.2.1", 443), timeout=1)   # TEST-NET-1: routes nowhere
    assert len(conftest.ATTEMPTS) == before + 1
    del conftest.ATTEMPTS[before:]   # the control's own attempt must not fail the session


def test_a_caught_attempt_is_still_recorded():
    before = len(conftest.ATTEMPTS)
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.connect(("192.0.2.1", 443))
    except OSError:
        pass   # the shape of the code under test: it catches and moves on
    finally:
        s.close()
    assert len(conftest.ATTEMPTS) == before + 1
    del conftest.ATTEMPTS[before:]



def test_a_name_lookup_is_blocked_and_recorded():
    """A lookup is a packet to a resolver, and it comes before any connect."""
    before = len(conftest.ATTEMPTS)
    with pytest.raises(conftest.NetworkBlocked):
        socket.getaddrinfo("beacon-suite-check.invalid", 443)   # .invalid never resolves (RFC 6761)
    assert conftest.ATTEMPTS[before:] == ["name lookup 'beacon-suite-check.invalid'"]
    del conftest.ATTEMPTS[before:]


def test_loopback_and_unix_sockets_are_allowed():
    a, b = socket.socketpair()
    a.close(), b.close()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    c = socket.create_connection(srv.getsockname(), timeout=1)
    c.close(), srv.close()


def test_a_caught_attempt_fails_the_session(tmp_path):
    """The record is only a control if the run's exit status carries it."""
    import shutil
    import subprocess
    import sys
    from pathlib import Path

    shutil.copy(Path(conftest.__file__), tmp_path / "conftest.py")
    (tmp_path / "test_reach.py").write_text(
        "import socket\n"
        "def test_reach():\n"
        "    try:\n"
        "        socket.create_connection(('192.0.2.1', 443), timeout=1)\n"
        "    except OSError:\n"
        "        pass\n")
    (tmp_path / "test_quiet.py").write_text("def test_quiet():\n    pass\n")
    run = lambda *names: subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *names],
        cwd=tmp_path, capture_output=True, text=True, timeout=120)
    reach = run("test_reach.py")
    assert reach.returncode == 1 and "NETWORK: 1 connection attempt(s) blocked" in reach.stdout, reach.stdout
    quiet = run("test_quiet.py")
    assert quiet.returncode == 0 and "NETWORK" not in quiet.stdout, quiet.stdout
