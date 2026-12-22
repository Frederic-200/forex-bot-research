"""Mean-reversion research candidates: bet that a stretched price comes back.

All three enter against a move that has gone unusually far and leave when
price is back at its average. Each sends a stop a multiple of the average
true range away, because a "stretched" price can keep stretching.

Not available to the live or sandbox loop until one passes the research
checklist and is added to the registry by hand.
"""

from __future__ import annotations

from typing import Sequence

from bot.brokers.base import Side
from bot.data.bars import Bar
from bot.strategies.base import Action, Enter, Exit, OpenPosition, Strategy
from bot.strategies.indicators import atr_stop_pips, rsi, zscore

ATR_LENGTH = 14


class BandReversion(Strategy):
    """Buy below the lower band, sell above the upper band, leave at the average.

    The bands sit `width` standard deviations either side of the average of
    the last `length` closes (Bollinger bands).
    """

    name = "band_reversion"

    def __init__(
        self, length: int = 20, width: float = 2.0, atr_mult: float = 2.0, pip_size: float = 0.0001
    ) -> None:
        if length < 5:
            raise ValueError("length must be at least 5")
        if width <= 0 or atr_mult <= 0 or pip_size <= 0:
            raise ValueError("width, atr_mult and pip_size must be greater than 0")
        self.length, self.width, self.atr_mult, self.pip_size = length, width, atr_mult, pip_size

    def on_bar(self, history: Sequence[Bar], position: OpenPosition | None) -> Action:
        if len(history) < max(self.length, ATR_LENGTH + 1):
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
        return Enter(side, atr_stop_pips(history, self.atr_mult, self.pip_size, ATR_LENGTH))


class RsiReversion(Strategy):
    """Buy when the RSI is at or under `threshold`, sell at or over 100 - threshold.

    Leave when the RSI is back across 50.
    """

    name = "rsi_reversion"

    def __init__(
        self,
        length: int = 14,
        threshold: float = 30.0,
        atr_mult: float = 2.0,
        pip_size: float = 0.0001,
    ) -> None:
        if length < 2:
            raise ValueError("length must be at least 2")
        if not 0 < threshold < 50:
            raise ValueError("threshold must be between 0 and 50")
        if atr_mult <= 0 or pip_size <= 0:
            raise ValueError("atr_mult and pip_size must be greater than 0")
        self.length, self.threshold = length, threshold
        self.atr_mult, self.pip_size = atr_mult, pip_size

    def on_bar(self, history: Sequence[Bar], position: OpenPosition | None) -> Action:
        if len(history) < max(self.length, ATR_LENGTH) + 1:
            return None
        value = rsi(history, self.length)
        if position is not None:
            back = value >= 50 if position.side is Side.BUY else value <= 50
            return Exit() if back else None
        if value <= self.threshold:
            side = Side.BUY
        elif value >= 100 - self.threshold:
            side = Side.SELL
        else:
            return None
        return Enter(side, atr_stop_pips(history, self.atr_mult, self.pip_size, ATR_LENGTH))


class TimedReversion(Strategy):
    """Band entry as in BandReversion, but give up after `max_bars` bars.

    Leaves at the average or when the time runs out, whichever is first. The
    stop is fixed at three average true ranges.
    """

    name = "timed_reversion"
    ATR_MULT = 3.0

    def __init__(
        self, length: int = 20, width: float = 2.0, max_bars: int = 12, pip_size: float = 0.0001
    ) -> None:
        if length < 5 or max_bars < 1:
            raise ValueError("length must be at least 5 and max_bars at least 1")
        if width <= 0 or pip_size <= 0:
            raise ValueError("width and pip_size must be greater than 0")
        self.length, self.width, self.max_bars, self.pip_size = length, width, max_bars, pip_size

    def on_bar(self, history: Sequence[Bar], position: OpenPosition | None) -> Action:
        if len(history) < max(self.length, ATR_LENGTH + 1):
            return None
        score = zscore(history, self.length)
        if position is not None:
            back = score >= 0 if position.side is Side.BUY else score <= 0
            return Exit() if back or position.bars_held >= self.max_bars else None
        if score <= -self.width:
            side = Side.BUY
        elif score >= self.width:
            side = Side.SELL
        else:
            return None
        return Enter(side, atr_stop_pips(history, self.ATR_MULT, self.pip_size, ATR_LENGTH))
