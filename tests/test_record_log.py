"""Tests for beacon.record_log, one per rule stated in the task README."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from beacon.record_log import (
    RecordLogRefused,
    check_chain,
    check_log,
    choose_log,
)

GENESIS = "0" * 64


def entry(**fields: object) -> str:
    """One JSONL entry that starts at the genesis hash unless overridden."""
    fields.setdefault("prev_hash", GENESIS)
    return json.dumps(fields)


# ---------------------------------------------------------------------------
# Rule 1: the exception type and its message
# ---------------------------------------------------------------------------


def test_refusal_is_a_value_error() -> None:
    assert issubclass(RecordLogRefused, ValueError)


def test_message_names_the_log_and_escapes_control_characters() -> None:
    log = Path("made-up/a\nb\tc")
    with pytest.raises(RecordLogRefused) as excinfo:
        check_chain(log, [], [])
    message = str(excinfo.value)
    assert "\n" not in message
    assert "\r" not in message
    assert "\\n" in message
    assert "\\t" in message
    assert repr(str(log)) in message


def test_message_holds_no_content_of_the_log(tmp_path: Path) -> None:
    secret = "s3cr3t-log-marker"
    log = tmp_path / "log.jsonl"
    with pytest.raises(RecordLogRefused) as excinfo:
        check_chain(log, [entry(event_id=secret)], [])
    assert secret not in str(excinfo.value)


def test_message_holds_no_content_of_the_chain(tmp_path: Path) -> None:
    secret = "s3cr3t-chain-marker"
    log = tmp_path / "log.jsonl"
    # The malformed line contains the secret but the refusal must not print it.
    with pytest.raises(RecordLogRefused) as excinfo:
        check_chain(log, ['{"event_id": "' + secret + '"'], [])
    assert secret not in str(excinfo.value)


def test_refusal_from_bad_json_has_no_cause_or_context(tmp_path: Path) -> None:
    log = tmp_path / "log"
    with pytest.raises(RecordLogRefused) as excinfo:
        check_chain(log, ["{not json"], ["{not json"])
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="mode 0 does not block stat on Windows, or for root",
)
def test_refusal_from_status_error_has_no_cause_or_context(tmp_path: Path) -> None:
    folder = tmp_path / "locked"
    folder.mkdir()
    log = folder / "log.jsonl"
    log.write_bytes(b"")
    folder.chmod(0)
    try:
        with pytest.raises(RecordLogRefused) as excinfo:
            check_log(log, False)
    finally:
        folder.chmod(0o700)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None


# ---------------------------------------------------------------------------
# Rule 2: choose_log
# ---------------------------------------------------------------------------


def test_choose_log_returns_a_path() -> None:
    assert isinstance(choose_log("r.md", None), Path)


@pytest.mark.parametrize(
    "env",
    ["relative.jsonl", "~/log.jsonl", "  spaced  ", "/absolute//log.jsonl"],
)
def test_env_override_is_returned_unchanged(env: str) -> None:
    got = choose_log("r.md", env)
    assert got == Path(env)
    assert str(got) == str(Path(env))


def test_env_override_is_not_expanded_or_made_absolute() -> None:
    got = choose_log("r.md", "~/log.jsonl")
    assert got.parts[0] == "~"
    assert not got.is_absolute()
    spaced = choose_log("r.md", "  spaced  ")
    assert str(spaced) == "  spaced  "


def test_empty_env_falls_back_to_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert choose_log("r.md", "") == Path(os.getcwd()) / "r.md.audit.jsonl"


def test_none_env_falls_back_to_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert choose_log("r.md", None) == Path(os.getcwd()) / "r.md.audit.jsonl"


def test_suffix_is_added_to_the_file_name(tmp_path: Path) -> None:
    record = tmp_path / "r.md"
    assert choose_log(record, None) == Path(str(record) + ".audit.jsonl")


def test_dot_prefixed_and_bare_record_agree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert choose_log("./r.md", None) == choose_log("r.md", None)


def test_dotdot_is_collapsed_as_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert choose_log("sub/../r.md", None) == choose_log("r.md", None)


def test_doubled_slashes_are_collapsed_as_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert choose_log("a//b//r.md", None) == choose_log("a/b/r.md", None)


@pytest.mark.skipif(
    os.name == "nt",
    reason="on Windows //leading/r.md is a UNC path; collapsing it would name a local file",
)
def test_leading_doubled_slash_is_collapsed() -> None:
    assert choose_log("//leading/r.md", None) == Path("/leading/r.md.audit.jsonl")


def test_symlinks_are_not_followed(symlinks_allowed, tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    link.symlink_to(target, target_is_directory=True)
    got = choose_log(link / "r.md", None)
    assert got == Path(str(link / "r.md") + ".audit.jsonl")
    assert got != Path(str(target / "r.md") + ".audit.jsonl")


# ---------------------------------------------------------------------------
# Rule 3: check_log (status only, lstat)
# ---------------------------------------------------------------------------


def test_missing_path_is_accepted_when_folder_exists(tmp_path: Path) -> None:
    assert check_log(tmp_path / "absent.jsonl", False) is None
    assert check_log(tmp_path / "absent.jsonl", True) is None


def test_missing_path_is_accepted_when_folder_does_not_exist(tmp_path: Path) -> None:
    assert check_log(tmp_path / "no" / "such" / "log.jsonl", False) is None
    assert check_log(tmp_path / "no" / "such" / "log.jsonl", True) is None


def test_check_log_creates_nothing(tmp_path: Path) -> None:
    log = tmp_path / "absent.jsonl"
    check_log(log, False)
    assert not log.exists()


def test_check_log_opens_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log = tmp_path / "log.jsonl"
    log.write_bytes(b"")

    def boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("check_log opened the file")

    monkeypatch.setattr("builtins.open", boom)
    check_log(log, False)


@pytest.mark.parametrize("contents", [b"", b"\n", b"x", b" \n \n"])
def test_default_true_refuses_anything_present(tmp_path: Path, contents: bytes) -> None:
    log = tmp_path / "log.jsonl"
    log.write_bytes(contents)
    with pytest.raises(RecordLogRefused):
        check_log(log, True)


def test_default_true_refuses_a_directory(tmp_path: Path) -> None:
    log = tmp_path / "folder"
    log.mkdir()
    with pytest.raises(RecordLogRefused):
        check_log(log, True)


def test_default_false_accepts_an_empty_regular_file(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    log.write_bytes(b"")
    assert check_log(log, False) is None


@pytest.mark.parametrize("contents", [b"x", b"\n", b"\n\n", b" ", b"{}"])
def test_default_false_refuses_a_file_with_any_byte(tmp_path: Path, contents: bytes) -> None:
    log = tmp_path / "log.jsonl"
    log.write_bytes(contents)
    with pytest.raises(RecordLogRefused):
        check_log(log, False)


def test_default_false_refuses_a_symlink_to_an_empty_file(symlinks_allowed, tmp_path: Path) -> None:
    target = tmp_path / "target.jsonl"
    target.write_bytes(b"")
    link = tmp_path / "link.jsonl"
    link.symlink_to(target)
    with pytest.raises(RecordLogRefused):
        check_log(link, False)


def test_default_false_refuses_a_dangling_symlink(symlinks_allowed, tmp_path: Path) -> None:
    link = tmp_path / "dangling.jsonl"
    link.symlink_to(tmp_path / "nowhere.jsonl")
    with pytest.raises(RecordLogRefused):
        check_log(link, False)


def test_default_false_refuses_a_directory(tmp_path: Path) -> None:
    log = tmp_path / "folder"
    log.mkdir()
    with pytest.raises(RecordLogRefused):
        check_log(log, False)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="Windows has no FIFOs")
def test_default_false_refuses_a_fifo(tmp_path: Path) -> None:
    log = tmp_path / "fifo"
    os.mkfifo(log)
    with pytest.raises(RecordLogRefused):
        check_log(log, False)


def test_refuses_when_a_folder_on_the_path_is_a_file(tmp_path: Path) -> None:
    parent = tmp_path / "plain-file"
    parent.write_text("x", encoding="utf-8")
    log = parent / "log.jsonl"
    with pytest.raises(RecordLogRefused):
        check_log(log, False)


def test_a_file_on_the_path_is_refused_when_lstat_says_missing(tmp_path, monkeypatch) -> None:
    """Windows run 2: there lstat of a path through a file raises FileNotFoundError,
    not NotADirectoryError. Simulated here, so it runs on any OS."""
    import beacon.record_log as rl

    parent = tmp_path / "plain-file"
    parent.write_text("x", encoding="utf-8")
    real = os.lstat

    def lstat(path, *a, **k):
        if os.fspath(path).startswith(os.fspath(parent) + os.sep):
            raise FileNotFoundError(2, "simulated Windows WinError 3", os.fspath(path))
        return real(path, *a, **k)

    monkeypatch.setattr(rl.os, "lstat", lstat)
    with pytest.raises(RecordLogRefused):
        check_log(parent / "log.jsonl", False)
    with pytest.raises(RecordLogRefused):
        check_log(parent / "deeper" / "log.jsonl", True)
    # Control: a missing log in a real folder, or under missing folders, is still accepted.
    check_log(tmp_path / "log.jsonl", False)
    check_log(tmp_path / "new" / "deeper" / "log.jsonl", True)


def test_a_linked_folder_on_the_path_is_a_folder(symlinks_allowed, tmp_path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    check_log(link / "log.jsonl", False)


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="mode 0 does not block stat on Windows, or for root",
)
def test_refuses_when_status_cannot_be_read(tmp_path: Path) -> None:
    folder = tmp_path / "locked"
    folder.mkdir()
    log = folder / "log.jsonl"
    log.write_bytes(b"")
    folder.chmod(0)
    try:
        with pytest.raises(RecordLogRefused):
            check_log(log, False)
    finally:
        folder.chmod(0o700)


def test_refuses_a_path_with_a_null_byte() -> None:
    with pytest.raises(RecordLogRefused):
        check_log("a\x00b", False)


# ---------------------------------------------------------------------------
# Rule 4: check_chain
# ---------------------------------------------------------------------------


def test_chain_with_one_matching_entry_is_accepted(tmp_path: Path) -> None:
    line = entry(event_id="a")
    assert check_chain(tmp_path / "log", [line], [line]) is None


def test_chain_with_matching_entries_is_accepted(tmp_path: Path) -> None:
    first = entry(event_id="a")
    second = json.dumps({"event_id": "b", "prev_hash": "f" * 64})
    assert check_chain(tmp_path / "log", [first, second], [first, second]) is None


def test_key_order_and_spacing_are_ignored(tmp_path: Path) -> None:
    left = '{"prev_hash":"' + GENESIS + '","v":1,"nested":{"b":2,"a":1}}'
    right = '{ "nested" : { "a" : 1, "b" : 2 } , "v" : 1 , "prev_hash" : "' + GENESIS + '" }'
    assert check_chain(tmp_path / "log", [left], [right]) is None


def test_empty_lists_are_refused(tmp_path: Path) -> None:
    with pytest.raises(RecordLogRefused):
        check_chain(tmp_path / "log", [], [])


def test_different_lengths_are_refused(tmp_path: Path) -> None:
    line = entry(event_id="a")
    with pytest.raises(RecordLogRefused):
        check_chain(tmp_path / "log", [line], [line, line])


@pytest.mark.parametrize("blank", ["", "   ", "\n"])
def test_blank_entries_are_refused(tmp_path: Path, blank: str) -> None:
    with pytest.raises(RecordLogRefused):
        check_chain(tmp_path / "log", [blank], [blank])


@pytest.mark.parametrize("bad", ["{", "[", "not json", '{"a":}'])
def test_malformed_json_is_refused(tmp_path: Path, bad: str) -> None:
    with pytest.raises(RecordLogRefused):
        check_chain(tmp_path / "log", [bad], [bad])


@pytest.mark.parametrize("non_object", ["[]", "123", '"text"', "null", "true"])
def test_non_object_entries_are_refused(tmp_path: Path, non_object: str) -> None:
    with pytest.raises(RecordLogRefused):
        check_chain(tmp_path / "log", [non_object], [non_object])


def test_a_later_non_object_entry_is_refused(tmp_path: Path) -> None:
    first = entry(event_id="a")
    with pytest.raises(RecordLogRefused):
        check_chain(tmp_path / "log", [first, "[]"], [first, "[]"])


def test_different_objects_are_refused(tmp_path: Path) -> None:
    left = entry(event_id="a")
    right = entry(event_id="b")
    with pytest.raises(RecordLogRefused):
        check_chain(tmp_path / "log", [left], [right])


@pytest.mark.parametrize(
    ("left", "right"),
    [("1", "1.0"), ("1", "true"), ("true", "1.0"), ("1", "2")],
)
def test_json_scalar_types_are_distinct(tmp_path: Path, left: str, right: str) -> None:
    first = '{"prev_hash":"' + GENESIS + '","v":' + left + "}"
    second = '{"prev_hash":"' + GENESIS + '","v":' + right + "}"
    with pytest.raises(RecordLogRefused):
        check_chain(tmp_path / "log", [first], [second])


@pytest.mark.parametrize(
    "prev_hash",
    [None, 0, "0" * 63, "0" * 65, ""],
)
def test_first_prev_hash_must_be_the_genesis_string(tmp_path: Path, prev_hash: object) -> None:
    first = json.dumps({"event_id": "a", "prev_hash": prev_hash})
    if prev_hash is None:
        first = json.dumps({"event_id": "a"})
    with pytest.raises(RecordLogRefused):
        check_chain(tmp_path / "log", [first], [first])


def test_duplicated_key_is_refused(tmp_path: Path) -> None:
    line = '{"prev_hash":"' + GENESIS + '","v":1,"v":1}'
    with pytest.raises(RecordLogRefused):
        check_chain(tmp_path / "log", [line], [line])


def test_duplicated_key_in_a_nested_object_is_refused(tmp_path: Path) -> None:
    line = '{"prev_hash":"' + GENESIS + '","nested":{"v":1,"v":1}}'
    with pytest.raises(RecordLogRefused):
        check_chain(tmp_path / "log", [line], [line])


@pytest.mark.parametrize("bad", [None, 42, b"bytes", {"not": "a string"}])
def test_non_string_entries_are_refused_not_crashed(tmp_path: Path, bad: object) -> None:
    first = entry(event_id="a")
    with pytest.raises(RecordLogRefused):
        check_chain(tmp_path / "log", [bad], [bad])  # type: ignore[list-item]
    with pytest.raises(RecordLogRefused):
        check_chain(tmp_path / "log", [first, bad], [first, bad])  # type: ignore[list-item]


@pytest.mark.parametrize("bad_input", [5, None, object()])
def test_non_list_arguments_are_refused_not_crashed(tmp_path: Path, bad_input: object) -> None:
    with pytest.raises(RecordLogRefused):
        check_chain(tmp_path / "log", bad_input, bad_input)  # type: ignore[arg-type]


def test_check_chain_prints_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    line = entry(event_id="a")
    check_chain(tmp_path / "log", [line], [line])
    assert capsys.readouterr().out == ""
