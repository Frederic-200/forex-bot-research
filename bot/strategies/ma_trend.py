"""Moving-average crossover with a volatility stop. A research candidate.

Enter when the fast average of closes crosses the slow one, in the direction
of the cross. Leave when it crosses back. The stop sits a multiple of the
average true range away, so it is wider when the market is more volatile.

Not available to the live or sandbox loop until it passes the research
checklist and is added to the registry by hand.
"""

from __future__ import annotations

from typing import Sequence

from bot.brokers.base import Side
from bot.data.bars import Bar
from bot.strategies.base import Action, Enter, Exit, OpenPosition, Strategy
from bot.strategies.indicators import atr_stop_pips, sma

ATR_LENGTH = 14


class MaTrend(Strategy):
    name = "ma_trend"

    def __init__(
        self, fast: int = 20, slow: int = 100, atr_mult: float = 2.0, pip_size: float = 0.0001
    ) -> None:
        if fast < 1 or slow <= fast:
            raise ValueError("need 1 <= fast < slow")
        if atr_mult <= 0 or pip_size <= 0:
            raise ValueError("atr_mult and pip_size must be greater than 0")
        self.fast, self.slow, self.atr_mult, self.pip_size = fast, slow, atr_mult, pip_size

    def on_bar(self, history: Sequence[Bar], position: OpenPosition | None) -> Action:
        if len(history) < max(self.slow, ATR_LENGTH) + 1:
            return None
        fast_now, slow_now = sma(history, self.fast), sma(history, self.slow)
        fast_prev, slow_prev = sma(history, self.fast, 1), sma(history, self.slow, 1)
        crossed_up = fast_prev <= slow_prev and fast_now > slow_now
        crossed_down = fast_prev >= slow_prev and fast_now < slow_now
        if not (crossed_up or crossed_down):
            return None

        side = Side.BUY if crossed_up else Side.SELL
        if position is None:
            return Enter(side, atr_stop_pips(history, self.atr_mult, self.pip_size, ATR_LENGTH))
        return Exit() if position.side is not side else None
