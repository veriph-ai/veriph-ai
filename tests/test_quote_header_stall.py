"""A planted run of stamp fields must not stall the quote check.

The brief-header pattern let each "Entry 1", "Doc 1" or "DktEntry 1" field split its spaces
two or three ways. With no closing page field the engine tried every split, so "Case 1" and 16
repeats of "Entry 1" (138 characters) took 13 s, tripling per field. A brief from the other side
is untrusted input and could carry that on purpose. The quotation cap is 600 characters, so the
time is checked at several lengths up to the cap, in a child process with a time limit, so a
regression fails here instead of hanging the run. Real stamps must still be stripped.

Limit: a slowdown that stays under the 0.8 s and 0.5 s time limits at these sizes is not caught.
"""

import subprocess
import sys
import textwrap

import pytest

from beacon.checks import quote_integrity as Q

_CHILD = textwrap.dedent(
    """
    import sys, time
    from beacon.checks.quote_integrity import _C2_BRIEF_HEADER_RE as R
    worst = 0.0
    for unit in ("Entry 1 ", "Doc 1 ", "DktEntry 1 ", "Doc #: 1 ", "Entry ID: 1 "):
        for n in (8, 16, 32, 64, 600):
            s = ("Case 1 " + unit * n)[:600]
            t = time.perf_counter()
            R.sub(" ", s)
            worst = max(worst, time.perf_counter() - t)
    print(f"{worst:.6f}")
    """
)


#: Shapes, not only one: the second stall ("Case " + digits + " Entry" + spaces, 18.8 s at 600
#: characters under the atomic-group regex) and a third family ("Doc", "Document" or "DktEntry"
#: then a long run of tabs or spaces, growing 8x per doubling) were missed by a test of one
#: shape. Every unit is repeated with every separator, with and without a closing page field.
_SHAPES_CHILD = textwrap.dedent(
    """
    import itertools, time
    from beacon.checks.quote_integrity import _C2_BRIEF_HEADER_RE as R
    CAP = 600
    UNITS = ["Case ", "Case:", "Case No. ", "USCA1 ", "1 ", "12 ", "1", " ", "\\t", ",", ", ", ":", "#", ".", "-",
             "/", "\\n", "Doc", "Doc ", "Document ", "Entry", "Entry ", "Entry ID", "Entry ID:", "DktEntry",
             "DktEntry:", "ID", "ID:", "ECF No.", "Filed", "Filed on ", "Date ", "Entered ", "Desc ", "Main ",
             "in ", "in TX", "TXSD", "Page", "Page ", "PageID", "of ", "01/03/20", "1/2/", "12:34", "X"]
    def fill(units, tail):
        s = ""
        for u in itertools.cycle(units):
            if len(s) + len(u) + len(tail) > CAP:
                break
            s += u
        return s + tail
    shapes = []
    for d in range(10, 400, 30):
        for field in (" Entry", " Doc", " Document", " DktEntry"):
            for gap in (" ", "\\t"):
                shapes.append("Case " + "1" * d + field + gap * (CAP - d - 20) + "X")
    for u in UNITS:
        for sep in ("", " ", ", ", "\\t", "1", " 1 "):
            for tail in ("", "X", " Page 7"):
                shapes.append(fill(["Case 1", sep, u], tail))
                shapes.append("Case 1" + fill([u, sep], tail))
    worst = 0.0
    for s in shapes:
        t = time.perf_counter()
        R.sub(" ", s)
        worst = max(worst, time.perf_counter() - t)
    def timed(n):
        # the least of three timings, so a busy machine does not decide the result
        s = "Case " + "1" * (n // 3) + " Entry" + " " * (n - n // 3 - 12) + "X"
        best = None
        for _ in range(3):
            t = time.perf_counter()
            R.sub(" ", s)
            d = time.perf_counter() - t
            best = d if best is None else min(best, d)
        return best
    print(" ".join(f"{x:.6f}" for x in (worst, timed(600), timed(1200), timed(2400))))
    """
)


def test_every_shape_up_to_the_cap_finishes_quickly():
    try:
        out = subprocess.run([sys.executable, "-c", _SHAPES_CHILD], capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        pytest.fail("the brief-header step did not finish within 60 s on the shape grid")
    assert out.returncode == 0, out.stderr
    # The grid's worst shape, then one long shape at 600, 1,200 and 2,400 characters. About 3 ms
    # on the build machine and 0.126 s on the slowest gate machine under load; the old regex
    # took 18.8 s on one shape.
    assert all(float(x) < 0.8 for x in out.stdout.split()), out.stdout


def test_planted_stamp_fields_up_to_the_cap_finish_quickly():
    try:
        out = subprocess.run([sys.executable, "-c", _CHILD], capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        pytest.fail("the brief-header pattern did not finish within 30 s on planted stamp fields")
    assert out.returncode == 0, out.stderr
    # Linear time is well under a millisecond here; the bound only has to separate that
    # from the old growth (13 s at 138 characters), with room for a slow test machine.
    assert float(out.stdout) < 0.5, out.stdout


@pytest.mark.parametrize(
    "stamp",
    [
        "Case 1:21-cv-00456-ABC Document 12 Filed 01/02/21 Page 7 of 30",
        "Case: 25-1234, 04/13/2026, DktEntry: 14.1, Page 35 of 57",
        "Case 2:19-bk-11 Doc 5 Filed 01/02/20 Entered 01/03/20 12:34:56 Desc Main Document Page 2 of 9",
        "Case: 21-1234 Document: 12 Page: 7 Date Filed: 01/02/2021",
        "Case 3:20-cr-7 ECF No. 5 Filed on 01/02/20 in TXSD Page 4 of 8",
        "Case 1:20-cv-1 Doc #: 45 Filed: 01/02/20 PageID#: 44",
        "USCA11 Case: 21-1 Document: 3 Date Filed: 01/02/2021 Page: 5 of 6",
    ],
)
def test_a_real_filing_stamp_is_still_stripped(stamp):
    quote = f"the court held {stamp} that the claim fails"
    assert Q._c2_strip_header(quote).split() == "the court held that the claim fails".split()


def test_words_between_case_and_page_are_still_not_a_stamp():
    # The fields stay closed token shapes: a planted clause is not stripped.
    quote = "Case 1 and the court found nothing Page 7"
    assert Q._c2_strip_header(quote) == quote
