"""constraints.txt pins every runtime and MCP dependency to one tested version.

1.0.0 shipped no dependency lock: an install took the newest versions the
package allowed, which were not the versions the release tests ran on. 1.0.2
ships constraints.txt, the versions of the 2026-12-03 release check (P3), and
the Windows CI installs with it.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONSTRAINTS = ROOT / "constraints.txt"


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _req_name(req: str) -> str:
    return _norm(re.split(r"[<>=!~;\[ ]", req.strip(), maxsplit=1)[0])


def _pins() -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in CONSTRAINTS.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, version = line.partition("==")
        assert sep and version and " " not in version, f"not an exact pin: {line!r}"
        assert _norm(name) not in pins, f"pinned twice: {name}"
        pins[_norm(name)] = version
    return pins


def test_the_file_exists_and_every_line_is_one_exact_pin():
    assert CONSTRAINTS.is_file()
    assert len(_pins()) >= 1


def test_it_does_not_pin_veriph_ai_itself_or_a_local_file():
    text = CONSTRAINTS.read_text(encoding="utf-8")
    body = [l for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#")]
    assert not any(_norm(l.partition("==")[0]) == "veriph-ai" for l in body)
    assert not any("@" in l or "file:" in l for l in body)


def test_every_runtime_and_mcp_dependency_is_pinned():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    wanted = {_req_name(r) for r in project["dependencies"]}
    wanted |= {_req_name(r) for r in project["optional-dependencies"]["mcp"]}
    missing = sorted(wanted - set(_pins()))
    assert not missing, f"not pinned in constraints.txt: {missing}"


def test_the_windows_ci_installs_with_it():
    workflow = (ROOT / ".github" / "workflows" / "windows.yml").read_text(encoding="utf-8")
    assert "-c constraints.txt" in workflow
