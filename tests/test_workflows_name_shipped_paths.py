"""Every repo path a workflow step names exists in this tree.

The workflows ship in the release tree, which leaves some files out. windows.yml once ran
scripts/build_release_tree.py with release/LEAVE-OUT.txt, both left out, so in the released
repo its first step failed on every push. Run in the release tree, this test fails on that.
Paths are read from `run:` lines and `working-directory:` values; a path built from a variable
is not checked.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
#: A repo-relative path: a top folder, a slash, and a file with one of these endings.
PATH = re.compile(r"(?<![\w$/.:\\-])((?:[A-Za-z_][\w.-]*/)+[\w.-]+\.(?:py|txt|toml|cfg|json|in|md))\b")


def named_paths(text: str) -> list[str]:
    """Paths in `run:` lines (one-line or block) and `working-directory:` values, in order.
    A block lasts while its lines are indented deeper than its `run:` line."""
    found, block_indent = [], None
    for line in text.splitlines():
        indent = len(line) - len(line.lstrip())
        stripped = line.strip()
        if block_indent is not None:
            if not stripped or indent > block_indent:
                found += PATH.findall(stripped)
                continue
            block_indent = None
        if stripped.startswith("working-directory:"):
            found.append(stripped.split(":", 1)[1].strip().strip("'\""))
        elif stripped.startswith("run:"):
            rest = stripped[4:].strip()
            if rest in ("|", ">", "|-", ">-"):
                block_indent = indent
            else:
                found += PATH.findall(rest)
    return found


def test_the_workflows_are_here():
    assert WORKFLOWS, f"no workflow in {ROOT / '.github' / 'workflows'}"


@pytest.mark.parametrize("wf", WORKFLOWS, ids=lambda p: p.name)
def test_every_path_a_step_names_is_in_this_tree(wf):
    missing = [p for p in named_paths(wf.read_text(encoding="utf-8")) if not (ROOT / p).exists()]
    assert not missing, f"{wf.name} names paths this tree does not have: {missing}"


def test_the_reader_finds_the_paths_of_a_build_step():
    # Positive control: the step that broke, as it was.
    step = (
        "      - name: Build the release tree and its wheel\n"
        "        shell: pwsh\n"
        "        run: |\n"
        "          python scripts/build_release_tree.py build --repo . --leave-out release/LEAVE-OUT.txt --out rt\n"
        "          python -m build --wheel --outdir dist rt\n"
        "      - name: next\n"
        "        working-directory: rt\n"
        "        run: python -m pytest --junitxml=../junit.xml tests\n"
    )
    assert named_paths(step) == ["scripts/build_release_tree.py", "release/LEAVE-OUT.txt", "rt"]
