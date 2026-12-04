"""The release workflow publishes by trusted publishing and holds no secret.

PyPI and TestPyPI trust this repository, `.github/workflows/release.yml` and a named
GitHub environment. Nothing here can run the workflow: these tests read its text, and
run the metadata check it embeds on hand-made wheels. They check what a reviewer of
the file would check by eye, so that an edit that widens a permission, adds a token or
unpins an action fails here first.

Not checked here, because it lives on GitHub and PyPI and not in this file: the
required reviewer on each environment, and the pending publishers themselves.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"


def _text() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def _code_lines(text: str) -> list[str]:
    """The lines with YAML comments removed; a full-line comment becomes empty.

    Used only to find structure. Every scan for a forbidden word reads the raw
    text instead, because GitHub expands an expression even after a `#` inside a
    run block.
    """
    out = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            out.append("")
        else:
            out.append(re.sub(r"\s+#.*$", "", line))
    return out


def _top_level(text: str) -> dict[str, list[str]]:
    """Each top-level key with the lines under it. A repeated key keeps both blocks."""
    blocks: dict[str, list[str]] = {}
    key = None
    for line in _code_lines(text):
        m = re.match(r"([A-Za-z_-]+):", line)
        if m:
            key = m.group(1)
            assert key not in blocks, f"top-level key {key!r} appears twice"
            blocks[key] = [line]
        elif key is not None:
            blocks[key].append(line)
    return blocks


def _jobs(text: str) -> dict[str, list[str]]:
    """Each job under `jobs:` with its body lines, by two-space indentation."""
    jobs: dict[str, list[str]] = {}
    name = None
    for line in _top_level(text)["jobs"][1:]:
        m = re.match(r"  ([A-Za-z0-9_-]+):\s*$", line)
        if m:
            name = m.group(1)
            jobs[name] = []
        elif name is not None:
            jobs[name].append(line)
    return jobs


def _job_key(body: list[str], key: str) -> list[str]:
    """The lines of one four-space key of a job (`permissions`, `steps`, ...)."""
    out: list[str] = []
    inside = False
    for line in body:
        if re.match(r"    [A-Za-z_-]+:", line):
            inside = line.startswith(f"    {key}:")
            if inside:
                out.append(line)
            continue
        if inside:
            out.append(line)
    return out


def _permissions(body: list[str]) -> list[tuple[str, str]]:
    block = _job_key(body, "permissions")
    assert block, "job has no permissions key"
    return [
        (m.group(1), m.group(2))
        for line in block[1:]
        if (m := re.match(r"      ([a-z-]+):\s*(\S+)\s*$", line))
    ] + [
        ("<other>", line)
        for line in block[1:]
        if line.strip() and not re.match(r"      [a-z-]+:", line)
    ]


def _steps(body: list[str]) -> list[str]:
    """The first line of each step."""
    return [line for line in _job_key(body, "steps") if re.match(r"      - ", line)]


def test_the_workflow_file_exists():
    assert WORKFLOW.is_file()


def test_triggers_are_a_published_release_and_a_manual_run_only():
    on = "\n".join(_top_level(_text())["on"])
    keys = re.findall(r"^  ([A-Za-z_]+):", on, re.M)
    assert sorted(keys) == ["release", "workflow_dispatch"]
    assert re.search(r"types:\s*\[published\]", on)
    assert "[" not in on.split("types:", 1)[0], "flow-form trigger list"


@pytest.mark.parametrize(
    "word",
    [
        "pull_request",
        "pull_request_target",
        "self-hosted",
        "actions/cache",
        "cache:",
        "cache-dependency-path",
        "continue-on-error",
    ],
)
def test_no_pull_request_trigger_runner_cache_or_ignored_failure(word):
    assert word not in _text()


def test_top_level_permissions_are_empty():
    perms = _top_level(_text())["permissions"]
    assert perms[0].strip() == "permissions: {}"
    assert not any(line.strip() for line in perms[1:])


def test_the_build_job_reads_contents_only():
    build = _jobs(_text())["build"]
    assert _permissions(build) == [("contents", "read")]
    assert not _job_key(build, "environment")


def test_the_jobs_are_build_and_the_two_publish_jobs():
    assert sorted(_jobs(_text())) == ["build", "publish-pypi", "publish-testpypi"]


@pytest.mark.parametrize(
    ("job", "event", "env", "url", "repository"),
    [
        ("publish-pypi", "release", "pypi", "https://pypi.org/p/veriph-ai", None),
        (
            "publish-testpypi",
            "workflow_dispatch",
            "testpypi",
            "https://test.pypi.org/p/veriph-ai",
            "https://test.pypi.org/legacy/",
        ),
    ],
)
def test_each_publish_job_is_exactly_what_it_should_be(job, event, env, url, repository):
    body = _jobs(_text())[job]
    assert [line for line in body if line.startswith("    if:")] == [
        f"    if: github.event_name == '{event}'"
    ]
    assert [line for line in body if line.startswith("    needs:")] == ["    needs: build"]
    assert [line.strip() for line in _job_key(body, "environment")] == [
        "environment:",
        f"name: {env}",
        f"url: {url}",
    ]
    assert _permissions(body) == [("id-token", "write")]
    steps = _steps(body)
    assert len(steps) == 2
    assert re.match(r"      - uses: actions/download-artifact@", steps[0])
    assert re.match(r"      - uses: pypa/gh-action-pypi-publish@", steps[1])
    with_lines = [
        line.strip() for line in _job_key(body, "steps") if line.startswith("          ")
    ]
    expected = ["name: dist", "path: dist/"]
    if repository:
        expected.append(f"repository-url: {repository}")
    assert with_lines == expected


@pytest.mark.parametrize(
    "word",
    [
        "secrets",
        "password",
        "api-token",
        "user:",
        "pypi_token",
        "twine_",
        "github.token",
        "github_token",
        "token:",
    ],
)
def test_no_secret_or_token_is_named_anywhere_in_the_raw_text(word):
    text = _text().lower().replace("id-token: write", "")
    assert word not in text


def test_every_action_is_pinned_to_a_full_commit_sha_with_its_tag():
    lines = [ln for ln in _text().splitlines() if "uses:" in ln]
    assert len(lines) == 7
    for line in lines:
        assert re.fullmatch(
            r"      - uses: [A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@[0-9a-f]{40}  # v\d+\.\d+\.\d+",
            line,
        ), line


def test_checkout_does_not_keep_credentials():
    assert re.search(
        r"actions/checkout@\S+.*\n\s+with:\n\s+persist-credentials: false\n", _text()
    )
    assert _text().count("persist-credentials") == 1


def test_the_build_runs_on_python_3_12():
    assert _text().count('python-version: "3.12"') == 1
    assert _text().count("python-version") == 1


def test_the_build_steps_in_order():
    build = _jobs(_text())["build"]
    steps = [s.strip() for s in _steps(build)]
    assert [s.split("@")[0] for s in steps] == [
        "- uses: actions/checkout",
        "- uses: actions/setup-python",
        "- name: Install the build tools",
        "- name: Build the sdist and the wheel",
        "- name: Check the distribution metadata",
        "- name: Check the name, and the version against the release tag",
        "- name: Print the sha256 of each built file",
        "- uses: actions/upload-artifact",
    ]
    runs = [
        line.strip()
        for line in build
        if line.strip().startswith("run: ") and "|" not in line
    ]
    assert runs == [
        "run: python -m pip install build==1.6.1 twine==7.0.0",
        "run: python -m build",
        "run: python -m twine check --strict dist/*",
    ]
    assert _text().count("pip install") == 1


def test_the_build_prints_the_commit_and_each_files_sha256():
    """The publish reviewer compares these with the tested release candidate before
    approving; without them the published bytes cannot be tied to the tested ones."""
    text = _text()
    step = text.split("- name: Print the sha256 of each built file\n", 1)[1].split("\n      - ", 1)[0]
    assert 'echo "commit $GITHUB_SHA" | tee -a "$GITHUB_STEP_SUMMARY"' in step
    assert "cd dist" in step
    assert 'sha256sum -- * | tee -a "$GITHUB_STEP_SUMMARY"' in step
    assert step.index("$GITHUB_SHA") < step.index("sha256sum")


def test_the_build_backend_is_pinned():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    requires = pyproject["build-system"]["requires"]
    assert len(requires) == 1
    assert re.fullmatch(r"hatchling==\d+\.\d+\.\d+", requires[0])


# ------------------------------------------------------- the embedded metadata check


def _embedded_check() -> str:
    text = _text()
    body = text.split("python - <<'PY'\n", 1)[1].split("\n          PY\n", 1)[0]
    return "\n".join(line[10:] for line in body.splitlines())


def _run_check(tmp_path, name, version, ref_type, ref_name, wheels=1):
    dist = tmp_path / "dist"
    dist.mkdir()
    for i in range(wheels):
        with zipfile.ZipFile(dist / f"x{i}-{version}-py3-none-any.whl", "w") as z:
            z.writestr(
                f"x-{version}.dist-info/METADATA",
                f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\n\n"
                "# Page\nName: veriph-ai\nVersion: 9.9.9\n",
            )
    return subprocess.run(
        [sys.executable, "-I", "-B", "-c", _embedded_check()],
        cwd=tmp_path,
        env={"REF_TYPE": ref_type, "REF_NAME": ref_name},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("name", "version", "ref_type", "ref_name"),
    [
        ("veriph-ai", "1.0.0", "tag", "v1.0.0"),
        ("veriph-ai", "1.0.0", "tag", "1.0.0"),
        ("veriph-ai", "1.0.0", "branch", "main"),
    ],
)
def test_the_embedded_check_passes_a_good_build(
    tmp_path, name, version, ref_type, ref_name
):
    result = _run_check(tmp_path, name, version, ref_type, ref_name)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"ok {name} {version}"


@pytest.mark.parametrize(
    ("name", "version", "ref_type", "ref_name", "wheels"),
    [
        ("beacon-core", "1.0.0", "tag", "v1.0.0", 1),
        ("Veriph-AI", "1.0.0", "tag", "v1.0.0", 1),
        ("veriph-ai", "1.0.0", "tag", "v1.0.1", 1),
        ("veriph-ai", "1.0.0", "tag", "vv1.0.0", 1),
        ("veriph-ai", "9.9.9", "tag", "v1.0.0", 1),
        ("veriph-ai", "1.0.0", "tag", "v1.0.0", 2),
        ("veriph-ai", "1.0.0", "tag", "v1.0.0", 0),
    ],
)
def test_the_embedded_check_fails_a_bad_build(
    tmp_path, name, version, ref_type, ref_name, wheels
):
    result = _run_check(tmp_path, name, version, ref_type, ref_name, wheels)
    assert result.returncode != 0
    assert "ok " not in result.stdout
