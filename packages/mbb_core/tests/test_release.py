"""Check the user-visible CLI version and the published chart catalog."""

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

from mbb_core import __version__
from mbb_core.cli import main
from mbb_core.solvers import get_solver

PACKAGE = Path(__file__).resolve().parents[1]


def test_cli_and_lockfile_match_package_version(capsys):
    project = tomllib.loads((PACKAGE / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    lock = tomllib.loads((PACKAGE / "uv.lock").read_text(encoding="utf-8"))
    versions = [p["version"] for p in lock["package"] if p["name"] == project["name"]]
    assert versions == [project["version"]] == [__version__]
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    expected = f"mbb {__version__}"
    assert capsys.readouterr().out.strip() == expected
    script = PACKAGE / "src" / "mbb_core" / "cli.py"
    assert subprocess.check_output([sys.executable, str(script), "--version"], text=True).strip() == expected


def test_catalog_names_and_ids_select_the_same_chart():
    catalog = PACKAGE.parents[1] / "knowledge" / "chart-archetypes" / "catalog.yaml"
    charts = yaml.safe_load(catalog.read_text(encoding="utf-8"))["archetypes"]
    assert charts
    for key, chart in charts.items():
        assert chart["id"] == key
        assert get_solver(key) is get_solver(chart["name"])
