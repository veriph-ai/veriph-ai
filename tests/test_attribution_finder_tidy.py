"""The tidy round: pronoun appositives, the colon, and comments that are true.

Each row of the brief's table names a sentence and the claims it must yield. A
pronoun takes no appositive however it is spelled, and a colon counts straight
after a complement cue. The last two tests check the module's own comments: a
constant has no source of its own, so the whole module's source is read.
"""

from __future__ import annotations

import inspect

import pytest

import beacon.attribution as attribution
from beacon.attribution import extract_attributions

NO_CLAIM: list[tuple[str | None, str]] = []

ROWS: list[tuple[str, list[tuple[str | None, str]]]] = [
    ("I, the undersigned, said the bridge would close.", NO_CLAIM),
    ("You, the reader, said the bridge would close.", NO_CLAIM),
    ("Then He, the director, said the bridge would close.", NO_CLAIM),
    ("He, the director, said the bridge would close.", NO_CLAIM),
    (
        "Maria Okafor, the director, said the bridge would close.",
        [("Maria Okafor", "said")],
    ),
    ("I said the bridge would close.", [(None, "said")]),
    ("Maria Okafor predicted : the bridge would close.", NO_CLAIM),
    (
        "Maria Okafor predicted: the bridge would close.",
        [("Maria Okafor", "predicted")],
    ),
    (
        "Maria Okafor denied\nthat the bridge would close.",
        [("Maria Okafor", "denied")],
    ),
    (
        "Maria Okafor, the city's director, predicted : the bridge would close.",
        NO_CLAIM,
    ),
]


@pytest.mark.parametrize(("text", "expected"), ROWS)
def test_the_table_rows(text: str, expected: list[tuple[str | None, str]]) -> None:
    claims = [(claim.speaker, claim.cue) for claim in extract_attributions(text)]
    assert claims == expected


OLD_PHRASES = (
    "or a pronoun, with or without an intervening appositive",
    "is lower case",
)

OLD_COMMENTS = (
    "#: counts straight after a name or a pronoun, with or without an intervening\n"
    "#: appositive, and needs no complement to do so.\n"
    "#: A name, then an appositive, then a cue. The appositive is lower case, one to\n"
    "#: eighty characters, and holds no comma, period, quotation mark, semicolon,\n"
)


def _joined_comments(source: str) -> str:
    """Join the stripped `#:` comment lines of source with single spaces."""
    comments = [
        line.lstrip()[2:].strip()
        for line in source.splitlines()
        if line.lstrip().startswith("#:")
    ]
    return " ".join(comments)


def test_the_comments_no_longer_hold_these_phrases() -> None:
    joined = _joined_comments(inspect.getsource(attribution))
    for phrase in OLD_PHRASES:
        assert phrase not in joined


def test_the_old_comments_hold_each_phrase_as_spelled() -> None:
    joined = _joined_comments(OLD_COMMENTS)
    for phrase in OLD_PHRASES:
        assert phrase in joined
