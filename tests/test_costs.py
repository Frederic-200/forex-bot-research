"""Spread recording, cost statistics and the cost report."""

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from bot.brokers.base import ClosedTrade, OrderRequest, Side, SymbolCosts
from bot.brokers.paper import PaperBroker
from bot.config import load_settings
from bot.data.spreads import SpreadRecorder, load_spreads, spread_path, spread_stats, stats_by_hour
from bot.execution import Executor
from bot.state import StateStore
from bot.tools import costs

T0 = datetime(2026, 1, 14, 12, 0, tzinfo=timezone.utc)


def test_recorder_appends_and_skips_an_unchanged_quote(tmp_path):
    recorder = SpreadRecorder(tmp_path)
    assert recorder.record("eurusd", 1.1000, 1.1001, T0) is True
    assert recorder.record("EURUSD", 1.1000, 1.1001, T0 + timedelta(minutes=1)) is False
    assert recorder.record("EURUSD", 1.1002, 1.1004, T0 + timedelta(minutes=2)) is True
    assert recorder.record("EURUSD", 0.0, 1.1004, T0) is False
    assert recorder.record("EURUSD", 1.2, 1.1, T0) is False

    path = spread_path(tmp_path, "EURUSD")
    assert path.read_text().splitlines()[0] == "time,bid,ask"
    samples = load_spreads(path)
    assert [(s.bid, s.ask) for s in samples] == [(1.1000, 1.1001), (1.1002, 1.1004)]
    assert samples[1].time == T0 + timedelta(minutes=2)


def test_a_new_recorder_keeps_appending_to_the_same_file(tmp_path):
    SpreadRecorder(tmp_path).record("EURUSD", 1.1000, 1.1001, T0)
    SpreadRecorder(tmp_path).record("EURUSD", 1.1005, 1.1006, T0 + timedelta(hours=1))
    lines = spread_path(tmp_path, "EURUSD").read_text().splitlines()
    assert len(lines) == 3 and lines.count("time,bid,ask") == 1


def test_loading_tolerates_a_missing_file_and_a_broken_line(tmp_path):
    assert load_spreads(tmp_path / "nothing.csv") == []
    path = spread_path(tmp_path, "EURUSD")
    path.write_text("time,bid,ask\n2026-01-14T12:00:00+00:00,1.1,1.1001\n2026-01-14T12:01")
    assert len(load_spreads(path)) == 1


def samples_with_spreads(pips, hour=12):
    from bot.data.spreads import SpreadSample

    start = T0.replace(hour=hour)
    return [
        SpreadSample(start + timedelta(seconds=i), 1.1, 1.1 + p * 0.0001)
        for i, p in enumerate(pips)
    ]


def test_spread_statistics_are_in_pips():
    stats = spread_stats(samples_with_spreads([0.1] * 18 + [0.5, 3.0]), 0.0001)
    assert stats.count == 20
    assert stats.mean == pytest.approx(0.265)
    assert stats.median == pytest.approx(0.1)
    assert stats.p90 == pytest.approx(0.1)
    assert stats.p95 == pytest.approx(0.5)
    assert stats.highest == pytest.approx(3.0)
    assert spread_stats([], 0.0001) is None


def test_statistics_by_hour_show_a_wide_rollover_hour():
    quiet = samples_with_spreads([0.1] * 10, hour=12)
    rollover = samples_with_spreads([2.0] * 10, hour=22)
    by_hour = stats_by_hour(quiet + rollover, 0.0001)
    assert list(by_hour) == [12, 22]
    assert by_hour[22].mean == pytest.approx(2.0) and by_hour[12].mean == pytest.approx(0.1)


def test_the_executor_records_the_quoted_price_for_slippage(config_dir, tmp_path):
    broker = PaperBroker(starting_balance=100.0)
    broker.connect()
    broker.set_quote("EURUSD", bid=1.1000, ask=1.1002)
    store = StateStore(tmp_path / "state.sqlite")
    limits = load_settings(env={}, config_dir=config_dir).risk
    executor = Executor(broker, store, limits, tmp_path)
    executor.open(OrderRequest("EURUSD", Side.SELL, 0.01, 1.1040, "o-1"), "test")
    (order,) = store.filled_orders()
    assert order.quoted_price == 1.1000 and order.entry_price == 1.1000
    assert costs.slippage_pips([order], "EURUSD", 0.0001) == [pytest.approx(0.0)]


def test_slippage_is_positive_for_a_worse_fill(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    buy = OrderRequest("EURUSD", Side.BUY, 0.01, 1.0960, "b")
    sell = OrderRequest("EURUSD", Side.SELL, 0.01, 1.1040, "s")
    other = OrderRequest("GBPUSD", Side.BUY, 0.01, 1.2, "g")
    store.record_intent(buy, "t", T0, quoted_price=1.10020)
    store.mark_open("b", "P1", 1.10023, T0)  # paid 0.3 pips more
    store.record_intent(sell, "t", T0, quoted_price=1.10000)
    store.mark_open("s", "P2", 1.10001, T0)  # sold 0.1 pips higher: better
    store.record_intent(other, "t", T0, quoted_price=1.25)
    store.mark_open("g", "P3", 1.26, T0)
    values = costs.slippage_pips(store.filled_orders(), "EURUSD", 0.0001)
    assert values == [pytest.approx(0.3), pytest.approx(-0.1)]


def test_an_older_state_file_gains_the_quoted_price_column(tmp_path):
    path = tmp_path / "state.sqlite"
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE orders (client_order_id TEXT PRIMARY KEY, source TEXT NOT NULL,"
        " symbol TEXT NOT NULL, side TEXT NOT NULL, lots REAL NOT NULL, stop_loss REAL NOT NULL,"
        " take_profit REAL, status TEXT NOT NULL, position_id TEXT, entry_price REAL, note TEXT,"
        " created_at REAL NOT NULL, updated_at REAL NOT NULL)"
    )
    old.execute(
        "INSERT INTO orders VALUES ('old-1','t','EURUSD','buy',0.01,1.09,NULL,'open','P1',1.1,"
        "NULL,1.0,1.0)"
    )
    old.commit()
    old.close()

    store = StateStore(path)
    assert store.get_order("old-1").quoted_price is None
    assert store.filled_orders() == []
    store.record_intent(OrderRequest("EURUSD", Side.BUY, 0.01, 1.09, "new-1"), "t", T0, 1.1)
    assert store.get_order("new-1").quoted_price == 1.1


SPEC = SymbolCosts(
    symbol="EURUSD",
    pip_size=0.0001,
    swap_long_pips=-0.8,
    swap_short_pips=0.13,
    triple_swap_day="Wednesday",
    commission_note="30 USD per 1,000,000 USD traded, charged on each side",
    commission_per_lot=6.7,
)


def test_commission_report_compares_the_statement_with_real_charges():
    trades = [
        ClosedTrade("D1", "P1", "EURUSD", T0, -0.08, lots=0.01, commission=-0.06),
        ClosedTrade("D2", "P2", "EURUSD", T0, -0.06, lots=0.01, commission=-0.06),
    ]
    text = "\n".join(costs.commission_report(SPEC, trades))
    assert "30 USD per 1,000,000 USD" in text and "6.70 per 1.0 lot" in text
    assert "2 real round trip(s): 6.00 per 1.0 lot" in text
    assert "Not available offline" in "\n".join(costs.commission_report(None, []))


def test_swap_and_spread_reports_flag_thin_data():
    assert "long -0.80, short +0.13" in "\n".join(costs.swap_report(SPEC, []))
    assert "triple on Wednesday" in "\n".join(costs.swap_report(SPEC, []))
    text = "\n".join(costs.spread_report(samples_with_spreads([0.1, 0.2]), 0.0001))
    assert "2 samples" in text and "TOO FEW SAMPLES" in text
    assert "No samples yet" in "\n".join(costs.spread_report([], 0.0001))
    assert "TOO FEW FILLS" in "\n".join(costs.slippage_report([0.1]))


def test_offline_report_runs_without_a_broker(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    SpreadRecorder(tmp_path).record("EURUSD", 1.1000, 1.1001, T0)
    assert costs.main(["--offline"]) == 0
    out = capsys.readouterr().out
    assert "1 samples" in out and "What the backtester uses now" in out
