"""
The exporter's contract is whetstone/replay.py's loader: whatever it writes has
to be accepted there. These drive the pure half (the MT5 calls themselves are
not exercised - there is no terminal here) and finish with a round trip through
the real loader and the real manifest check.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import export_ticks as ex
from whetstone.core import DataError
from whetstone.replay import check_manifest, run_replay
from whetstone.replay import ticks as load_ticks

# --- the conversion rate ----------------------------------------------------

def test_rate_is_one_when_profit_is_already_the_account_currency():
    # EURUSD on a USD account: profit is booked in USD, nothing to convert.
    assert ex.conversion_rate(1.10, "EUR", "USD", "USD") == 1.0


def test_rate_inverts_the_price_when_the_account_currency_is_the_base():
    # USDJPY on a USD account: profit is JPY, and USDJPY quotes USD in JPY, so
    # its reciprocal is the JPY -> USD rate.
    assert ex.conversion_rate(150.0, "USD", "JPY", "USD") == pytest.approx(1 / 150.0)


def test_a_cross_rate_is_refused_rather_than_approximated():
    """
    EURGBP on a USD account needs GBPUSD, which this exporter does not fetch. A
    wrong rate here scales every trade's P&L silently, so it has to stop.
    """
    with pytest.raises(ValueError, match="cross rate"):
        ex.conversion_rate(0.85, "EUR", "GBP", "USD")


def test_a_nonpositive_price_cannot_be_inverted():
    with pytest.raises(ValueError):
        ex.conversion_rate(0.0, "USD", "JPY", "USD")


# --- the DST guard ----------------------------------------------------------

def test_a_range_inside_one_offset_reports_no_change():
    assert ex.dst_changes_between(ex.parse_day("2026-09-01"),
                                  ex.parse_day("2026-10-01")) == []


@pytest.mark.parametrize("start,end,expected", [
    ("2026-03-01", "2026-04-01", "2026-03-29"),   # last Sunday of March 2026
    ("2026-10-01", "2026-11-01", "2026-10-25"),   # last Sunday of October 2026
])
def test_a_range_crossing_a_switch_reports_it(start, end, expected):
    found = ex.dst_changes_between(ex.parse_day(start), ex.parse_day(end))
    assert expected in found


def test_a_range_spanning_a_year_reports_both_switches():
    found = ex.dst_changes_between(ex.parse_day("2026-01-01"),
                                   ex.parse_day("2026-12-31"))
    assert found == ["2026-03-29", "2026-10-25"]


# --- server time -> UTC -----------------------------------------------------

def raw_tick(epoch_server, bid, ask):
    return {"time": epoch_server, "bid": bid, "ask": ask}


def test_server_timestamps_are_shifted_back_to_utc():
    """
    MT5 stamps ticks in the broker's clock. Leaving a UTC+3 feed uncorrected
    would slide every bar three hours and move the 22:00-06:00 New York window
    off the data it is meant to select.
    """
    noon_server = int(datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc).timestamp())
    rows = list(ex.tick_rows([raw_tick(noon_server, 1.1, 1.1001)],
                             "EURUSD", "EUR", "USD", "USD", broker_offset=3.0))
    assert rows[0][0] == datetime(2026, 9, 1, 9, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("bid,ask", [
    (0.0, 1.1001),       # no bid
    (1.1, 0.0),          # no ask
    (1.1002, 1.1),       # crossed
])
def test_unusable_quotes_are_dropped(bid, ask):
    one = int(datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc).timestamp())
    rows = list(ex.tick_rows([raw_tick(one, bid, ask)],
                             "EURUSD", "EUR", "USD", "USD", broker_offset=0.0))
    assert rows == [], "replay.py rejects these outright, so they cannot ship"


# --- the round trip ---------------------------------------------------------

def exported(tmp_path, offset=0.0):
    # 0 because the config fixture pins broker_utc_offset_hours to 0 and the
    # engine refuses a dataset that disagrees with it. The shift itself is
    # covered above, on its own.
    """Write a small export the way the real thing does, and return the paths."""
    base = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)
    eur = [raw_tick(int(base.timestamp()) + i, 1.10000 + i / 1e5,
                    1.10010 + i / 1e5) for i in range(5)]
    jpy = [raw_tick(int(base.timestamp()) + i, 150.000 + i / 1e3,
                    150.010 + i / 1e3) for i in range(5)]

    rows = sorted(
        list(ex.tick_rows(eur, "EURUSD", "EUR", "USD", "USD", offset))
        + list(ex.tick_rows(jpy, "USDJPY", "USD", "JPY", "USD", offset)),
        key=lambda row: row[0])

    ticks = tmp_path / "ticks.csv"
    count = ex.write_rows(rows, ticks, {"EURUSD": 5, "USDJPY": 3})

    costs = {
        s: {"contract_size": 100000.0, "volume_min": 0.01, "volume_step": 0.01,
            "volume_max": 100.0, "commission_per_lot_side": 3.5,
            "fee_per_lot_side": 0.0, "slippage_price": 1e-05}
        for s in ("EURUSD", "USDJPY")}
    manifest = tmp_path / "assumptions.json"
    manifest.write_text(json.dumps(ex.build_manifest("USD", 10000.0, offset, costs)),
                        encoding="utf-8")
    return ticks, manifest, count


def test_the_written_csv_is_accepted_by_the_replay_loader(tmp_path):
    ticks, _, count = exported(tmp_path)
    assert count == 10
    loaded = list(load_ticks(ticks))
    assert len(loaded) == 10
    # Ordered, which load_ticks enforces and refuses the file over.
    assert loaded == sorted(loaded, key=lambda t: t.time)


def test_the_written_manifest_is_accepted_by_check_manifest(tmp_path, config):
    _, manifest, _ = exported(tmp_path)
    check_manifest(config, json.loads(manifest.read_text(encoding="utf-8")))


def test_the_manifest_declares_the_data_as_real_and_the_swaps_as_absent(tmp_path):
    _, manifest, _ = exported(tmp_path)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["data_origin"] == "historical_ticks"
    # Swaps are not inferred from anything. Saying so in the file is what keeps
    # an overnight-cost omission from being discovered only from the numbers.
    assert data["swap_policy"] == "explicit_events"
    assert data["swaps"] == []


def test_a_manifest_missing_its_costs_is_rejected(tmp_path, config):
    """Guards the round trip itself: check_manifest must be able to fail here."""
    _, manifest, _ = exported(tmp_path)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    del data["symbols"]["EURUSD"]["commission_per_lot_side"]
    with pytest.raises(DataError, match="commission_per_lot_side"):
        check_manifest(config, data)


def test_the_export_runs_end_to_end_through_the_real_engine(tmp_path, config):
    """
    The strongest form of the contract: the exporter's own output, through
    run_replay, with no hand-editing in between. Ten ticks produce no trades -
    the point is that the engine accepts the data and reports a clean warmup
    rather than rejecting the file.
    """
    ticks_path, manifest_path, _ = exported(tmp_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    result = run_replay(ticks_path, config, manifest,
                        "2026-09-01T00:00:00+00:00",
                        "2026-09-02T00:00:00+00:00")

    assert result["metrics"]["trades"] == 0
    assert result["data_sha256"], "the run must fingerprint the data it read"


def test_two_runs_of_one_export_agree(tmp_path, config):
    """
    Determinism is the whole basis for comparing one rule change against
    another. If the exporter emitted anything unstable - unordered ticks, a
    varying rate - this is where it would show.
    """
    ticks_path, manifest_path, _ = exported(tmp_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    args = (config, manifest, "2026-09-01T00:00:00+00:00", "2026-09-02T00:00:00+00:00")

    first = run_replay(ticks_path, *args)
    second = run_replay(ticks_path, *args)
    assert first == second


# --- finding the config from anywhere ---------------------------------------
# lathe-export is on PATH, so it runs from any directory, and a default of
# "config.yaml" would otherwise mean whatever file the shell happens to be
# standing next to.

def test_a_config_in_the_current_directory_wins(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("symbols: [EURUSD]\n", encoding="utf-8")
    assert ex.resolve_config("config.yaml") == (tmp_path / "config.yaml").resolve()


def test_the_repository_config_is_found_from_an_unrelated_directory(tmp_path, monkeypatch):
    """The case the whole function exists for: cwd has no config.yaml."""
    monkeypatch.chdir(tmp_path)
    assert not (tmp_path / "config.yaml").exists()
    found = ex.resolve_config("config.yaml")
    assert found.name == "config.yaml"
    assert found.parent == Path(ex.__file__).resolve().parent


def test_a_config_that_exists_nowhere_names_both_places_it_looked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as caught:
        ex.resolve_config("not-a-real-config.yaml")
    message = str(caught.value)
    assert str(tmp_path) in message                 # where you are
    assert "beside the code" in message             # and where else it tried
    assert "full path" in message                   # and how to settle it
    # Not "--config": the resolver is shared with `lathe`, which has no such
    # flag, so the message has to make sense for every command that uses it.
