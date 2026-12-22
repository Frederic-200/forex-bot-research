from datetime import datetime, timedelta, timezone

import pytest

from bot.backtest.costs import ZERO_COST
from bot.backtest.engine import BacktestResult, Trade
from bot.backtest.metrics import summarize
from bot.backtest.walkforward import split_folds, walk_forward
from bot.brokers.base import Side
from bot.data.bars import Bar, DataError, load_csv, resample, save_csv, validate
from bot.data.synthetic import random_walk
from bot.strategies.base import Enter
from bot.strategies.sma_cross import SmaCross

T0 = datetime(2026, 1, 5, tzinfo=timezone.utc)


def hourly(closes, start=T0):
    return [
        Bar(time=start + timedelta(hours=i), open=c, high=c + 0.0002, low=c - 0.0002, close=c)
        for i, c in enumerate(closes)
    ]


# -- data -------------------------------------------------------------------


def test_csv_round_trip(tmp_path):
    bars = random_walk(n_bars=50)
    path = tmp_path / "nested" / "bars.csv"
    save_csv(bars, path)
    assert load_csv(path) == bars


def test_timestamps_without_a_zone_are_read_as_utc(tmp_path):
    path = tmp_path / "bars.csv"
    path.write_text(
        "time,open,high,low,close,volume\n2026-01-05T08:00:00,1.1,1.2,1.0,1.15,10\n"
    )
    (bar,) = load_csv(path)
    assert bar.time == datetime(2026, 1, 5, 8, tzinfo=timezone.utc)


def test_missing_columns_are_reported(tmp_path):
    path = tmp_path / "bars.csv"
    path.write_text("time,open,close\n2026-01-05T08:00:00,1.1,1.15\n")
    with pytest.raises(DataError):
        load_csv(path)


def test_out_of_order_bars_are_rejected():
    bars = hourly([1.1, 1.2])
    with pytest.raises(DataError):
        validate([bars[1], bars[0]])


def test_impossible_bar_is_rejected():
    with pytest.raises(DataError):
        validate([Bar(time=T0, open=1.1, high=1.0, low=1.2, close=1.1)])


def test_resample_to_four_hours():
    bars = [
        Bar(time=T0 + timedelta(hours=i), open=o, high=h, low=l, close=c, volume=1)
        for i, (o, h, l, c) in enumerate(
            [
                (1.10, 1.12, 1.09, 1.11),
                (1.11, 1.15, 1.10, 1.14),
                (1.14, 1.14, 1.08, 1.09),
                (1.09, 1.10, 1.07, 1.10),
                (1.10, 1.11, 1.10, 1.11),
            ]
        )
    ]
    first, second = resample(bars, 4)
    assert first == Bar(time=T0, open=1.10, high=1.15, low=1.07, close=1.10, volume=4)
    assert second.time == T0 + timedelta(hours=4)
    assert second.close == 1.11


def test_synthetic_data_is_repeatable_and_valid():
    assert random_walk(n_bars=100, seed=3) == random_walk(n_bars=100, seed=3)
    validate(random_walk(n_bars=500))


# -- metrics ----------------------------------------------------------------


def _result(pnls, start=100.0):
    result = BacktestResult(starting_balance=start)
    result.equity.append((T0, start))
    balance = start
    for i, pnl in enumerate(pnls):
        time = T0 + timedelta(hours=i + 1)
        balance += pnl
        result.trades.append(
            Trade(Side.BUY, 0.01, time, 1.1, time, 1.1, "signal", 0, 0.0, 0.0, pnl)
        )
        result.equity.append((time, balance))
    return result


def test_summary_numbers():
    summary = summarize(_result([2.0, -3.0, 1.0]))
    # Balance path: 100 -> 102 -> 99 -> 100
    assert summary.trades == 3
    assert summary.wins == 2 and summary.losses == 1
    assert summary.win_rate == pytest.approx(2 / 3)
    assert summary.net_profit == pytest.approx(0.0)
    assert summary.profit_factor == pytest.approx(1.0)  # 3.00 won / 3.00 lost
    assert summary.max_drawdown == pytest.approx(3.0)  # 102 down to 99
    assert summary.max_drawdown_pct == pytest.approx(3 / 102 * 100)
    assert summary.final_balance == pytest.approx(100.0)


def test_summary_with_no_trades():
    summary = summarize(_result([]))
    assert summary.trades == 0
    assert summary.win_rate == 0.0
    assert summary.profit_factor is None
    assert summary.max_drawdown == 0.0


# -- example strategy ---------------------------------------------------------


def test_sma_cross_waits_for_enough_history():
    strategy = SmaCross(fast=2, slow=4, stop_pips=30)
    assert strategy.on_bar(hourly([1.1, 1.1, 1.1]), None) is None


def test_sma_cross_buys_when_fast_crosses_above_slow():
    strategy = SmaCross(fast=2, slow=4, stop_pips=30)
    # Falling, then a sharp rise on the last bar lifts the fast average above the slow
    history = hourly([1.1050, 1.1040, 1.1030, 1.1020, 1.1010, 1.1080])
    assert strategy.on_bar(history, None) == Enter(Side.BUY, 30)


def test_sma_cross_rejects_bad_parameters():
    with pytest.raises(ValueError):
        SmaCross(fast=50, slow=20)


# -- walk-forward -------------------------------------------------------------


def test_folds_are_consecutive_and_do_not_overlap():
    bars = hourly([1.1 + i * 0.0001 for i in range(100)])
    folds = split_folds(bars, n_folds=4, train_fraction=0.6)
    assert len(folds) == 4
    seen = []
    for train, test in folds:
        assert len(train) == 15 and len(test) == 10
        assert train[-1].time < test[0].time
        seen.extend(train)
        seen.extend(test)
    assert seen == bars  # every bar used once, in order


def test_too_many_folds_is_an_error():
    with pytest.raises(ValueError):
        split_folds(hourly([1.1, 1.2, 1.3]), n_folds=3)


def test_walk_forward_runs_and_picks_parameters_from_the_grid():
    bars = random_walk(n_bars=1200, seed=11)
    grid = [
        {"fast": 5, "slow": 20, "stop_pips": 30},
        {"fast": 10, "slow": 40, "stop_pips": 30},
    ]
    outcome = walk_forward(bars, SmaCross, grid, ZERO_COST, n_folds=3)
    assert len(outcome.folds) == 3
    for fold in outcome.folds:
        assert fold.best_params in grid
    assert outcome.out_of_sample_trades == sum(f.test.trades for f in outcome.folds)
