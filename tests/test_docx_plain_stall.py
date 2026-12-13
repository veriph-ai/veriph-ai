"""A run of capitals after an open parenthesis must not stall the Word report's plain text.

The pattern that removes a parenthesized list of setting names let a run of capitals split
into setting-name tokens in every possible way, because the separator between names was
optional. "(" and 60 capitals in a finding's text, such as an unfound quotation the brief
wrote, took about 11 s in `plain()` for that row. It is now a scanner whose time grows with
the length; it must give the regex's own matches and output.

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


_TOK = ["(", ")", "((", "))", "A", "AB", "ABC", "ABCD", "BEACON_URL", "CLOUD_MODEL", "X1_2",
        "A=1", "MODEL=off", "=", "=\u00e9t\u00e9", "or", "and", "OR", ",", ", ", " or ", " and ", "a", "Abcd",
        "\u00c9COLE", "\u0391\u0392\u0393\u0394", "\uff21\uff22\uff23\uff24", "\u0661\u0662", "_", "9", "-"]
_SEP = ["", "", " ", "  ", "\t", "\n", "\u00a0", "\u2003", "\u3000", "\r\n"]


def _settings(r):
    names = r.choices(["BEACON_URL", "CLOUD_MODEL", "ABCD", "X1_2", "NETWORK=off"],
                      k=r.randint(1, 4))
    s = r.choice(["", " ", "  ", "\n"]) + "("
    for i, n in enumerate(names):
        s += n + (r.choice([",", ", ", " or ", " and ", "", " "]) if i < len(names) - 1 else "")
    s += r.choice([")", ")", "", "))"])
    if r.random() < 0.4:  # one edit, so near misses are compared too
        i = r.randrange(len(s))
        s = s[:i] + r.choice(["", "a", " ", "(", ")", "=", "\u00c9"]) + s[i + 1:]
    return s


#: The reference regex is the slow one: its time multiplies across the names in one list,
#: so an input holds at most 24 name characters in all.
_NAME_CHAR = re.compile(r"[A-Z0-9_]")


def _draw(r):
    if r.random() < 0.5:
        return "Set it up" + _settings(r) + " first."
    parts = []
    for _ in range(r.randint(1, 14)):
        parts.append(r.choice(_TOK))
        if r.random() < 0.7:
            parts.append(r.choice(_SEP))
    return "".join(parts)


def _inputs(seed, n):
    r = random.Random(seed)
    yield ""
    for _ in range(n):
        s = _draw(r)
        while len(_NAME_CHAR.findall(s)) > 24:
            s = _draw(r)
        yield s


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_the_scanner_gives_the_regex_matches_on_generated_text(seed):
    from beacon.docx_report import _PLAIN, _SETTING_LIST_REGEX

    scanner = _PLAIN[3][0]
    matched = 0
    for s in _inputs(seed, 3000):
        want = [m.span() for m in _SETTING_LIST_REGEX.finditer(s)]
        assert list(scanner.spans(s)) == want, repr(s)
        assert scanner.sub("", s) == _SETTING_LIST_REGEX.sub("", s), repr(s)
        matched += bool(want)
    assert matched > 400  # the generator reaches the pattern


def test_setting_names_are_still_removed():
    from beacon.docx_report import plain

    out = plain("No model was set (BEACON_LOCAL_VERIFIER_URL or BEACON_CLOUD_MODEL), so the check did not run.")
    assert "BEACON" not in out and "did not run" in out, out
