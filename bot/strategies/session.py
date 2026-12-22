"""Trade by the clock: short in the European morning, long in the US session.

A research candidate from two published findings on intraday currency
returns (Breedon and Ranaldo 2013; Krohn, Mueller and Whelan 2024): the euro
tends to fall against the dollar from the European open until the US open,
and to rise through the US session, most clearly after the London 4 pm
fixing. All hours are New York time, so they follow daylight saving.

Each weekday: sell at `short_start`, close at 08:00; buy at `long_start`,
close at 16:00. A leg that is stopped out is not entered again that day. The
papers use no stop; the stop here exists because every order needs one.

Hourly bars only: the hours cannot be hit on longer bars.

Not available to the live or sandbox loop until it passes the research
checklist and is added to the registry by hand.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Sequence

from bot.brokers.base import Side
from bot.data.bars import Bar
from bot.risk.calendar import NEW_YORK
from bot.strategies.base import Action, Enter, Exit, OpenPosition, Strategy
from bot.strategies.indicators import atr_stop_pips

ATR_LENGTH = 14
BAR = timedelta(hours=1)
SHORT_END = 8  # the US open
LONG_END = 16  # an hour before the 5 pm rollover, so no swap and no weekend hold


class SessionRule(Strategy):
    name = "session"

    def __init__(
        self,
        short_start: int = 2,
        long_start: int = 9,
        atr_mult: float = 3.0,
        pip_size: float = 0.0001,
    ) -> None:
        if not 0 <= short_start < SHORT_END:
            raise ValueError(f"short_start must be an hour from 0 to {SHORT_END - 1}")
        # One position at a time: the long cannot start in the bar the short closes.
        if not SHORT_END < long_start < LONG_END:
            raise ValueError(f"long_start must be an hour from {SHORT_END + 1} to {LONG_END - 1}")
        if atr_mult <= 0 or pip_size <= 0:
            raise ValueError("atr_mult and pip_size must be greater than 0")
        self.short_start, self.long_start = short_start, long_start
        self.atr_mult, self.pip_size = atr_mult, pip_size

    def on_bar(self, history: Sequence[Bar], position: OpenPosition | None) -> Action:
        # A decision made now is filled at the open of the next bar.
        now = (history[-1].time + BAR).astimezone(NEW_YORK)
        if position is not None:
            start, end = (
                (self.short_start, SHORT_END)
                if position.side is Side.SELL
                else (self.long_start, LONG_END)
            )
            # The bar count also ends a leg whose closing hour fell in a gap in the data.
            over = not start <= now.hour < end or position.bars_held >= end - start
            return Exit() if over else None
        if now.weekday() >= 5 or now.minute != 0 or len(history) < ATR_LENGTH + 1:
            return None
        if now.hour == self.short_start:
            side = Side.SELL
        elif now.hour == self.long_start:
            side = Side.BUY
        else:
            return None
        return Enter(side, atr_stop_pips(history, self.atr_mult, self.pip_size, ATR_LENGTH))
