"""Document intake: gates G-C, G-D and G-E
on synthetic fixtures, plus the hidden-text notice's must-fire and must-not-fire shapes.

These tests need macOS and the pinned poppler (26.09.0) at BEACON_POPPLER_BIN, or at the side-by-side
build this machine uses. Without it every test here SKIPS and says why: a skip is not a pass, and
the gates are not met by a run that skipped them.

Every control is made to fire, and its twin must pass (the same shape, ported from
another test).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile

import pytest

from beacon import cli, hidden_text, intake as I, pdf_sandbox as S

import pdf_fixtures as F
from test_store_build import isolated  # noqa: F401  (fixture)

SIDE_BY_SIDE = "/opt/homebrew/beacon-tools/poppler-26.09.0/bin"
POPPLER = os.environ.get(S.POPPLER_ENV) or SIDE_BY_SIDE
QPDF_PINNED = f"/opt/homebrew/beacon-tools/qpdf-{S.PINNED_QPDF_VERSION}/bin/qpdf"  # side by side, out of brew's reach
QPDF = os.environ.get(S.QPDF_ENV) or QPDF_PINNED


def _home_apart(tmp_path, monkeypatch):
    """Point HOME at a new folder beside tmp_path. The sandbox denies the home folder, so when
    HOME and TMPDIR are one folder a fake tool in tmp_path is refused as inside the home before
    the version check this test is about."""
    home = tmp_path.parent / f"{tmp_path.name}-home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))


def _pinned_available() -> str | None:
    if sys.platform != "darwin":
        return "macOS only (sandbox-exec)"
    if not os.path.isfile(os.path.join(POPPLER, "pdftotext")):
        return f"no pdftotext at {POPPLER}; set {S.POPPLER_ENV} to poppler {I.PINNED_POPPLER_VERSION}'s bin dir"
    if not os.access(QPDF, os.X_OK):  # the text-layer check (intake runs it) needs the pinned qpdf
        return f"no qpdf at {QPDF}; set {S.QPDF_ENV} to qpdf {S.PINNED_QPDF_VERSION}"
    return None


pytestmark = pytest.mark.skipif(_pinned_available() is not None, reason=str(_pinned_available()))


@pytest.fixture
def poppler(monkeypatch):
    monkeypatch.setenv(S.POPPLER_ENV, POPPLER)
    monkeypatch.setenv(S.QPDF_ENV, QPDF)
    return POPPLER


@pytest.fixture
def env(isolated, poppler, tmp_path):  # noqa: F811
    """No store, no keys, audit log in tmp, the pinned poppler."""
    return tmp_path


def _write(path, data: bytes):
    path.write_bytes(data)
    return path


def raises(substr, fn):
    with pytest.raises(S.InstrumentError) as e:
        fn()
    assert substr in str(e.value), f"wrong refusal: {e.value}"


# ---------------------------------------------------------------- G-E: the sandbox is in force


def test_timeout_fires(poppler):
    with S.workdir() as td:
        S.run("/bin/sleep", ["0"], td, timeout=5)
        raises("timeout", lambda: S.run("/bin/sleep", ["5"], td, timeout=1))


def test_cpu_limit_fires(poppler):
    with S.workdir() as td:
        raises("cpu limit", lambda: S.run("/bin/bash", ["-c", "while :; do :; done"], td, cpu_s=1, timeout=30))


def test_file_size_limit_fires(poppler):
    dd = ["if=/dev/zero", "of=x", "bs=1048576", "count=8"]
    with S.workdir() as td:
        S.run("/bin/dd", dd, td, fsize_b=16 << 20)
        raises("file-size limit", lambda: S.run("/bin/dd", dd, td, fsize_b=1 << 20))


def test_network_is_denied(poppler):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = str(srv.getsockname()[1])
    try:
        with S.workdir() as td:
            S.run("/usr/bin/nc", ["-z", "127.0.0.1", port], td, sandbox=False, timeout=10)
            raises("exit", lambda: S.run("/usr/bin/nc", ["-z", "127.0.0.1", port], td, timeout=10))
    finally:
        srv.close()


def test_write_outside_the_work_dir_is_denied(poppler):
    with tempfile.TemporaryDirectory() as outside:
        target = os.path.join(os.path.realpath(outside), "probe")
        with S.workdir() as td:
            S.run("/usr/bin/touch", ["inside"], td)
            assert os.path.exists(os.path.join(td, "inside"))
            raises("exit", lambda: S.run("/usr/bin/touch", [target], td))
        assert not os.path.exists(target)


def test_exec_of_another_binary_is_denied(poppler):
    with S.workdir() as td:
        S.run("/bin/bash", ["-c", "/usr/bin/true || exit 7"], td, sandbox=False)
        raises("exit", lambda: S.run("/bin/bash", ["-c", "/usr/bin/true || exit 7"], td))


def test_reads_under_denied_roots_are_refused_and_the_staged_copy_is_not(poppler, tmp_path):
    src = _write(tmp_path / "in.pdf", F.brief(1))
    probes = []
    for root in ("/private/tmp", "/private/var/tmp"):
        fd, pr = tempfile.mkstemp(dir=root, prefix="beacon-intake-read-probe-")
        os.write(fd, b"probe\n")
        os.close(fd)
        probes.append(pr)
    try:
        with S.workdir() as td:
            staged = S.stage(str(src), td)
            S.run("/bin/cat", [staged], td)                                  # twin: the staged copy
            for pr in probes:
                S.run("/bin/cat", [pr], td, sandbox=False)                   # same query, unsandboxed
                raises("exit", lambda pr=pr: S.run("/bin/cat", [pr], td))
            for d in (os.path.expanduser("~"), "/Volumes"):
                S.run("/bin/ls", [d], td, sandbox=False)
                raises("exit", lambda d=d: S.run("/bin/ls", [d], td))
    finally:
        for pr in probes:
            os.remove(pr)
    for bad in (os.path.expanduser("~"), "/private/tmp", "/private/var/tmp"):
        raises("cannot read", lambda bad=bad: S.run("/usr/bin/true", [], bad))


def test_pixel_budget_and_forged_page_lines(poppler, tmp_path):
    PIL = pytest.importorskip("PIL.Image")
    with S.workdir() as td:
        big = os.path.join(td, "big.pdf")
        PIL.new("L", (10, 10), 255).save(big, resolution=0.01)              # 1000 x 1000 in page
        sizes = S.page_sizes(big, td)
        raises("over the page budget", lambda: S.check_pixel_budget(sizes, 150))
        S.check_pixel_budget(S.page_sizes(str(_write(tmp_path / "b.pdf", F.brief(1))), td), 150)
        raises("over the document budget", lambda: S.check_pixel_budget([(612, 792)] * 1000, 150))
        # A forged title cannot change what is read: refused, or sanitized by pdfinfo (>= 26.07).
        inj = _write(tmp_path / "inj.pdf", F.build_pages([F.visible()], info_title="x\nPage    1 size:  10 x 10 pts"))
        try:
            got = S.page_sizes(str(inj), td)
        except S.InstrumentError as e:
            assert "page lines are not" in str(e)
        else:
            assert got == [(612.0, 792.0)]
        inj2 = _write(tmp_path / "inj2.pdf", F.build_pages([F.visible()], info_title="x\nEncrypted:      yes"))
        try:
            enc = S.encrypted_from_info(S.pdfinfo_text(str(inj2), td))
        except S.InstrumentError as e:
            assert "Encrypted line" in str(e)
        else:
            assert enc is False


def test_decompression_bomb_is_refused(poppler):
    PIL = pytest.importorskip("PIL.Image")
    with S.workdir() as td:
        PIL.new("L", (100, 100)).save(os.path.join(td, "ok.pgm"))
        S.open_gray(os.path.join(td, "ok.pgm"))
        PIL.new("L", (7000, 6000)).save(os.path.join(td, "big.pgm"))      # 42 M px > 40 M
        raises("pixel bound", lambda: S.open_gray(os.path.join(td, "big.pgm")))


def test_xml_entities_are_refused():
    assert S.parse_xml(b"<a><b/></a>").tag == "a"
    raises("entity", lambda: S.parse_xml(b'<!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>'))
    raises("not well-formed", lambda: S.parse_xml(b"<a><b></a>"))


def test_poppler_must_be_configured(monkeypatch):
    monkeypatch.delenv(S.POPPLER_ENV, raising=False)
    raises("is not set", S.poppler_bin)
    monkeypatch.setenv(S.POPPLER_ENV, "/Volumes")
    raises("denied read root", S.poppler_bin)
    monkeypatch.setenv(S.POPPLER_ENV, POPPLER)
    assert S.poppler_bin() == os.path.realpath(POPPLER)


def test_importing_beacon_needs_no_poppler(monkeypatch):
    monkeypatch.delenv(S.POPPLER_ENV, raising=False)
    code = "import beacon.cli, beacon.intake, beacon.hidden_text, beacon.pdf_sandbox"
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env={k: v for k, v in os.environ.items() if k != S.POPPLER_ENV})
    assert p.returncode == 0, p.stderr


def test_sandboxed_text_equals_unsandboxed(poppler, tmp_path):
    src = _write(tmp_path / "b.pdf", F.brief(3))
    with S.workdir() as td:
        mine = S.tool_output("pdftotext", list(I.CONVERTER_ARGS), str(src), "o.txt", td)
    # The corpus invocation exactly (doc_text.py:150): `pdftotext -q <pdf> -`, to stdout.
    ref = subprocess.run([S.tool("pdftotext"), "-q", str(src), "-"], capture_output=True, check=True).stdout
    assert mine == ref and mine.strip()


def test_intake_text_is_the_corpus_path_without_repairs(poppler, tmp_path):
    """The corpus text (doc_text.pdf_text, minus overrides): `pdftotext -q <pdf> -` read with
    text=True, then clean_text. Intake must hand `check` exactly that string."""
    from beacon import corpus_text
    src = _write(tmp_path / "b.pdf", F.roman_prefixed(3))
    I.prepare_out(tmp_path / "out")
    text_path, rec = I.run_intake(src, tmp_path / "out")
    corpus = subprocess.run([S.tool("pdftotext"), "-q", str(src), "-"], capture_output=True, text=True,
                            check=True).stdout
    assert corpus_text.clean_text(corpus) != corpus, "fixture must exercise the clean-up"
    assert text_path.read_text(encoding="utf-8") == corpus_text.clean_text(corpus)
    assert rec["converter"]["args"] == ["-q"]
    assert rec["cleaning"]["source_sha256"] == corpus_text.SOURCE_SHA256


# ---------------------------------------------------------------- G-D: fails closed


def _intake(src, out):
    return cli.main(["intake", str(src), "--out", str(out)])


def _refused(env, data: bytes, name="in.pdf", code=I.EXIT_REFUSED):
    src = _write(env / name, data)
    out = env / "out"
    rc = _intake(src, out)
    assert rc == code
    assert not (out / I.TEXT_NAME).exists(), "a refusal wrote text"
    assert not (env / "audit.jsonl").exists(), "a refusal reached check"
    rec = json.loads((out / I.RECORD_NAME).read_text())
    assert rec["state"] == "refused" and rec["exit_code"] == code
    assert rec["original"]["sha256"] == hashlib.sha256(data).hexdigest()
    return rec


def test_exit_codes_are_distinct_from_checks():
    assert {I.EXIT_REFUSED, I.EXIT_NO_INTAKE}.isdisjoint(set(cli.EXIT_CODES.values()) | {2})
    assert I.EXIT_REFUSED != I.EXIT_NO_INTAKE


def test_a_docx_shaped_file_that_is_not_a_real_zip_is_refused(env):
    """Word intake exists now (tests/test_docx_intake.py), so a .docx is read, not held. These
    bytes only start like a zip, so the reader refuses them as malformed; a zip that is not a
    Word file is held, and test_docx_intake.py tests that."""
    rec = _refused(env, F.docx_shaped(), name="brief.docx", code=I.EXIT_REFUSED)
    assert "malformed" in rec["reason"]
    # No client-facing "send the PDF".
    assert "send" not in rec["reason"].lower()


def test_unrecognised_bytes_are_held(env):
    _refused(env, b"hello, this is plain text\n", name="brief.txt", code=I.EXIT_NO_INTAKE)


def test_no_text_layer_is_refused(env):
    rec = _refused(env, F.no_text(3))
    assert "no text layer" in rec["reason"]


def test_mostly_no_text_is_refused_and_its_twin_passes(env, tmp_path):
    rec = _refused(env, F.mostly_no_text(3))           # 2 of 3 pages empty
    assert "2 of 3" in rec["reason"]
    twin = _write(tmp_path / "twin.pdf", F.build_pages([F.visible(), F.visible(), ["q", "Q"]]))  # 1 of 3 empty
    text_path, rec2 = I.run_intake(twin, tmp_path)
    assert rec2["state"] == "converted" and rec2["page_text_chars"][2] == 0


def test_malformed_is_refused(env):
    rec = _refused(env, F.malformed())
    assert rec["reason"].startswith("instrument:")


def test_oversize_is_refused(env, monkeypatch):
    monkeypatch.setattr(I, "MAX_INPUT_B", 100)
    rec = _refused(env, F.brief(1))
    assert "byte bound" in rec["reason"]


def test_converter_timeout_is_refused(env, monkeypatch):
    monkeypatch.setattr(S, "TIMEOUT_S", 0.001)
    rec = _refused(env, F.brief(3))
    assert "timeout" in rec["reason"]


def _qpdf():
    q = shutil.which("qpdf")
    if not q:
        pytest.skip("qpdf not installed: the encrypted fixtures cannot be built")
    return q


@pytest.mark.parametrize("user_pw", ["secret", ""], ids=["user-password", "owner-only"])
def test_encrypted_is_refused(env, tmp_path, user_pw):
    plain = _write(tmp_path / "plain.pdf", F.brief(2))
    enc = tmp_path / "enc.pdf"
    subprocess.run([_qpdf(), "--encrypt", user_pw, "owner", "256", "--", str(plain), str(enc)], check=True)
    rec = _refused(env, enc.read_bytes())
    assert "encrypted" in rec["reason"] or rec["reason"].startswith("instrument:")
    if user_pw == "":
        # Opens without a password, so pdfinfo runs: the refusal must be the encryption check itself.
        assert rec["reason"] == "the PDF is encrypted"


def test_wrong_converter_version_is_refused(env, tmp_path, monkeypatch):
    _home_apart(tmp_path, monkeypatch)
    fake = tmp_path / "fakebin"
    fake.mkdir()
    for n in S.TOOLS:
        os.symlink(os.path.join(POPPLER, n), fake / n)
    (fake / "pdftotext").unlink()
    (fake / "pdftotext").write_text("#!/bin/sh\necho 'pdftotext version 26.02.0' >&2\n")
    (fake / "pdftotext").chmod(stat.S_IRWXU)
    monkeypatch.setenv(S.POPPLER_ENV, str(fake))
    rec = _refused(env, F.brief(1))
    assert "not the pinned poppler" in rec["reason"]


def test_unconfigured_converter_is_refused(env, monkeypatch):
    monkeypatch.delenv(S.POPPLER_ENV)
    rec = _refused(env, F.brief(1))
    assert "is not set" in rec["reason"]


def test_a_non_empty_out_dir_is_a_usage_error(env):
    src = _write(env / "in.pdf", F.brief(1))
    out = env / "out"
    out.mkdir()
    (out / "keep").write_text("x")
    assert _intake(src, out) == 2
    assert (out / "keep").read_text() == "x"


# ---------------------------------------------------------------- G-C: determinism and hashes


def test_intake_is_deterministic_and_ties_to_the_audit_chain(env):
    src = _write(env / "in.pdf", F.brief(3))
    shas = []
    for k in range(2):
        rc = _intake(src, env / f"out{k}")
        assert rc in cli.EXIT_CODES.values()                       # it reached check
        shas.append(json.loads((env / f"out{k}" / I.RECORD_NAME).read_text())["text"]["checked_sha256"])
    assert shas[0] == shas[1]
    rec = json.loads((env / "out0" / I.RECORD_NAME).read_text())
    events = [json.loads(line) for line in (env / "audit.jsonl").read_text().splitlines()]
    digests = {e["content_digest"] for e in events if "content_digest" in e}
    assert rec["text"]["content_digest"] in digests                 # the record names what check read
    assert rec["original"]["sha256"] == hashlib.sha256(src.read_bytes()).hexdigest()
    assert rec["converter"]["version"].endswith(I.PINNED_POPPLER_VERSION)
    assert set(rec["converter"]["binaries_sha256"]) == set(S.TOOLS)
    assert rec["pages"] == 3 and len(rec["page_text_chars"]) == 3


def test_one_changed_byte_changes_both_hashes(env, tmp_path):
    a = F.brief(2)
    b = a.replace(b"(The district", b"(Tha district", 1)
    assert len(a) == len(b) and a != b
    _, ra = I.run_intake(_write(tmp_path / "a.pdf", a), _mk(tmp_path / "oa"))
    _, rb = I.run_intake(_write(tmp_path / "b.pdf", b), _mk(tmp_path / "ob"))
    assert ra["original"]["sha256"] != rb["original"]["sha256"]
    assert ra["text"]["checked_sha256"] != rb["text"]["checked_sha256"]
    assert ra.keys() == rb.keys()


def _mk(p):
    p.mkdir()
    return p


# ---------------------------------------------------------------- the notice row (W1)


@pytest.mark.parametrize("kind", ["H1", "H2", "H3", "H4"])
def test_hidden_text_is_noticed_on_its_page(env, tmp_path, kind, monkeypatch):
    pytest.importorskip("PIL")
    monkeypatch.setattr(I, "HIDDEN_TEXT_NOTICE", True)
    _, rec = I.run_intake(_write(tmp_path / "h.pdf", F.with_hidden(kind, pages=3, on_page=2)), _mk(tmp_path / "o"))
    row = rec["hidden_text_notice"]
    assert row["state"] == "noticed", row
    assert row["detail"]["noticed_pages"] == [2]
    assert row["text"] == hidden_text.NOTICE_W1.format(pages="2")
    assert F.PLANTED.split()[1] not in json.dumps(row)             # the planted words are not repeated


@pytest.mark.parametrize("pdf", [F.brief(3), F.build_pages([F.visible() + F.LIGHT_L1])], ids=["clean", "light-L1"])
def test_visible_text_is_not_noticed(env, tmp_path, pdf, monkeypatch):
    pytest.importorskip("PIL")
    monkeypatch.setattr(I, "HIDDEN_TEXT_NOTICE", True)
    _, rec = I.run_intake(_write(tmp_path / "c.pdf", pdf), _mk(tmp_path / "o"))
    assert rec["hidden_text_notice"]["state"] == "not_noticed"


def test_a_notice_that_could_not_run_says_so(env, tmp_path, monkeypatch):
    monkeypatch.setattr(I, "HIDDEN_TEXT_NOTICE", True)

    def boom(pdf):
        raise S.InstrumentError("render: forced")
    monkeypatch.setattr(hidden_text, "check", boom)
    text_path, rec = I.run_intake(_write(tmp_path / "c.pdf", F.brief(1)), _mk(tmp_path / "o"))
    assert text_path is not None                                    # the notice does not gate intake
    row = rec["hidden_text_notice"]
    assert row["state"] == "not_checked" and "could not be checked" in row["text"]


# ---------------------------------------------------------------- the 0-citations line


def test_intake_json_and_output_carry_the_zero_citations_line(env, capsys):
    from beacon.verification_record import ZERO_CITATIONS

    src = _write(env / "in.pdf", F.brief(3))          # prose with no citation in it
    rc = _intake(src, env / "out")
    assert rc in cli.EXIT_CODES.values()
    rec = json.loads((env / "out" / I.RECORD_NAME).read_text())
    assert rec["check"]["citations_extracted"] == 0
    assert rec["check"]["audit_event_id"]
    assert ZERO_CITATIONS in capsys.readouterr().out
