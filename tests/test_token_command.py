"""Addendum W-TOKEN v3: `veriph-ai token`, the saved token and lookups answer, and the MCP
server's audit-log default. Measured on macOS; the ACL case runs on Windows only.

Numbers in the test names follow the addendum's test list.
"""

from __future__ import annotations

import asyncio
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from beacon import cli, netpolicy, token_command
from beacon import user_settings as us
from sddl_sids import trustees

DUMMY = "dummytok-7Hq2xP9wLm4Zr8Vn"
posix_only = pytest.mark.skipif(os.name == "nt", reason="pty and POSIX modes; Windows has K2's ACL test")
windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows ACL; tested on Windows")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A fresh user: no token in the environment, no BEACON_NETWORK, private folders."""
    h = tmp_path / "home"
    h.mkdir()
    for k in ("COURTLISTENER_API_TOKEN", "BEACON_NETWORK", "BEACON_AUDIT_LOG"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(h / "cfg"))
    monkeypatch.setenv("XDG_DATA_HOME", str(h / "data"))
    monkeypatch.setenv("LOCALAPPDATA", str(h / "lad"))
    return h


def _child_env(home: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if k not in ("COURTLISTENER_API_TOKEN", "BEACON_NETWORK", "BEACON_AUDIT_LOG")}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / "cfg"), XDG_DATA_HOME=str(home / "data"),
               LOCALAPPDATA=str(home / "lad"), **extra)
    return env


def _interactive(monkeypatch, token: str, answer: str | None):
    monkeypatch.setattr(us, "stdin_is_terminal", lambda: True)
    monkeypatch.setattr(token_command.getpass, "getpass", lambda prompt: token)

    def fake_input(prompt):
        if answer is None:
            raise EOFError
        return answer

    monkeypatch.setattr("builtins.input", fake_input)


def _args(**kw):
    base = {"lookups": None, "remove": False, "status": False}
    base.update(kw)
    return SimpleNamespace(**base)


# --- 1 and 2: a pseudo-terminal, end to end (POSIX) -----------------------------------------

def _pty(cmd: list[str], env: dict[str, str], script: list[tuple[bytes, bytes]]) -> tuple[int, bytes]:
    """Run `cmd` on a pseudo-terminal; for each (prompt, reply), wait for the prompt, then
    type the reply. getpass flushes typed-ahead input, so a reply sent early is lost.
    The child is killed after 20 seconds, and the test then fails on its exit code."""
    import pty
    import select
    import signal
    import time

    pid, fd = pty.fork()
    if pid == 0:  # pragma: no cover - the child
        os.execve(cmd[0], cmd, env)
    out, steps, deadline = b"", list(script), time.monotonic() + 20
    while time.monotonic() < deadline:
        if steps and steps[0][0] in out:
            os.write(fd, steps.pop(0)[1])
            out += b"\x00"  # mark the reply point so the same prompt is not matched twice
        r, _, _ = select.select([fd], [], [], 0.2)
        if not r:
            continue
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        out += chunk
    else:
        os.kill(pid, signal.SIGKILL)
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status), out


def _pty_run(argv: list[str], env: dict[str, str], script: list[tuple[bytes, bytes]]):
    return _pty([sys.executable, "-B", "-m", "beacon.cli", *argv], env, script)


@posix_only
def test_1_2_a_token_saved_at_the_prompt_is_used_and_never_echoed(home):
    code, transcript = _pty_run(["token"], _child_env(home),
                                [(b"CourtListener token: ", (DUMMY + "\n").encode()), (b"[y/N] ", b"y\n")])
    assert code == 0, transcript
    assert DUMMY.encode() not in transcript, "the token was echoed"
    assert b"Saved. veriph-ai will use this token for lookups." in transcript
    assert b"Lookups are on." in transcript
    p = home / "cfg" / "veriph-ai" / "courtlistener-token"
    assert p.read_text(encoding="utf-8").strip() == DUMMY
    # Read back by the shared resolver (the one check, doctor and the MCP server use).
    env = _child_env(home)
    probe = subprocess.run([sys.executable, "-B", "-c",
                            "from beacon import user_settings as u; t=u.resolve_token();"
                            f"print(t.source, t.value == {DUMMY!r}, u.resolve_lookups())"],
                           env=env, capture_output=True, text=True, encoding="utf-8")
    assert probe.stdout.split() == ["saved", "True", "(True,", "'saved')"], probe.stdout + probe.stderr


@posix_only
def test_2_control_a_prompt_with_echo_shows_the_token(home):
    """Control for test 1's no-echo check: the same pty, with the token typed at `input()`
    (which echoes), shows it in the transcript."""
    _, transcript = _pty([sys.executable, "-B", "-c", "input('x: ')"], _child_env(home),
                         [(b"x: ", (DUMMY + "\n").encode())])
    assert DUMMY.encode() in transcript


# --- 3: not a terminal ---------------------------------------------------------------------

@pytest.mark.parametrize("argv", [["token"], ["token", "--lookups", "on"], ["token", "--lookups", "off"]])
def test_3_a_stdin_that_is_not_a_terminal_is_refused_and_nothing_is_written(home, argv):
    p = subprocess.run([sys.executable, "-B", "-m", "beacon.cli", *argv], input=DUMMY + "\ny\n",
                       env=_child_env(home), capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 2
    assert p.stderr.strip() == token_command.NOT_A_TERMINAL
    assert not (home / "cfg").exists() and not (home / "lad").exists()
    assert DUMMY not in p.stdout + p.stderr


def test_3_status_runs_without_a_terminal_and_prints_no_part_of_the_token(home):
    """--status changes nothing and reads no token from the user, so an assistant may run
    it to check setup. Its output names sources only."""
    env = _child_env(home)
    probe = subprocess.run([sys.executable, "-B", "-c",
                            f"from beacon import user_settings as u; u.save_token({DUMMY!r}); u.save_lookups(True)"],
                           env=env, capture_output=True, text=True, encoding="utf-8")
    assert probe.returncode == 0, probe.stderr
    p = subprocess.run([sys.executable, "-B", "-m", "beacon.cli", "token", "--status"], input="",
                       env=env, capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr
    out = p.stdout + p.stderr
    assert "(saved by veriph-ai token, " in out and "lookups: on (saved by veriph-ai token)" in out
    pieces = {DUMMY[i:i + 4] for i in range(len(DUMMY) - 3)}
    assert not [x for x in pieces if x in out], "a part of the token was printed"
    # Control: the same check finds a 4-character piece when one is planted.
    assert [x for x in pieces if x in out + DUMMY[-4:]], "the check cannot see a piece of the token"


def test_3_remove_runs_without_a_terminal(home):
    env = _child_env(home)
    subprocess.run([sys.executable, "-B", "-c",
                    f"from beacon import user_settings as u; u.save_token({DUMMY!r})"], env=env, check=True)
    p = subprocess.run([sys.executable, "-B", "-m", "beacon.cli", "token", "--remove"], input="",
                       env=env, capture_output=True, text=True, encoding="utf-8")
    assert (p.returncode, p.stdout.strip()) == (0, token_command.REMOVED), p.stderr
    assert not (home / "cfg" / "veriph-ai" / "courtlistener-token").exists()
    assert DUMMY not in p.stdout + p.stderr


# --- 4: modes at creation ------------------------------------------------------------------

@posix_only
def test_4_files_are_created_0600_in_a_0700_folder_and_never_chmod_ed(home, monkeypatch):
    opened, chmods = [], []
    real_open, real_chmod = os.open, os.chmod
    monkeypatch.setattr(os, "open", lambda p, flags, mode=0o777, **kw: (opened.append((str(p), mode)),
                                                                        real_open(p, flags, mode, **kw))[1])
    monkeypatch.setattr(os, "chmod", lambda p, m, **kw: (chmods.append(str(p)), real_chmod(p, m, **kw))[1])
    us.save_token(DUMMY)
    us.save_lookups(False)
    assert opened and all(mode == 0o600 for _, mode in opened), opened
    assert not any(c.endswith(("courtlistener-token", "settings.json")) for c in chmods), chmods
    d = home / "cfg" / "veriph-ai"
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    for name in ("courtlistener-token", "settings.json"):
        assert stat.S_IMODE((d / name).stat().st_mode) == 0o600


@posix_only
def test_4_a_looser_folder_or_file_is_tightened_and_doctor_says_so(home):
    us.save_token(DUMMY)
    d = home / "cfg" / "veriph-ai"
    os.chmod(d, 0o755)
    os.chmod(d / "courtlistener-token", 0o644)
    notes = us.tighten_existing()
    assert len(notes) == 2 and all(n.startswith("tightened ") for n in notes)
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    assert stat.S_IMODE((d / "courtlistener-token").stat().st_mode) == 0o600


# --- 5: precedence and doctor's sentences, verbatim ------------------------------------------

def test_5_token_precedence_and_sentences(home, monkeypatch):
    assert us.token_sentence() == "not set: run veriph-ai token in a terminal window of your own"
    path = us.save_token(DUMMY)
    t = us.resolve_token()
    assert (t.value, t.source) == (DUMMY, "saved")
    assert us.token_sentence(t) == f"(saved by veriph-ai token, {path})"
    monkeypatch.setenv("COURTLISTENER_API_TOKEN", "fromenv")
    t = us.resolve_token()
    assert (t.value, t.source) == ("fromenv", "environment")
    assert us.token_sentence(t) == (f"(from the environment; a saved token at {path} is not used "
                                    "while the variable is set)")
    us.remove_token()
    assert us.token_sentence() == "(from the environment)"
    monkeypatch.setenv("COURTLISTENER_API_TOKEN", "")
    us.save_token(DUMMY)
    assert us.resolve_token().source == "saved", "an empty variable counts as unset"


def test_5_lookups_precedence_and_sentences(home, monkeypatch):
    assert us.resolve_lookups() == (False, "default")
    assert us.lookups_sentence() == "lookups: off (the default)"
    us.save_lookups(True)
    assert us.lookups_sentence() == "lookups: on (saved by veriph-ai token)"
    assert netpolicy.lookups_enabled() is True
    assert netpolicy.network_enabled() is False, "the saved answer turns on lookups only"
    monkeypatch.setenv("BEACON_NETWORK", "off")
    assert netpolicy.lookups_enabled() is False
    assert us.lookups_sentence() == "lookups: off (from BEACON_NETWORK; the saved answer on is not used while it is set)"
    us.save_lookups(False)
    monkeypatch.setenv("BEACON_NETWORK", "on")
    assert netpolicy.lookups_enabled() is True and netpolicy.network_enabled() is True
    assert us.lookups_sentence() == "lookups: on (from BEACON_NETWORK; the saved answer off is not used while it is set)"
    monkeypatch.delenv("BEACON_NETWORK")
    assert us.lookups_sentence() == "lookups: off (saved by veriph-ai token)"
    us.settings_path().unlink()
    monkeypatch.setenv("BEACON_NETWORK", "on")
    assert us.lookups_sentence() == "lookups: on (from BEACON_NETWORK)"
    monkeypatch.setenv("BEACON_NETWORK", "On")
    with pytest.raises(netpolicy.NetworkSettingInvalid):
        netpolicy.network_enabled()
    with pytest.raises(netpolicy.NetworkSettingInvalid):
        netpolicy.lookups_enabled()


def test_5_doctor_prints_the_token_and_lookups_sources(home, monkeypatch, capsys):
    us.save_token(DUMMY)
    us.save_lookups(False)
    asyncio.run(cli.doctor())
    out = capsys.readouterr().out
    path = us.token_path()
    assert f"COURTLISTENER_API_TOKEN: not checked: BEACON_NETWORK is off (saved by veriph-ai token, {path})" in out
    assert "lookups: off (saved by veriph-ai token)" in out
    assert "Run veriph-ai token in a terminal window of your own" in out
    assert "export COURTLISTENER_API_TOKEN" not in out
    assert DUMMY not in out


# --- 5b: the lookups question ----------------------------------------------------------------

@pytest.mark.parametrize("answer,on", [("", False), (None, False), ("n", False), ("maybe", False),
                                       ("no", False), ("y", True), ("YES", True), (" Yes ", True)])
def test_5b_the_question_defaults_to_no(home, monkeypatch, capsys, answer, on):
    _interactive(monkeypatch, DUMMY, answer)
    assert token_command.run(_args()) == 0
    out = capsys.readouterr().out
    assert us.saved_lookups() is on
    assert (token_command.ON if on else token_command.OFF) in out


def test_5b_lookups_off_holds_for_the_next_call_without_a_restart(home, monkeypatch, capsys):
    monkeypatch.setattr(us, "stdin_is_terminal", lambda: True)
    assert token_command.run(_args(lookups="on")) == 0
    assert netpolicy.lookups_enabled() is True
    assert token_command.run(_args(lookups="off")) == 0
    assert netpolicy.lookups_enabled() is False
    out = capsys.readouterr().out
    assert out.splitlines() == [token_command.ON, token_command.OFF]
    assert not us.token_path().exists(), "--lookups needs no token"


def test_5b_a_check_after_lookups_off_sends_nothing(home, monkeypatch, tmp_path, capsys):
    import conftest

    monkeypatch.setattr(us, "stdin_is_terminal", lambda: True)
    us.save_token(DUMMY)
    token_command.run(_args(lookups="off"))
    doc = tmp_path / "b.txt"
    doc.write_text("Brown v. Board of Education, 347 U.S. 483 (1954).\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    capsys.readouterr()  # drop the --lookups off message, which names the same step
    before = len(conftest.ATTEMPTS)
    asyncio.run(cli.check(doc, None, None))
    assert len(conftest.ATTEMPTS) == before
    out = capsys.readouterr().out
    assert "veriph-ai token --lookups on" in out, "the user is not told how to turn lookups on"


def test_a26_the_not_checked_reason_names_the_token_command_first():
    """Ruled 2026-12-01: the reason a user reads names the step the install
    page teaches, then the variable."""
    r = netpolicy.NETWORK_OFF
    assert r.startswith("NOT CHECKED: lookups are off; run veriph-ai token --lookups on")
    assert "BEACON_NETWORK=on" in r
    assert r.index("veriph-ai token --lookups on") < r.index("BEACON_NETWORK=on")


# --- the stored answer enables CourtListener lookups ONLY (W-TOKEN v4, K3) ---------------

def test_saved_lookups_on_never_lets_a_model_send(home, monkeypatch):
    """Stored lookups on, a cloud model configured with a key, BEACON_NETWORK unset:
    no model request is attempted, and the model check says why."""
    import conftest
    from beacon.verifier.base import AnthropicVerifier, ModelTier

    us.save_lookups(True)
    monkeypatch.setenv("BEACON_CLOUD_MODEL", "anthropic")
    monkeypatch.setenv("BEACON_VERIFIER_API_KEY", "dummy")
    v = AnthropicVerifier(tier=ModelTier.REASONING)
    before = len(conftest.ATTEMPTS)
    with pytest.raises(RuntimeError) as exc:
        v._get_client()
    assert str(exc.value) == netpolicy.MODEL_NETWORK_OFF
    assert v.credential_missing() == "BEACON_NETWORK"
    assert len(conftest.ATTEMPTS) == before
    # Control: the same verifier builds its client once BEACON_NETWORK=on.
    monkeypatch.setenv("BEACON_NETWORK", "on")
    assert v._get_client() is not None


def test_saved_lookups_on_does_send_a_courtlistener_lookup(home, monkeypatch):
    """The other direction: with BEACON_NETWORK unset, the stored answer on lets a
    CourtListener request go (to a recording transport), and off stops it."""
    import httpx

    from beacon.groundtruth.courtlistener import CourtListenerSource, GroundTruthUnavailable

    seen = []
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: seen.append(r) or httpx.Response(200, json={"results": []})))
    src = CourtListenerSource(client=client, min_interval=0.0)
    us.save_lookups(True)
    asyncio.run(src._request("GET", "https://www.courtlistener.com/x"))
    assert len(seen) == 1
    us.save_lookups(False)
    with pytest.raises(GroundTruthUnavailable):
        asyncio.run(src._request("GET", "https://www.courtlistener.com/x"))
    assert len(seen) == 1


def _stub_doctor_lookups(monkeypatch):
    """doctor sends two lookups when lookups are on: the token probe and the existence
    probe. No test may reach CourtListener, so both are replaced here."""
    async def probe(token):
        return False, "not checked: stubbed in this test"

    class _Source:
        async def resolve(self, citation):
            return cli.Resolution(found=False, unavailable_reason="stubbed in this test")

    monkeypatch.setattr(cli, "_probe_courtlistener", probe)
    monkeypatch.setattr(cli, "shipped_source", lambda api_token=None: (_Source(), {}))


def test_doctor_shows_lookups_and_model_sending_separately(home, monkeypatch, capsys):
    import conftest

    _stub_doctor_lookups(monkeypatch)
    before = len(conftest.ATTEMPTS)
    us.save_lookups(True)
    asyncio.run(cli.doctor())
    out = capsys.readouterr().out
    assert "lookups: on (saved by veriph-ai token)" in out
    # W-TOKEN v4's wording, verbatim
    assert ("model sending: off: BEACON_NETWORK is not set; a saved lookups answer does not "
            "turn on model sending") in out
    monkeypatch.setenv("BEACON_NETWORK", "off")
    asyncio.run(cli.doctor())
    assert "model sending: off (from BEACON_NETWORK)" in capsys.readouterr().out
    assert len(conftest.ATTEMPTS) == before, "doctor reached the network"


# --- 5c: the MCP server with an empty environment ---------------------------------------------

def test_5c_the_mcp_server_uses_the_saved_token_and_its_audit_default(home, monkeypatch):
    from beacon import mcp_server as m

    seen = []
    real = m.shipped_source
    monkeypatch.setattr(m, "shipped_source", lambda api_token: (seen.append(api_token), real(api_token=None))[1])
    us.save_token(DUMMY)
    us.save_lookups(True)
    _gate, audit = m.build_gate(verifier=None)
    assert seen == [DUMMY]
    assert netpolicy.lookups_enabled() is True
    # The data folder is LOCALAPPDATA on Windows, XDG_DATA_HOME elsewhere (K7b).
    assert audit.path == home / ("lad" if os.name == "nt" else "data") / "veriph-ai" / "audit.jsonl"


def test_5c_a_token_saved_after_the_server_started_is_picked_up(home, monkeypatch):
    from beacon import mcp_server as m

    seen = []
    real = m.shipped_source
    monkeypatch.setattr(m, "shipped_source", lambda api_token: (seen.append(api_token), real(api_token=None))[1])
    monkeypatch.setattr(m, "_gate", None)
    monkeypatch.setattr(m, "_audit", None)
    first = m._get_gate()
    assert seen == [None]
    assert m._get_gate() is first, "no token yet: no rebuild"
    us.save_token(DUMMY)
    second = m._get_gate()
    assert seen == [None, DUMMY] and second is not first
    assert m._get_audit().path == home / ("lad" if os.name == "nt" else "data") / "veriph-ai" / "audit.jsonl"


def test_k7_the_audit_variable_still_wins_for_the_mcp_server(home, monkeypatch, tmp_path):
    from beacon import mcp_server as m

    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "mine.jsonl"))
    assert m._audit_log_path() == str(tmp_path / "mine.jsonl")


def test_doctor_names_an_old_audit_log_it_still_reads(home, monkeypatch, tmp_path, capsys):
    """Product name part E: through 1.2 an existing beacon-audit.jsonl is still the default,
    and doctor says so once."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "beacon-audit.jsonl").write_text("", encoding="utf-8")
    asyncio.run(cli.doctor())
    out = capsys.readouterr().out
    assert "beacon-audit.jsonl (the default)" in out
    notes = [ln for ln in out.splitlines() if "reading the old name" in ln]
    assert len(notes) == 1 and notes[0].startswith(f"[{cli.WARN}] audit log: reading the old name"), notes
    assert not (tmp_path / "veriph-ai-audit.jsonl").exists()


def test_k7a_doctor_prints_both_audit_paths_with_sources(home, monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    asyncio.run(cli.doctor())
    out = capsys.readouterr().out
    assert f"audit log (veriph-ai check, run here): {tmp_path / 'veriph-ai-audit.jsonl'} (the default)" in out \
        or f"audit log (veriph-ai check, run here): {os.path.abspath('veriph-ai-audit.jsonl')} (the default)" in out
    # The data folder is LOCALAPPDATA on Windows, XDG_DATA_HOME elsewhere (K7b).
    data = home / ("lad" if os.name == "nt" else "data")
    assert f"audit log (MCP server): {data / 'veriph-ai' / 'audit.jsonl'} (the default)" in out
    assert not data.exists(), "doctor creates nothing to print the paths"
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "x.jsonl"))
    asyncio.run(cli.doctor())
    out = capsys.readouterr().out
    assert f"audit log (MCP server): {tmp_path / 'x.jsonl'} (from BEACON_AUDIT_LOG)" in out


def test_every_test_has_its_own_settings_and_data_folders(tmp_path):
    """conftest points the settings and data folders into the test's own folder, so a
    developer's saved token or lookups answer never reaches a test."""
    assert str(us.settings_dir()).startswith(str(tmp_path))
    assert str(us.data_dir()).startswith(str(tmp_path))


# --- K7b: the documented folder strings ----------------------------------------------------

@pytest.mark.skipif(os.name == "nt", reason="pins the POSIX path strings; Windows writes them with backslashes")
def test_k7b_folders_posix(monkeypatch):
    monkeypatch.setattr(us, "_windows", lambda: False)
    monkeypatch.setenv("HOME", "/h/ann")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    assert str(us.settings_dir()) == "/h/ann/.config/veriph-ai"
    assert str(us.data_dir()) == "/h/ann/.local/share/veriph-ai"
    assert str(us.token_path()) == "/h/ann/.config/veriph-ai/courtlistener-token"
    assert str(us.settings_path()) == "/h/ann/.config/veriph-ai/settings.json"
    assert str(us.mcp_audit_default()) == "/h/ann/.local/share/veriph-ai/audit.jsonl"
    monkeypatch.setenv("XDG_CONFIG_HOME", "/x/cfg")
    monkeypatch.setenv("XDG_DATA_HOME", "/x/data")
    assert str(us.settings_dir()) == "/x/cfg/veriph-ai"
    assert str(us.data_dir()) == "/x/data/veriph-ai"


def test_k7b_folders_windows(monkeypatch):
    monkeypatch.setattr(us, "_windows", lambda: True)
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\ann\AppData\Local")
    monkeypatch.setenv("APPDATA", r"C:\Users\ann\AppData\Roaming")
    sep = os.sep
    want = "C:\\Users\\ann\\AppData\\Local" + sep + "veriph-ai"
    assert str(us.settings_dir()) == want
    assert str(us.data_dir()) == want
    assert str(us.token_path()) == want + sep + "courtlistener-token"


# --- 6: --remove and --status ----------------------------------------------------------------

def test_6_remove_and_status(home, monkeypatch, capsys):
    monkeypatch.setattr(us, "stdin_is_terminal", lambda: True)
    assert token_command.run(_args(remove=True)) == 0
    assert capsys.readouterr().out.strip() == token_command.NO_TOKEN
    us.save_token(DUMMY)
    assert token_command.run(_args(status=True)) == 0
    out = capsys.readouterr().out
    assert f"(saved by veriph-ai token, {us.token_path()})" in out
    assert "lookups: off (the default)" in out
    for n in range(4, len(DUMMY) + 1):
        assert DUMMY[-n:] not in out and DUMMY[:n] not in out
    assert token_command.run(_args(remove=True)) == 0
    assert capsys.readouterr().out.strip() == token_command.REMOVED
    assert not us.token_path().exists()


@pytest.mark.parametrize("bad", ["", "   ", "two words", "tab\there"])
def test_1_an_empty_or_spaced_token_is_rejected_and_nothing_saved(home, monkeypatch, capsys, bad):
    _interactive(monkeypatch, bad, "y")
    assert token_command.run(_args()) == 2
    assert not us.token_path().exists() and us.saved_lookups() is None
    cap = capsys.readouterr()
    assert cap.err.strip() == token_command.BAD_TOKEN
    if bad.strip():
        assert bad not in cap.out + cap.err, "the rejected value was printed"


# --- 7: the leak sweep, with its control -----------------------------------------------------

def _sweep(texts: list[str]) -> int:
    return sum(t.count(DUMMY) for t in texts)


def test_7_no_command_prints_or_logs_the_token(home, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(us, "stdin_is_terminal", lambda: True)
    us.save_token(DUMMY)
    monkeypatch.setenv("COURTLISTENER_API_TOKEN", DUMMY)
    monkeypatch.chdir(tmp_path)
    doc = tmp_path / "b.txt"
    doc.write_text("Brown v. Board of Education, 347 U.S. 483 (1954).\n", encoding="utf-8")
    texts = []
    asyncio.run(cli.doctor())
    asyncio.run(cli.check(doc, None, None))
    token_command.run(_args(status=True))
    token_command.run(_args(lookups="off"))
    from beacon import mcp_server as m
    monkeypatch.setattr(m, "_gate", None)
    monkeypatch.setattr(m, "_audit", None)
    m._get_gate()
    cap = capsys.readouterr()
    texts += [cap.out, cap.err]
    for p in [*tmp_path.rglob("*.jsonl"), *(home / "data").rglob("*")]:
        if p.is_file():
            texts.append(p.read_text(encoding="utf-8", errors="replace"))
    assert len(texts) >= 3, "the sweep read nothing"
    # Control: a planted copy in one output must be found.
    assert _sweep([*texts, f"x {DUMMY} y"]) == 1, "the sweep cannot see the token"
    assert _sweep(texts) == 0


# --- 8: the Windows ACL --------------------------------------------------------------------

@windows_only
def test_8_the_saved_files_are_readable_by_the_user_only(home):
    path = us.save_token(DUMMY)
    us.save_lookups(False)
    sid, _name = us._current_user()
    for p in (path.parent, path, us.settings_path()):
        sddl = us._dacl_sddl(str(p))
        assert trustees(sddl) == [sid.upper()], sddl
        out = subprocess.run(["icacls", str(p)], capture_output=True).stdout.decode("oem", errors="replace")
        assert us.dacl_is_only(sddl, sid), f"{sddl}\n{out}"


SAMPLE = ("C:\\Users\\ann\\AppData\\Local\\veriph-ai\\courtlistener-token DESKTOP-1\\ann:(F)\n"
          "\n"
          "Successfully processed 1 files; Failed processing 0 files\n")
SAMPLE_WIDE = ("C:\\Users\\ann\\AppData\\Local\\veriph-ai\\courtlistener-token NT AUTHORITY\\SYSTEM:(I)(F)\n"
               "                                                              BUILTIN\\Administrators:(I)(F)\n"
               "                                                              DESKTOP-1\\ann:(I)(F)\n"
               "\n"
               "Successfully processed 1 files; Failed processing 0 files\n")
PATH = "C:\\Users\\ann\\AppData\\Local\\veriph-ai\\courtlistener-token"


@pytest.mark.parametrize("sddl, ok", [
    ("D:PAI(A;OICI;FA;;;S-1-5-21-1)", True),
    ("D:P(A;;0x1f01ff;;;s-1-5-21-1)", True),
    ("D:PAI(A;OICIIO;GA;;;S-1-5-21-1)(A;;FA;;;S-1-5-21-1)", True),
    ("D:AI(A;OICI;FA;;;S-1-5-21-1)", False),            # not protected: inherits
    ("D:PAI(A;OICI;FA;;;S-1-5-21-1)(A;;FA;;;SY)", False),
    ("D:PAI(A;OICI;FA;;;S-1-5-21-1)(D;;FA;;;WD)", False),
    ("D:P(D;;FA;;;S-1-5-21-1)", False),                  # a deny entry, even for the user
    ("D:NO_ACCESS_CONTROL", False),                     # a NULL DACL: everyone
    ("D:P", False),
    ("", False),
    ("D:PAI(A;OICI;FA;;;S-1-5-21-11)", False),          # a SID that only starts the same
    ("D:PAI(XA;;FA;;;S-1-5-21-1;(x))", False),          # a conditional entry
    ("D:P(A;;FA;;;LA)", False),                         # the local Administrator, not this user
])
def test_8_the_sddl_read_back_allows_only_the_user(sddl, ok):
    assert us.dacl_is_only(sddl, "S-1-5-21-1") is ok


def test_8_the_local_administrator_alias_is_that_user():
    assert us.dacl_is_only("D:P(A;;FA;;;LA)", "S-1-5-21-9-500")


def test_8_a_failed_read_back_names_what_it_read(home, monkeypatch):
    monkeypatch.setattr(us, "_windows", lambda: True)
    monkeypatch.setattr(us, "_current_user", lambda: ("S-1-5-21-1", "DESKTOP-1\\ann"))
    monkeypatch.setattr(us, "_icacls", lambda *a: SAMPLE_WIDE.replace(PATH, a[0]) if len(a) == 1 else "")
    monkeypatch.setattr(us, "_set_dacl", lambda path, sddl: None)
    monkeypatch.setattr(us, "_dacl_sddl", lambda p: WIDE)
    with pytest.raises(us.SettingsNotPrivate) as e:
        us.save_token(DUMMY)
    assert str(e.value) == us.ACL_REFUSAL
    cause = str(e.value.__cause__)
    assert WIDE in cause and "S-1-5-21-1" in cause and "DESKTOP-1\\\\ann" in cause, cause
    assert "BUILTIN\\\\Administrators" in cause, "the icacls principals are in the cause"


def test_8_icacls_read_back_is_parsed():
    assert us.acl_principals(SAMPLE, PATH) == ["DESKTOP-1\\ann"]
    assert us.acl_principals(SAMPLE_WIDE, PATH) == ["NT AUTHORITY\\SYSTEM", "BUILTIN\\Administrators",
                                                    "DESKTOP-1\\ann"]


ONLY_ANN = "D:PAI(A;OICI;FA;;;S-1-5-21-1)"
WIDE = "D:PAI(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;S-1-5-21-1)"
# What CPython 3.12.4+ mkdir(mode=0o700) leaves on Windows (run 3): explicit, protected
# SYSTEM, Administrators and OWNER RIGHTS entries, which an icacls grant does not remove.
MKDIR_700 = "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;OW)"


@pytest.fixture
def fake_acl(monkeypatch):
    """Windows ACLs on any OS: a path starts with MKDIR_700 plus the user; _set_dacl
    replaces it; _dacl_sddl reads what is there. `stuck` names paths whose set is lost."""
    monkeypatch.setattr(us, "_windows", lambda: True)
    monkeypatch.setattr(us, "_current_user", lambda: ("S-1-5-21-1", "DESKTOP-1\\ann"))
    monkeypatch.setattr(us, "_icacls", lambda *a: SAMPLE_WIDE.replace(PATH, a[0]) if len(a) == 1 else "")
    state = {"acl": {}, "sets": [], "stuck": ()}

    def set_dacl(path, sddl):
        state["sets"].append((path, sddl))
        if not (state["stuck"] and path.endswith(state["stuck"])):
            state["acl"][path] = sddl

    def read(path):
        return state["acl"].get(path, MKDIR_700 + "(A;OICI;FA;;;S-1-5-21-1)")

    monkeypatch.setattr(us, "_set_dacl", set_dacl)
    monkeypatch.setattr(us, "_dacl_sddl", read)
    return state


def test_8_the_mkdir_entries_are_replaced_not_kept(home, fake_acl):
    """A grant left SYSTEM, Administrators and OWNER RIGHTS; the set replaces them."""
    assert not us.dacl_is_only(MKDIR_700 + "(A;OICI;FA;;;S-1-5-21-1)", "S-1-5-21-1"), "control"
    path = us.save_token(DUMMY)
    assert fake_acl["sets"] == [(str(path.parent), "D:P(A;OICI;FA;;;S-1-5-21-1)"),
                                (str(path), "D:P(A;;FA;;;S-1-5-21-1)")]
    for p in (path.parent, path):
        assert us.dacl_is_only(fake_acl["acl"][str(p)], "S-1-5-21-1")


def test_8_the_set_dacl_has_one_entry_for_the_user():
    assert us.user_only_sddl("S-1-5-21-1", folder=True) == "D:P(A;OICI;FA;;;S-1-5-21-1)"
    assert us.user_only_sddl("S-1-5-21-1", folder=False) == "D:P(A;;FA;;;S-1-5-21-1)"


def test_8_a_read_back_with_another_principal_deletes_the_file_and_refuses(home, fake_acl, monkeypatch,
                                                                         capsys):
    fake_acl["stuck"] = "courtlistener-token"   # the file keeps the mkdir entries
    _interactive(monkeypatch, DUMMY, "y")
    assert token_command.run(_args()) == 1
    assert capsys.readouterr().err.strip() == us.ACL_REFUSAL
    assert not us.token_path().exists(), "the file must be deleted after a failed read-back"
    assert us.token_path().parent.is_dir(), "control: the folder passed, the file was refused"


def test_8_control_a_read_back_of_the_user_alone_saves(home, fake_acl, monkeypatch):
    _interactive(monkeypatch, DUMMY, "n")
    assert token_command.run(_args()) == 0
    assert us.token_path().read_text(encoding="utf-8").strip() == DUMMY
