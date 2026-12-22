"""Walk-forward testing: tune on one stretch of data, judge on the next.

The data is cut into consecutive folds. In each fold the first part (train)
picks the best parameters, and the following part (test) scores them on bars
they were never tuned on. Only the test results count as evidence.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from bot.backtest.costs import CostModel
from bot.backtest.engine import BacktestResult, run_backtest
from bot.backtest.metrics import Summary, summarize
from bot.data.bars import Bar
from bot.strategies.base import Strategy

Params = Mapping[str, Any]
StrategyFactory = Callable[..., Strategy]


@dataclass(frozen=True)
class Fold:
    index: int
    best_params: Params
    train: Summary
    test: Summary


@dataclass(frozen=True)
class WalkForwardResult:
    folds: list[Fold]

    @property
    def out_of_sample_net(self) -> float:
        return sum(fold.test.net_profit for fold in self.folds)

    @property
    def out_of_sample_trades(self) -> int:
        return sum(fold.test.trades for fold in self.folds)

    @property
    def profitable_folds(self) -> int:
        return sum(1 for fold in self.folds if fold.test.net_profit > 0)


def split_folds(
    bars: Sequence[Bar], n_folds: int, train_fraction: float = 0.7
) -> list[tuple[Sequence[Bar], Sequence[Bar]]]:
    """Cut bars into n_folds consecutive (train, test) pairs, in time order."""
    if n_folds < 1:
        raise ValueError("n_folds must be at least 1")
    if not 0 < train_fraction < 1:
        raise ValueError("train_fraction must be between 0 and 1")
    fold_size = len(bars) // n_folds
    train_size = int(fold_size * train_fraction)
    if train_size < 1 or fold_size - train_size < 1:
        raise ValueError("not enough bars for this many folds")
    folds = []
    for i in range(n_folds):
        start = i * fold_size
        end = start + fold_size if i < n_folds - 1 else len(bars)
        folds.append((bars[start : start + train_size], bars[start + train_size : end]))
    return folds


def walk_forward(
    bars: Sequence[Bar],
    factory: StrategyFactory,
    param_grid: Sequence[Params],
    cost: CostModel | None = None,
    lots: float = 0.01,
    starting_balance: float = 100.0,
    n_folds: int = 4,
    train_fraction: float = 0.7,
) -> WalkForwardResult:
    if not param_grid:
        raise ValueError("param_grid must contain at least one parameter set")

    def run(data: Sequence[Bar], params: Params) -> BacktestResult:
        return run_backtest(data, factory(**params), cost, lots, starting_balance)

    folds: list[Fold] = []
    for index, (train, test) in enumerate(split_folds(bars, n_folds, train_fraction)):
        scored = [(summarize(run(train, params)), params) for params in param_grid]
        # Best net profit on the training part; ties keep the earlier entry.
        best_summary, best_params = max(scored, key=lambda item: item[0].net_profit)
        folds.append(
            Fold(
                index=index,
                best_params=best_params,
                train=best_summary,
                test=summarize(run(test, best_params)),
            )
        )
    return WalkForwardResult(folds=folds)
