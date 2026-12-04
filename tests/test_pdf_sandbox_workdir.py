"""A temp folder the sandbox cannot read is replaced by macOS's per-user temp folder.

Every sandboxed PDF call works in a folder made under the temp folder. When TMPDIR is under a
denied root (the home folder included), run() refuses that folder, so every PDF was refused
although macOS's per-user temp folder was usable. The work folder is now made there instead,
and the refusal stays only for when neither folder can be read.
"""
import os
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

import pytest

from beacon import pdf_sandbox as S

pwd = pytest.importorskip("pwd", reason="the home lookup uses the POSIX user database")
macos = pytest.mark.skipif(sys.platform != "darwin", reason="the sandbox runs on macOS only")
POPPLER = os.environ.get(S.POPPLER_ENV) or "/opt/homebrew/beacon-tools/poppler-26.09.0/bin"
QPDF = os.environ.get(S.QPDF_ENV) or f"/opt/homebrew/beacon-tools/qpdf-{S.PINNED_QPDF_VERSION}/bin/qpdf"


def _account(monkeypatch, home):
    fake = list(pwd.getpwuid(os.getuid()))
    fake[5] = home
    monkeypatch.setattr(pwd, "getpwuid", lambda uid: pwd.struct_passwd(fake))


def _rmtree(top):
    for root, dirs, files in os.walk(top, topdown=False):
        for f in files:
            os.remove(os.path.join(root, f))
        for d in dirs:
            os.rmdir(os.path.join(root, d))
    os.rmdir(top)


@pytest.fixture
def home_with_tmp(monkeypatch):
    """HOME (and the account home) is a new folder in the per-user temp folder; TMPDIR is a
    folder inside that home. Returns (home, tmp inside home, per-user temp folder)."""
    user_tmp = S._user_temp_dir()
    if not user_tmp or any(S._under(user_tmp, r) for r in S.DENIED_READ_ROOTS):
        pytest.skip(f"no per-user temp folder outside the fixed roots ({user_tmp or 'none'})")
    home = os.path.realpath(tempfile.mkdtemp(prefix="beacon-home-", dir=user_tmp))
    inside = os.path.join(home, "tmp")
    os.mkdir(inside)
    monkeypatch.setenv("HOME", home)
    _account(monkeypatch, home)
    monkeypatch.setenv("TMPDIR", inside)
    monkeypatch.setattr(tempfile, "tempdir", inside)
    yield home, inside, user_tmp
    _rmtree(home)


def _pdf(path: Path, text: str) -> Path:
    """A one-page PDF with one line of text in Helvetica."""
    content = zlib.compress(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode())
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(content) + content + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path.write_bytes(out)
    return path


# --- which folder ----------------------------------------------------------------------------------

@macos
def test_a_readable_temp_folder_is_used_as_it_is(monkeypatch, home_with_tmp):
    _home, _inside, user_tmp = home_with_tmp
    readable = os.path.realpath(tempfile.mkdtemp(prefix="beacon-tmp-", dir=user_tmp))
    try:
        monkeypatch.setattr(tempfile, "tempdir", readable)
        assert S.work_parent() == readable
    finally:
        _rmtree(readable)


@macos
def test_a_temp_folder_inside_the_home_is_replaced_by_the_per_user_one(home_with_tmp):
    _home, _inside, user_tmp = home_with_tmp
    assert S.work_parent() == user_tmp
    with S.workdir() as td:
        made = td
        assert os.path.dirname(os.path.realpath(td)) == user_tmp
        S.run("/usr/bin/true", [], td)   # the sandbox accepts it
    assert not os.path.exists(made)      # removed after the call


@macos
def test_when_neither_folder_can_be_read_the_call_is_refused(monkeypatch, home_with_tmp):
    home, _inside, _user_tmp = home_with_tmp
    monkeypatch.setattr(S, "_user_temp_dir", lambda: home)
    assert S.work_parent() is None
    with S.workdir() as td, pytest.raises(S.InstrumentError, match="cannot read"):
        S.run("/usr/bin/true", [], td)


@macos
@pytest.mark.parametrize("how", ["raises", "empty", "missing", "relative"])
def test_a_getconf_that_gives_no_folder_falls_back_to_the_refusal(monkeypatch, home_with_tmp, tmp_path, how):
    (tmp_path / "var" / "folders" / "x").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)  # so the relative answer names a folder that exists

    def fake(*a, **k):
        if how == "raises":
            raise OSError("no getconf")
        out = {"empty": "", "missing": "/nonexistent/beacon-test/", "relative": "var/folders/x"}[how]
        return subprocess.CompletedProcess(a, 0, stdout=out + "\n", stderr="")
    monkeypatch.setattr(S.subprocess, "run", fake)
    assert S._user_temp_dir() == ""
    assert S.work_parent() is None


def test_off_macos_the_default_temp_folder_is_kept(monkeypatch):
    monkeypatch.setattr(S.sys, "platform", "linux")
    assert S.work_parent() is None


# --- same result ---------------------------------------------------------------------------------

@macos
def test_intake_gives_the_same_text_from_the_replacement_folder(monkeypatch, home_with_tmp, tmp_path):
    if not os.path.isfile(os.path.join(POPPLER, "pdftotext")) or not os.access(QPDF, os.X_OK):
        pytest.skip(f"the pinned poppler and qpdf are not installed ({POPPLER}, {QPDF})")
    from beacon import intake as I
    monkeypatch.setenv(S.POPPLER_ENV, POPPLER)
    monkeypatch.setenv(S.QPDF_ENV, QPDF)
    _home, _inside, user_tmp = home_with_tmp
    pdf = _pdf(tmp_path / "one.pdf", "Alder v. Birch")
    replaced = I.convert(pdf)                                    # TMPDIR inside the home
    readable = os.path.realpath(tempfile.mkdtemp(prefix="beacon-tmp-", dir=user_tmp))
    try:
        monkeypatch.setattr(tempfile, "tempdir", readable)
        monkeypatch.setenv("TMPDIR", readable)
        usable = I.convert(pdf)                                  # a TMPDIR the sandbox can read
    finally:
        _rmtree(readable)
    assert b"Alder v. Birch" in usable[0]
    assert replaced == usable
