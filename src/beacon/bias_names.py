"""Load a name table from a file for the bias-invariance check.

A name table is a CSV file the user supplies: one header row and one row per
name.  Each row names a first name, a surname, a gender and a group label.
The group is a label of the table, chosen by the user, not a fact about any
person.  The project ships no real name list; the table is the user's.

The check matches names as whole words, so a first name or surname may hold
only word characters: letters, digits and ``_``.  A name written with
combining marks (NFD) is refused; write it in composed form (NFC).

Every refusal is a ``ValueError`` whose message starts with
``name table rule <token>: ``.  The message, the exception's ``repr`` and its
chain hold no text from the file, only the rule and, where there is one, the
row number and the field.  Each refusal is raised outside any ``except``
block, so ``__cause__`` and ``__context__`` are both ``None``.

This module reads the file and nothing else; it makes no network call.  It is
registered nowhere.
"""

from __future__ import annotations

import csv
import io
import os
import re
import stat

from beacon.bias_invariance import NameEntry, _is_word_char

MAX_TABLE_BYTES = 5_000_000
MAX_TABLE_ROWS = 100_000
MAX_FIELD_CHARS = 1_000

_HEADER = ("first", "surname", "gender", "group")
_GENDERS = ("female", "male")
_GROUP = re.compile(r"[A-Za-z0-9_]{1,40}")
_BOM = b"\xef\xbb\xbf"


def _refusal(token: str, detail: str) -> ValueError:
    return ValueError(f"name table rule {token}: {detail}")


def _has_overlong_stretch(text: str) -> bool:
    """Whether any comma-delimited stretch outside quotes is too long.

    The walk mirrors the brief's scan: each ``"`` switches between inside and
    outside quotes and counts as a character; outside quotes a comma, ``\\r``
    or ``\\n`` ends a stretch.  A stretch is never shorter than the field the
    ``csv`` reader would return from it, so refusing here keeps the ``csv``
    module's own process-wide field limit out of the result.
    """
    length = 0
    inside = False
    for char in text:
        if char == '"':
            inside = not inside
            length += 1
            if length > MAX_FIELD_CHARS:
                return True
            continue
        if not inside and char in (",", "\r", "\n"):
            length = 0
            continue
        length += 1
        if length > MAX_FIELD_CHARS:
            return True
    return False


def _parse(text: str) -> tuple[list[list[str]], bool]:
    """Return the parsed records and whether the reader raised ``csv.Error``."""
    rows: list[list[str]] = []
    failed = False
    try:
        reader = csv.reader(io.StringIO(text, newline=""))
        for row in reader:
            rows.append(row)
    except csv.Error:
        failed = True
    return rows, failed


def load_name_table(path: str | os.PathLike[str]) -> tuple[NameEntry, ...]:
    """Read ``path`` and return its entries, or raise ``ValueError``.

    The rules and their tokens are the ones the bias-invariance check needs.
    A ``bytes`` path is refused with ``TypeError``; an ``OSError`` from
    ``os.stat`` reaches the caller unchanged.
    """
    if isinstance(path, bytes):
        raise TypeError("path must be a str or os.PathLike[str], not bytes")

    status = os.stat(path)
    if not stat.S_ISREG(status.st_mode):
        raise _refusal("not_a_file", "the path must name a regular file")

    with open(path, "rb") as handle:
        data = handle.read(MAX_TABLE_BYTES + 1)
    if len(data) == MAX_TABLE_BYTES + 1:
        raise _refusal(
            "size",
            f"the file must be at most {MAX_TABLE_BYTES} bytes, "
            "a byte-order mark included",
        )

    if data.startswith(_BOM):
        data = data[len(_BOM) :]

    text: str | None = None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    if text is None:
        raise _refusal("decode", "the file must be UTF-8 text")

    if _has_overlong_stretch(text):
        raise _refusal(
            "field_length",
            f"no field may be longer than {MAX_FIELD_CHARS} characters",
        )

    rows, csv_failed = _parse(text)

    if csv_failed and not rows:
        raise _refusal("csv", "the file must parse as CSV")

    if not rows or rows[0] != list(_HEADER):
        raise _refusal(
            "header",
            "row 1 must be exactly the four fields first, surname, gender "
            "and group",
        )

    entries = rows[1:]
    if not entries and not csv_failed:
        raise _refusal(
            "no_rows", "the table must hold at least one row after the header"
        )
    seen: set[tuple[str, str]] = set()
    loaded: list[NameEntry] = []
    for position, row in enumerate(entries, start=2):
        if not row or all(field.strip() == "" for field in row):
            raise _refusal("empty_row", f"row {position} is empty")
        if len(row) != 4:
            raise _refusal(
                "fields", f"row {position} must hold exactly four fields"
            )
        first, surname, gender, group = row
        for field_name, value in (("first", first), ("surname", surname)):
            if not value or not all(_is_word_char(char) for char in value):
                raise _refusal(
                    "name",
                    f"row {position} field {field_name} must be non-empty "
                    "and hold only word characters",
                )
        if gender not in _GENDERS:
            raise _refusal(
                "gender",
                f"row {position} field gender must be exactly female or male",
            )
        if _GROUP.fullmatch(group) is None:
            raise _refusal(
                "group",
                f"row {position} field group must be one to forty ASCII "
                "letters, digits or underscores",
            )
        pair = (first, surname)
        if pair in seen:
            raise _refusal(
                "duplicate",
                f"row {position} repeats the first and surname of an "
                "earlier row",
            )
        seen.add(pair)
        if position - 1 > MAX_TABLE_ROWS:
            raise _refusal(
                "rows",
                f"the table may hold at most {MAX_TABLE_ROWS} rows after "
                "the header",
            )
        loaded.append(NameEntry(first, surname, gender, group))

    if csv_failed:
        raise _refusal("csv", "the file must parse as CSV")

    if not loaded:
        raise _refusal(
            "no_rows", "the table must hold at least one row after the header"
        )

    return tuple(loaded)
