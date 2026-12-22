"""Trend plus pullback. A research candidate.

Trade only with the long-term trend: buys while the close and the short
average are both above the long average, sells in the mirror case. Enter
when price has dipped to the wrong side of the short average and then closes
back across it. The stop is a multiple of the average true range, the target
is `reward` times the stop, and the trade is left early if price closes on
the wrong side of the long average.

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


class TrendPullback(Strategy):
    name = "pullback"

    def __init__(
        self,
        trend_len: int = 200,
        pull_len: int = 20,
        reward: float = 2.0,
        atr_mult: float = 2.0,
        pip_size: float = 0.0001,
    ) -> None:
        if pull_len < 2 or trend_len <= pull_len:
            raise ValueError("need 2 <= pull_len < trend_len")
        if reward <= 0 or atr_mult <= 0 or pip_size <= 0:
            raise ValueError("reward, atr_mult and pip_size must be greater than 0")
        self.trend_len, self.pull_len = trend_len, pull_len
        self.reward, self.atr_mult, self.pip_size = reward, atr_mult, pip_size

    def on_bar(self, history: Sequence[Bar], position: OpenPosition | None) -> Action:
        if len(history) < max(self.trend_len, ATR_LENGTH) + 1:
            return None
        close, previous_close = history[-1].close, history[-2].close
        trend = sma(history, self.trend_len)

        if position is not None:
            wrong_side = close < trend if position.side is Side.BUY else close > trend
            return Exit() if wrong_side else None

        pull_now, pull_prev = sma(history, self.pull_len), sma(history, self.pull_len, 1)
        if close > trend and pull_now > trend and previous_close < pull_prev and close > pull_now:
            side = Side.BUY
        elif close < trend and pull_now < trend and previous_close > pull_prev and close < pull_now:
            side = Side.SELL
        else:
            return None
        stop = atr_stop_pips(history, self.atr_mult, self.pip_size, ATR_LENGTH)
        return Enter(side, stop, take_profit_pips=stop * self.reward)
