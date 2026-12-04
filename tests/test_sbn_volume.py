"""short_by_name volume agreement: a two-sided check.

POSITIVE: a short form that shares a name word with the cited case but carries ANOTHER volume
          is withheld. Without the volume test both cases are kept.
NEGATIVES: a correct short form still attaches:
  N1 same volume, same reporter -> resolves by `group` (never reaches the volume test);
  N2 same volume, a reporter spelling `group` does not equate -> reaches `short_by_name` with a
     name match and an EQUAL volume: the keep side of the volume test;
  N3 a name-only short form with no volume -> the volume test does not apply.
CONTROL: a short form naming another case withholds (unchanged).
"""
from __future__ import annotations

import pytest

from beacon.checks.attachment import Attachment

B = "303 F.3d 404"
Q = "a short-form quotation in the passage."
TAIL = "; see Gamma v. Delta, 303 F.3d 404 (2d Cir. 2001)."
GEN = "897 F.3d 1225"
GTAIL = "; see City & Cnty. of San Francisco v. Trump, 897 F.3d 1225 (9th Cir. 2018)."


def _d(short: str, tail: str = TAIL, cited: str = B) -> dict:
    return Attachment(f"Courts agree that “{Q}” {short}{tail}").decide(Q, cited)


@pytest.mark.parametrize("short,tail,cited", [
    ("Gamma, 677 F.3d at 1278", TAIL, B),                   # shared name word, another volume
    ("In re Aiken\n\nCnty., 725 F.3d at 259", GTAIL, GEN),  # a line break cuts the name to its generic word
], ids=["shared-name-other-volume", "row-10240-shape"])
def test_a_different_volume_withholds(short, tail, cited):
    d = _d(short, tail, cited)
    assert d["located"] and d["resolved"][0] == "short_by_name" and d["moved"], d


def test_n1_same_volume_same_reporter_attaches_by_group():
    d = _d("Gamma, 303 F.3d at 406")
    assert d["resolved"][0] == "group" and not d["moved"], d


def test_n2_same_volume_reaches_the_volume_test_and_attaches():
    d = _d("Gamma, 303 F. App'x at 406")
    assert d["resolved"][0] == "short_by_name" and not d["moved"], d


def test_n3_no_volume_attaches():
    d = _d("Gamma, supra, at 406")
    assert d["resolved"][0] == "short_by_name" and not d["moved"], d


def test_control_another_name_withholds():
    d = _d("Anago, 677 F.3d at 1278")
    assert d["resolved"][0] == "short_by_name" and d["moved"], d
