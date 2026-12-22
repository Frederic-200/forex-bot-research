"""Rolling walk-forward on top of the backtest engine.

Every parameter set is backtested once over the whole history. Time is then
cut into windows: a training period followed by a test period. For each
window the parameter set that earned most in training is chosen, and only
its trades in the test period count.

No look-ahead: a strategy only ever sees closed bars, and the training score
of a window uses only trades that had fully CLOSED before its test period
began.

Approximation: where the chosen parameters change between two windows, a
trade of the old set can still be open when the new set starts trading. The
out-of-sample trades are listed as if both were held.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Mapping, Sequence

from bot.backtest.costs import CostModel
from bot.backtest.engine import Trade, run_backtest
from bot.data.bars import Bar
from bot.research.candidates import Candidate

ParamKey = tuple  # sorted (name, value) pairs


def key_of(params: Mapping[str, Any]) -> ParamKey:
    return tuple(sorted(params.items()))


@dataclass(frozen=True)
class Window:
    train_start: datetime
    test_start: datetime
    test_end: datetime


def make_windows(
    first: datetime, last: datetime, train_days: int = 730, test_days: int = 182
) -> list[Window]:
    """Consecutive test periods, each preceded by `train_days` of training."""
    if train_days < 1 or test_days < 1:
        raise ValueError("train_days and test_days must be at least 1")
    windows = []
    test_start = first + timedelta(days=train_days)
    while test_start + timedelta(days=test_days) <= last:
        test_end = test_start + timedelta(days=test_days)
        windows.append(Window(test_start - timedelta(days=train_days), test_start, test_end))
        test_start = test_end
    return windows


def run_grid(
    bars: Sequence[Bar], candidate: Candidate, cost: CostModel, lots: float = 0.01
) -> dict[ParamKey, list[Trade]]:
    """Backtest every parameter set of the candidate over all the bars."""
    return {
        key_of(params): run_backtest(
            bars, candidate.factory(**params, pip_size=cost.pip_size), cost, lots
        ).trades
        for params in candidate.grid
    }


def train_net(trades: Sequence[Trade], window: Window) -> float:
    return sum(
        t.pnl
        for t in trades
        if t.entry_time >= window.train_start and t.exit_time < window.test_start
    )


def test_trades(trades: Sequence[Trade], window: Window) -> list[Trade]:
    return [t for t in trades if window.test_start <= t.entry_time < window.test_end]


test_trades.__test__ = False  # not a pytest test


def all_test_trades(trades: Sequence[Trade], windows: Sequence[Window]) -> list[Trade]:
    """One fixed parameter set's trades across every test period."""
    if not windows:
        return []
    start, end = windows[0].test_start, windows[-1].test_end
    return [t for t in trades if start <= t.entry_time < end]


@dataclass(frozen=True)
class Fold:
    window: Window
    params: ParamKey
    train_net: float
    trades: tuple[Trade, ...]

    @property
    def net(self) -> float:
        return sum(t.pnl for t in self.trades)


def walk(grid_trades: Mapping[ParamKey, Sequence[Trade]], windows: Sequence[Window]) -> list[Fold]:
    """Pick the best training parameters per window; keep their test trades."""
    folds = []
    for window in windows:
        # Ties keep the earlier grid entry.
        best = max(grid_trades, key=lambda key: train_net(grid_trades[key], window))
        folds.append(
            Fold(
                window,
                best,
                train_net(grid_trades[best], window),
                tuple(test_trades(grid_trades[best], window)),
            )
        )
    return folds


def out_of_sample(folds: Sequence[Fold]) -> list[Trade]:
    return sorted((t for fold in folds for t in fold.trades), key=lambda t: t.exit_time)


# -- statistics over a list of trades ---------------------------------------------


def net(trades: Sequence[Trade]) -> float:
    return sum(t.pnl for t in trades)


def profit_factor(trades: Sequence[Trade]) -> float | None:
    """Gross wins divided by gross losses. None when there are no losses."""
    wins = sum(t.pnl for t in trades if t.pnl > 0)
    losses = -sum(t.pnl for t in trades if t.pnl < 0)
    return wins / losses if losses > 0 else None


def max_drawdown(trades: Sequence[Trade]) -> float:
    """Largest fall from a peak of the profit curve, in account currency.

    It counts how far each trade was under water while still open
    (`Trade.worst_open`), not only where it closed, because the live drawdown
    halt watches equity, which includes open losses.
    """
    peak = total = worst = 0.0
    for trade in sorted(trades, key=lambda t: t.exit_time):
        lowest = total + min(trade.worst_open, trade.pnl)
        worst = max(worst, peak - lowest)
        total += trade.pnl
        peak = max(peak, total)
    return worst
