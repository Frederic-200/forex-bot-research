"""The strategy interface shared by backtest, sandbox and live.

A strategy sees the bars closed so far and the open position (if any), and
answers with an action. It never places orders itself; the engine (and from
Phase 3 the risk gate) decides whether and how the action is executed.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Sequence

from bot.brokers.base import Side
from bot.data.bars import Bar


@dataclass(frozen=True)
class Enter:
    """Open a position at the next bar's open."""

    side: Side
    stop_pips: float  # required: distance from entry to the stop-loss
    take_profit_pips: float | None = None


@dataclass(frozen=True)
class Exit:
    """Close the open position at the next bar's open."""


Action = Enter | Exit | None


@dataclass(frozen=True)
class OpenPosition:
    side: Side
    entry_price: float
    stop_price: float
    take_profit_price: float | None
    bars_held: int


class Strategy(ABC):
    name: str = "strategy"

    @abstractmethod
    def on_bar(self, history: Sequence[Bar], position: OpenPosition | None) -> Action:
        """Called once per closed bar. `history[-1]` is the bar that just closed.

        Only bars up to and including the closed one are visible, so a
        strategy cannot look into the future.
        """
