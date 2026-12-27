"""
export_ticks.py - pull real bid/ask tick history out of MT5 for whetstone replay.

whetstone/replay.py can measure the strategy against history, but it needs
bid/ask ticks and a costs manifest, and nothing else in the repo produces
either: the only bundled data is four synthetic ticks spanning fifteen
seconds. This is the missing fuel line.

Run it on the Windows machine with the terminal open, same as preflight.py:

    python export_ticks.py --start 2026-09-01 --end 2026-10-01 \
                           --commission-per-lot-side 3.5 --out history

It writes <out>/ticks.csv and <out>/assumptions.json, then prints the replay
command to run against them.

Three things the MT5 API cannot tell us, so they are arguments rather than
guesses:

  commission and fees   Not exposed by the API at all. They come off every
                        trade, so defaulting them to zero would flatter every
                        result. --commission-per-lot-side is required.
  slippage              A modelling assumption, not broker data. Defaults to
                        one point, which is optimistic for news and overnight.
  starting balance      Taken from the account unless overridden. Overriding
                        makes a run reproducible after the balance moves.
"""
import argparse
import csv
import json
import sys
from datetime import date, datetime, timedelta, timezone
from heapq import merge
from pathlib import Path

import yaml

# Guarded the way preflight.py guards it: the package is Windows-only, and a
# traceback is a poor way to say so. Kept out of the sorted block above on
# purpose, since it has to be able to fail.
try:
    import MetaTrader5 as mt5
except ImportError:
    print("MetaTrader5 is not installed. On Windows:  pip install MetaTrader5")
    print("The package is Windows-only and needs the MT5 terminal on this machine.")
    sys.exit(1)

import config_schema as schema
from mt5_connector import MT5Connector

# --- pure helpers, no terminal needed ---------------------------------------

def conversion_rate(bid: float, base: str, profit: str, account: str) -> float:
    """
    Rate converting one unit of a symbol's profit currency into the account's.

    replay.py multiplies gross profit by this, so it has to be the rate at that
    moment rather than a constant: a JPY profit booked to a USD account is worth
    whatever USDJPY was trading at.

      profit == account   1.0, nothing to convert (EURUSD on a USD account)
      base == account     1/bid, the symbol quotes the account currency against
                          the profit one, so its reciprocal converts back
                          (USDJPY on a USD account: JPY -> USD)

    Anything else needs a third pair and is refused rather than approximated,
    because a silently wrong rate scales every trade's P&L.
    """
    if profit == account:
        return 1.0
    if base == account:
        if bid <= 0:
            raise ValueError("cannot invert a non-positive price")
        return 1.0 / bid
    raise ValueError(
        f"converting {profit} to {account} needs a cross rate that this "
        f"exporter does not fetch. Export a symbol whose profit or base "
        f"currency is {account}, or add the cross pair by hand.")


# The EU switches on the last Sunday of March and October, and most brokers run
# a European clock. replay.py requires one explicit offset for the whole
# dataset and says to split at a change, so a range that straddles one is a
# refusal here rather than an hour of silently misplaced daily resets.
def _last_sunday(year: int, month: int) -> date:
    d = date(year, month, 31)          # both March and October have 31 days
    while d.weekday() != 6:
        d -= timedelta(days=1)
    return d


def dst_changes_between(start: datetime, end: datetime) -> list:
    """European DST switch dates inside [start, end], as ISO date strings."""
    found = []
    for year in range(start.year, end.year + 1):
        for month in (3, 10):
            switch = _last_sunday(year, month)
            if start.date() <= switch <= end.date():
                found.append(switch.isoformat())
    return sorted(found)


def build_manifest(account_currency: str, starting_balance: float,
                   broker_offset: float, symbol_costs: dict) -> dict:
    """The assumptions.json shape check_manifest() accepts."""
    return {
        "schema_version": 1,
        "data_origin": "historical_ticks",
        "account_currency": account_currency,
        "starting_balance": float(starting_balance),
        "broker_utc_offset_hours": float(broker_offset),
        # No swap events are inferred. Holding overnight costs or earns money
        # and this says plainly that none of it is modelled, rather than
        # leaving the omission to be discovered from the numbers.
        "swap_policy": "explicit_events",
        "swaps": [],
        "symbols": symbol_costs,
    }


def tick_rows(raw, symbol: str, base: str, profit: str, account: str,
              broker_offset: float):
    """
    Turn one symbol's MT5 tick array into replay.py's CSV rows.

    MT5 stamps ticks in the broker's server time, not UTC, and the Python
    package does not convert. Subtracting the offset here is what keeps the
    session windows honest: an uncorrected UTC+3 feed would shift every bar
    three hours and move the whole 22:00-06:00 New York window off the data it
    is meant to select.
    """
    shift = timedelta(hours=broker_offset)
    for entry in raw:
        bid, ask = float(entry["bid"]), float(entry["ask"])
        if bid <= 0 or ask <= 0 or ask < bid:
            continue          # a one-sided or crossed quote is not a usable tick
        when = datetime.fromtimestamp(int(entry["time"]), tz=timezone.utc) - shift
        yield (when, symbol, bid, ask,
               conversion_rate(bid, base, profit, account))


def write_rows(rows, path: Path, digits: dict) -> int:
    """Write merged rows, already in time order, and return the count."""
    written = 0
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["timestamp", "symbol", "bid", "ask",
                         "quote_to_account_rate"])
        for when, symbol, bid, ask, rate in rows:
            places = digits.get(symbol, 5)
            writer.writerow([when.isoformat(),
                             symbol,
                             f"{bid:.{places}f}",
                             f"{ask:.{places}f}",
                             f"{rate:.10g}"])
            written += 1
    return written


# --- the terminal half ------------------------------------------------------

def resolve_config(path: str) -> Path:
    """
    Find the config, whether or not the shell is standing in the repository.

    Installed on PATH as `lathe-export`, this command runs from anywhere, and
    then a default of "config.yaml" quietly means "a file in whatever folder I
    happen to be in" - which is either missing or, worse, somebody else's. So a
    name that does not resolve against the current directory is tried next to
    the code, and the caller prints whichever won.
    """
    here = Path(path)
    if here.exists():
        return here.resolve()
    beside = Path(__file__).resolve().parent / path
    if beside.exists():
        return beside
    raise SystemExit(
        f"cannot find {path!r}, either in {Path.cwd()} or beside the code in "
        f"{Path(__file__).resolve().parent}. Pass --config with a full path.")


def parse_day(text: str) -> datetime:
    """
    A bare date means midnight UTC; a full timestamp is taken as given.

    The "Z" is rewritten by hand, and timezone.utc is spelled out rather than
    datetime.UTC, because this project's CI still runs Python 3.10: that alias
    arrived in 3.11, and fromisoformat only learned to read a trailing "Z" in
    3.11 too. Linters offer to modernise both. Taking either offer breaks the
    build on 3.10.
    """
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise SystemExit(f"cannot read {text!r} as a date (use YYYY-MM-DD)")
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def fetch_day(symbol: str, day_start: datetime, day_end: datetime,
              broker_offset: float):
    """
    One symbol, one day. Day-sized requests keep memory bounded: a month of
    EURUSD ticks is millions of rows, and copy_ticks_range returns the whole
    span in one array.

    The range is asked for in server time, because that is the clock MT5
    answers in.
    """
    shift = timedelta(hours=broker_offset)
    raw = mt5.copy_ticks_range(symbol, day_start + shift, day_end + shift,
                               mt5.COPY_TICKS_INFO)
    if raw is None:
        raise RuntimeError(
            f"copy_ticks_range({symbol}, {day_start:%Y-%m-%d}) failed: "
            f"{mt5.last_error()}. Open that symbol's chart in the terminal and "
            f"scroll back far enough for it to download the history.")
    return raw


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", required=True, help="first day, e.g. 2026-09-01")
    ap.add_argument("--end", required=True, help="last day, exclusive")
    ap.add_argument("--out", default="history", help="output directory")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--symbols", nargs="*",
                    help="default: the symbols in config.yaml")
    ap.add_argument("--commission-per-lot-side", type=float, required=True,
                    help="your broker's commission per lot, one side. Not "
                         "readable from the API; 0 only if truly zero.")
    ap.add_argument("--fee-per-lot-side", type=float, default=0.0)
    ap.add_argument("--slippage-points", type=float, default=1.0,
                    help="adverse slippage in points (default 1)")
    ap.add_argument("--starting-balance", type=float,
                    help="default: the account's current balance")
    args = ap.parse_args()

    start, end = parse_day(args.start), parse_day(args.end)
    if start >= end:
        raise SystemExit("--start must precede --end")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    config_path = resolve_config(args.config)
    print(f"[export] config: {config_path}")
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    symbols = args.symbols or cfg.get("symbols") or []
    if not symbols:
        raise SystemExit("no symbols given and none in the config")

    conn = MT5Connector()
    conn.connect()

    broker_offset = conn.server_utc_offset_hours()
    if broker_offset is None:
        raise SystemExit(
            "could not derive the broker's UTC offset (no tick - market "
            "closed?). Every exported timestamp depends on it, so this stops "
            "rather than assuming UTC. Re-run during market hours.")
    print(f"[export] broker server is UTC{broker_offset:+.0f}")

    # replay.py refuses a manifest whose offset disagrees with a config that
    # pins one. Catching it here costs a second; catching it there costs the
    # whole export, because the engine only looks once the data is written.
    pinned = schema.broker_offset(cfg)
    if pinned is not None and float(pinned) != float(broker_offset):
        raise SystemExit(
            f"broker.utc_offset_hours in {config_path} says {pinned:+.0f} but "
            f"the server reports {broker_offset:+.0f}, and whetstone refuses a "
            f"dataset that disagrees with its config. Set it to 'auto' (it is "
            f"derived at runtime anyway) or correct it to {broker_offset:+.0f}.")

    switches = dst_changes_between(start, end)
    if switches:
        raise SystemExit(
            f"the range crosses a European DST change ({', '.join(switches)}) "
            f"and the broker's clock almost certainly moves with it. One "
            f"dataset carries one offset, so export each side separately and "
            f"replay them as separate runs.")

    account = mt5.account_info()
    if account is None:
        raise SystemExit(f"account_info() failed: {mt5.last_error()}")
    balance = args.starting_balance if args.starting_balance else float(account.balance)

    costs, digits, meta = {}, {}, {}
    for symbol in symbols:
        # Select first: copy_ticks_range needs the symbol selected, and this is
        # the order symbol_limits() in the connector already establishes.
        conn.ensure_symbol(symbol)
        info = mt5.symbol_info(symbol)
        if info is None:
            raise SystemExit(f"symbol_info({symbol}) failed - is it in Market Watch?")
        digits[symbol] = int(info.digits)
        meta[symbol] = (info.currency_base, info.currency_profit)
        costs[symbol] = {
            "contract_size": float(info.trade_contract_size),
            "volume_min": float(info.volume_min),
            "volume_step": float(info.volume_step),
            "volume_max": float(info.volume_max),
            "commission_per_lot_side": float(args.commission_per_lot_side),
            "fee_per_lot_side": float(args.fee_per_lot_side),
            "slippage_price": float(info.point) * args.slippage_points,
        }
        print(f"[export] {symbol}: {info.currency_base}/{info.currency_profit}, "
              f"contract {info.trade_contract_size:g}, point {info.point:g}")

    # Day by day, merging the symbols so the whole file is in time order, which
    # replay.py requires and rejects outright if broken.
    def day_rows():
        day = start
        while day < end:
            nxt = min(day + timedelta(days=1), end)
            streams = []
            for symbol in symbols:
                base, profit = meta[symbol]
                raw = fetch_day(symbol, day, nxt, broker_offset)
                streams.append(list(tick_rows(raw, symbol, base, profit,
                                              account.currency, broker_offset)))
                print(f"[export] {day:%Y-%m-%d} {symbol}: {len(streams[-1])} ticks")
            # Each stream is already sorted; merge on time alone so that two
            # symbols sharing a timestamp keep a stable order.
            yield from merge(*streams, key=lambda row: row[0])
            day = nxt

    ticks_path = out / "ticks.csv"
    count = write_rows(day_rows(), ticks_path, digits)

    manifest = build_manifest(account.currency, balance, broker_offset, costs)
    manifest_path = out / "assumptions.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n",
                             encoding="utf-8")

    size_mb = ticks_path.stat().st_size / 1_000_000
    print(f"\n[export] {count} ticks -> {ticks_path} ({size_mb:.1f} MB)")
    print(f"[export] costs -> {manifest_path}")
    if count == 0:
        print("[export] no ticks in that range. Open each symbol's chart in "
              "the terminal and scroll back to make it download history.")
        return 1
    # Worth eyeballing once. Whether MT5 wants the request in server time and
    # answers in it is the one thing here that cannot be tested without a
    # terminal, and getting it wrong shifts every bar by the offset rather than
    # failing outright.
    with ticks_path.open(encoding="utf-8") as f:
        f.readline()
        first = f.readline().split(",")[0]
    print(f"[export] first tick (UTC): {first}")
    print("[export] check that against the symbol's chart in the terminal, "
          "allowing for the offset above, before trusting a result.")

    print("\nReplay it with:\n")
    print(f"  python -m whetstone replay --ticks {ticks_path} \\")
    print(f"      --config {config_path} --assumptions {manifest_path} \\")
    print(f"      --out {out / 'replay'} \\")
    print(f"      --start {start.isoformat()} --end {end.isoformat()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
