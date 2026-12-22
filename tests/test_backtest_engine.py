"""Backtest engine tests. Every expected number is worked out by hand.

At 0.01 lot one position is 1,000 units, so a price move of 0.0010
(10 pips on EURUSD) is worth 1.00 in account currency.
"""

from datetime import datetime, timedelta, timezone

import pytest

from bot.backtest.costs import ZERO_COST, CostModel
from bot.backtest.engine import run_backtest, swap_nights
from bot.brokers.base import Side
from bot.data.bars import Bar
from bot.strategies.base import Enter, Exit, Strategy

START = datetime(2026, 1, 5, 10, tzinfo=timezone.utc)


def make_bars(rows, start=START):
    """rows: (open, high, low, close) tuples, one hour apart."""
    return [
        Bar(time=start + timedelta(hours=i), open=o, high=h, low=l, close=c)
        for i, (o, h, l, c) in enumerate(rows)
    ]


class Scripted(Strategy):
    """Returns a fixed action at chosen bar indices and records what it saw."""

    name = "scripted"

    def __init__(self, actions):
        self.actions = actions
        self.seen_lengths = []
        self.last_closes = []

    def on_bar(self, history, position):
        self.seen_lengths.append(len(history))
        self.last_closes.append(history[-1].close)
        return self.actions.get(len(history) - 1)


BASE = [
    (1.1000, 1.1010, 1.0990, 1.1005),  # bar 0: decision to buy at its close
    (1.1010, 1.1030, 1.1005, 1.1025),  # bar 1: entry at its open
    (1.1030, 1.1040, 1.1020, 1.1035),  # bar 2: exit at its open
]


def test_long_round_trip_without_costs():
    strategy = Scripted({0: Enter(Side.BUY, stop_pips=50), 1: Exit()})
    result = run_backtest(make_bars(BASE), strategy, ZERO_COST, lots=0.01, starting_balance=100)
    (trade,) = result.trades
    # Bought 1.1010, sold 1.1030: 20 pips on 1,000 units = 2.00
    assert trade.entry_price == pytest.approx(1.1010)
    assert trade.exit_price == pytest.approx(1.1030)
    assert trade.pnl == pytest.approx(2.00)
    assert trade.reason == "signal"
    assert result.final_balance == pytest.approx(102.00)


def test_decision_executes_on_next_bar_open_not_the_decision_bar():
    strategy = Scripted({0: Enter(Side.BUY, stop_pips=50), 1: Exit()})
    bars = make_bars(BASE)
    (trade,) = run_backtest(bars, strategy, ZERO_COST).trades
    assert trade.entry_time == bars[1].time
    assert trade.entry_price != pytest.approx(bars[0].close)


def test_strategy_never_sees_future_bars():
    strategy = Scripted({})
    bars = make_bars(BASE)
    run_backtest(bars, strategy, ZERO_COST)
    assert strategy.seen_lengths == [1, 2, 3]
    assert strategy.last_closes == [bar.close for bar in bars]


def test_long_round_trip_with_costs():
    cost = CostModel(
        spread_pips=1.0,
        slippage_pips=0.2,
        commission_per_lot=7.0,
        swap_long_pips=-0.5,
        swap_short_pips=-0.5,
    )
    strategy = Scripted({0: Enter(Side.BUY, stop_pips=50), 1: Exit()})
    (trade,) = run_backtest(make_bars(BASE), strategy, cost, lots=0.01).trades
    # Entry: 1.1010 + 0.00005 half spread + 0.00002 slippage = 1.10107
    # Exit:  1.1030 - 0.00005 - 0.00002 = 1.10293
    # Gross: 0.00186 * 1,000 = 1.86; commission 7.00 * 0.01 = 0.07; no night held
    assert trade.entry_price == pytest.approx(1.10107)
    assert trade.exit_price == pytest.approx(1.10293)
    assert trade.commission == pytest.approx(0.07)
    assert trade.swap == pytest.approx(0.0)
    assert trade.pnl == pytest.approx(1.79)


def test_long_stop_loss_is_hit():
    rows = [BASE[0], (1.1010, 1.1015, 1.1005, 1.1010), (1.1005, 1.1008, 1.0985, 1.0990)]
    strategy = Scripted({0: Enter(Side.BUY, stop_pips=20)})
    (trade,) = run_backtest(make_bars(rows), strategy, ZERO_COST).trades
    # Entry 1.1010, stop 1.0990: -20 pips = -2.00
    assert trade.reason == "stop"
    assert trade.exit_price == pytest.approx(1.0990)
    assert trade.pnl == pytest.approx(-2.00)


def test_gap_through_stop_fills_at_the_worse_open():
    rows = [BASE[0], (1.1010, 1.1015, 1.1005, 1.1010), (1.0970, 1.0975, 1.0960, 1.0965)]
    strategy = Scripted({0: Enter(Side.BUY, stop_pips=20)})
    (trade,) = run_backtest(make_bars(rows), strategy, ZERO_COST).trades
    # Stop was 1.0990 but the bar opened at 1.0970: -40 pips = -4.00
    assert trade.reason == "gap_stop"
    assert trade.exit_price == pytest.approx(1.0970)
    assert trade.pnl == pytest.approx(-4.00)


def test_take_profit_is_hit():
    rows = [BASE[0], (1.1010, 1.1035, 1.1005, 1.1030)]
    strategy = Scripted({0: Enter(Side.BUY, stop_pips=20, take_profit_pips=20)})
    (trade,) = run_backtest(make_bars(rows), strategy, ZERO_COST).trades
    assert trade.reason == "take_profit"
    assert trade.exit_price == pytest.approx(1.1030)
    assert trade.pnl == pytest.approx(2.00)


def test_stop_wins_when_one_bar_touches_stop_and_target():
    rows = [BASE[0], (1.1010, 1.1035, 1.0985, 1.1000)]
    strategy = Scripted({0: Enter(Side.BUY, stop_pips=20, take_profit_pips=20)})
    (trade,) = run_backtest(make_bars(rows), strategy, ZERO_COST).trades
    assert trade.reason == "stop"
    assert trade.pnl == pytest.approx(-2.00)


def test_short_stop_is_triggered_by_the_ask_price():
    cost = CostModel(
        spread_pips=1.0,
        slippage_pips=0.0,
        commission_per_lot=0.0,
        swap_long_pips=0.0,
        swap_short_pips=0.0,
    )
    # Mid high of 1.10292 alone would not reach the stop at 1.10295,
    # but the ask (mid + 0.00005) does.
    rows = [BASE[0], (1.1010, 1.1012, 1.1005, 1.1010), (1.1015, 1.10292, 1.1010, 1.1020)]
    strategy = Scripted({0: Enter(Side.SELL, stop_pips=20)})
    (trade,) = run_backtest(make_bars(rows), strategy, cost).trades
    # Sold at 1.1010 - 0.00005 = 1.10095; stop 20 pips above = 1.10295: -2.00
    assert trade.entry_price == pytest.approx(1.10095)
    assert trade.reason == "stop"
    assert trade.exit_price == pytest.approx(1.10295)
    assert trade.pnl == pytest.approx(-2.00)


def test_short_profit():
    rows = [BASE[0], (1.1010, 1.1012, 1.1000, 1.1002), (1.0990, 1.0995, 1.0985, 1.0990)]
    strategy = Scripted({0: Enter(Side.SELL, stop_pips=50), 1: Exit()})
    (trade,) = run_backtest(make_bars(rows), strategy, ZERO_COST).trades
    # Sold 1.1010, bought back 1.0990: +20 pips = +2.00
    assert trade.pnl == pytest.approx(2.00)


def test_swap_is_charged_per_night_held():
    cost = CostModel(
        spread_pips=0.0,
        slippage_pips=0.0,
        commission_per_lot=0.0,
        swap_long_pips=-0.5,
        swap_short_pips=-0.5,
    )
    flat = (1.1000, 1.1005, 1.0995, 1.1000)
    # Monday bars at 20:00, 21:00, 22:00 and 23:00 UTC. In January 5 pm New
    # York is 22:00 UTC, so a position opened at 21:00 is held through one
    # rollover.
    bars = make_bars([flat] * 4, start=datetime(2026, 1, 5, 20, tzinfo=timezone.utc))
    strategy = Scripted({0: Enter(Side.BUY, stop_pips=50), 2: Exit()})
    (trade,) = run_backtest(bars, strategy, cost).trades
    # -0.5 pip * 0.0001 * 1,000 units = -0.05
    assert trade.nights == 1
    assert trade.swap == pytest.approx(-0.05)
    assert trade.pnl == pytest.approx(-0.05)

    # Midnight UTC is not a rollover: the same trade two hours later costs nothing.
    late = make_bars([flat] * 4, start=datetime(2026, 1, 5, 22, tzinfo=timezone.utc))
    strategy = Scripted({0: Enter(Side.BUY, stop_pips=50), 2: Exit()})
    (trade,) = run_backtest(late, strategy, cost).trades
    assert trade.nights == 0 and trade.swap == 0


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


def test_swap_nights_follow_the_new_york_rollover():
    wednesday = 2
    # January 2026: 5 pm New York is 22:00 UTC. The 5th is a Monday.
    assert swap_nights(utc(2026, 1, 5, 21), utc(2026, 1, 5, 21, 59), wednesday) == 0
    assert swap_nights(utc(2026, 1, 5, 21), utc(2026, 1, 5, 22), wednesday) == 1
    # Wednesday's rollover is charged three times.
    assert swap_nights(utc(2026, 1, 7, 21), utc(2026, 1, 7, 22), wednesday) == 3
    assert swap_nights(utc(2026, 1, 7, 21), utc(2026, 1, 7, 22), None) == 1
    # Friday 21:00 to Sunday 22:00: Friday's rollover only, the weekend is free.
    assert swap_nights(utc(2026, 1, 9, 21), utc(2026, 1, 11, 22), wednesday) == 1
    # A full week from Monday 21:00 is 1 + 1 + 3 + 1 + 1 = 7 nights.
    assert swap_nights(utc(2026, 1, 5, 21), utc(2026, 1, 12, 21), wednesday) == 7
    # July: New York is UTC-4, so the rollover is 21:00 UTC.
    assert swap_nights(utc(2026, 7, 6, 20), utc(2026, 7, 6, 21), wednesday) == 1


def test_a_short_can_be_paid_swap_and_wednesday_counts_three_times():
    cost = CostModel(
        spread_pips=0.0,
        slippage_pips=0.0,
        commission_per_lot=0.0,
        swap_long_pips=-0.80,
        swap_short_pips=0.13,
    )
    flat = (1.1000, 1.1005, 1.0995, 1.1000)
    # Wednesday 7 January 2026, bars at 20:00 to 23:00 UTC.
    bars = make_bars([flat] * 4, start=utc(2026, 1, 7, 20))
    (short,) = run_backtest(
        bars, Scripted({0: Enter(Side.SELL, stop_pips=50), 2: Exit()}), cost
    ).trades
    # 3 nights * +0.13 pip * 0.0001 * 1,000 units = +0.039
    assert short.nights == 3 and short.swap == pytest.approx(0.039)
    (long,) = run_backtest(
        bars, Scripted({0: Enter(Side.BUY, stop_pips=50), 2: Exit()}), cost
    ).trades
    assert long.swap == pytest.approx(-0.24)


def test_profit_on_a_usd_base_pair_is_converted_at_the_exit_price():
    cost = CostModel(
        pip_size=0.01,
        spread_pips=0.0,
        slippage_pips=0.0,
        commission_per_lot=6.0,
        swap_long_pips=0.0,
        swap_short_pips=0.0,
        account_is_base=True,
    )
    rows = [
        (150.00, 150.10, 149.90, 150.05),
        (150.00, 150.30, 149.95, 150.25),  # buy at 150.00
        (160.00, 160.10, 159.90, 160.00),  # sell at 160.00
    ]
    strategy = Scripted({0: Enter(Side.BUY, stop_pips=500), 1: Exit()})
    (trade,) = run_backtest(make_bars(rows), strategy, cost).trades
    # 10.00 yen * 1,000 units = 10,000 yen; at 160 that is 62.50 USD.
    # Commission 6.00 * 0.01 = 0.06.
    assert trade.pnl == pytest.approx(62.50 - 0.06)


def test_open_position_is_closed_at_end_of_data():
    strategy = Scripted({0: Enter(Side.BUY, stop_pips=50)})
    (trade,) = run_backtest(make_bars(BASE), strategy, ZERO_COST).trades
    assert trade.reason == "end_of_data"
    assert trade.exit_price == pytest.approx(1.1035)
    assert trade.pnl == pytest.approx(2.50)


def test_second_entry_is_ignored_while_a_position_is_open():
    strategy = Scripted(
        {0: Enter(Side.BUY, stop_pips=50), 1: Enter(Side.BUY, stop_pips=50)}
    )
    assert len(run_backtest(make_bars(BASE), strategy, ZERO_COST).trades) == 1


def test_exit_without_a_position_does_nothing():
    strategy = Scripted({0: Exit(), 1: Exit()})
    result = run_backtest(make_bars(BASE), strategy, ZERO_COST)
    assert result.trades == []
    assert result.final_balance == 100.0


def test_entry_without_a_stop_is_an_error():
    strategy = Scripted({0: Enter(Side.BUY, stop_pips=0)})
    with pytest.raises(ValueError):
        run_backtest(make_bars(BASE), strategy, ZERO_COST)


def test_empty_data_gives_an_empty_result():
    result = run_backtest([], Scripted({}), ZERO_COST, starting_balance=50)
    assert result.trades == []
    assert result.final_balance == 50
# -- bid-price bars and open-trade drawdown ---------------------------------------


def test_bid_bars_put_the_whole_spread_on_the_ask_side():
    cost = CostModel(
        spread_pips=1.0, slippage_pips=0.0, commission_per_lot=0.0,
        swap_long_pips=0.0, swap_short_pips=0.0, price_basis="bid",
    )
    assert cost.bid_offset == 0.0 and cost.ask_offset == pytest.approx(0.0001)
    mid = CostModel(spread_pips=1.0)
    assert mid.bid_offset == pytest.approx(-0.00005) and mid.ask_offset == pytest.approx(0.00005)
    with pytest.raises(ValueError):
        CostModel(price_basis="ask")

    # A long buys at the bar price plus the spread and sells at the bar price.
    (long,) = run_backtest(
        make_bars(BASE), Scripted({0: Enter(Side.BUY, stop_pips=50), 1: Exit()}), cost
    ).trades
    assert long.entry_price == pytest.approx(1.1011) and long.exit_price == pytest.approx(1.1030)
    # A short sells at the bar price and buys back a spread above it.
    (short,) = run_backtest(
        make_bars(BASE), Scripted({0: Enter(Side.SELL, stop_pips=50), 1: Exit()}), cost
    ).trades
    assert short.entry_price == pytest.approx(1.1010) and short.exit_price == pytest.approx(1.1031)
    # Either way the round trip costs exactly one spread: 1 pip on 1,000 units.
    assert long.pnl == pytest.approx(1.90) and short.pnl == pytest.approx(-2.10)


def test_a_short_stop_on_bid_bars_triggers_a_spread_early():
    cost = CostModel(
        spread_pips=2.0, slippage_pips=0.0, commission_per_lot=0.0,
        swap_long_pips=0.0, swap_short_pips=0.0, price_basis="bid",
    )
    rows = [
        BASE[0],
        (1.1010, 1.1012, 1.1000, 1.1005),  # sell at 1.1010, stop 10 pips up at 1.1020
        (1.1005, 1.1018, 1.1000, 1.1010),  # bid high 1.1018, so the ask reached 1.1020
    ]
    (trade,) = run_backtest(
        make_bars(rows), Scripted({0: Enter(Side.SELL, stop_pips=10)}), cost
    ).trades
    assert trade.reason == "stop" and trade.exit_price == pytest.approx(1.1020)


def test_a_winning_trade_remembers_how_far_under_water_it_went():
    rows = [
        BASE[0],
        (1.1010, 1.1015, 1.1005, 1.1010),  # buy at 1.1010
        (1.1010, 1.1012, 1.0980, 1.1000),  # dips 30 pips, the 50-pip stop holds
        (1.1040, 1.1045, 1.1035, 1.1040),  # exit at 1.1040
    ]
    strategy = Scripted({0: Enter(Side.BUY, stop_pips=50), 2: Exit()})
    (trade,) = run_backtest(make_bars(rows), strategy, ZERO_COST).trades
    assert trade.pnl == pytest.approx(3.00)
    assert trade.worst_open == pytest.approx(-3.00)  # 30 pips on 1,000 units

    # A stopped trade's worst point is its exit, not the rest of that bar.
    rows[2] = (1.1010, 1.1012, 1.0900, 1.0950)
    (stopped,) = run_backtest(make_bars(rows), Scripted({0: Enter(Side.BUY, stop_pips=50)}), ZERO_COST).trades
    assert stopped.reason == "stop" and stopped.worst_open == pytest.approx(-5.00)
