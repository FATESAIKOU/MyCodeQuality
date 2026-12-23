"""#193 review (F1): the four packages report pyproject's version.

`pyproject.toml` is the one place a release bumps; a package left behind would publish a version that does not match
its own metadata. Pure text/stdlib: reads pyproject.toml from the repo root and imports the four packages.
"""

import tomllib
from pathlib import Path

import mcqreport
import mcqweekly
import qmetrics
import taskquality

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = {"qmetrics": qmetrics, "taskquality": taskquality, "mcqreport": mcqreport, "mcqweekly": mcqweekly}


def _pyproject_version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def test_each_package_version_is_the_pyproject_version():
    expected = _pyproject_version()
    assert expected  # an empty version would make the comparison vacuous
    assert {name: module.__version__ for name, module in PACKAGES.items()} == dict.fromkeys(PACKAGES, expected)
