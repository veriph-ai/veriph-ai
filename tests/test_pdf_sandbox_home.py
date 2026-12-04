"""The PDF sandbox denies reads in the home folder wherever it is, not only under /Users.

A home outside the fixed roots (a network home, a service account, HOME pointed elsewhere) was
readable by the sandboxed converter. Both HOME as set and the account's home from the user
database are denied. The profile hash recorded in intake.json stays the same on every machine.
"""
import os
import subprocess
import sys
import tempfile

import pytest

from beacon import pdf_sandbox as S

try:  # the natives modules are left out of the release tree
    from beacon.production import natives_staging as N
except ModuleNotFoundError:
    N = None

pwd = pytest.importorskip("pwd", reason="the home lookup uses the POSIX user database")

macos = pytest.mark.skipif(sys.platform != "darwin", reason="the sandbox runs on macOS only")


def _open_place():
    """A folder outside every fixed denied root: macOS's per-user temp folder. Skips otherwise."""
    if sys.platform != "darwin":
        pytest.skip("macOS only")
    d = subprocess.run(["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"],
                       capture_output=True, text=True).stdout.strip()
    real = os.path.realpath(d) if d else ""
    if not real or any(S._under(real, r) for r in S.DENIED_READ_ROOTS):
        pytest.skip(f"no per-user temp folder outside the fixed roots ({real or 'none'})")
    return real


@pytest.fixture
def outside(monkeypatch):
    """Three new folders outside the fixed roots: a home, an account home and a temp folder for
    the work dirs. tempfile is pointed at the temp folder, so S.workdir() is made there."""
    place = _open_place()
    made = [tempfile.mkdtemp(prefix=f"beacon-home-{n}-", dir=place) for n in ("env", "acct", "tmp")]
    made = [os.path.realpath(m) for m in made]
    monkeypatch.setattr(tempfile, "tempdir", made[2])
    yield made
    for m in made:
        for root, dirs, files in os.walk(m, topdown=False):
            for f in files:
                os.remove(os.path.join(root, f))
            for d in dirs:
                os.rmdir(os.path.join(root, d))
        os.rmdir(m)


def _account(monkeypatch, home):
    real = pwd.getpwuid(os.getuid())
    fake = list(real)
    fake[5] = home
    monkeypatch.setattr(pwd, "getpwuid", lambda uid: pwd.struct_passwd(fake))


def _secret(folder):
    p = os.path.join(folder, "secret.txt")
    with open(p, "w") as fh:
        fh.write("not for the converter\n")
    return p


# --- homes(): which folders, and the refusals ----------------------------------------------------

def test_homes_are_home_as_set_and_the_account_home_resolved(symlinks_allowed, monkeypatch, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (tmp_path / "link").symlink_to(a)
    monkeypatch.setenv("HOME", str(tmp_path / "link"))
    _account(monkeypatch, str(b))
    assert S.homes() == (os.path.realpath(a), os.path.realpath(b))


@pytest.mark.parametrize("value", [None, "", "relative/home"])
def test_an_unset_or_relative_home_falls_back_to_the_account(monkeypatch, tmp_path, value):
    if value is None:
        monkeypatch.delenv("HOME", raising=False)
    else:
        monkeypatch.setenv("HOME", value)
    _account(monkeypatch, str(tmp_path))
    assert S.homes() == (os.path.realpath(tmp_path),) * 2


def test_no_account_home_uses_home_as_set(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    _account(monkeypatch, "")
    assert S.homes() == (os.path.realpath(tmp_path),) * 2


def test_no_home_at_all_is_refused(monkeypatch):
    monkeypatch.delenv("HOME", raising=False)
    _account(monkeypatch, "")
    with pytest.raises(S.InstrumentError, match="no home folder"):
        S.homes()


@pytest.mark.parametrize("which", ["env", "account"])
def test_a_home_at_the_root_folder_is_refused(monkeypatch, tmp_path, which):
    monkeypatch.setenv("HOME", "/" if which == "env" else str(tmp_path))
    _account(monkeypatch, "/" if which == "account" else str(tmp_path))
    with pytest.raises(S.InstrumentError, match="home folder is /"):
        S.homes()


# --- the profile and its recorded hash -------------------------------------------------------------

def test_the_profile_denies_both_homes(monkeypatch, tmp_path):
    p = S.profile("/w", "/e", ("/h/one", "/h/two"))
    deny = p[p.index("(deny file-read*"):p.index("(deny process-exec)")]
    assert '(subpath "/h/one")' in deny and '(subpath "/h/two")' in deny
    for root in S.DENIED_READ_ROOTS:
        assert f'(subpath "{root}")' in deny


@pytest.mark.parametrize("name", ["pdf_sandbox", "natives_staging"])
def test_the_recorded_hash_is_the_same_for_any_home(monkeypatch, tmp_path, name):
    mod = S if name == "pdf_sandbox" else N
    if mod is None:
        pytest.skip("beacon.production is not in this tree")
    hashes = set()
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        monkeypatch.setenv("HOME", str(tmp_path / name))
        _account(monkeypatch, str(tmp_path / name))
        hashes.add(mod.profile_template_sha256())
    assert len(hashes) == 1
    template = mod.profile("<WORKDIR>", "<EXE>", S.HOME_PLACEHOLDERS)
    assert '(subpath "<HOME>") (subpath "<ACCOUNT_HOME>")' in template


# --- the sandbox in force (macOS) ------------------------------------------------------------------

@macos
@pytest.mark.parametrize("which", ["env", "account"])
def test_a_home_outside_the_fixed_roots_cannot_be_read(monkeypatch, outside, which):
    env_home, acct_home, _ = outside
    monkeypatch.setenv("HOME", env_home)
    _account(monkeypatch, acct_home)
    secret = _secret(env_home if which == "env" else acct_home)
    with S.workdir() as td:
        staged = os.path.join(td, "twin.txt")
        with open(staged, "w") as fh:
            fh.write("readable\n")
        S.run("/bin/cat", [staged], td)                     # twin: a file in the work dir is read
        S.run("/bin/cat", [secret], td, sandbox=False)       # the same read, unsandboxed, works
        with pytest.raises(S.InstrumentError, match="exit"):
            S.run("/bin/cat", [secret], td)



@macos
@pytest.mark.parametrize("which", ["env", "account"])
def test_a_home_outside_the_fixed_roots_cannot_be_listed(monkeypatch, outside, which):
    env_home, acct_home, _ = outside
    monkeypatch.setenv("HOME", env_home)
    _account(monkeypatch, acct_home)
    home = env_home if which == "env" else acct_home
    inner = os.path.join(home, "sub")
    os.mkdir(inner)
    _secret(inner)
    with S.workdir() as td:
        S.run("/bin/ls", [td], td)                           # twin: the work dir can be listed
        for folder in (home, inner):
            S.run("/bin/ls", [folder], td, sandbox=False)    # the same listing, unsandboxed, works
            with pytest.raises(S.InstrumentError, match="exit"):
                S.run("/bin/ls", [folder], td)


@macos
def test_a_work_dir_inside_the_home_is_refused(monkeypatch, outside):
    env_home, acct_home, _ = outside
    monkeypatch.setenv("HOME", env_home)
    _account(monkeypatch, acct_home)
    for home in (env_home, acct_home):
        inside = os.path.join(home, "w")
        os.mkdir(inside)
        with pytest.raises(S.InstrumentError, match="cannot read"):
            S.run("/usr/bin/true", [], inside)


@macos
def test_a_converter_inside_the_home_is_refused(monkeypatch, outside):
    env_home, acct_home, _ = outside
    monkeypatch.setenv("HOME", env_home)
    _account(monkeypatch, acct_home)
    for home in (env_home, acct_home):
        monkeypatch.setenv(S.POPPLER_ENV, home)
        with pytest.raises(S.InstrumentError, match="denied read root"):
            S.poppler_bin()
