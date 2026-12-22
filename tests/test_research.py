"""Research harness: indicators, rule sets, walk-forward windows and the checklist."""

from datetime import datetime, timedelta, timezone

import pytest

from bot.backtest.costs import ZERO_COST, CostModel
from bot.backtest.engine import Trade, run_backtest
from bot.brokers.base import Side
from bot.data.bars import Bar
from bot.research import run as research_run
from bot.research.candidates import CANDIDATES, SYMBOL_COSTS, Candidate
from bot.research.checklist import FAIL, INCONCLUSIVE, PASS, neighbours, run_checks, verdict
from bot.research.walk import (
    Fold,
    Window,
    all_test_trades,
    key_of,
    make_windows,
    max_drawdown,
    profit_factor,
    test_trades,
    train_net,
    walk,
)
from bot.strategies import STRATEGY_NAMES
from bot.strategies.base import Enter, Exit, OpenPosition
from bot.strategies.donchian import DonchianBreakout
from bot.strategies.indicators import MIN_STOP_PIPS, atr, atr_stop_pips, highest_high, lowest_low, sma
from bot.strategies.ma_trend import MaTrend
from bot.strategies.pullback import TrendPullback

T0 = datetime(2026, 1, 5, tzinfo=timezone.utc)


def bars_from_closes(closes, spread=0.0005):
    """Hourly bars that open at the previous close and range `spread` either side."""
    bars, previous = [], closes[0]
    for i, close in enumerate(closes):
        high, low = max(previous, close) + spread, min(previous, close) - spread
        bars.append(Bar(T0 + timedelta(hours=i), previous, high, low, close))
        previous = close
    return bars


def held(side):
    return OpenPosition(side, 1.1, 1.09, None, 3)


# -- indicators -------------------------------------------------------------------


def test_indicators_by_hand():
    bars = bars_from_closes([1.0, 2.0, 3.0, 4.0], spread=0.5)
    assert sma(bars, 2) == pytest.approx(3.5)
    assert sma(bars, 2, offset=1) == pytest.approx(2.5)
    assert highest_high(bars, 2) == pytest.approx(4.5)
    assert highest_high(bars, 2, offset=1) == pytest.approx(3.5)
    assert lowest_low(bars, 3) == pytest.approx(0.5)
    # Each bar spans previous close - 0.5 to close + 0.5: a true range of 2.0.
    assert atr(bars, 3) == pytest.approx(2.0)
    with pytest.raises(ValueError):
        sma(bars, 5)
    with pytest.raises(ValueError):
        atr(bars, 4)


def test_atr_counts_a_gap_from_the_previous_close():
    bars = [
        Bar(T0, 1.10, 1.11, 1.09, 1.10),
        Bar(T0 + timedelta(hours=1), 1.20, 1.21, 1.19, 1.20),  # gapped up 0.10
    ]
    assert atr(bars, 1) == pytest.approx(0.11)  # high 1.21 minus the prior close 1.10


def test_atr_stop_is_in_pips_and_has_a_floor():
    bars = bars_from_closes([1.1000] * 20, spread=0.0010)  # true range 20 pips
    assert atr_stop_pips(bars, 2.0, 0.0001) == pytest.approx(40.0)
    quiet = bars_from_closes([1.1000] * 20, spread=0.00001)
    assert atr_stop_pips(quiet, 2.0, 0.0001) == MIN_STOP_PIPS


# -- rule sets --------------------------------------------------------------------


def test_ma_trend_enters_on_a_cross_and_exits_on_the_opposite_cross():
    strategy = MaTrend(fast=2, slow=4, atr_mult=2.0)
    falling = [1.20 - 0.001 * i for i in range(20)]
    turn_up = falling + [falling[-1] + 0.01]
    assert strategy.on_bar(bars_from_closes(falling), None) is None
    action = strategy.on_bar(bars_from_closes(turn_up), None)
    assert isinstance(action, Enter) and action.side is Side.BUY and action.stop_pips > 0
    assert isinstance(strategy.on_bar(bars_from_closes(turn_up), held(Side.SELL)), Exit)
    assert strategy.on_bar(bars_from_closes(turn_up), held(Side.BUY)) is None
    assert strategy.on_bar(bars_from_closes(turn_up[:4]), None) is None  # too few bars


def test_donchian_uses_only_earlier_bars_for_the_channel():
    strategy = DonchianBreakout(entry_len=6, atr_mult=2.0)
    flat = [1.1000] * 20
    assert strategy.on_bar(bars_from_closes(flat), None) is None
    # A close above the earlier highs (1.1005) is a breakout, even though the
    # breakout bar's own high is higher still.
    up = strategy.on_bar(bars_from_closes(flat + [1.1020]), None)
    assert isinstance(up, Enter) and up.side is Side.BUY
    down = strategy.on_bar(bars_from_closes(flat + [1.0980]), None)
    assert isinstance(down, Enter) and down.side is Side.SELL
    # In a long, a close under the low of the previous 3 bars exits.
    assert isinstance(strategy.on_bar(bars_from_closes(flat + [1.0980]), held(Side.BUY)), Exit)
    assert strategy.on_bar(bars_from_closes(flat + [1.1020]), held(Side.BUY)) is None


def test_pullback_buys_a_dip_only_in_an_uptrend():
    strategy = TrendPullback(trend_len=20, pull_len=3, reward=2.0, atr_mult=2.0)
    rising = [1.1000 + 0.0010 * i for i in range(30)]
    dip = rising + [rising[-1] - 0.0040]  # closes under the short average
    assert strategy.on_bar(bars_from_closes(dip), None) is None
    recovered = dip + [rising[-1] + 0.0010]  # closes back above it
    action = strategy.on_bar(bars_from_closes(recovered), None)
    assert isinstance(action, Enter) and action.side is Side.BUY
    assert action.take_profit_pips == pytest.approx(action.stop_pips * 2.0)
    # The same shape in a downtrend is not a buy.
    falling = [1.2000 - 0.0010 * i for i in range(30)]
    mirrored = falling + [falling[-1] - 0.0040, falling[-1] + 0.0010]
    assert strategy.on_bar(bars_from_closes(mirrored), None) is None
    # A long is left when price closes under the long average.
    crash = rising + [1.0900]
    assert isinstance(strategy.on_bar(bars_from_closes(crash), held(Side.BUY)), Exit)


@pytest.mark.parametrize("name", list(CANDIDATES))
def test_every_grid_entry_runs_through_the_engine(name):
    candidate = CANDIDATES[name]
    closes = [1.1 + 0.01 * ((i // 40) % 2) + 0.0002 * (i % 7) for i in range(400)]
    for params in candidate.grid:
        result = run_backtest(bars_from_closes(closes), candidate.factory(**params), CostModel())
        assert all(trade.lots == 0.01 for trade in result.trades)


def test_research_candidates_are_not_available_to_the_trading_loop():
    assert STRATEGY_NAMES == ("sma_cross",)


def test_check_pair_costs():
    assert SYMBOL_COSTS["USDJPY"].account_is_base and SYMBOL_COSTS["USDJPY"].pip_size == 0.01
    assert all(cost.triple_swap_weekday == 2 for cost in SYMBOL_COSTS.values())
    assert CostModel().stressed().spread_pips == 2.0 and CostModel().stressed().slippage_pips == 0.4
    assert CostModel().stressed().commission_per_lot == CostModel().commission_per_lot


# -- windows and walk-forward -----------------------------------------------------


def day(n):
    return T0 + timedelta(days=n)


def trade(entry_day, exit_day, pnl):
    return Trade(Side.BUY, 0.01, day(entry_day), 1.1, day(exit_day), 1.1, "signal", 0, 0.0, 0.0, pnl)


def test_windows_tile_the_history_after_the_first_training_period():
    windows = make_windows(day(0), day(100), train_days=40, test_days=20)
    assert [(w.train_start, w.test_start, w.test_end) for w in windows] == [
        (day(0), day(40), day(60)),
        (day(20), day(60), day(80)),
        (day(40), day(80), day(100)),
    ]
    assert make_windows(day(0), day(50), train_days=40, test_days=20) == []


def test_training_ignores_trades_still_open_when_the_test_period_starts():
    window = Window(day(0), day(40), day(60))
    trades = [trade(5, 10, 3.0), trade(35, 45, 100.0), trade(41, 50, -2.0), trade(60, 61, 9.0)]
    # The +100 trade was entered in training but closed in the test period:
    # its result was not known at day 40, so it must not steer the choice.
    assert train_net(trades, window) == 3.0
    assert [t.pnl for t in test_trades(trades, window)] == [-2.0]
    assert [t.pnl for t in all_test_trades(trades, [window])] == [-2.0]


def test_walk_picks_the_best_training_parameters_per_window():
    windows = make_windows(day(0), day(80), train_days=40, test_days=20)
    a, b = key_of({"n": 1}), key_of({"n": 2})
    runs = {
        a: [trade(1, 2, 5.0), trade(41, 42, -1.0), trade(61, 62, 4.0)],
        b: [trade(1, 2, 1.0), trade(30, 31, 9.0), trade(41, 42, 2.0), trade(61, 62, -3.0)],
    }
    folds = walk(runs, windows)
    # Window 1 trains on days 0-40: b earned 10 against a's 5.
    # Window 2 trains on days 20-60: b earned 11, a lost 1.
    assert [fold.params for fold in folds] == [b, b]
    assert [fold.net for fold in folds] == [2.0, -3.0]


def test_profit_factor_and_drawdown():
    trades = [trade(1, 2, 4.0), trade(2, 3, -3.0), trade(3, 4, -2.0), trade(4, 5, 6.0)]
    assert profit_factor(trades) == pytest.approx(2.0)
    assert max_drawdown(trades) == pytest.approx(5.0)
    assert profit_factor([trade(1, 2, 1.0)]) is None and max_drawdown([]) == 0.0


# -- checklist --------------------------------------------------------------------

AXES = Candidate("toy", MaTrend, {"n": (1, 2, 3), "m": (10, 20)})


def test_neighbours_differ_by_one_step_on_one_parameter():
    assert set(neighbours(AXES, key_of({"n": 2, "m": 10}))) == {
        key_of({"n": 1, "m": 10}),
        key_of({"n": 3, "m": 10}),
        key_of({"n": 2, "m": 20}),
    }
    assert len(neighbours(AXES, key_of({"n": 1, "m": 20}))) == 2


def checklist(test_pnls, neighbour_pnl=1.0, stressed_pnl=1.0, pairs=None, live=85.0):
    windows = make_windows(day(0), day(80), train_days=40, test_days=20)
    chosen = key_of({"n": 2, "m": 10})
    half = len(test_pnls) // 2
    first = tuple(trade(41, 42, p) for p in test_pnls[:half])
    second = tuple(trade(61, 62, p) for p in test_pnls[half:])
    folds = [Fold(windows[0], chosen, 1.0, first), Fold(windows[1], chosen, 1.0, second)]
    grid = {key: [trade(41, 42, neighbour_pnl)] for key in neighbours(AXES, chosen)}
    grid[chosen] = list(first + second)
    pairs = pairs if pairs is not None else {"GBPUSD": [trade(41, 42, 1.0)]}
    return run_checks(
        AXES, windows, folds, grid, [trade(41, 42, stressed_pnl)], pairs,
        {"demo": 200.0, "live": live},
    )


def statuses(checks):
    return [check.status for check in checks]


def test_a_strong_result_passes_every_check():
    checks = checklist([2.0, -1.0] * 60)
    assert [check.number for check in checks] == [1, 2, 3, 4, 5, 6, 7, 8, 8]
    assert statuses(checks) == [PASS] * 9 and verdict(checks) == PASS


def test_too_few_trades_is_inconclusive_not_a_pass():
    checks = checklist([2.0, -1.0] * 10)
    assert checks[0].status == INCONCLUSIVE and verdict(checks) == INCONCLUSIVE


def test_each_check_can_fail_on_its_own():
    assert statuses(checklist([1.1, -1.0] * 60))[1] == FAIL  # wins only 1.1 times losses
    assert statuses(checklist([2.0, -1.0] * 60, stressed_pnl=-1.0))[2] == FAIL
    one_bad_window = [2.0, -1.0] * 30 + [1.0, -2.0] * 30
    assert statuses(checklist(one_bad_window))[3] == FAIL  # 1 of 2 windows
    assert statuses(checklist([2.0, -1.0] * 60, neighbour_pnl=-1.0))[4] == FAIL
    # Profitable only because of a few huge winners.
    lucky = [50.0] * 5 + [-1.0] * 115
    assert statuses(checklist(lucky))[5] == FAIL
    losers = {s: [trade(41, 42, 1.0), trade(42, 43, -2.0)] for s in ("GBPUSD", "AUDUSD")}
    assert statuses(checklist([2.0, -1.0] * 60, pairs=losers))[6] == FAIL
    one_loser = {**losers, "AUDUSD": [trade(41, 42, 3.0)], "USDJPY": []}
    assert statuses(checklist([2.0, -1.0] * 60, pairs=one_loser))[6] == PASS
    assert verdict(checklist([1.1, -1.0] * 60)) == FAIL


def test_drawdown_is_judged_against_each_account_size():
    # Twelve 1.00 losses in a row: a 12.00 drawdown. Fine for 200, too much for 85.
    pnls = [3.0] * 54 + [-1.0] * 12 + [3.0] * 54
    checks = checklist(pnls)
    demo, live = checks[7], checks[8]
    assert demo.status == PASS and live.status == FAIL
    assert "12.00" in live.detail and "smallest account this fits in: 120.00" in live.detail
    assert verdict(checks) == FAIL


# -- the command ------------------------------------------------------------------


def test_the_command_runs_end_to_end_and_logs_every_variant(tmp_path, monkeypatch, capsys):
    from bot.data.bars import save_csv

    closes = [1.1 + 0.02 * ((i // 150) % 2) + 0.0003 * (i % 11) for i in range(24 * 120)]
    save_csv(bars_from_closes(closes), tmp_path / "EURUSD_H1.csv")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    log = tmp_path / "log.csv"
    args = ["--strategy", "donchian", "--timeframe", "H1", "--train-days", "40",
            "--test-days", "20", "--log", str(log)]
    assert research_run.main(args) == 0
    out = capsys.readouterr().out
    assert "donchian on EURUSD H1" in out and "== Summary ==" in out
    assert "no data for GBPUSD" in out
    rows = log.read_text().splitlines()
    grid_size = len(CANDIDATES["donchian"].grid)
    assert rows[0].startswith("run_at,strategy") and len(rows) == 1 + grid_size + 2

    assert research_run.main(["--strategy", "donchian", "--timeframe", "H1", "--no-log"]) == 2
def test_drawdown_counts_losses_on_trades_that_were_still_open():
    from dataclasses import replace

    won = replace(trade(1, 2, 4.0), worst_open=-9.0)  # closed +4 after being 9 down
    lost = trade(2, 3, -3.0)
    # Closed results alone fall 3 from the peak; the open dip was 9.
    assert max_drawdown([won, lost]) == pytest.approx(9.0)
    later = replace(trade(3, 4, 1.0), worst_open=-5.0)
    # Peak 4, then -3 leaves 1, then 5 under water: 8 below the peak.
    assert max_drawdown([replace(won, worst_open=0.0), lost, later]) == pytest.approx(8.0)


def test_research_costs_treat_the_downloaded_bars_as_bid_prices():
    assert all(cost.price_basis == "bid" for cost in SYMBOL_COSTS.values())
    assert SYMBOL_COSTS["EURUSD"].stressed().price_basis == "bid"
# -- cost sensitivity -------------------------------------------------------------


def test_cost_sensitivity_reruns_one_candidate_at_each_level(tmp_path, monkeypatch, capsys):
    from bot.data.bars import save_csv
    from bot.research import sensitivity

    closes = [1.1 + 0.02 * ((i // 150) % 2) + 0.0003 * (i % 11) for i in range(24 * 120)]
    save_csv(bars_from_closes(closes), tmp_path / "EURUSD_H1.csv")
    accounts = (("demo", 200.0), ("live", 85.0))

    dear = sensitivity.evaluate_level("donchian", "H1", 1.0, 0.2, str(tmp_path), accounts, 40, 20)
    cheap = sensitivity.evaluate_level("donchian", "H1", 0.1, 0.0, str(tmp_path), accounts, 40, 20)
    assert dear.windows == cheap.windows and dear.trades > 0
    # Lower costs can only help a fixed set of trades; here the chosen
    # parameters are the same, so the cheaper level earns more.
    assert cheap.net > dear.net
    assert 7 not in dear.failed and 7 not in dear.inconclusive

    assert sensitivity.level_cost(0.5, 0.2).spread_pips == 0.5
    assert sensitivity.level_cost(0.5, 0.2).price_basis == "bid"

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    log = tmp_path / "log.csv"
    args = ["--strategy", "donchian", "--timeframe", "H1", "--train-days", "40",
            "--test-days", "20", "--workers", "1", "--log", str(log)]
    assert sensitivity.main(args) == 0
    out = capsys.readouterr().out
    assert "donchian on EURUSD H1" in out and "== Summary ==" in out
    assert len(log.read_text().splitlines()) == 1 + len(sensitivity.LEVELS)
    assert "cost sensitivity" in log.read_text()
def test_check_8_uses_a_reference_account_and_live_is_optional(tmp_path, monkeypatch, capsys):
    from bot.data.bars import save_csv
    from bot.research.checklist import REFERENCE_ACCOUNT

    assert REFERENCE_ACCOUNT == 200.0
    closes = [1.1 + 0.02 * ((i // 150) % 2) + 0.0003 * (i % 11) for i in range(24 * 120)]
    save_csv(bars_from_closes(closes), tmp_path / "EURUSD_H1.csv")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    base = ["--strategy", "donchian", "--timeframe", "H1", "--train-days", "40",
            "--test-days", "20", "--no-log"]

    assert research_run.main(base) == 0
    out = capsys.readouterr().out
    assert "of the reference account (200.00)" in out and "live account" not in out
    assert "smallest account this fits in" in out

    assert research_run.main(base + ["--reference-account", "500", "--live-account", "85"]) == 0
    out = capsys.readouterr().out
    assert "of the reference account (500.00)" in out and "of the live account (85.00)" in out
