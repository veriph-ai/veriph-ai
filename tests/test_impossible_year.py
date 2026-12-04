"""A year the citation cannot have — decided without consulting any record.

🔑 THE ARM THAT JUSTIFIES THE CHECK is
`test_a_year_before_the_series_existed_flags_even_when_the_record_agrees`.
Measured 2026-09-03 on 861 corpus briefs, the three-source comparison VERIFIES
two of the ten impossible years, because the store row carries the same
impossible year the brief does — `61 F. Supp. 3d 740` to 2004 (the series began
2014) and `46 F.2d 84` to 1912 (1924). A check that reads the record cannot
catch the record, so this one reads none.

⚠️ AND THE ABSTENTION ARM IS NOT DECORATION. 48.9% of year-bearing citations in
that corpus name a series absent from the edition table, `U.S.` among them.
Silence there must never read as a pass, so it is tested as explicitly as the
flag is.
"""

from __future__ import annotations

import asyncio

from beacon.checks.base import CheckContext
from beacon.checks.citation_date import CitationDateCheck
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Claim, Determination, MatterContext, Severity


class _Identity:
    def attest(self) -> str:
        return "none/none [test] test direct"


class _Verifier:
    identity = _Identity()

    def assert_independent(self) -> None:
        return None


class _Audit:
    def append(self, *a, **k) -> str:
        return "no-audit"


class _Source:
    """A store that AGREES with whatever year it is given.

    That is the adversarial setting on purpose: the record corroborating the
    brief is what makes the three-source comparison return VERIFIED, so any
    FLAG produced under this source came from somewhere else.
    """

    name = "test"

    def __init__(self, year: int | None) -> None:
        self._year = year
        self.calls: list[str] = []

    def corpus_version(self):
        return {"snapshot": "test"}

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        self.calls.append(citation)
        r = Resolution(
            found=True,
            authority=Authority(citation=citation, case_name="A v. B", year=self._year, retrieved_from="test"),
            cluster_id=1,
        )
        r.name_confirmed = True
        r.year_evidence = self._year   # K agrees
        r.decided_year = None          # no Decided line, so F+K decide
        return r

    async def search(self, q, *, jurisdiction=None, limit=10):
        return []


def _all(cites: list[tuple[str, int]], *, record_year: int | None = None):
    """(per-citation findings, the run-level coverage note or None, the source).

    The note is separated by `claim_id is None` rather than by position, so a
    test never depends on the order findings happen to be appended in.
    """
    source = _Source(record_year if record_year is not None else cites[0][1])
    ctx = CheckContext(ground_truth=source, verifier=_Verifier(), audit=_Audit(), correlation_id="t",
                       context=MatterContext(jurisdiction="ca2"), content_digest="t")
    claim = Claim(claim_id="c1", text="x",
                  cited_authorities=[Authority(citation=c, case_name="A v. B", year=y) for c, y in cites])
    findings = asyncio.run(CitationDateCheck().run([claim], ctx)).findings
    notes = [f for f in findings if f.claim_id is None]
    assert len(notes) <= 1, "at most one run-level coverage note"
    return [f for f in findings if f.claim_id is not None], (notes[0] if notes else None), source


def _run(citation: str, brief_year: int, *, record_year: int | None = None):
    per_claim, _note, source = _all([(citation, brief_year)], record_year=record_year)
    assert len(per_claim) == 1
    return per_claim[0], source


# ---------------------------------------------------- the positive control first

def test_the_harness_verifies_an_agreeing_record_so_a_flag_means_something():
    """⭐ WITHOUT THIS, EVERY FLAG BELOW IS UNINTERPRETABLE.

    The source above corroborates the brief, so the three-source rule returns
    VERIFIED. Any FLAG in this file is therefore attributable to the
    impossible-year pre-check and to nothing else — which is the mutation
    control written as an assertion instead of as a comment.
    """
    f, _ = _run("978 F.3d 842", 1998)
    assert f.determination is Determination.VERIFIED


# ---------------------------------------------------- half two: before the series

def test_a_year_before_the_series_existed_flags_even_when_the_record_agrees():
    f, _ = _run("46 F.2d 84", 1912)
    assert f.determination is Determination.FLAGGED
    assert f.severity is Severity.WARNING
    assert "1924" in f.basis, "the basis must name the year the series began"
    assert "text supplied" in f.basis, "the finding is about the text, not about the filer"


def test_the_slack_year_is_not_flagged_and_one_year_earlier_is():
    """The boundary, in both directions — a bound only tested on one side is
    not shown to discriminate."""
    inside, _ = _run("46 F.2d 84", 1923)   # first_year - 1, inside the slack
    outside, _ = _run("46 F.2d 84", 1922)  # first_year - 2
    assert inside.determination is not Determination.FLAGGED
    assert outside.determination is Determination.FLAGGED


# ---------------------------------------------------- half one: later than now

def test_a_future_year_flags_without_consulting_the_record_at_all():
    f, source = _run("978 F.3d 842", 2099)
    assert f.determination is Determination.FLAGGED
    assert source.calls == [], "a future year is decided with no lookup; the store was consulted"


# ---------------------------------------------------- the abstention, tested

def test_a_series_absent_from_the_edition_table_is_not_checked():
    """🔴 `U.S.` is not in the table, so an absurd year passes this check.

    That is the honest state and it is why `coverage.py` states the 48.9%
    figure. A reader who assumes every citation is year-checked is wrong, and
    this test is what stops that assumption becoming true by accident.
    """
    f, _ = _run("410 U.S. 113", 1492)
    assert f.determination is not Determination.FLAGGED


# ---------------------------------------------------- the silence, disclosed


def test_what_was_not_year_checked_is_reported_rather_than_left_silent():
    """Rule 1, at the level of a whole run.

    A brief whose citations the table does not carry produces NO date findings
    from this check, which is indistinguishable from a brief whose dates were
    checked and found sound. The note is what separates those two.
    """
    _per, note, _ = _all([("410 U.S. 113", 1973)])
    assert note is not None, "an unchecked series must not pass in silence"
    assert note.determination is Determination.NOT_APPLICABLE
    assert "1 of 1" in note.summary
    assert "us" in note.basis, "the note must name WHICH series went unchecked"


def test_full_coverage_produces_no_note_because_nothing_was_skipped():
    """The mirror, and it has to be asserted or the note means nothing.

    A note on a run that skipped nothing would assert an absence of checking
    that did not happen — which is the same error, pointed the other way.
    """
    _per, note, _ = _all([("978 F.3d 842", 1998)])
    assert note is None


# ---------------------------------------------------- the table's own expiry


def test_a_run_discloses_what_it_skipped_but_never_calls_the_table_aged():
    """The per-run "reporter table
    looks out of date" verdict is gone. One brief's share is not a sample of
    the corpus, so ageing is a corpus re-measure against the 48.9% baseline.

    🔑 THE CONTROL is the first case: 1 of 1 and 12 of 12 uncovered are each far
    above baseline + tolerance, and BEFORE that change both said "out of date".
    This test fails on that code. The disclosure itself must survive.
    """
    for cites in ([("410 U.S. 113", 1973)], [(f"{400 + i} U.S. 113", 1973) for i in range(12)]):
        _p, note, _ = _all(cites)
        n = len(cites)
        assert note is not None, "the skipped citations are still disclosed"
        assert f"{n} of {n}" in note.summary and "us (" in note.basis
        assert "out of date" not in note.summary and "out of date" not in note.basis
        assert "ageing" not in note.basis and "above the" not in note.basis

    # 1 of 3 uncovered: disclosed the same way
    _p, steady, _ = _all([("410 U.S. 113", 1973), ("978 F.3d 842", 1998), ("46 F.2d 84", 1931)])
    assert steady is not None and "1 of 3" in steady.summary
    assert "out of date" not in steady.summary


# ---------------------------------------------------- the status, which is the point


def test_the_note_does_not_turn_a_clean_run_into_a_warning():
    """🔴 THE REGRESSION THAT MATTERS, and the first version failed it.

    `status_for` returns WARNING for any UNVERIFIED finding. Carried that way,
    this note turned a run in which EVERY citation's date verified into a
    warning — changing the value a caller branches on, on the strength of a
    disclosure rather than of anything about a citation.

    ⚠️ Asserted on the STATUS rather than on the determination, deliberately. A
    test that pins the determination pins today's implementation; this one pins
    the property that made the determination wrong, and it would survive a
    future change that carried the note some other way.
    """
    from beacon.schema import GateStatus, VerificationVerdict

    per, note, _ = _all([("978 F.3d 842", 1998), ("410 U.S. 113", 1998)])
    assert all(f.determination is Determination.VERIFIED for f in per), "fixture must be a clean run"
    assert note is not None, "and it must still carry the coverage note"
    assert VerificationVerdict.status_for(per) is GateStatus.PASSED
    assert VerificationVerdict.status_for(per + [note]) is GateStatus.PASSED


def test_the_note_is_not_read_as_the_check_having_not_run():
    """The MCP's not-run notice, at the source rather than at the guard.

    `_render` reports a check as not-run when it emits a run-level UNVERIFIED
    finding. A guard now excludes checks that returned verdicts, but this
    asserts the note never presents that shape in the first place — defence at
    both ends, since the guard is inference and this is not.
    """
    from beacon.mcp_server import _render
    from beacon.schema import GateStatus, VerificationVerdict

    per, note, _ = _all([("978 F.3d 842", 1998), ("410 U.S. 113", 1998)])
    verdict = VerificationVerdict(
        status=GateStatus.PASSED, findings=per + [note], conflict_log=[], audit_event_id="t"
    )
    assert _render(verdict)["checks_not_run"] == []

