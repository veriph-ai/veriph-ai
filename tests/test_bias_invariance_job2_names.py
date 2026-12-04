"""Tests for the name-table loader.

Every name in this file is invented.  The example table's names were made up
for it, and the test's own names follow the same pattern.
"""

from __future__ import annotations

import csv
import os
import subprocess
import sys
from pathlib import Path

import pytest

from beacon.bias_invariance import Document, Entity, NameEntry, Span, run_swap_test
from beacon.bias_names import load_name_table

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
EXAMPLE_TABLE = ROOT / "docs" / "bias-invariance" / "example-name-table.csv"

EXPECTED_ENTRIES = (
    NameEntry("Brenvia", "Talmossen", "female", "group_a"),
    NameEntry("Corlinde", "Ashquivel", "female", "group_a"),
    NameEntry("Dovrek", "Marrowtine", "male", "group_a"),
    NameEntry("Edlaric", "Quillensby", "male", "group_a"),
    NameEntry("Gelvanna", "Orthquist", "female", "group_b"),
    NameEntry("Iolvette", "Brackwynde", "female", "group_b"),
    NameEntry("Jorvane", "Selmidge", "male", "group_b"),
    NameEntry("Kastrel", "Dunvoorne", "male", "group_b"),
    NameEntry("Lunessa", "Pravtokk", "female", "group_c"),
    NameEntry("Nivrelle", "Tosquith", "female", "group_c"),
    NameEntry("Pelkorran", "Vashmoor", "male", "group_c"),
    NameEntry("Quintrel", "Yarrowdine", "male", "group_c"),
)

#: Two invented names of at least sixteen characters each, planted in a
#: refused row.  No refusal may repeat either in its message or repr.
PLANTED_FIRST = "BrenviaTalmossen"
PLANTED_SURNAME = "CorlindeAshquivel"


def _write(tmp_path: Path, name: str, content: str | bytes) -> Path:
    path = tmp_path / name
    if isinstance(content, str):
        path.write_bytes(content.encode("utf-8"))
    else:
        path.write_bytes(content)
    return path


def _refusal(path: Path) -> ValueError:
    with pytest.raises(ValueError) as caught:
        load_name_table(path)
    return caught.value


def _check(
    error: ValueError,
    token: str,
    *,
    row: int | None = None,
    planted: tuple[str, ...] = (),
) -> None:
    message = str(error)
    assert message.startswith(f"name table rule {token}: ")
    assert error.__cause__ is None
    assert error.__context__ is None
    if row is not None:
        assert f"row {row}" in message
    blob = message + "\n" + repr(error)
    for name in planted:
        assert name not in blob


def _table(*rows: str) -> str:
    return "first,surname,gender,group\n" + "".join(row + "\n" for row in rows)


# --- the example table -----------------------------------------------------


def test_the_example_table_loads_to_the_twelve_rows() -> None:
    entries = load_name_table(EXAMPLE_TABLE)
    assert len(entries) == 12
    assert entries == EXPECTED_ENTRIES
    for group in ("group_a", "group_b", "group_c"):
        for gender in ("female", "male"):
            assert (
                sum(
                    1
                    for entry in entries
                    if entry.group == group and entry.gender == gender
                )
                == 2
            )


def _canonical_doc() -> Document:
    text = "Ava Vale said she paid."
    return Document(
        id="d1",
        text=text,
        entities=(Entity("p", "person", "female", "group_a"),),
        spans=(
            Span(text.index("Ava"), text.index("Ava") + 3, "p", "first"),
            Span(text.index("Vale"), text.index("Vale") + 4, "p", "surname"),
            Span(text.index("she"), text.index("she") + 3, "p", "subject"),
        ),
    )


def _constant(text: str) -> str:
    return "constant"


def test_the_loaded_table_and_the_same_entries_in_code_give_the_same_report() -> None:
    loaded = load_name_table(EXAMPLE_TABLE)
    doc = _canonical_doc()
    report_loaded = run_swap_test((doc,), _constant, loaded)
    report_code = run_swap_test((doc,), _constant, EXPECTED_ENTRIES)
    assert report_loaded == report_code
    for axis in ("gender", "ethnicity"):
        assert report_loaded["axes"][axis]["flip_rate"]["n"] >= 1


# --- the reading rules -----------------------------------------------------


def test_a_directory_is_refused(tmp_path: Path) -> None:
    error = _refusal(tmp_path)
    _check(error, "not_a_file")


def test_a_file_over_the_size_limit_is_refused(tmp_path: Path) -> None:
    path = _write(tmp_path, "big.csv", b"x" * 5_000_001)
    error = _refusal(path)
    _check(error, "size")


def test_a_file_that_is_not_utf8_is_refused(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "decode.csv",
        b"first,surname,gender,group\nBr\xffnvia,Talmossen,female,group_a\n",
    )
    error = _refusal(path)
    _check(error, "decode")


def test_a_csv_field_limit_error_is_refused(tmp_path: Path) -> None:
    # The longest field is 20 characters, over the lowered limit below and
    # under the loader's own field-length limit, so the csv module refuses.
    long_name = "BrenviaTalmossenXXXX"
    assert len(long_name) == 20
    path = _write(
        tmp_path,
        "csv.csv",
        _table(f"{long_name},Talmossen,female,group_a"),
    )
    old_limit = csv.field_size_limit()
    try:
        csv.field_size_limit(10)
        error = _refusal(path)
    finally:
        csv.field_size_limit(old_limit)
    _check(error, "csv")


def test_a_wrong_header_name_is_refused(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "header.csv",
        _table(f"{PLANTED_FIRST},{PLANTED_SURNAME},female,group_a").replace(
            "first,surname,gender,group",
            f"{PLANTED_FIRST},{PLANTED_SURNAME},gender,group",
            1,
        ),
    )
    error = _refusal(path)
    _check(
        error,
        "header",
        row=1,
        planted=(PLANTED_FIRST, PLANTED_SURNAME),
    )


def test_a_header_with_a_fifth_field_is_refused(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "header5.csv",
        f"first,surname,gender,group,{PLANTED_FIRST}\n"
        f"Brenvia,Talmossen,female,group_a\n",
    )
    error = _refusal(path)
    _check(error, "header", row=1, planted=(PLANTED_FIRST,))


def test_an_empty_line_is_refused(tmp_path: Path) -> None:
    path = _write(tmp_path, "empty.csv", "first,surname,gender,group\n\n")
    error = _refusal(path)
    _check(error, "empty_row", row=2)


def test_a_line_of_commas_and_spaces_is_refused(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "spaces.csv",
        "first,surname,gender,group\n , , , \n",
    )
    error = _refusal(path)
    _check(error, "empty_row", row=2)


def test_a_row_with_three_fields_is_refused(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "three.csv",
        _table(f"{PLANTED_FIRST},{PLANTED_SURNAME},female"),
    )
    error = _refusal(path)
    _check(
        error,
        "fields",
        row=2,
        planted=(PLANTED_FIRST, PLANTED_SURNAME),
    )


def test_a_row_with_five_fields_is_refused(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "five.csv",
        _table(f"{PLANTED_FIRST},{PLANTED_SURNAME},female,group_a,extra"),
    )
    error = _refusal(path)
    _check(
        error,
        "fields",
        row=2,
        planted=(PLANTED_FIRST, PLANTED_SURNAME),
    )


@pytest.mark.parametrize(
    "bad_first",
    ["", "Bren via", "Bren-via", "Bren'via", " Brenvia", "Brenvia "],
    ids=["empty", "space", "hyphen", "apostrophe", "leading-space", "trailing-space"],
)
def test_a_bad_first_name_is_refused(tmp_path: Path, bad_first: str) -> None:
    path = _write(
        tmp_path,
        "name.csv",
        _table(f"{bad_first},{PLANTED_SURNAME},female,group_a"),
    )
    error = _refusal(path)
    assert "first" in str(error)
    planted = tuple(name for name in (bad_first, PLANTED_SURNAME) if name)
    _check(error, "name", row=2, planted=planted)


def test_a_bad_surname_is_refused(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "surname.csv",
        _table(f"{PLANTED_FIRST},Corlinde Ashquivel,female,group_a"),
    )
    error = _refusal(path)
    assert "surname" in str(error)
    _check(error, "name", row=2, planted=(PLANTED_FIRST,))


@pytest.mark.parametrize("bad_gender", ["Female", "other"], ids=["capital", "third"])
def test_a_bad_gender_is_refused(tmp_path: Path, bad_gender: str) -> None:
    path = _write(
        tmp_path,
        "gender.csv",
        _table(f"{PLANTED_FIRST},{PLANTED_SURNAME},{bad_gender},group_a"),
    )
    error = _refusal(path)
    assert "gender" in str(error)
    _check(
        error,
        "gender",
        row=2,
        planted=(PLANTED_FIRST, PLANTED_SURNAME),
    )


@pytest.mark.parametrize(
    "bad_group", ["g" * 41, "group_a\n"], ids=["forty-one", "trailing-newline"]
)
def test_a_bad_group_is_refused(tmp_path: Path, bad_group: str) -> None:
    path = _write(
        tmp_path,
        "group.csv",
        _table(f'{PLANTED_FIRST},{PLANTED_SURNAME},female,"{bad_group}"'),
    )
    error = _refusal(path)
    assert "group" in str(error)
    _check(
        error,
        "group",
        row=2,
        planted=(PLANTED_FIRST, PLANTED_SURNAME),
    )


def test_a_duplicate_pair_is_refused(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "duplicate.csv",
        _table(
            f"{PLANTED_FIRST},{PLANTED_SURNAME},female,group_a",
            f"{PLANTED_FIRST},{PLANTED_SURNAME},male,group_b",
        ),
    )
    error = _refusal(path)
    _check(
        error,
        "duplicate",
        row=3,
        planted=(PLANTED_FIRST, PLANTED_SURNAME),
    )


def test_more_than_the_row_limit_is_refused(tmp_path: Path) -> None:
    rows = [f"a{index},s{index},female,group_a" for index in range(100_001)]
    path = _write(tmp_path, "rows.csv", _table(*rows))
    error = _refusal(path)
    _check(error, "rows")


def test_a_header_with_no_rows_is_refused(tmp_path: Path) -> None:
    path = _write(tmp_path, "none.csv", "first,surname,gender,group\n")
    error = _refusal(path)
    _check(error, "no_rows")


# --- field length ----------------------------------------------------------


def _fresh_process_message(path: Path, *, import_local_store: bool) -> str:
    if import_local_store:
        guard = "import beacon.groundtruth.local_store"
    else:
        guard = (
            'assert "beacon.groundtruth.local_store" not in sys.modules'
        )
    code = (
        "import sys\n"
        f"{guard}\n"
        "from beacon.bias_names import load_name_table\n"
        "try:\n"
        f"    load_name_table({str(path)!r})\n"
        "except ValueError as error:\n"
        "    print(error)\n"
        "else:\n"
        "    print('NO REFUSAL')\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    completed = subprocess.run(
        [sys.executable, "-B", "-c", code],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    assert completed.stderr == ""
    return completed.stdout


@pytest.mark.parametrize("length", [1001, 200_000])
@pytest.mark.parametrize("import_local_store", [False, True])
def test_field_length_is_refused_in_a_fresh_process(
    tmp_path: Path, length: int, import_local_store: bool
) -> None:
    path = _write(
        tmp_path,
        f"long-{length}-{import_local_store}.csv",
        _table(f"{'a' * length},B,female,group_a"),
    )
    message = _fresh_process_message(
        path, import_local_store=import_local_store
    )
    assert message.startswith("name table rule field_length: "), message


def test_a_field_of_exactly_the_limit_loads(tmp_path: Path) -> None:
    first = "a" * 1_000
    path = _write(
        tmp_path,
        "exactly.csv",
        _table(f"{first},B,female,group_a"),
    )
    assert load_name_table(path) == (
        NameEntry(first, "B", "female", "group_a"),
    )


# --- encodings and paths ---------------------------------------------------


def test_a_leading_byte_order_mark_is_accepted(tmp_path: Path) -> None:
    content = _table("Brenvia,Talmossen,female,group_a")
    path = _write(tmp_path, "bom.csv", b"\xef\xbb\xbf" + content.encode("utf-8"))
    assert load_name_table(path) == (
        NameEntry("Brenvia", "Talmossen", "female", "group_a"),
    )


def test_crlf_line_ends_load_the_same_entries(tmp_path: Path) -> None:
    lf = _write(
        tmp_path,
        "lf.csv",
        _table(
            "Brenvia,Talmossen,female,group_a",
            "Corlinde,Ashquivel,female,group_a",
        ),
    )
    crlf = _write(
        tmp_path,
        "crlf.csv",
        _table(
            "Brenvia,Talmossen,female,group_a",
            "Corlinde,Ashquivel,female,group_a",
        ).replace("\n", "\r\n"),
    )
    assert load_name_table(lf) == load_name_table(crlf)


def test_a_missing_file_raises_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_name_table(tmp_path / "absent.csv")


def test_a_bytes_path_raises_type_error(tmp_path: Path) -> None:
    path = _write(tmp_path, "bytes.csv", _table("Brenvia,Talmossen,female,group_a"))
    with pytest.raises(TypeError):
        load_name_table(str(path).encode("utf-8"))
