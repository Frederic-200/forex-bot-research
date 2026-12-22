"""Band reversion that only trades in a range. A research candidate.

Entry and exit are BandReversion's: trade against a close that is `width`
standard deviations from its average, leave at the average. The difference
is a filter: no entry while the last `trend_len` bars moved in a straight
enough line (efficiency ratio above `max_er`), because a stretched price in
a trend tends to keep stretching. The filter never closes a position.

Not available to the live or sandbox loop until it passes the research
checklist and is added to the registry by hand.
"""

from __future__ import annotations

from typing import Sequence

from bot.brokers.base import Side
from bot.data.bars import Bar
from bot.strategies.base import Action, Enter, Exit, OpenPosition, Strategy
from bot.strategies.indicators import atr_stop_pips, efficiency_ratio, zscore

ATR_LENGTH = 14


class RegimeReversion(Strategy):
    name = "regime_reversion"
    ATR_MULT = 3.0

    def __init__(
        self,
        length: int = 20,
        width: float = 2.0,
        trend_len: int = 100,
        max_er: float = 0.3,
        pip_size: float = 0.0001,
    ) -> None:
        if length < 5 or trend_len < 2:
            raise ValueError("length must be at least 5 and trend_len at least 2")
        if not 0 < max_er <= 1:
            raise ValueError("max_er must be above 0 and at most 1")
        if width <= 0 or pip_size <= 0:
            raise ValueError("width and pip_size must be greater than 0")
        self.length, self.width, self.trend_len = length, width, trend_len
        self.max_er, self.pip_size = max_er, pip_size

    def on_bar(self, history: Sequence[Bar], position: OpenPosition | None) -> Action:
        if len(history) < max(self.length, self.trend_len + 1, ATR_LENGTH + 1):
            return None
        score = zscore(history, self.length)
        if position is not None:
            back = score >= 0 if position.side is Side.BUY else score <= 0
            return Exit() if back else None
        if score <= -self.width:
            side = Side.BUY
        elif score >= self.width:
            side = Side.SELL
        else:
            return None
        if efficiency_ratio(history, self.trend_len) > self.max_er:
            return None
        return Enter(side, atr_stop_pips(history, self.ATR_MULT, self.pip_size, ATR_LENGTH))
