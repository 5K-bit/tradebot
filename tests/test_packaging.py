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


def test_the_lathe_script_reads_the_command_line():
    """
    It must point at trader:cli, not trader:main.

    The generated console-script wrapper calls its target with no arguments and
    main() defaults to none, so a script pointed at main would accept
    `lathe --mode paper` and silently run in whatever mode config.yaml names.
    A flag that is quietly dropped is worse than one that errors, because this
    one decides whether real orders are sent.
    """
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    assert data["project"]["scripts"]["lathe"] == "trader:cli"


def test_no_console_script_swallows_the_command_line():
    """
    No entry point may default its argv to an empty sequence.

    The generated wrapper calls its target with no arguments, so a default
    decides what the parser sees. argparse treats None as "read sys.argv", so
    `main(argv=None)` is fine and a function with no parameters calling
    parse_args() bare is fine. A default of () or [] is not: the parser is
    handed an empty list, sys.argv is never consulted, and every flag vanishes
    without an error. trader.main is deliberately written that way to keep
    pytest's argv out of the suite, which is why `lathe` goes through cli().
    """
    import importlib
    import inspect

    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    for command, target in data["project"]["scripts"].items():
        module_name, _, attribute = target.partition(":")
        function = getattr(importlib.import_module(module_name), attribute)
        for name, parameter in inspect.signature(function).parameters.items():
            default = parameter.default
            swallows = (isinstance(default, (tuple, list)) and not default)
            assert not swallows, (
                f"console script {command!r} points at {target!r}, whose "
                f"{name!r} defaults to {default!r}. The wrapper passes no "
                f"arguments, so every flag typed on the command line would be "
                f"silently ignored. Point the script at a wrapper that reads "
                f"sys.argv instead.")
