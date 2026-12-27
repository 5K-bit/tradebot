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

### Fixed

- `describe_mode` reported DEMO as "orders go to the broker with real money". With the demo guard holding that is false; DEMO and LIVE are now described distinctly. The existing test passed either way, because "no real money" contains "real money", and is now precise.
- `export_ticks.py` greets a missing MetaTrader5 with a sentence rather than a traceback, as `preflight.py` already did.

## [0.1.0] - 2026-11-02

First tagged release. See [docs/releases/v0.1.0.md](docs/releases/v0.1.0.md).

### Added

- `VERSION` file and a release workflow: runs the full CI, checks the tag matches `VERSION` and is on the default branch, packages the source as a zip with SHA256SUMS, and publishes a prerelease.
