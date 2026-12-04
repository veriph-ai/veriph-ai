"""The version is one number everywhere: pyproject, the installed metadata,
`beacon.__version__` (sent in the CourtListener User-Agent) and `--version`.

Before 1.0.0 the package said 1.0.0 while `beacon.__version__` said 0.1.0, so every
request to CourtListener named the wrong version, and `veriph-ai --version` was a
usage error (exit 2).
"""
from __future__ import annotations

import importlib.metadata
import tomllib
from pathlib import Path

import pytest

import beacon
from beacon import cli, netpolicy

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"


def test_the_package_version_matches_pyproject():
    if not PYPROJECT.is_file():
        pytest.skip("no pyproject.toml beside the tests (installed-wheel run); the metadata test covers it")
    version = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]["version"]
    assert beacon.__version__ == version


def test_the_package_version_matches_the_installed_metadata():
    try:
        installed = importlib.metadata.version("veriph-ai")
    except importlib.metadata.PackageNotFoundError:
        pytest.skip("veriph-ai is not installed in this environment (source-tree run)")
    assert beacon.__version__ == installed


def test_the_user_agent_names_the_package_version():
    assert netpolicy.user_agent() == f"veriph-ai/{beacon.__version__}"


@pytest.mark.parametrize("name", ["veriph-ai", "beacon-verify"])
def test_version_prints_the_command_and_number_and_exits_0(name, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", [name, "--version"])
    with pytest.raises(SystemExit) as stop:
        cli.main(["--version"])
    assert stop.value.code == 0
    out = capsys.readouterr()
    assert out.out == f"{name} {beacon.__version__}\n"
    assert out.err == ""
