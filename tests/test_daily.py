"""Daily bars (trading days ending at 5 pm New York) and the daily reversion rule."""

from datetime import datetime, timedelta, timezone

import pytest

from bot.backtest.costs import CostModel
from bot.backtest.engine import run_backtest
from bot.brokers.base import Side
from bot.data.bars import Bar, resample_daily
from bot.research.candidates import CANDIDATES
from bot.research.run import TIMEFRAME_HOURS, load_bars
from bot.risk.calendar import NEW_YORK
from bot.strategies.base import Enter, Exit, OpenPosition
from bot.strategies.daily_reversion import DailyReversion

HOUR, DAY = timedelta(hours=1), timedelta(days=1)


def utc(*parts):
    return datetime(*parts, tzinfo=timezone.utc)


def hourly(first, count, price=1.1):
    return [Bar(first + i * HOUR, price, price + 0.001, price - 0.001, price, 1) for i in range(count)]


def test_a_day_ends_at_five_pm_new_york_in_winter_and_summer():
    # Tuesday 6 January 2026: 5 pm New York is 22:00 UTC. Tuesday 7 July: 21:00 UTC.
    for five_pm in (utc(2026, 1, 6, 22), utc(2026, 7, 7, 21)):
        bars = [
            Bar(five_pm - 2 * HOUR, 1.10, 1.11, 1.09, 1.105, 1),
            Bar(five_pm - HOUR, 1.105, 1.12, 1.10, 1.115, 1),
            Bar(five_pm, 1.20, 1.21, 1.19, 1.205, 1),
            Bar(five_pm + HOUR, 1.205, 1.23, 1.18, 1.22, 1),
        ]
        before, after = resample_daily(bars)
        assert before == Bar(five_pm - DAY, 1.10, 1.12, 1.09, 1.115, 2)
        assert after == Bar(five_pm, 1.20, 1.23, 1.18, 1.22, 2)
        assert after.time.astimezone(NEW_YORK).hour == 17


def test_sunday_evening_belongs_to_mondays_bar_and_friday_ends_the_week():
    sunday_open = utc(2026, 1, 4, 22)  # Sunday 5 pm New York
    friday_close = utc(2026, 1, 9, 22)
    week = hourly(sunday_open, 24 * 5)
    assert week[-1].time + HOUR == friday_close
    days = resample_daily(week + hourly(sunday_open + 7 * DAY, 3))
    assert len(days) == 6
    assert [d.time.astimezone(NEW_YORK).weekday() for d in days] == [6, 0, 1, 2, 3, 6]
    assert all(d.volume == 24 for d in days[:5])


def test_an_hour_before_the_sunday_open_joins_mondays_bar():
    sunday_open = utc(2026, 1, 4, 22)
    early = Bar(sunday_open - HOUR, 1.3, 1.31, 1.29, 1.3, 1)
    (monday,) = resample_daily([early] + hourly(sunday_open, 5))
    assert monday.time == sunday_open
    assert monday.open == 1.3 and monday.volume == 6


def daily(closes, spread=0.004):
    first = utc(2026, 1, 5, 22)
    return [Bar(first + i * DAY, c, c + spread, c - spread, c) for i, c in enumerate(closes)]


FLAT = [1.1] * 20


def test_buys_after_a_sharp_fall_and_sells_after_a_sharp_rise():
    strategy = DailyReversion(lookback=3, threshold=1.5, max_days=3)
    buy = strategy.on_bar(daily(FLAT + [1.095, 1.09, 1.08]), None)
    assert isinstance(buy, Enter) and buy.side is Side.BUY and buy.stop_pips > 0
    sell = strategy.on_bar(daily(FLAT + [1.105, 1.11, 1.12]), None)
    assert isinstance(sell, Enter) and sell.side is Side.SELL
    assert strategy.on_bar(daily(FLAT + [1.099, 1.098, 1.097]), None) is None
    # The same fall is not sharp enough for a higher threshold.
    assert DailyReversion(threshold=3.0).on_bar(daily(FLAT + [1.095, 1.09, 1.08]), None) is None


def test_the_move_is_measured_over_the_lookback_only():
    closes = FLAT + [1.08, 1.08, 1.08, 1.08]  # the fall was 4 days ago
    assert DailyReversion(lookback=3, threshold=1.5).on_bar(daily(closes), None) is None
    assert isinstance(DailyReversion(lookback=5, threshold=1.5).on_bar(daily(closes), None), Enter)


def test_leaves_after_max_days_and_waits_for_enough_bars():
    strategy = DailyReversion(lookback=3, threshold=1.5, max_days=3)
    bars = daily(FLAT)
    held = lambda days: OpenPosition(Side.BUY, 1.1, 1.08, None, days)  # noqa: E731
    assert strategy.on_bar(bars, held(2)) is None
    assert isinstance(strategy.on_bar(bars, held(3)), Exit)
    assert strategy.on_bar(daily([1.1] * 11 + [1.095, 1.09, 1.08]), None) is None


def test_through_the_engine_a_trade_lasts_max_days():
    closes = FLAT + [1.095, 1.09, 1.08] + [1.08] * 10
    costs = CostModel(swap_long_pips=0.0, swap_short_pips=0.0)
    for max_days in (3, 5):
        strategy = DailyReversion(lookback=3, threshold=1.5, max_days=max_days)
        (trade,) = run_backtest(daily(closes), strategy, costs).trades
        assert trade.side is Side.BUY and trade.reason == "signal"
        assert trade.exit_time - trade.entry_time == max_days * DAY


def test_research_runs_it_on_daily_bars_only(tmp_path):
    assert CANDIDATES["daily_reversion"].timeframes == ("D1",)
    assert len(CANDIDATES["daily_reversion"].grid) == 8
    assert "D1" in TIMEFRAME_HOURS
    # Single-pair rules: only daily_reversion uses daily bars (daily_breakout is a basket).
    assert all(
        "D1" not in c.timeframes
        for name, c in CANDIDATES.items()
        if name != "daily_reversion" and not c.basket
    )
    lines = ["time,open,high,low,close,volume"] + [
        f"{bar.time.isoformat()},{bar.open},{bar.high},{bar.low},{bar.close},{bar.volume}"
        for bar in hourly(utc(2026, 1, 4, 22), 48)
    ]
    (tmp_path / "EURUSD_H1.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert len(load_bars(tmp_path, "EURUSD", "D1")) == 2
    assert len(load_bars(tmp_path, "EURUSD", "H4")) == 13  # aligned to UTC, so the first holds 2 hours


@pytest.mark.parametrize(
    "build",
    [
        lambda: DailyReversion(lookback=0),
        lambda: DailyReversion(max_days=0),
        lambda: DailyReversion(threshold=0),
        lambda: DailyReversion(pip_size=0),
    ],
)
def test_bad_parameters_are_refused(build):
    with pytest.raises(ValueError):
        build()
