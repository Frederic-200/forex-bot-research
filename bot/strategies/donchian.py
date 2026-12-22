"""Channel breakout with a volatility stop. A research candidate.

Buy when a bar closes above the highest high of the previous `entry_len`
bars; sell when it closes below their lowest low. Leave when a bar closes
beyond the opposite extreme of the previous `entry_len // 2` bars.

Not available to the live or sandbox loop until it passes the research
checklist and is added to the registry by hand.
"""

from __future__ import annotations

from typing import Sequence

from bot.brokers.base import Side
from bot.data.bars import Bar
from bot.strategies.base import Action, Enter, Exit, OpenPosition, Strategy
from bot.strategies.indicators import atr_stop_pips, highest_high, lowest_low

ATR_LENGTH = 14


class DonchianBreakout(Strategy):
    name = "donchian"

    def __init__(self, entry_len: int = 55, atr_mult: float = 2.0, pip_size: float = 0.0001) -> None:
        if entry_len < 4:
            raise ValueError("entry_len must be at least 4")
        if atr_mult <= 0 or pip_size <= 0:
            raise ValueError("atr_mult and pip_size must be greater than 0")
        self.entry_len, self.exit_len = entry_len, entry_len // 2
        self.atr_mult, self.pip_size = atr_mult, pip_size

    def on_bar(self, history: Sequence[Bar], position: OpenPosition | None) -> Action:
        if len(history) < max(self.entry_len, ATR_LENGTH) + 1:
            return None
        close = history[-1].close
        # Channels use the bars BEFORE the one that just closed (offset 1).
        if position is None:
            if close > highest_high(history, self.entry_len, 1):
                side = Side.BUY
            elif close < lowest_low(history, self.entry_len, 1):
                side = Side.SELL
            else:
                return None
            return Enter(side, atr_stop_pips(history, self.atr_mult, self.pip_size, ATR_LENGTH))
        if position.side is Side.BUY and close < lowest_low(history, self.exit_len, 1):
            return Exit()
        if position.side is Side.SELL and close > highest_high(history, self.exit_len, 1):
            return Exit()
        return None
