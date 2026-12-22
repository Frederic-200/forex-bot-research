"""Daily bars: bet against a sharp move of a few days, and leave within days.

A research candidate for daily bars (trading days that end at 5 pm New York).
If the close is more than `threshold` average true ranges below the close
`lookback` days earlier, buy; if it is that far above, sell. Leave after
`max_days` days or at the stop, whichever is first. The stop is fixed at two
average true ranges.

It trades far less often than the hourly rules, so costs take a smaller share
of each trade, but every stop is wider.

Not available to the live or sandbox loop until it passes the research
checklist and is added to the registry by hand.
"""

from __future__ import annotations

from typing import Sequence

from bot.brokers.base import Side
from bot.data.bars import Bar
from bot.strategies.base import Action, Enter, Exit, OpenPosition, Strategy
from bot.strategies.indicators import atr, atr_stop_pips

ATR_LENGTH = 14


class DailyReversion(Strategy):
    name = "daily_reversion"
    ATR_MULT = 2.0

    def __init__(
        self,
        lookback: int = 3,
        threshold: float = 1.5,
        max_days: int = 3,
        pip_size: float = 0.0001,
    ) -> None:
        if lookback < 1 or max_days < 1:
            raise ValueError("lookback and max_days must be at least 1")
        if threshold <= 0 or pip_size <= 0:
            raise ValueError("threshold and pip_size must be greater than 0")
        self.lookback, self.threshold = lookback, threshold
        self.max_days, self.pip_size = max_days, pip_size

    def on_bar(self, history: Sequence[Bar], position: OpenPosition | None) -> Action:
        if position is not None:
            return Exit() if position.bars_held >= self.max_days else None
        if len(history) < max(self.lookback, ATR_LENGTH) + 1:
            return None
        move = history[-1].close - history[-1 - self.lookback].close
        limit = self.threshold * atr(history, ATR_LENGTH)
        if limit <= 0:
            return None
        if move <= -limit:
            side = Side.BUY
        elif move >= limit:
            side = Side.SELL
        else:
            return None
        return Enter(side, atr_stop_pips(history, self.ATR_MULT, self.pip_size, ATR_LENGTH))
