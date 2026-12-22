"""The clock-based session rule: hours are New York time, summer and winter."""

from datetime import datetime, timedelta, timezone

import pytest

from bot.backtest.costs import CostModel
from bot.backtest.engine import run_backtest
from bot.brokers.base import Side
from bot.data.bars import Bar
from bot.research.candidates import CANDIDATES
from bot.risk.calendar import NEW_YORK
from bot.strategies.base import Enter, Exit, OpenPosition
from bot.strategies.session import SessionRule

HOUR = timedelta(hours=1)


def utc(*parts):
    return datetime(*parts, tzinfo=timezone.utc)


def bars_closing_at(close_time, count=30):
    """Flat hourly bars, the last one closing at `close_time`."""
    first = close_time - count * HOUR
    return [Bar(first + i * HOUR, 1.1, 1.1005, 1.0995, 1.1) for i in range(count)]


def held(side, bars_held=1):
    return OpenPosition(side, 1.1, 1.09, None, bars_held)


# Tuesday 6 January 2026: New York is UTC-5. Tuesday 7 July 2026: UTC-4.
WINTER_2AM, SUMMER_2AM = utc(2026, 1, 6, 7), utc(2026, 7, 7, 6)


def test_short_leg_starts_at_two_new_york_time_in_winter_and_summer():
    strategy = SessionRule(short_start=2, long_start=9, atr_mult=2.0)
    for two_am in (WINTER_2AM, SUMMER_2AM):
        sell = strategy.on_bar(bars_closing_at(two_am), None)
        assert isinstance(sell, Enter) and sell.side is Side.SELL and sell.stop_pips > 0
        assert strategy.on_bar(bars_closing_at(two_am - HOUR), None) is None
        # An hour late is too late: a stopped-out leg is not entered again.
        assert strategy.on_bar(bars_closing_at(two_am + HOUR), None) is None
    late = SessionRule(short_start=3, long_start=9)
    assert late.on_bar(bars_closing_at(WINTER_2AM), None) is None
    assert isinstance(late.on_bar(bars_closing_at(WINTER_2AM + HOUR), None), Enter)


def test_long_leg_starts_at_its_hour():
    nine, eleven = WINTER_2AM + 7 * HOUR, WINTER_2AM + 9 * HOUR
    buy = SessionRule(long_start=9).on_bar(bars_closing_at(nine), None)
    assert isinstance(buy, Enter) and buy.side is Side.BUY
    after_fix = SessionRule(long_start=11)
    assert after_fix.on_bar(bars_closing_at(nine), None) is None
    assert isinstance(after_fix.on_bar(bars_closing_at(eleven), None), Enter)


def test_legs_close_at_eight_and_at_four():
    strategy = SessionRule(short_start=2, long_start=9)
    seven, eight = WINTER_2AM + 5 * HOUR, WINTER_2AM + 6 * HOUR
    assert strategy.on_bar(bars_closing_at(seven), held(Side.SELL, 5)) is None
    assert isinstance(strategy.on_bar(bars_closing_at(eight), held(Side.SELL, 6)), Exit)
    three_pm, four_pm = WINTER_2AM + 13 * HOUR, WINTER_2AM + 14 * HOUR
    assert strategy.on_bar(bars_closing_at(three_pm), held(Side.BUY, 6)) is None
    assert isinstance(strategy.on_bar(bars_closing_at(four_pm), held(Side.BUY, 7)), Exit)
    # Held for the whole window although the clock says mid-window: bars were missing.
    assert isinstance(strategy.on_bar(bars_closing_at(seven), held(Side.SELL, 6)), Exit)


def test_nothing_starts_at_the_weekend_or_without_enough_bars():
    strategy = SessionRule()
    saturday_2am = WINTER_2AM + timedelta(days=4)
    assert saturday_2am.astimezone(NEW_YORK).weekday() == 5
    assert strategy.on_bar(bars_closing_at(saturday_2am), None) is None
    assert strategy.on_bar(bars_closing_at(WINTER_2AM, count=10), None) is None


def test_through_the_engine_trades_open_and_close_on_the_clock():
    start = utc(2026, 3, 2)  # a Monday; the clocks change on 8 March
    bars = [
        Bar(start + i * HOUR, 1.1, 1.1005, 1.0995, 1.1)
        for i in range(24 * 14)
        if (start + i * HOUR).astimezone(NEW_YORK).weekday() < 5
    ]
    trades = run_backtest(bars, SessionRule(short_start=2, long_start=11), CostModel()).trades
    assert len(trades) >= 18
    hours = {
        (t.entry_time.astimezone(NEW_YORK).hour, t.exit_time.astimezone(NEW_YORK).hour)
        for t in trades
    }
    assert hours == {(2, 8), (11, 16)}


def test_only_hourly_bars_are_allowed_in_research():
    assert CANDIDATES["session"].timeframes == ("H1",)


@pytest.mark.parametrize(
    "build",
    [
        lambda: SessionRule(short_start=8),
        lambda: SessionRule(short_start=-1),
        lambda: SessionRule(long_start=8),
        lambda: SessionRule(long_start=16),
        lambda: SessionRule(atr_mult=0),
    ],
)
def test_bad_parameters_are_refused(build):
    with pytest.raises(ValueError):
        build()
