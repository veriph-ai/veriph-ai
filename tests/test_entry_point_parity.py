"""The suite must give the same answer however it is invoked.

🔴 IT DID NOT. Measured at 9b898d2: `.venv/bin/pytest tests/` failed
`test_the_tombstone_stays_deleted` with `ModuleNotFoundError: No module named
'evals'`, while `.venv/bin/python -m pytest tests/` passed 1170.

That test imports `evals.citation_eval.harness.currency_screen`. `evals/` is a
namespace package, there was no root conftest.py, and no pythonpath was set — so
the import resolved only when the repo root happened to be on `sys.path`, which
`python -m pytest` supplies from cwd and the pytest binary does not.

⚠️ THE FAILING FORM IS THE ONE A CI RUNNER REACHES FOR. A green local
`python -m pytest` was not evidence about a runner invoking `pytest` directly.

🔑 `pythonpath = ["."]` in pyproject fixes it. This test is what makes it a
CONTROL rather than a configuration line: delete the setting and this fails,
naming the cause. A fix nothing asserts is a fix until someone tidies it.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VENV_PYTEST = ROOT / ".venv" / "bin" / "pytest"

#: The test that exercises the namespace-package import. Targeted rather than
#: running the whole suite twice: this is the property under test, and a
#: full-suite subprocess would add ~4s per entry point for no extra coverage.
TARGET = "tests/test_adverse_authority_detection.py::test_the_tombstone_stays_deleted"


def _run(argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv, cwd=ROOT, capture_output=True, text=True, timeout=300,
    )


@pytest.mark.skipif(not VENV_PYTEST.exists(), reason="venv pytest binary not present")
def test_the_pytest_binary_and_python_m_pytest_agree():
    """POSITIVE CONTROL for the pythonpath pin.

    Both invocations must pass. Before the fix the first failed and the second
    passed, and nothing in either run said which sys.path it had.
    """
    direct = _run([str(VENV_PYTEST), TARGET, "-q"])
    module = _run([sys.executable, "-m", "pytest", TARGET, "-q"])

    assert direct.returncode == module.returncode, (
        "the suite's result depends on which entry point invoked it.\n"
        f"  {VENV_PYTEST.name}: rc={direct.returncode}\n"
        f"  python -m pytest: rc={module.returncode}\n"
        "Check `pythonpath` in [tool.pytest.ini_options].\n"
        f"--- direct ---\n{direct.stdout[-1500:]}"
    )
    assert direct.returncode == 0, direct.stdout[-1500:]


@pytest.mark.skipif(not VENV_PYTEST.exists(), reason="venv pytest binary not present")
def test_the_namespace_import_resolves_under_the_bare_binary():
    """The specific import that broke, asserted directly.

    ⭐ Separate from the parity test on purpose: parity would also be satisfied
    if BOTH entry points failed, and a test that passes when everything is
    broken is the defect this repository keeps finding.
    """
    r = _run([str(VENV_PYTEST), TARGET, "-q"])
    assert "No module named 'evals'" not in (r.stdout + r.stderr), r.stdout[-1500:]
    assert r.returncode == 0, r.stdout[-1500:]
