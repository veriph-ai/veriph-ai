"""Each verification record gets its own audit log.

Runs that shared one log gave every record after the first a printed check that failed, with nothing altered.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from beacon import cli, intake as I
from beacon.provenance import AuditLog
from beacon.record_log import RecordLogRefused, check_chain, check_log, choose_log

from test_store_build import isolated  # noqa: F401  (fixture)
from test_store_opens_read_only import wal_store  # noqa: F401  (fixture)

IDS = ["--filing", "Opening Brief", "--caption", "Doe v. Roe, No. 26-1", "--forum", "9th Cir."]
TEXT = "The district court granted summary judgment. We review de novo and affirm.\n"
SECRET = "SECRETROW"


@pytest.fixture
def ready(wal_store, monkeypatch):  # noqa: F811
    from beacon.groundtruth.local_store import snapshot_manifest

    assert snapshot_manifest(wal_store, recompute=True)["snapshot_id"]
    for side in ("-wal", "-shm"):
        wal_store.with_name(wal_store.name + side).unlink(missing_ok=True)
    monkeypatch.delenv("BEACON_AUDIT_LOG")
    monkeypatch.setenv("BEACON_NETWORK", "off")
    return wal_store


def _run(tmp_path, name="r.md"):
    d = tmp_path / "brief.txt"
    d.write_text(TEXT, encoding="utf-8")
    return cli.main(["check", str(d), "--record", str(tmp_path / name), *IDS])


def _printed_check(record, edit=lambda t: t):
    """The record's own script over the record's own chain: its output."""
    blocks = [b for _, b in re.findall(r"```(\w*)\n(.*?)```", record.read_text(encoding="utf-8"), re.S)]
    script = [b for b in blocks if "CHAIN BROKEN" in b]
    chain = [b for b in blocks if '"record_hash"' in b and "CHAIN BROKEN" not in b]
    assert len(script) == 1 and len(chain) == 1
    v = record.with_suffix(".py")
    v.write_text(script[0], encoding="utf-8")
    c = record.with_suffix(".chain")
    c.write_text(edit(chain[0]), encoding="utf-8")
    p = subprocess.run([sys.executable, "-B", str(v), str(c)], capture_output=True, text=True)
    return p.stdout + p.stderr


def _no_source(monkeypatch):
    def fail(*a, **k):
        raise AssertionError("a source, model or converter was reached")

    monkeypatch.setattr(cli, "shipped_source", fail)
    monkeypatch.setattr(cli, "_verifier", fail)
    monkeypatch.setattr(I, "run_intake", fail)
    monkeypatch.setattr(I, "prepare_out", fail)


def test_two_records_in_a_row_each_pass_their_own_check(ready, tmp_path, monkeypatch):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    for name in ("r1.md", "r2.md"):
        assert _run(tmp_path, name) in cli.EXIT_CODES.values()
        out = _printed_check(tmp_path / name)
        assert "INTACT" in out and "BROKEN" not in out, out
        log = tmp_path / (name + ".audit.jsonl")
        assert log.stat().st_size and AuditLog(log).verify_chain() == []
    assert sorted(p.name for p in cwd.iterdir()) == []


def test_the_check_still_fails_on_an_edited_row(ready, tmp_path):
    assert _run(tmp_path) in cli.EXIT_CODES.values()
    def edit(t):
        assert t.count("0" * 64) == 1
        return t.replace("0" * 64, "1" + "0" * 63)

    assert "BROKEN" in _printed_check(tmp_path / "r.md", edit)


@pytest.mark.parametrize("body", [SECRET + "\n", "\n"])
def test_an_explicit_log_with_any_byte_is_refused(ready, tmp_path, monkeypatch, capsys, body):
    log = tmp_path / "mine.jsonl"
    log.write_text(body)
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(log))
    _no_source(monkeypatch)
    assert _run(tmp_path) == cli.EXIT_RECORD_NOT_WRITTEN
    o = capsys.readouterr()
    assert "RECORD NOT WRITTEN" in o.err and "must be new" in o.err and SECRET not in o.err + o.out and "STATUS" not in o.out
    assert log.read_text() == body and not (tmp_path / "r.md").exists()


def test_an_explicit_empty_log_is_used(ready, tmp_path, monkeypatch):
    log = tmp_path / "mine.jsonl"
    log.touch()
    monkeypatch.setenv("BEACON_AUDIT_LOG", str(log))
    assert _run(tmp_path) in cli.EXIT_CODES.values()
    assert log.stat().st_size and "INTACT" in _printed_check(tmp_path / "r.md")
    assert not (tmp_path / "r.md.audit.jsonl").exists()


@pytest.mark.parametrize("kind", ["empty", "dir", "link", "dangling"])
def test_the_default_log_is_never_reused(request, ready, tmp_path, monkeypatch, kind):
    if kind in ("link", "dangling"):
        request.getfixturevalue("symlinks_allowed")  # only these two make a symlink
    log, other = tmp_path / "r.md.audit.jsonl", tmp_path / "other"
    {"empty": log.touch, "dir": log.mkdir, "link": lambda: (other.touch(), os.symlink(other, log)),
     "dangling": lambda: os.symlink(other, log)}[kind]()
    _no_source(monkeypatch)
    assert _run(tmp_path) == cli.EXIT_RECORD_NOT_WRITTEN
    assert not (tmp_path / "r.md").exists() and (not other.exists() or other.stat().st_size == 0)


def test_two_spellings_of_one_record_give_one_log(ready, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "brief.txt").write_text(TEXT, encoding="utf-8")
    assert cli.main(["check", "brief.txt", "--record", "./r.md", *IDS]) in cli.EXIT_CODES.values()
    (tmp_path / "r.md").rename(tmp_path / "kept.md")
    assert cli.main(["check", "brief.txt", "--record", "r.md", *IDS]) == cli.EXIT_RECORD_NOT_WRITTEN


def test_intake_is_refused_before_conversion(ready, tmp_path, monkeypatch):
    (tmp_path / "r.md.audit.jsonl").touch()
    (tmp_path / "x.pdf").write_bytes(b"not read")
    _no_source(monkeypatch)
    rc = cli.main(["intake", str(tmp_path / "x.pdf"), "--out", str(tmp_path / "o"), "--record", str(tmp_path / "r.md"), *IDS])
    assert rc == cli.EXIT_RECORD_NOT_WRITTEN and not (tmp_path / "o").exists()


@pytest.mark.parametrize("where", ["first", "last", "unreadable", "no newline"])
def test_a_row_added_during_the_run_is_refused_at_write_time(ready, tmp_path, monkeypatch, capsys, where):
    real, log = cli._write_record, tmp_path / "r.md.audit.jsonl"

    def add(*a, **k):
        t = log.read_text()
        foreign = AuditLog(tmp_path / "f.jsonl")
        foreign.append(next(iter(AuditLog(log))).event_type, "someone-else", {"x": SECRET})
        row = (tmp_path / "f.jsonl").read_text()
        log.write_text({"first": row + t, "last": t + row, "unreadable": t + SECRET + "\n", "no newline": t.rstrip("\n")}[where])
        return real(*a, **k)

    monkeypatch.setattr(cli, "_write_record", add)
    assert _run(tmp_path) == cli.EXIT_RECORD_NOT_WRITTEN
    o = capsys.readouterr()
    assert "RECORD NOT WRITTEN" in o.err and SECRET not in o.err and not (tmp_path / "r.md").exists()


def test_without_a_record_the_log_is_where_it_was(ready, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "brief.txt").write_text(TEXT, encoding="utf-8")
    for n in (1, 2):
        assert cli.main(["check", "brief.txt"]) in cli.EXIT_CODES.values()
    assert AuditLog("veriph-ai-audit.jsonl").verify_chain() == []
    assert len({r.correlation_id for r in AuditLog("veriph-ai-audit.jsonl")}) == 2
    assert not (tmp_path / "beacon-audit.jsonl").exists()
    assert not list(tmp_path.glob("*.audit.jsonl"))


def test_the_help_says_where_the_log_goes(capsys):
    with pytest.raises(SystemExit):
        cli.main(["check", "--help"])
    t = " ".join(capsys.readouterr().out.split())
    assert ".audit.jsonl" in t and "BEACON_AUDIT_LOG" in t and "empty or new" in t


@pytest.mark.parametrize("env", [False, True])
def test_a_log_folder_that_is_a_dangling_link_is_exit_8(symlinks_allowed, ready, tmp_path, monkeypatch, capsys, env):
    os.symlink(tmp_path / "nowhere", tmp_path / "link")
    _no_source(monkeypatch)
    if env:
        monkeypatch.setenv("BEACON_AUDIT_LOG", str(tmp_path / "link" / "a.jsonl"))
    assert _run(tmp_path, "r.md" if env else "link/r.md") == cli.EXIT_RECORD_NOT_WRITTEN
    assert "RECORD NOT WRITTEN" in capsys.readouterr().err and not (tmp_path / "nowhere").exists()


def test_a_log_folder_lost_after_the_early_check_is_exit_8(ready, tmp_path, monkeypatch, capsys):
    def gone(path):
        raise FileExistsError(path)

    monkeypatch.setattr(cli, "AuditLog", gone)
    assert _run(tmp_path) == cli.EXIT_RECORD_NOT_WRITTEN
    assert "RECORD NOT WRITTEN" in capsys.readouterr().err


def test_a_row_added_between_the_two_reads_is_refused(ready, tmp_path, monkeypatch, capsys):
    real, log, seen = AuditLog.__iter__, tmp_path / "r.md.audit.jsonl", []

    def then_add(self):
        rows = list(real(self))
        if self.path == log and not seen and rows:
            seen.append(1)
            self.append(rows[0].event_type, "someone-else", {"x": SECRET})
        return iter(rows)

    real_write = cli._write_record

    def write(*a, **k):
        monkeypatch.setattr(AuditLog, "__iter__", then_add)
        return real_write(*a, **k)

    monkeypatch.setattr(cli, "_write_record", write)
    assert _run(tmp_path) == cli.EXIT_RECORD_NOT_WRITTEN and seen
    assert SECRET not in capsys.readouterr().err and not (tmp_path / "r.md").exists()


@pytest.mark.parametrize("a,b", [([1, 2], [1]), ([], [1]), ([1], [1.0]), ({"k": [1]}, {"k": [True]}), ({"k": 1}, {"k": 1.0})])
def test_nested_values_that_differ_are_refused(a, b, capsys):
    one, two = (json.dumps({"prev_hash": "0" * 64, "t": SECRET, "v": v}) for v in (a, b))
    check_chain("log", [one], [one])
    for x, y in ((one, two), (two, one)):
        with pytest.raises(RecordLogRefused):
            check_chain("log", [x], [y])
    o = capsys.readouterr()
    assert o.out == "" and o.err == ""


def test_the_module_refuses_a_dangling_default_log_and_expands_nothing(symlinks_allowed, tmp_path):
    os.symlink(tmp_path / "nowhere", tmp_path / "log")
    with pytest.raises(RecordLogRefused):
        check_log(tmp_path / "log", True)
    assert choose_log("r.md", "$HOME/a.jsonl") == Path("$HOME/a.jsonl")
