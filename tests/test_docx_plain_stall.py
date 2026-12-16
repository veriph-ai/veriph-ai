"""A run of capitals after an open parenthesis must not stall the Word report's plain text.

Until 1.2.1 a pattern removed a parenthesized list of setting names, and "(" and 60 capitals
in a finding's text took about 11 s in `plain()`. Since 1.2.1 `plain()` prints a finding's text
as written, so the pattern and its scanner are gone; these timings stay as a guard.

Limit: a slowdown that stays under the 10 s time limit at these sizes is not caught.
"""

import os
import random
import re
import subprocess
import sys
import textwrap

import pytest

_CHILD = textwrap.dedent(
    """
    import time
    from beacon.docx_report import plain
    def once(n):
        worst = 0.0
        for s in ("Not found: (" + "A" * n, "x (" + "AB_C" * (n // 4) + " or", " " * n + "(" + "Q" * n + "="):
            t = time.perf_counter()
            plain(s)
            worst = max(worst, time.perf_counter() - t)
        return worst
    def timed(n):
        # the least of three timings, so a busy machine does not decide the ratio
        return min(once(n) for _ in range(3))
    print(" ".join(f"{timed(n):.6f}" for n in (3000, 6000, 24000)))
    """
)


def test_a_run_of_capitals_finishes_quickly():
    # The child finds the package where the parent did, installed or only on sys.path.
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    try:
        out = subprocess.run([sys.executable, "-c", _CHILD], capture_output=True, text=True, timeout=120, env=env)
    except subprocess.TimeoutExpired:
        pytest.fail("plain() did not finish within 120 s on a run of capitals after an open parenthesis")
    assert out.returncode == 0, out.stderr
    # Milliseconds on the build machine at every size; the regex took about 11 s at 60 capitals.
    # The bound is sized for the slowest gate machine under load, not the build machine.
    assert all(float(x) < 10.0 for x in out.stdout.split()), out.stdout
