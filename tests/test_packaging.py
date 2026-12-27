"""
The packaging list has to stay complete.

The root modules import each other by bare name, so one left out of
pyproject.toml installs without complaint and then fails on first use - which is
exactly what happened when this list was first written: `mt5_connector` was
missing, and `lathe-export` got as far as its own import line before dying.
A list maintained by hand needs a test, or it silently rots as modules are
added.
"""
from pathlib import Path

import pytest

try:
    import tomllib
except ModuleNotFoundError:          # Python 3.10, where it is not built in
    import tomli as tomllib

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = ROOT / "pyproject.toml"


@pytest.fixture(scope="module")
def declared():
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    return data["tool"]["setuptools"]


def test_every_root_module_ships(declared):
    on_disk = {p.stem for p in ROOT.glob("*.py")}
    listed = set(declared["py-modules"])
    missing = on_disk - listed
    assert not missing, (
        f"these modules are in the repository but not in pyproject.toml's "
        f"py-modules, so an installed command cannot import them: "
        f"{sorted(missing)}")


def test_nothing_is_listed_that_does_not_exist(declared):
    """A renamed or deleted module left behind here breaks the build."""
    on_disk = {p.stem for p in ROOT.glob("*.py")}
    stale = set(declared["py-modules"]) - on_disk
    assert not stale, f"listed in pyproject.toml but not present: {sorted(stale)}"


def test_the_whetstone_package_ships(declared):
    assert "whetstone" in declared["packages"]


def test_the_console_scripts_point_at_callables():
    """
    Each entry point must name something importable and callable, or the command
    installs and then fails the moment it is typed.
    """
    import importlib

    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    scripts = data["project"]["scripts"]
    assert scripts, "no console scripts declared"

    for command, target in scripts.items():
        module_name, _, attribute = target.partition(":")
        module = importlib.import_module(module_name)
        assert hasattr(module, attribute), (
            f"console script {command!r} points at {target!r}, but "
            f"{module_name} has no {attribute!r}")
        assert callable(getattr(module, attribute))


def test_metatrader5_is_not_a_hard_dependency():
    """
    It is Windows-only. Declaring it would make the research tools
    uninstallable everywhere else, and they do not import it.
    """
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    names = " ".join(data["project"]["dependencies"]).lower()
    assert "metatrader5" not in names
