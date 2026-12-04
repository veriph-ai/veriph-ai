"""Existence parse form.

`_precheck` parses `_parse_form(citation)`: whitespace runs collapsed and a spaced series ordinal joined
("F. 3d" -> "F.3d"). Both NONE rows were declined as "does not parse" for exactly these two reasons.
The messages keep the citation AS WRITTEN, and the guards (short form, statute) are unchanged.
"""
import re

import pytest

from beacon.extract import normalize_citation
from beacon.groundtruth.courtlistener import CourtListenerSource, _parse_form
from beacon.groundtruth.local_store import canonical_key

# parsecount.py, the measurement that defined the population, verbatim.
def _parsecount_B(c: str) -> str:
    a = re.sub(r"\s+", " ", c).strip()
    return re.sub(r"\b(F|P|So|S\.W|N\.E|N\.W|A|S\.E)\.\s+(\d(?:d|th))\b", r"\1.\2", a)


def _src():
    return CourtListenerSource(api_token="stub-token")   # never the no-argument constructor


@pytest.mark.parametrize("raw", ["182 F. Supp.\n3d 220", "163 F. 3d 1000"])
def test_the_two_none_strings_now_parse(raw):
    assert normalize_citation(raw)[0] is None            # the defect, at the raw string
    early, base = _src()._precheck(raw)
    assert early is None and base is not None
    assert canonical_key(base) == canonical_key(" ".join(raw.split()).replace("F. 3d", "F.3d"))


@pytest.mark.parametrize("raw", ["123 F.3d 456", "182 F. Supp. 3d 220", "555 U.S. 1"])
def test_a_citation_that_already_parsed_is_unchanged(raw):
    assert _parse_form(raw) == raw
    assert _src()._precheck(raw) == (None, normalize_citation(raw)[0])


def test_a_short_form_still_takes_its_guard():
    early, base = _src()._precheck("182 F. Supp.\n3d at 225")
    assert base is None and early.not_applicable and "short-form" in early.unavailable_reason


def test_a_statute_still_takes_its_guard_and_is_named_as_written():
    raw = "42  U.S.C.\n§ 1983"
    early, base = _src()._precheck(raw)
    assert base is None and early.coverage_gap and repr(raw) in early.unavailable_reason


def test_an_unparsed_string_is_still_named_as_written():
    raw = "Id. at\n5"
    early, _ = _src()._precheck(raw)
    assert early.not_applicable and repr(raw) in early.unavailable_reason


@pytest.mark.parametrize("raw", [
    "182 F. Supp.\n3d 220", "163 F. 3d 1000", "5 So. 2d 7", "9 S.W. 3d 1", "7 N.E. 2d  8", "1 P. 3d 2",
    "2 A. 3d 3", "4 S.E. 2d 5", "6 N.W. 2d 7", "8 F. 4th 9", "10 Cal. App. 4th 11", "12 F.\t3d 13",
])
def test_the_fix_equals_the_measurement(raw):
    """The population was measured with parsecount.py; the fix must not drift from it."""
    assert _parse_form(raw) == _parsecount_B(raw)
