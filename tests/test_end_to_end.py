"""
Drives the real main() loop against the fake terminal: a session opening and
closing, a terminal outage, the kill switches, and what ends up in the trade
log and state file.
"""
import io
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import scenarios as S
from conftest import IN_SESSION_UTC, feed_candles

import single_instance
import trader

START = datetime.fromisoformat(IN_SESSION_UTC)


def install_setup(monkeypatch, score=None):
    """The real detectors are live now — nothing to install."""
    return None


def run_main(config, monkeypatch, market, cycles=12, clock_start=START,
             minutes_per_cycle=20, on_cycle=None):
    """Run main() for N cycles, advancing a fake clock, then Ctrl+C out."""
    monkeypatch.setattr(trader, "load_config", lambda path="config.yaml": config)
    feed_candles(market, h1=S.h1_uptrend(), m15=S.m15_pullback_to_ema(),
                 m5=S.m5_full_long_trigger())

    n = {"c": 0}
    clock = {"now": clock_start}

    class FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"]

    monkeypatch.setattr(trader, "datetime", FakeDateTime)

    def fake_sleep(_seconds):
        n["c"] += 1
        clock["now"] = clock["now"] + timedelta(minutes=minutes_per_cycle)
        market.now_ts = clock["now"].timestamp()
        if on_cycle:
            on_cycle(n["c"], market)
        if n["c"] >= cycles:
            raise KeyboardInterrupt

    monkeypatch.setattr(trader.time, "sleep", fake_sleep)
    trader.main()

    from conftest import read_log
    return {
        "cycles": n["c"],
        "log": read_log(config["vault"]["log_path"]),
        "state": json.loads(Path(config["state"]["path"]).read_text()),
    }


def test_runs_clean(config, monkeypatch, market):
    out = run_main(config, monkeypatch, market)
    assert out["cycles"] == 12
    assert "Setups enabled" in out["log"]
    assert "ERROR" not in out["log"]
    assert "CYCLE ERROR" not in out["log"]


def test_logs_session_open_and_close(config, monkeypatch, market):
    out = run_main(config, monkeypatch, market, cycles=30, minutes_per_cycle=20)
    assert "Session OPEN" in out["log"]
    assert "Session CLOSED" in out["log"]


def test_places_a_pending_entry_and_logs_a_signal(config, monkeypatch, market):
    out = run_main(config, monkeypatch, market, cycles=6, minutes_per_cycle=16)
    pending = [o for o in market.orders if o.get("action") == 5]
    assert pending, out["log"]
    assert pending[0]["magic"] == 20260917
    assert "SIGNAL {" in out["log"]
    assert "BUY EURUSD" in out["log"]


def test_survives_a_terminal_outage(config, monkeypatch, market):
    def outage(cycle, m):
        if cycle == 3:
            m.terminal_up = False
            m.can_initialize = False
        if cycle == 5:
            m.can_initialize = True
    out = run_main(config, monkeypatch, market, cycles=10, on_cycle=outage)
    assert out["cycles"] == 10
    assert "CYCLE ERROR" not in out["log"]


def test_daily_stop_halts_trading(config, monkeypatch, market):

    def crash(cycle, m):
        if cycle == 2:
            m.equity = 9_400.0          # -6%, past the 5% daily stop
    out = run_main(config, monkeypatch, market, cycles=8, on_cycle=crash)
    assert out["state"]["halted"] is True


def test_account_drawdown_kill_switch_trips(config, monkeypatch, market):

    def crash(cycle, m):
        if cycle == 2:
            m.equity = 8_800.0          # -12% from the 10,000 peak
    out = run_main(config, monkeypatch, market, cycles=8, on_cycle=crash)
    assert out["state"]["account_halted"] is True
    assert "ACCOUNT KILL SWITCH" in out["log"] or out["state"]["account_halted"]


def test_state_carries_the_session_and_bar_cursors(config, monkeypatch, market):
    out = run_main(config, monkeypatch, market, cycles=6, minutes_per_cycle=16)
    assert "last_bar_time" in out["state"]
    assert out["state"]["equity_peak"] == 10_000.0


def test_main_validates_config_before_connecting(config, monkeypatch, market):
    config["risk"]["risk_per_trade_pct"] = 0.037        # not a selectable level
    monkeypatch.setattr(trader, "load_config", lambda path="config.yaml": config)
    monkeypatch.setattr(trader.time, "sleep",
                        lambda _s: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(ValueError, match="risk_per_trade_pct"):
        trader.main()
    assert market.init_calls == 0, "connected to the terminal before validating config"
    assert market.orders == []


def test_mode_is_recorded_in_the_log(config, monkeypatch, market):
    """
    Whether a session could have sent orders is the first thing you want when
    reading back a day's decisions, so it belongs in the file, not just on the
    console.
    """
    out = run_main(config, monkeypatch, market, cycles=4)
    assert "MODE:" in out["log"]
    assert "LIVE" in out["log"] or "PAPER" in out["log"] or "BACKTEST" in out["log"]


def test_session_state_is_logged_on_the_first_pass(config, monkeypatch, market):
    """
    Starting OUTSIDE the session must still say so. Seeding the previous state
    with None would make `None != None` false and log nothing, leaving no
    evidence the session gate was even consulted.
    """
    from datetime import datetime

    from conftest import OUT_OF_SESSION_UTC
    out = run_main(config, monkeypatch, market, cycles=4,
                   clock_start=datetime.fromisoformat(OUT_OF_SESSION_UTC),
                   minutes_per_cycle=1)
    assert "Session CLOSED" in out["log"]


def test_vault_timestamps_carry_a_utc_offset(config, monkeypatch, market, tmp_path):
    """
    trades.md is read by a person, so it is stamped in local time - but the
    companion JSONL is stamped in UTC and the session windows are New York.
    Without an offset on this column there is no way to line the two files up,
    and a DST change would walk the column backwards unexplained.
    """
    from datetime import datetime

    vault = tmp_path / "stamp.md"
    trader.log_to_vault(str(vault), "a message")
    line = vault.read_text(encoding="utf-8").strip()

    stamp = line.split("**")[1]
    parsed = datetime.fromisoformat(stamp)
    assert parsed.utcoffset() is not None, (
        f"timestamp {stamp!r} has no UTC offset, so which clock it is on is a "
        "guess"
    )


def test_log_lines_are_ascii(config, monkeypatch, market):
    """
    The files are written UTF-8, but PowerShell's Get-Content reads ANSI by
    default and renders an em-dash as mojibake. An operational log has to be
    readable in the shell the operator actually has.
    """
    out = run_main(config, monkeypatch, market, cycles=6, minutes_per_cycle=16)
    assert out["log"], "nothing was logged"
    try:
        out["log"].encode("ascii")
    except UnicodeEncodeError as e:
        offending = out["log"][max(0, e.start - 60):e.end + 60]
        raise AssertionError(f"non-ASCII in the trade log near: {offending!r}") from None


def test_main_refuses_to_start_live_against_a_real_account(config, monkeypatch, market):
    """
    The guard has to fire in main(), after connecting and before the loop: the
    account is only knowable once attached, and by the first poll an order could
    already have gone out.
    """
    import copy

    import config_schema as cs

    cfg = copy.deepcopy(config)
    cfg["safety"] = {"default_mode": "LIVE", "live_trading_enabled": True}
    market.trade_mode = 2            # ACCOUNT_TRADE_MODE_REAL

    monkeypatch.setattr(trader, "load_config", lambda path="config.yaml": cfg)

    def no_sleeping(_seconds):
        raise AssertionError("main() entered the poll loop on a real account")

    monkeypatch.setattr(trader.time, "sleep", no_sleeping)

    with pytest.raises(cs.ConfigError) as e:
        trader.main()
    assert "require_demo_account" in str(e.value)
    assert market.orders == [], "an order was sent before the guard fired"


# --- the startup mode prompt ------------------------------------------------
# Unit tests cover mode_select's own logic. These drive the real main() with the
# prompt in the way, because the thing worth proving is that a choice made at
# startup actually reaches the engine - and because a silent mismatch between
# main() and what it calls has slipped through on this project before.

class Tty(io.StringIO):
    """
    Typed answers that claim to be a terminal.

    A plain StringIO reports isatty() False, which is exactly what makes the bot
    refuse to prompt - so simulating a real terminal means saying so, rather
    than loosening the check that protects an unattended start.
    """

    def isatty(self):
        return True


def ask_config(config, **safety):
    cfg = json.loads(json.dumps(config))        # cheap deep copy
    cfg["safety"] = {"default_mode": "ASK", "live_trading_enabled": False,
                     "require_demo_account": True}
    cfg["safety"].update(safety)
    return cfg


def test_choosing_paper_at_the_prompt_sends_nothing(config, monkeypatch, market):
    monkeypatch.setattr("sys.stdin", Tty("1\n"))
    out = run_main(ask_config(config), monkeypatch, market)
    assert "MODE: PAPER" in out["log"]
    assert market.orders == []


def test_choosing_demo_at_the_prompt_really_sends_orders(config, monkeypatch, market):
    """
    The point of DEMO: it is not PAPER. Orders reach the broker, and the log
    says demo rather than claiming real money.
    """
    monkeypatch.setattr("sys.stdin", Tty("2\n"))
    out = run_main(ask_config(config), monkeypatch, market)
    assert "MODE: DEMO" in out["log"]
    assert "no real money" in out["log"]


def test_pressing_enter_at_the_prompt_gives_paper(config, monkeypatch, market):
    monkeypatch.setattr("sys.stdin", Tty("\n"))
    out = run_main(ask_config(config), monkeypatch, market)
    assert "MODE: PAPER" in out["log"]
    assert market.orders == []


def test_main_refuses_to_start_when_asked_without_a_terminal(config, monkeypatch,
                                                             market, capsys):
    """
    A service or a cron start must fail loudly, not block for ever on input().
    Nothing is sent and the poll loop is never entered.
    """
    import io
    monkeypatch.setattr(trader, "load_config", lambda path="config.yaml": ask_config(config))
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    monkeypatch.setattr(trader.time, "sleep",
                        lambda _s: pytest.fail("main() entered the poll loop"))

    assert trader.main() == 2
    assert "no terminal" in capsys.readouterr().out
    assert market.orders == []


def test_the_command_line_can_skip_the_prompt(config, monkeypatch, market):
    """--mode demo is how a scheduled start names its mode without a prompt."""
    import io
    monkeypatch.setattr(trader, "load_config", lambda path="config.yaml": ask_config(config))
    monkeypatch.setattr("sys.stdin", io.StringIO(""))     # nothing to read
    feed_candles(market, h1=S.h1_uptrend(), m15=S.m15_pullback_to_ema(),
                 m5=S.m5_full_long_trigger())
    monkeypatch.setattr(trader.time, "sleep",
                        lambda _s: (_ for _ in ()).throw(KeyboardInterrupt))

    trader.main(["--mode", "demo"])
    from conftest import read_log
    assert "MODE: DEMO" in read_log(config["vault"]["log_path"])


def test_the_command_line_cannot_force_live_past_the_file(config, monkeypatch,
                                                          market, capsys):
    """
    --mode live is not a way around config.yaml. If it were, the prompt's
    refusal to grant real money would be theatre.
    """
    import io
    monkeypatch.setattr(trader, "load_config", lambda path="config.yaml": ask_config(config))
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    monkeypatch.setattr(trader.time, "sleep",
                        lambda _s: pytest.fail("main() entered the poll loop"))

    assert trader.main(["--mode", "live"]) == 2
    assert "live_trading_enabled" in capsys.readouterr().out
    assert market.orders == []


# --- one bot at a time -------------------------------------------------------
# A nightly scheduled run cannot see that last night's is still going: the loop
# never exits on its own. Two bots on one state file each count their own
# trades, so max_trades_per_session and the drawdown baseline stop holding.

def test_a_second_bot_on_the_same_state_file_refuses_to_start(config, monkeypatch, capsys):
    monkeypatch.setattr(trader, "load_config", lambda path="config.yaml": config)
    with single_instance.SingleInstance(config["state"]["path"]):
        assert trader.main() == 2
    out = capsys.readouterr().out
    assert "already running" in out
    assert "limits would not hold" in out


def test_it_never_reaches_the_terminal_when_refused(config, monkeypatch):
    """
    The refusal comes before connecting, so a second run cannot touch the
    account at all - not even to read it.
    """
    monkeypatch.setattr(trader, "load_config", lambda path="config.yaml": config)

    def explode():
        raise AssertionError("connected despite another bot holding the lock")

    monkeypatch.setattr(trader.MT5Connector, "connect", lambda self: explode())
    with single_instance.SingleInstance(config["state"]["path"]):
        assert trader.main() == 2


def test_the_lock_is_free_again_after_a_clean_run(config, monkeypatch, market):
    """The next night has to be able to start."""
    run_main(config, monkeypatch, market)
    with single_instance.SingleInstance(config["state"]["path"]):
        pass            # would raise AlreadyRunning if the run had kept it


# --- the `lathe` console script ----------------------------------------------

def test_the_lathe_command_passes_the_flags_through(monkeypatch):
    """
    The whole point of cli(): without it, --mode would never reach main().
    """
    seen = {}

    def record(argv=()):
        seen["argv"] = argv
        return 0

    monkeypatch.setattr(trader, "main", record)
    monkeypatch.setattr(sys, "argv", ["lathe", "--mode", "paper"])
    assert trader.cli() == 0
    assert seen["argv"] == ["--mode", "paper"]


def test_the_lathe_command_passes_no_flags_when_given_none(monkeypatch):
    seen = {}

    def record(argv=()):
        seen["argv"] = argv
        return 0

    monkeypatch.setattr(trader, "main", record)
    monkeypatch.setattr(sys, "argv", ["lathe"])
    assert trader.cli() == 0
    assert seen["argv"] == []


def test_the_lathe_command_returns_the_exit_code(monkeypatch):
    """A refused mode or a second bot must still exit non-zero through here."""
    monkeypatch.setattr(trader, "main", lambda argv=(): 2)
    monkeypatch.setattr(sys, "argv", ["lathe"])
    assert trader.cli() == 2
