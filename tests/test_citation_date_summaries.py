"""Each unverified year row says what could not be confirmed.

Every unverified row of the date check used one shared summary, "Could not verify -
ground truth unavailable", and the Word report writes those words as "the case text was
not available". Only one branch means that: the citation did not resolve. The other six
had the case record and failed for a reason of their own, so each now names it. Each case
first asserts the branch by its basis, so a summary test cannot pass on the wrong branch.
"""

from __future__ import annotations

import pytest

from beacon.schema import Determination
from test_citation_date_check import _resolution, _run

OLD = "ground truth unavailable"


def _ambiguous():
    r = _resolution(D=None, F=2020, K=None)
    r.identity_ambiguous = True
    return r


def _unread():
    r = _resolution(D=None, F=2020, K=2020)
    r.decided_line = "unread"
    return r


CASES = [
    pytest.param(2020, lambda: _resolution(D=2020, F=2020, K=2020, name_confirmed=False),
                 "the case identity is not confirmed",
                 "Year not checked — the case could not be confirmed as the one cited", id="identity"),
    pytest.param(2020, _ambiguous,
                 "more than one decision may sit at this citation",
                 "Year not checked — more than one decision may sit at this citation", id="ambiguous"),
    pytest.param(2020, _unread,
                 "the opinion's Decided line could not be read",
                 "Could not verify — the opinion's Decided line could not be read", id="decided-line-unread"),
    pytest.param(2020, lambda: _resolution(D=2999, F=2999, K=2999),
                 "every record source carries a year no decided case can have",
                 "Could not verify — every date in the case record is later than this year", id="record-impossible"),
    pytest.param(2019, lambda: _resolution(D=2020, F=2019, K=None),
                 "the record disagrees with itself",
                 "Could not verify — the case record's dates disagree with each other", id="record-disagrees"),
    pytest.param(2020, lambda: _resolution(D=None, F=2020, K=None),
                 "the record carries no Decided line and its date_filed",
                 "Could not verify — the decision date could not be confirmed from the case record", id="no-corroboration"),
]


@pytest.mark.parametrize("cited_year, make, branch, summary", CASES)
def test_each_unverified_year_row_names_its_reason(cited_year, make, branch, summary):
    finding, _ = _run(cited_year, make())
    assert finding.determination is Determination.UNVERIFIED, finding
    assert branch in finding.basis, finding.basis
    assert finding.summary == summary, finding.summary
    assert OLD not in finding.summary


@pytest.mark.parametrize("cited_year, make, branch, summary", CASES)
def test_the_word_report_keeps_each_summary_as_written(cited_year, make, branch, summary):
    from beacon.docx_report import plain

    assert plain(summary) == summary


def test_a_citation_that_did_not_resolve_keeps_the_source_wording():
    finding, _ = _run(2020, _resolution(D=None, F=None, K=None, found=False))
    assert finding.determination is Determination.UNVERIFIED, finding
    assert "the year could not be checked: not found" in finding.basis, finding.basis
    assert finding.summary == "Could not verify — " + OLD
