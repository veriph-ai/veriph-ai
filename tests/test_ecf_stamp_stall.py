"""A planted run of spaces must not stall the court-filing stamp step on the brief.

The stamp pattern let the spaces after a field keyword ("Entry", "Doc", "Page") split
among its optional-space slots. "Case 1:21-cv-4 Entry" with 1,600 spaces and a letter
took 12 s, growing about 8x per doubling. The step runs on the whole brief, which the
other side can write, and no length cap applies. It is now a scanner whose time grows
with the length; it must give the regex's own matches, spans and output.

Limit: a slowdown that stays under the 10 s time limit at these sizes is not caught.
"""

import os
import random
import subprocess
import sys
import textwrap

import pytest

from beacon.textutil import strip_court_filing_furniture

_CHILD = textwrap.dedent(
    """
    import time
    from beacon.textutil import strip_court_filing_furniture as strip
    def once(n):
        worst = 0.0
        for kw in ("Entry", "Doc", "Page", "DktEntry", "Document:", "Date Filed"):
            s = "Case 1:21-cv-4 " + kw + " " * n + "X"
            t = time.perf_counter()
            strip(s)
            worst = max(worst, time.perf_counter() - t)
        return worst
    def timed(n):
        # the least of three timings, so a busy machine does not decide the ratio
        return min(once(n) for _ in range(3))
    print(" ".join(f"{timed(n):.6f}" for n in (3200, 6400, 25600)))
    """
)


def test_planted_spaces_finish_quickly():
    # The child finds the package where the parent did, installed or only on sys.path.
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    try:
        out = subprocess.run([sys.executable, "-c", _CHILD], capture_output=True, text=True, timeout=120, env=env)
    except subprocess.TimeoutExpired:
        pytest.fail("the filing-stamp step did not finish within 120 s on planted spaces")
    assert out.returncode == 0, out.stderr
    # Milliseconds on the build machine at every size; the regex took 12 s at 1,600 spaces.
    # The bound is sized for the slowest gate machine under load, not the build machine.
    assert all(float(x) < 10.0 for x in out.stdout.split()), out.stdout


_TOK = ["Case", "case", "CASE", "Case:", "Case #", "Case No.", "USCA11", "1:26-cv-00297-KES-EPG", "#2:19-bk-11",
        "25-70015", "12-345678", "Document", "Doc", "Doc.", "Doc #:", "45", "45-2", "Page", "Page:", "PageID",
        "Page ID", "PageID#:", "of", "7", "Filed", "Date Filed", "01/02/21", "1/2/2021", "Entry", "Entry ID:",
        "DktEntry:", "14.1", ":", "#", "-", "X", "the", "court",
        "\u017fase", "\u212aase", "\u0663\u0664", "\uff11\uff12", "\u0661:\u0662-cv-\u0663", "Entry \u0661\u0662"]
_SEP = [" ", "  ", "", "\t", "\n", ", ", "\u00a0", "\u2003", "\u3000", "\u200b", "\r\n"]


_FIELDS = ["Document 12", "Doc #: 45", "Page 7 of 30", "PageID#: 44", "Page ID 3", "Filed 01/02/20",
           "Date Filed: 1/2/2021", "Entry ID: 5", "DktEntry: 14.1", "Doc. 12-3", "Entry \u0661"]


def _stamp(r):
    s = r.choice(["Case ", "USCA11 Case: ", "case no. ", "CASE #"])
    s += r.choice(["1:26-cv-00297-KES-EPG", "25-70015", "#3:20-cr-7", "\u0661:\u0662-cv-\u0663"])
    for f in r.choices(_FIELDS, k=r.randint(1, 4)):
        s += r.choice([" ", "  ", "\u00a0", "\t", "\n", ""]) + f
    if r.random() < 0.4:  # one edit, so near misses are compared too
        i = r.randrange(len(s))
        s = s[:i] + r.choice(["", "X", " ", "-", "\u2003", "9"]) + s[i + 1:]
    return s


def _inputs(seed, n):
    r = random.Random(seed)
    for _ in range(n):
        if r.random() < 0.5:
            yield "Prose before. " + _stamp(r) + " prose after."
            continue
        parts = []
        for _ in range(r.randint(1, 14)):
            parts.append(r.choice(_TOK))
            if r.random() < 0.8:
                parts.append(r.choice(_SEP))
        yield "".join(parts)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_the_scanner_gives_the_regex_matches_on_generated_text(seed):
    from beacon.textutil import _ECF_STAMP_RE, _ECF_STAMP_REGEX

    matched = 0
    for s in _inputs(seed, 3000):
        want = [m.span() for m in _ECF_STAMP_REGEX.finditer(s)]
        assert list(_ECF_STAMP_RE.spans(s)) == want, repr(s)
        assert _ECF_STAMP_RE.findall(s) == _ECF_STAMP_REGEX.findall(s), repr(s)
        assert _ECF_STAMP_RE.sub("", s) == _ECF_STAMP_REGEX.sub("", s), repr(s)
        matched += bool(want)
    assert matched > 800  # the generator reaches the pattern


@pytest.mark.parametrize(
    "stamp",
    [
        "Case 1:26-cv-00297-KES-EPG Document 12 Filed 01/02/21 Page 7 of 30",
        "USCA11 Case: 21-1234 Document: 3 Date Filed: 01/02/2021 Page: 5",
        "Case: 25-70015 DktEntry: 14.1 Page 35 of 57",
        "Case 1:20-cv-1 Doc #: 45 Filed: 01/02/20 PageID#: 44",
    ],
)
def test_a_real_stamp_is_still_stripped(stamp):
    out, report = strip_court_filing_furniture(f"The court held that the claim fails.\n{stamp}\nIt affirmed.")
    assert "Case" not in out and "affirmed" in out and "claim fails" in out, (out, report)
