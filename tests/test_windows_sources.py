"""Native Windows (brief v2, C6, C7, T8, T9): declared sources and manifest paths.

  T8 (a)  a file reached through a link swapped in after the boundary check is not read:
          [A] the check itself, with an open file outside and a checked path inside;
          [W] through a directory junction (no admin rights needed), end to end.
  T8 (b)  [A] a path that differs from a folder only in letter case is inside, with the
          Windows path rules (`ntpath`); and still outside with POSIX rules.
  T8 (c)  [W] a `\\\\?\\` path to a file inside the folders is read.
  T9      [A] drive, `.\\` and UNC manifest entries are file entries; a backslash token with
          no extension stays prose; POSIX entries read as before.
"""

from __future__ import annotations

import ntpath
import os
import posixpath
import subprocess
from pathlib import Path

import pytest

from beacon import declared_sources as ds
from beacon.declared_sources import read_declared_sources
from beacon.groundtruth.documents import parse_source_ref

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows links and paths; tested on Windows")


def _manifest(*entries: str) -> str:
    return "---\nsources:\n" + "".join(f"  - {e}\n" for e in entries) + "---\nbody\n"


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --- T8 (a) -------------------------------------------------------------------------------

def test_t8a_an_open_file_outside_is_not_inside(tmp_path):
    inside = _write(tmp_path / "root" / "note.md", "inside")
    outside = _write(tmp_path / "elsewhere" / "secret.md", "outside")
    folders = [ds._realpath(tmp_path / "root")]
    fd = os.open(outside, os.O_RDONLY)
    try:
        assert not ds._reached_inside(fd, str(inside), folders)
    finally:
        os.close(fd)
    fd = os.open(inside, os.O_RDONLY)
    try:
        assert ds._reached_inside(fd, str(inside), folders), "control: the checked file itself"
    finally:
        os.close(fd)


@windows_only
def test_t8a_a_junction_swapped_in_is_not_followed(tmp_path):
    root = tmp_path / "root"
    _write(root / "dir" / "note.md", "inside")
    _write(tmp_path / "elsewhere" / "note.md", "outside")
    folders = [ds._realpath(root)]
    checked = ds._realpath(root / "dir" / "note.md")
    # After the boundary check, swap the folder for a junction to a folder outside.
    os.rename(root / "dir", root / "dir-old")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "dir"), str(tmp_path / "elsewhere")],
                   check=True, capture_output=True)
    text, reason = ds._read_candidate(checked, folders)
    assert text is None and reason == ds._REACHED_ELSEWHERE_REASON


# --- T8 (b) -------------------------------------------------------------------------------

def test_t8b_letter_case_with_windows_path_rules(monkeypatch):
    monkeypatch.setattr(ds.os, "path", ntpath)
    assert ds._inside_boundary(r"C:\Cases\Ann\Notes\a.md", [r"c:\cases\ann\notes"])
    assert not ds._inside_boundary(r"C:\Cases\Ann\Other\a.md", [r"c:\cases\ann\notes"])


def test_t8b_letter_case_with_posix_path_rules(monkeypatch):
    monkeypatch.setattr(ds.os, "path", posixpath)
    assert not ds._inside_boundary("/Cases/Ann/Notes/a.md", ["/cases/ann/notes"])
    assert ds._inside_boundary("/cases/ann/notes/a.md", ["/cases/ann/notes"])


# --- T8 (c) -------------------------------------------------------------------------------

@windows_only
def test_t8c_an_extended_length_path_inside_is_read(tmp_path):
    note = _write(tmp_path / "root" / "note.md", "the note body")
    extended = "\\\\?\\" + str(note.resolve())
    sources, reasons = read_declared_sources(
        _manifest(extended), document_dir=tmp_path / "root", roots=[])
    assert reasons == [] and sources[0].text == "the note body"


def test_t8c_extended_length_prefixes_with_windows_path_rules(monkeypatch):
    """T8c on any OS: the boundary check under Windows path rules (ntpath)."""
    monkeypatch.setattr(ds.os, "path", ntpath)
    assert ds._inside_boundary("\\\\?\\C:\\Root\\note.md", ["C:\\root"])
    assert ds._inside_boundary("C:\\root\\note.md", ["\\\\?\\C:\\Root"])
    assert ds._inside_boundary("\\\\?\\UNC\\srv\\share\\root\\a.md", ["\\\\srv\\share\\root"])
    # The prefix never lets a path out of the folder.
    assert not ds._inside_boundary("\\\\?\\C:\\other\\note.md", ["C:\\root"])
    assert not ds._inside_boundary("\\\\?\\C:\\rootx\\note.md", ["C:\\root"])
    assert not ds._inside_boundary("\\\\?\\UNC\\srv\\other\\a.md", ["\\\\srv\\share\\root"])


def test_the_prefix_is_kept_under_posix_path_rules(monkeypatch):
    monkeypatch.setattr(ds.os, "path", posixpath)
    assert ds._plain("\\\\?\\C:\\root") == "\\\\?\\C:\\root"


def test_a_folder_that_cannot_be_opened_is_not_a_regular_file(tmp_path, monkeypatch):
    """Windows refuses os.open of a folder with PermissionError (run 2); simulated here."""
    (tmp_path / "root" / "sub").mkdir(parents=True)
    real_open = os.open

    def open_(path, flags, *a, **k):
        if os.path.isdir(path):
            raise PermissionError(13, "simulated Windows refusal", path)
        return real_open(path, flags, *a, **k)

    monkeypatch.setattr(ds.os, "open", open_)
    sources, reasons = read_declared_sources(
        _manifest(str(tmp_path / "root" / "sub")), document_dir=tmp_path / "root", roots=[])
    assert sources[0].text is None
    assert reasons == [f"{tmp_path / 'root' / 'sub'}: not a regular file"], reasons
    # Control: a PermissionError on a FILE still says it could not be read.
    _write(tmp_path / "root" / "f.md", "x")

    def deny(path, flags, *a, **k):
        raise PermissionError(13, "denied", path)

    monkeypatch.setattr(ds.os, "open", deny)
    _, reasons = read_declared_sources(
        _manifest(str(tmp_path / "root" / "f.md")), document_dir=tmp_path / "root", roots=[])
    assert reasons == [f"{tmp_path / 'root' / 'f.md'}: could not be read (PermissionError)"], reasons


# --- T9 -----------------------------------------------------------------------------------

@pytest.mark.parametrize("entry", [
    r"C:\cases\ann\notes\a.md",
    "C:/cases/ann/notes/a.md",
    r".\notes\a.md",
    r"\\server\share\notes\a.md",
    r"raw\ediscovery\note.md",
])
def test_t9_windows_paths_are_file_entries(entry):
    ref = parse_source_ref(entry)
    assert (ref.kind, ref.target) == ("file", entry)


@pytest.mark.parametrize("entry", [r"see\this", r"a\b", "plain prose", "C:note"])
def test_t9_a_backslash_token_without_an_extension_stays_prose(entry):
    assert parse_source_ref(entry).kind == "prose"


@pytest.mark.parametrize("entry", ["raw/ediscovery/note.md", "/abs/note.md", "./a.md", "~/a.md"])
def test_t9_posix_entries_read_as_before(entry):
    assert parse_source_ref(entry).kind == "file"
