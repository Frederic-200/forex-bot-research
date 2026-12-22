"""Daily bars: follow a breakout of the recent closing range.

A research candidate for daily bars (trading days that end at 5 pm New York),
judged on four pairs together by `python -m bot.research.basket`.

Buy when the close is above the highest close of the previous `entry_len`
days; sell when it is below the lowest. Leave a buy when the close falls
below the lowest close of the previous `exit_len` days (the reverse for a
sell), where `exit_len` is `entry_len * exit_frac`, rounded down, at least 2.
The stop is `atr_mult` average true ranges.

Not available to the live or sandbox loop until it passes the research
checklist and is added to the registry by hand.
"""

from __future__ import annotations

from typing import Sequence

from bot.brokers.base import Side
from bot.data.bars import Bar
from bot.strategies.base import Action, Enter, Exit, OpenPosition, Strategy
from bot.strategies.indicators import atr_stop_pips

ATR_LENGTH = 14
MIN_EXIT_LEN = 2


def _closes(history: Sequence[Bar], length: int) -> list[float]:
    """Closes of the `length` bars BEFORE the one that just closed."""
    return [bar.close for bar in history[-length - 1 : -1]]


class DailyBreakout(Strategy):
    name = "daily_breakout"

    def __init__(
        self,
        entry_len: int = 20,
        exit_frac: float = 0.5,
        atr_mult: float = 2.0,
        pip_size: float = 0.0001,
    ) -> None:
        if entry_len < 4:
            raise ValueError("entry_len must be at least 4")
        if not 0 < exit_frac <= 1:
            raise ValueError("exit_frac must be above 0 and at most 1")
        if atr_mult <= 0 or pip_size <= 0:
            raise ValueError("atr_mult and pip_size must be greater than 0")
        self.entry_len = entry_len
        self.exit_len = max(int(entry_len * exit_frac), MIN_EXIT_LEN)
        self.atr_mult, self.pip_size = atr_mult, pip_size

    def on_bar(self, history: Sequence[Bar], position: OpenPosition | None) -> Action:
        if len(history) < max(self.entry_len, ATR_LENGTH) + 1:
            return None
        close = history[-1].close
        if position is None:
            previous = _closes(history, self.entry_len)
            if close > max(previous):
                side = Side.BUY
            elif close < min(previous):
                side = Side.SELL
            else:
                return None
            return Enter(side, atr_stop_pips(history, self.atr_mult, self.pip_size, ATR_LENGTH))
        recent = _closes(history, self.exit_len)
        if position.side is Side.BUY and close < min(recent):
            return Exit()
        if position.side is Side.SELL and close > max(recent):
            return Exit()
        return None
