# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- `export_ticks.py`: exports real bid/ask tick history and a per-symbol cost manifest from MetaTrader5 into the format `whetstone replay` consumes. Corrects the broker's clock to UTC, refuses a range crossing a European DST change, and refuses a cross rate rather than approximating it. Commission, fees and slippage are explicit arguments, because the API cannot report them and a silent zero would flatter every result. Its MetaTrader5 calls are not exercised by the suite.
- `safety.default_mode: ASK`, which asks at startup whether to run PAPER, DEMO or LIVE instead of taking a fixed mode from the file. Enter chooses PAPER. The menu can move toward safety but never away from it: DEMO forces `require_demo_account`, and LIVE is offered only when the config already permits real money and then requires the word typed in full. Started without a terminal it refuses and names `--mode`, rather than blocking on `input()`.
- `--mode paper|demo|live` on `trader.py`, and `-Mode` on `run.ps1` (untested PowerShell).
- `docs/first-replay-run.md`: runbook for the first real export and replay, including the warm-up the engine needs, the DST-safe date windows, and why a MetaQuotes-Demo dataset overstates results.
- A `lathe` command for the bot itself, so it runs from any directory too. It goes through `trader.cli()` rather than `main()` directly: the generated console-script wrapper passes no arguments and `main(argv=())` defaults to none, so a script pointed at `main` would have accepted `lathe --mode paper` and silently run in whichever mode `config.yaml` names. A test refuses any entry point whose argv defaults to an empty sequence.
- `pyproject.toml`, so `python -m pip install -e .` puts `whetstone` and `lathe-export` on the PATH and they run from any directory. Editable, so `git pull` updates them. `tests/test_packaging.py` keeps the module list complete, because a root module left out of it installs cleanly and then fails on first use.
- `lathe-export` falls back to the `config.yaml` beside the code when the current directory has none, and prints which file it used. On the PATH, a bare default of `config.yaml` otherwise means whatever folder the shell is standing in.

- `schedule_lathe.ps1` registers the nightly run and a morning review as Windows scheduled tasks, and `-Remove` takes them away again. The start time is computed from `config.yaml` by `schedule_times.py` rather than hardcoded: Task Scheduler fires at a local wall-clock time while the session is defined in New York, so a fixed "21:55" is right in one timezone and hours wrong in every other. It also reports the date the two zones stop lining up, because the United States and Europe change for daylight saving a fortnight apart and a weekly trigger cannot follow that.
- `single_instance.py` stops a second bot running against the same state file. Nothing prevented it before, and a nightly schedule makes it likely, because the loop never exits on its own. Two bots each count their own trades, so `max_trades_per_session` would have become six and the drawdown baseline would have been measured from a figure the other process moved.

### Fixed

- `describe_mode` reported DEMO as "orders go to the broker with real money". With the demo guard holding that is false; DEMO and LIVE are now described distinctly. The existing test passed either way, because "no real money" contains "real money", and is now precise.
- `export_ticks.py` greets a missing MetaTrader5 with a sentence rather than a traceback, as `preflight.py` already did.
- `trader.py` resolves `config.yaml` next to the code when the current directory has none, shared with `export_ticks.py` through `config_schema.resolve_config`. Installed as `lathe`, the bot runs from anywhere, and opening a bare `config.yaml` meant it died with `FileNotFoundError` outside the repository - the one thing putting it on the PATH was meant to fix.
- `requirements.txt` now declares `tzdata`. `sessions.py` resolves `America/New_York` through `zoneinfo` and Windows ships no tz database, so a fresh Windows install raised `ZoneInfoNotFoundError` at the first session check. `whetstone/requirements-replay.txt` already declared it; the bot needs it just as much.

## [0.1.0] - 2026-11-02

First tagged release. See [docs/releases/v0.1.0.md](docs/releases/v0.1.0.md).

### Added

- `VERSION` file and a release workflow: runs the full CI, checks the tag matches `VERSION` and is on the default branch, packages the source as a zip with SHA256SUMS, and publishes a prerelease.
