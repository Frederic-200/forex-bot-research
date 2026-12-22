"""Moving-average crossover. An EXAMPLE for exercising the framework.

It is here to prove the plumbing works end to end. It is not a tested or
recommended trading strategy.
"""

from __future__ import annotations

from typing import Sequence

from bot.brokers.base import Side
from bot.data.bars import Bar
from bot.strategies.base import Action, Enter, Exit, OpenPosition, Strategy


def _sma(history: Sequence[Bar], length: int, offset: int = 0) -> float:
    end = len(history) - offset
    window = history[end - length : end]
    return sum(bar.close for bar in window) / length


class SmaCross(Strategy):
    name = "sma_cross"

    def __init__(self, fast: int = 20, slow: int = 50, stop_pips: float = 40.0) -> None:
        if fast < 1 or slow <= fast:
            raise ValueError("need 1 <= fast < slow")
        if stop_pips <= 0:
            raise ValueError("stop_pips must be greater than 0")
        self.fast = fast
        self.slow = slow
        self.stop_pips = stop_pips

    def on_bar(self, history: Sequence[Bar], position: OpenPosition | None) -> Action:
        if len(history) < self.slow + 1:
            return None

        fast_now, slow_now = _sma(history, self.fast), _sma(history, self.slow)
        fast_prev, slow_prev = _sma(history, self.fast, 1), _sma(history, self.slow, 1)
        crossed_up = fast_prev <= slow_prev and fast_now > slow_now
        crossed_down = fast_prev >= slow_prev and fast_now < slow_now

        if crossed_up:
            if position is None:
                return Enter(Side.BUY, self.stop_pips)
            if position.side is Side.SELL:
                return Exit()
        if crossed_down:
            if position is None:
                return Enter(Side.SELL, self.stop_pips)
            if position.side is Side.BUY:
                return Exit()
        return None
