"""What a sandboxed PDF tool can do to the unsandboxed parent.

The sandbox stops a compromised poppler from reading the home folder, /Users, /Volumes and the
temp roots. An outside audit (Antigravity 4.1, reproduced on 8e8fcfa) found three ways around it:

  a. The tool may write anything in its own work folder, including a symbolic link to a file it
     is denied. The parent then read "its output" through the link, unsandboxed.
  b. The tool inherited the parent's whole environment, which can hold a CourtListener or model
     token.
  c. `_sandboxed_stdout` read the pipe before it started its timeout, so a tool that kept its
     output open and slept was never stopped (a sleeping tool uses no CPU, so RLIMIT_CPU did not
     end it either).

Every file and value here is planted; no real key or token is used. The "tool" is a system binary
(`ln`, `awk`, `tail`, `cat`) run under the real profile, standing in for a compromised poppler.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time

import pytest

from beacon import pdf_sandbox as S

macos = pytest.mark.skipif(sys.platform != "darwin", reason="the sandbox runs on macOS only")


def _can_make_a_link() -> bool:
    """Try to make a symbolic link in a new temp folder. A standard Windows account cannot
    (WinError 1314, "a required privilege is not held") unless Developer Mode is on."""
    with tempfile.TemporaryDirectory() as d:
        try:
            os.symlink(os.path.join(d, "target"), os.path.join(d, "link"))
        except OSError:
            return False
        return True


#: The two tests below plant the tool's link with os.symlink in the test itself, so they
#: need an account that may make one. On Windows 11 the release runs failed here with
#: WinError 1314 before the product code ran. The product's link refusal is still tested
#: wherever a link can be made.
needs_links = pytest.mark.skipif(not _can_make_a_link(), reason="this account cannot make a symbolic link")
PLANTED = "PLANTED-VALUE-NOT-A-REAL-TOKEN"


@pytest.fixture
def denied_file(monkeypatch, tmp_path):
    """A planted file in the home folder, which the sandbox denies. HOME is pointed at a new folder
    in macOS's per-user temp folder, so nothing is written in the real home. Off macOS, any file."""
    home = str(tmp_path)
    if sys.platform == "darwin":
        user_tmp = S._user_temp_dir()
        if not user_tmp:
            pytest.skip("no per-user temp folder")
        home = os.path.realpath(tempfile.mkdtemp(prefix="beacon-home-", dir=user_tmp))
        monkeypatch.setenv("HOME", home)
    path = os.path.join(home, "planted.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(PLANTED + "\n")
    yield path
    os.remove(path)
    if home != str(tmp_path):
        os.rmdir(home)


@pytest.fixture
def pdf(tmp_path):
    """Any bytes do: the stand-in tools never parse it."""
    p = tmp_path / "in.pdf"
    p.write_bytes(b"%PDF-1.4\n%planted\n")
    return str(p)


# --- a. output through a link --------------------------------------------------------------------

@macos
def test_the_tool_cannot_read_the_denied_file_itself(denied_file):
    # The control: the sandbox does deny the file, so a link is the only way the bytes come out.
    with S.workdir() as td:
        with pytest.raises(S.InstrumentError):
            S.run("/bin/cat", [denied_file], td)


@macos
def test_a_link_the_tool_makes_to_a_denied_file_is_refused(denied_file):
    with S.workdir() as td:
        S.run("/bin/ln", ["-s", denied_file, "out.txt"], td)   # the sandbox lets the tool make it
        assert os.path.islink(os.path.join(td, "out.txt"))
        with pytest.raises(S.InstrumentError, match="link"):
            S.read_output(td, "out.txt")


@macos
def test_a_linked_folder_is_refused_too(denied_file):
    with S.workdir() as td:
        S.run("/bin/ln", ["-s", os.path.dirname(denied_file), "r"], td)
        with pytest.raises(S.InstrumentError, match="link"):
            S.read_output(td, os.path.join("r", "planted.txt"))


@macos
def test_a_regular_output_is_read_as_before():
    with S.workdir() as td:
        S.run("/usr/bin/awk", ['BEGIN { printf "ordinary output" > "out.txt" }'], td)
        assert S.read_output(td, "out.txt") == b"ordinary output"


@needs_links
def test_tool_output_refuses_a_link(monkeypatch, tmp_path, pdf, denied_file):
    # tool_output itself, with the tool replaced by one that leaves a link as its output.
    td = str(tmp_path / "w")
    os.mkdir(td)
    monkeypatch.setattr(S, "tool", lambda name: "/bin/false")
    monkeypatch.setattr(S, "run", lambda exe, args, workdir, **kw: os.symlink(denied_file, os.path.join(workdir, args[-1])))
    with pytest.raises(S.InstrumentError, match="link"):
        S.tool_output("pdftotext", ["-q"], pdf, "out.txt", td)


def test_tool_output_still_says_when_there_is_no_output(monkeypatch, tmp_path, pdf):
    td = str(tmp_path / "w")
    os.mkdir(td)
    monkeypatch.setattr(S, "tool", lambda name: "/bin/false")
    monkeypatch.setattr(S, "run", lambda *a, **k: None)
    with pytest.raises(S.InstrumentError, match="pdftotext: no output file"):
        S.tool_output("pdftotext", ["-q"], pdf, "out.txt", td)


@needs_links
def test_a_chunk_that_is_a_link_is_never_moved(monkeypatch, tmp_path, pdf, denied_file):
    C = pytest.importorskip("beacon.production.chunked")   # the release leaves beacon.production out
    monkeypatch.setattr(S, "qpdf_tool", lambda: "/bin/false")
    monkeypatch.setattr(S, "run", lambda exe, args, workdir, **kw: os.symlink(denied_file, os.path.join(workdir, args[-1])))
    monkeypatch.setattr(S, "workdir", lambda: tempfile.TemporaryDirectory(dir=str(tmp_path)))
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(S.InstrumentError, match="link"):
        C._split(pdf, [(1, 1)], str(out))
    assert os.listdir(out) == []


# --- b. the environment --------------------------------------------------------------------------

@macos
def test_run_does_not_hand_the_tool_the_parent_environment(monkeypatch):
    monkeypatch.setenv("COURTLISTENER_API_TOKEN", PLANTED)
    with S.workdir() as td:
        S.run("/usr/bin/awk", ['BEGIN { printf "%s|%s", ENVIRON["COURTLISTENER_API_TOKEN"], ENVIRON["HOME"] > "env.txt" }'], td)
        token, home = S.read_output(td, "env.txt").decode().split("|")
    assert token == ""
    assert home == os.path.realpath(td)   # the control: the tool does get an environment


@macos
def test_sandboxed_stdout_does_not_hand_the_tool_the_parent_environment(monkeypatch, pdf):
    monkeypatch.setenv("ANTHROPIC_API_KEY", PLANTED)
    with S.workdir() as td:
        out = S._sandboxed_stdout("/usr/bin/awk", "awk",
                                  ['BEGIN { printf "%s|%s", ENVIRON["ANTHROPIC_API_KEY"], ENVIRON["PATH"] }'],
                                  pdf, td, cap=1 << 10)
    assert out == b"|/usr/bin:/bin"


# --- c. the timeout ------------------------------------------------------------------------------

def _within(seconds, fn):
    """fn's result or error, or "hung" after `seconds`; a hung call's process group is killed."""
    started = []
    real = subprocess.Popen

    def popen(*a, **k):
        p = real(*a, **k)
        started.append(p)
        return p
    box = {}

    def call():
        try:
            box["value"] = fn()
        except Exception as e:  # noqa: BLE001 - the test reads it
            box["value"] = e
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(S.subprocess, "Popen", popen)
        t = threading.Thread(target=call, daemon=True)
        t0 = time.monotonic()
        t.start()
        t.join(seconds)
        if t.is_alive():
            for p in started:
                os.killpg(p.pid, 9)
            t.join(5)
            return "hung", time.monotonic() - t0
    return box["value"], time.monotonic() - t0


@macos
def test_a_tool_that_keeps_its_output_open_is_stopped_at_the_timeout(pdf):
    with S.workdir() as td:
        got, took = _within(15, lambda: S._sandboxed_stdout("/usr/bin/tail", "tail", ["-f"], pdf, td,
                                                            cap=1 << 10, timeout=1))
    assert got != "hung", "the timeout did not fire"
    assert isinstance(got, S.InstrumentError) and "timeout" in str(got)
    assert took < 10


@macos
def test_a_tool_that_finishes_is_read_as_before(pdf):
    with S.workdir() as td:
        got, took = _within(15, lambda: S._sandboxed_stdout("/bin/echo", "echo", ["ok"], pdf, td,
                                                            cap=1 << 10, timeout=5))
    assert got == b"ok " + os.path.join(os.path.realpath(td), "input.pdf").encode() + b"\n"


@macos
def test_output_over_the_cap_still_fails_as_over_the_cap(pdf):
    with S.workdir() as td:
        got, _ = _within(15, lambda: S._sandboxed_stdout(
            "/usr/bin/awk", "awk", ['BEGIN { for (i = 0; i < 5000; i++) print "xxxxxxxxxx" }'],
            pdf, td, cap=1 << 10, timeout=5))
    assert isinstance(got, S.InstrumentError) and "cap" in str(got)
