"""The distribution and the command are veriph-ai; beacon-verify stays as an alias.

The import package is still ``beacon``: only the name people install and type changed.
PyPI shows PYPI.md as the project page, so that page must not carry the internal
product name. The two ruled exceptions are the ``beacon-verify`` alias and the
``beacon`` import package.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
PROJECT = PYPROJECT["project"]


def test_the_distribution_is_veriph_ai():
    assert PROJECT["name"] == "veriph-ai"


def test_the_version_is_a_plain_release_number():
    assert re.fullmatch(r"\d+\.\d+\.\d+", PROJECT["version"])


def test_both_command_names_run_the_same_entry_point():
    scripts = PROJECT["scripts"]
    assert scripts["veriph-ai"] == "beacon.cli:main"
    assert scripts["beacon-verify"] == "beacon.cli:main"


def test_the_mcp_command_is_unchanged():
    assert PROJECT["scripts"]["veriph-ai-mcp"] == "beacon.mcp_server:cli"


def test_the_import_package_is_still_beacon():
    assert PYPROJECT["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"] == [
        "src/beacon"
    ]
    import beacon.cli

    assert callable(beacon.cli.main)


def test_the_project_links():
    assert PROJECT["urls"] == {
        "Homepage": "https://veriph.ai",
        "Source": "https://github.com/veriph-ai/veriph-ai",
    }


def test_pypi_shows_its_own_page():
    assert PROJECT["readme"] == "PYPI.md"
    assert (ROOT / "PYPI.md").is_file()


def test_the_pypi_page_does_not_name_the_internal_product():
    text = (ROOT / "PYPI.md").read_text(encoding="utf-8")
    # The two ruled exceptions, removed before the check.
    # Removed only as whole words: a name glued to one ("import beacon_x",
    # "beacon-verify2") must still be caught.
    rest = re.sub(r"(?<![\w-])beacon-verify(?![\w-])", "", text)
    rest = re.sub(r"(?<![\w-])import beacon(?![\w-])", "", rest)
    assert "beacon" not in rest.lower()


@pytest.mark.parametrize(
    ("argv0", "shown"),
    [
        ("bin/veriph-ai", "veriph-ai"),
        ("veriph-ai", "veriph-ai"),
        ("x/bin/beacon-verify", "beacon-verify"),
        ("beacon-verify.exe", "beacon-verify"),
        ("veriph-ai.exe", "veriph-ai"),
        ("pytest", "veriph-ai"),
        ("src/beacon/cli.py", "veriph-ai"),
        ("", "veriph-ai"),
    ],
)
def test_help_shows_the_name_the_user_typed(monkeypatch, capsys, argv0, shown):
    from beacon import cli

    monkeypatch.setattr("sys.argv", [argv0])
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--help"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out.startswith(f"usage: {shown} ")


def test_the_readme_quick_start_uses_veriph_ai_and_names_the_alias():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    quick = readme.split("## Quick start", 1)[1].split("\n## ", 1)[0]
    assert "veriph-ai doctor" in quick
    assert "veriph-ai check brief.txt" in quick
    assert "`beacon-verify` still works as another name for `veriph-ai`." in quick
    assert "beacon-verify" not in readme.replace(
        "`beacon-verify` still works as another name for `veriph-ai`.", ""
    )


def test_the_cli_docstring_usage_says_veriph_ai():
    from beacon import cli

    usage = [
        ln.strip()
        for ln in (cli.__doc__ or "").splitlines()
        if ln.strip().startswith(("veriph-ai ", "beacon-verify "))
    ]
    assert usage == [
        "veriph-ai doctor          check credentials and report what can run",
        "veriph-ai check FILE      verify a document",
    ]
