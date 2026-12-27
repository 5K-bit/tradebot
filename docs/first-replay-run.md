# The first replay run

The acceptance status in [whetstone/README.md](../whetstone/README.md) names
three things still outstanding: export real ticks, replay a real dataset, and
compare against a Windows/MT5 demo. This is the runbook for the first two.

Everything here runs on the Windows machine with the MT5 terminal open, the
same place `preflight.py` runs. Nothing here sends an order.

## What this run does and does not establish

It establishes how the strategy's own rules would have behaved on real quotes,
with real spreads, under a declared cost model.

It does not establish profitability. Two reasons, both worth holding on to:

- **MetaQuotes-Demo quotes EURUSD at about 0.10 pips.** No real broker does;
  0.6 to 1.5 is normal. Spread comes off every single trade, so a result from
  that feed is an optimistic ceiling, not a forecast.
- **Fills are modelled, not observed.** Full volume, no latency, no liquidity
  limits. The replay engine says so itself in its own docstring.

A good outcome here means the plumbing is proven and the rules are measurable.
Deciding whether to risk money needs the demo forward test that follows.

## 0. Get the code

```
cd $HOME\tradebot
git pull
```

`export_ticks.py` and `mode_select.py` should now be present.

## 1. Install the replay dependencies

```
python -m pip install -r whetstone\requirements-replay.txt
```

## 2. Prove the plumbing on three days first

Do not start with a month. A short range costs a minute and catches the two
things that actually go wrong: missing tick history, and a misread clock.

```
python export_ticks.py --start 2026-12-21 --end 2026-12-24 --commission-per-lot-side 0 --out history-smoke
```

**Check the line that reads `first tick (UTC)`.** Open the EURUSD M5 chart in
the terminal, find that moment, and confirm the bid roughly matches. The
exporter corrects the broker's clock to UTC, and that correction is the one
thing in it that could not be tested without a terminal. If the timestamp is
hours away from where the chart puts it, stop and report it rather than
exporting a month of shifted data.

Expect roughly a few hundred thousand ticks for three days of two symbols. A
report of `0 ticks` means the terminal has not downloaded that history: open
each symbol's chart, scroll back past the start date, and run it again.

## 3. Export the real range

```
python export_ticks.py --start 2026-11-01 --end 2026-12-27 --commission-per-lot-side 0 --out history
```

Three things about the arguments:

- **`--commission-per-lot-side 0`** is right for MetaQuotes-Demo, which is
  spread-only. For any other broker, read it off the symbol specification
  (right-click the symbol in Market Watch, Specification) and pass the real
  figure. The API cannot report it, and a zero that should not be zero
  flatters every trade in the result.
- **The range must not cross a European DST change.** The next ones are
  2027-03-28 and 2027-10-31; the last was 2026-10-25. One dataset carries one
  broker offset, so a straddling range is refused rather than silently
  misplacing the daily-loss reset. Export each side separately if you need to.
- **`--end` is exclusive.**

## 4. Replay it

The exporter prints the exact command. It looks like this:

```
python -m whetstone replay --ticks history\ticks.csv --config config.yaml --assumptions history\assumptions.json --out history\replay --start 2026-11-01T00:00:00+00:00 --end 2026-12-27T00:00:00+00:00
```

**The first few days of any export are warm-up and produce no decisions.** The
engine needs 60 H1 bars before it will evaluate anything, which is 60 market
hours, so about 3.5 calendar days. That is why the export above starts well
before the period worth looking at. Nothing is wrong if the early part of the
window is silent.

## 5. Read the result

```
type history\replay\report.md
```

`summary.json` carries the same numbers in machine-readable form, with a
`run_id` that fingerprints the engine, the config, the data and the cost
assumptions together, so two runs can be compared only when all four match.

Worth reading first:

- **trades** - if this is zero over six weeks, the rules never found a setup
  they would take. That is a finding, not a failure, and the rejection reasons
  are where to look next.
- **the cost columns** - commission and spread should visibly reduce the
  result. If costs look like nothing, check what was passed in step 3.
- **win rate and average R together** - neither means much alone. A low win
  rate with a high average R is the shape these rules are built for.

## If something goes wrong

| What you see | What it means |
|---|---|
| `0 ticks in that range` | The terminal has not downloaded that history. Open each symbol's chart and scroll back past the start date. |
| `the range crosses a European DST change` | Split the export at the date it names. |
| `broker.utc_offset_hours in config.yaml says ... but the server reports ...` | The config pins an offset that no longer matches. Set it back to `auto`. |
| `could not derive the broker's UTC offset` | No tick available, so probably the weekend. Run it during market hours. |
| `converting ... needs a cross rate` | A symbol whose profit currency is neither the account currency nor quoted against it. EURUSD and USDJPY on a USD account are both fine. |
| `MetaTrader5 is not installed` | Windows only, and `pip install MetaTrader5`. |

## After this run

What remains for acceptance is the demo forward test described in
[whetstone-phase1.md](whetstone-phase1.md): submit real orders to a demo
account and compare order, deal and position IDs, volumes, prices and cost
totals against the terminal's own history. That is what tells you the fills in
this replay resemble fills the broker would actually give.
