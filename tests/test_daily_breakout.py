"""The daily breakout rule and the four-pair basket research."""

from datetime import datetime, timedelta, timezone

import pytest

from bot.backtest.costs import CostModel
from bot.backtest.engine import Trade, run_backtest
from bot.brokers.base import Side
from bot.data.bars import Bar, save_csv
from bot.research import basket, run, sensitivity
from bot.research.candidates import CANDIDATES
from bot.research.checklist import FAIL, PASS
from bot.research.walk import Window, key_of
from bot.strategies.base import Enter, Exit, OpenPosition
from bot.strategies.daily_breakout import DailyBreakout

DAY, HOUR = timedelta(days=1), timedelta(hours=1)
T0 = datetime(2026, 1, 5, 22, tzinfo=timezone.utc)


def daily(closes, spread=0.002):
    return [Bar(T0 + i * DAY, c, c + spread, c - spread, c) for i, c in enumerate(closes)]


FLAT = [1.10 + 0.001 * (i % 3) for i in range(25)]  # range 1.100 to 1.102


def held(side):
    return OpenPosition(side, 1.1, 1.09, None, 3)


def test_buys_above_the_highest_close_and_sells_below_the_lowest():
    rule = DailyBreakout(entry_len=20, exit_frac=0.5, atr_mult=2.0)
    buy = rule.on_bar(daily(FLAT + [1.105]), None)
    assert isinstance(buy, Enter) and buy.side is Side.BUY and buy.stop_pips > 0
    sell = rule.on_bar(daily(FLAT + [1.097]), None)
    assert isinstance(sell, Enter) and sell.side is Side.SELL
    # Equal to the highest close is not a breakout.
    assert rule.on_bar(daily(FLAT + [1.102]), None) is None


def test_exit_uses_the_shorter_range_and_its_minimum():
    rule = DailyBreakout(entry_len=20, exit_frac=0.25)
    assert rule.exit_len == 5
    assert DailyBreakout(entry_len=4, exit_frac=0.25).exit_len == 2
    rising = [1.10 + 0.001 * i for i in range(25)]
    assert rule.on_bar(daily(rising + [1.123]), held(Side.BUY)) is None
    assert isinstance(rule.on_bar(daily(rising + [1.115]), held(Side.BUY)), Exit)
    falling = [1.20 - 0.001 * i for i in range(25)]
    assert rule.on_bar(daily(falling + [1.177]), held(Side.SELL)) is None
    assert isinstance(rule.on_bar(daily(falling + [1.185]), held(Side.SELL)), Exit)


def test_waits_for_enough_bars():
    assert DailyBreakout(entry_len=20).on_bar(daily(FLAT[:20]), None) is None


def test_through_the_engine_a_trend_is_followed_and_left():
    closes = FLAT + [1.103 + 0.002 * i for i in range(15)] + [1.12 - 0.004 * i for i in range(15)]
    costs = CostModel(swap_long_pips=0.0, swap_short_pips=0.0)
    trades = run_backtest(daily(closes), DailyBreakout(entry_len=20, exit_frac=0.25, atr_mult=3.0), costs).trades
    assert trades and trades[0].side is Side.BUY and trades[0].reason == "signal"


@pytest.mark.parametrize(
    "build",
    [
        lambda: DailyBreakout(entry_len=3),
        lambda: DailyBreakout(exit_frac=0),
        lambda: DailyBreakout(exit_frac=1.5),
        lambda: DailyBreakout(atr_mult=0),
        lambda: DailyBreakout(pip_size=0),
    ],
)
def test_bad_parameters_are_refused(build):
    with pytest.raises(ValueError):
        build()


def test_the_candidate_is_a_basket_on_daily_bars_with_eight_settings():
    candidate = CANDIDATES["daily_breakout"]
    assert candidate.basket and candidate.timeframes == ("D1",) and len(candidate.grid) == 8
    assert [name for name, c in CANDIDATES.items() if c.basket] == ["daily_breakout"]


# -- the basket ---------------------------------------------------------------------


def trade(entry_day, pnl):
    start = T0 + entry_day * DAY
    return Trade(Side.BUY, 0.01, start, 1.1, start + DAY, 1.1, "signal", 0, 0.0, 0.0, pnl)


def test_one_setting_is_chosen_for_all_pairs_on_the_combined_result():
    a, b = key_of({"n": 1}), key_of({"n": 2})
    window = Window(T0, T0 + 10 * DAY, T0 + 20 * DAY)
    # Setting a is best on EURUSD alone, but b is best for the pairs together.
    per_pair = {
        "EURUSD": {a: [trade(1, 5.0), trade(11, 1.0)], b: [trade(1, 4.0), trade(11, 2.0)]},
        "GBPUSD": {a: [trade(2, -3.0), trade(12, 1.0)], b: [trade(2, 3.0), trade(12, -1.0)]},
    }
    pooled = basket.pool(per_pair)
    assert [t.pnl for t in pooled[b]] == [4.0, 3.0, 2.0, -1.0]
    (fold,) = basket.walk(pooled, [window])
    assert fold.params == b
    assert [t.pnl for t in basket.pair_test_trades(per_pair["EURUSD"], [fold])] == [2.0]
    assert [t.pnl for t in basket.pair_test_trades(per_pair["GBPUSD"], [fold])] == [-1.0]


def test_check_7_allows_one_weak_traded_pair_but_not_two():
    from tests.test_research import checklist

    good = [trade(1, 2.0), trade(2, -1.0)]
    weak = [trade(1, 1.0), trade(2, -2.0)]
    one = checklist([2.0, -1.0] * 60, pairs={"EURUSD": good, "GBPUSD": weak, "AUDUSD": good, "USDJPY": good})
    two = checklist([2.0, -1.0] * 60, pairs={"EURUSD": good, "GBPUSD": weak, "AUDUSD": weak, "USDJPY": good})
    assert [c.status for c in one if c.number == 7] == [PASS]
    assert [c.status for c in two if c.number == 7] == [FAIL]


def hourly_wave(base, count, pip):
    """Hourly bars with slow waves, enough to trigger daily breakouts."""
    bars, previous = [], base
    for i in range(count):
        close = base + pip * 300 * ((i // 400) % 2) + pip * 5 * (i % 7)
        bars.append(Bar(T0 + i * HOUR, previous, max(previous, close) + pip, min(previous, close) - pip, close))
        previous = close
    return bars


def test_the_basket_command_runs_on_four_pairs_and_logs(tmp_path, monkeypatch, capsys):
    count = 24 * 260
    save_csv(hourly_wave(1.10, count, 0.0001), tmp_path / "EURUSD_H1.csv")
    save_csv(hourly_wave(1.30, count, 0.0001), tmp_path / "GBPUSD_H1.csv")
    save_csv(hourly_wave(0.70, count, 0.0001), tmp_path / "AUDUSD_H1.csv")
    save_csv(hourly_wave(150.0, count, 0.01), tmp_path / "USDJPY_H1.csv")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    log = tmp_path / "log.csv"
    args = ["--train-days", "120", "--test-days", "60", "--log", str(log)]
    assert basket.main(args) == 0
    out = capsys.readouterr().out
    assert "daily_breakout on EURUSD+GBPUSD+AUDUSD+USDJPY D1" in out
    assert "7. Not a clear loser on the traded pairs" in out
    rows = log.read_text().splitlines()
    # header + 8 settings x 4 pairs + 4 per-pair + stressed + pooled
    assert len(rows) == 1 + 32 + 4 + 1 + 1


def test_the_basket_refuses_missing_pairs(tmp_path, monkeypatch, capsys):
    save_csv(hourly_wave(1.10, 24 * 260, 0.0001), tmp_path / "EURUSD_H1.csv")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert basket.main(["--no-log"]) == 2
    assert "needs all four pairs" in capsys.readouterr().err


def test_single_pair_tools_skip_the_basket_candidate(tmp_path, monkeypatch, capsys):
    save_csv(hourly_wave(1.10, 24 * 40, 0.0001), tmp_path / "EURUSD_H1.csv")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert run.main(["--strategy", "daily_breakout", "--timeframe", "D1", "--no-log"]) == 0
    out = capsys.readouterr().out
    assert "daily_breakout is judged on four pairs" in out and "0 candidates were tested" in out
    assert sensitivity.main(["--strategy", "daily_breakout", "--timeframe", "D1", "--workers", "1", "--no-log"]) == 0
    assert "daily_breakout" not in capsys.readouterr().out.split("== Summary ==")[0]
