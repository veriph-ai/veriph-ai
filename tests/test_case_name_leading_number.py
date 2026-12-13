"""A case name that begins with a number keeps it: "412 Harbor, Inc. v. State Liquor Board".

Both name sources started the plaintiff after the number, so the extracted case name was
"Harbor, Inc. v. State Liquor Board", and the name comparison read a name the brief does not
print. A leading token of one to three digits is now kept when one space separates it from an
uppercase name that does not begin with a reporter, and the token before it does not end in a
digit or a period. A four-digit year before a case name is never taken. Every case name and
citation here is made up.
"""
from __future__ import annotations

import pytest

from beacon import extract as E

CITE = "101 A.2d 1 (1955)"


def _names(text: str) -> list[str | None]:
    return [a.case_name for a in E.extract_citations(text)]


# --- the fix -------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, name", [
    (f"The court held in 412 Harbor, Inc. v. State Liquor Board, {CITE}, that a license is a privilege.",
     "412 Harbor, Inc. v. State Liquor Board"),
    (f"412 Harbor, Inc. v. State Liquor Board, {CITE}.", "412 Harbor, Inc. v. State Liquor Board"),
    (f"See 412 Harbor, Inc. v. State Liquor Board, {CITE}.", "412 Harbor, Inc. v. State Liquor Board"),
    (f"Accord 7 Eleven, Inc. v. Doe, {CITE}.", "7 Eleven, Inc. v. Doe"),
    (f"See Roe v. Wade, 410 U.S. 113 (1973); 55 Pine Corp. v. Doe, {CITE}.", "55 Pine Corp. v. Doe"),
    ("See 412 Harbor, Inc. v. State Liquor Board, 2020 WL 1234567, at *2 (D. Me. Mar. 3, 2020).",
     "412 Harbor, Inc. v. State Liquor Board"),
])
def test_a_leading_number_stays_in_the_case_name(text, name):
    assert name in _names(text)


def test_the_regex_path_keeps_the_number_too():
    # The neutral cite in its printed form ("2019-Ohio-1234") is the regex path's
    # authority; eyecite's is the normalized "2019 Ohio 1234". Each carries its own name.
    text = "See 412 Harbor v. Board, 2019-Ohio-1234."
    by_cite = {a.citation: a.case_name for a in E.extract_citations(text)}
    assert by_cite.get("2019-Ohio-1234") == "412 Harbor v. Board"
    assert all(m.citation != "2019-Ohio-1234" for m in E._eyecite_matches(text))


# --- controls: what is never taken ---------------------------------------------------------------

@pytest.mark.parametrize("text, name", [
    # a four-digit year before a case name stays out of it
    (f"In 1955 Smith v. Jones, {CITE}, held so.", "Smith v. Jones"),
    # a number after a period: a pin cite or a sentence end
    (f"See id. at 12. 412 Harbor, Inc. v. State Liquor Board, {CITE}.", "Harbor, Inc. v. State Liquor Board"),
    # a number after a digit: the end of an earlier citation
    (f"See Roe v. Wade, 410 U.S. 113 412 Harbor v. Board, {CITE}.", "Harbor v. Board"),
    # a number before a reporter is its volume, not part of a name
    ("As held in Alder 407 U.S. v. Birch Lobby, Inc., 477 U.S. 242 (1986).", "U.S. v. Birch Lobby, Inc."),
    # no number: unchanged
    (f"The rule is old. Harbor v. Board, {CITE}.", "Harbor v. Board"),
])
def test_what_is_not_taken(text, name):
    names = _names(text)
    assert name in names
    assert not any(n and n != name and n.endswith(name) for n in names)


@pytest.mark.parametrize("before, name, want", [
    ("held in 412 ", "Harbor v. Board", "412 Harbor v. Board"),
    ("412 ", "Harbor v. Board", "412 Harbor v. Board"),
    ("held in 1955 ", "Harbor v. Board", "Harbor v. Board"),       # four digits
    ("held in 41255 ", "Harbor v. Board", "Harbor v. Board"),      # five digits
    ("at 12. 412 ", "Harbor v. Board", "Harbor v. Board"),         # after a period
    ("U.S. 113 412 ", "Harbor v. Board", "Harbor v. Board"),       # after a digit
    ("held in 412  ", "Harbor v. Board", "Harbor v. Board"),       # two spaces
    ("held in 412\n", "Harbor v. Board", "Harbor v. Board"),       # not a space
    ("held in A412 ", "Harbor v. Board", "Harbor v. Board"),       # not a whole token
    ("held in 412 ", "harbor v. Board", "harbor v. Board"),        # lowercase name
    ("Alder 407 ", "U.S. v. Birch Lobby", "U.S. v. Birch Lobby"),  # a reporter: a volume
])
def test_the_rule(before, name, want):
    text = before + name
    assert E._with_leading_number(text, len(before), name) == want
