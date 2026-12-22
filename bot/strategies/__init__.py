"""Strategies emit actions only. They never talk to a broker."""

from __future__ import annotations

STRATEGY_NAMES = ("sma_cross",)


def build_strategy(name: str):
    if name == "sma_cross":
        from bot.strategies.sma_cross import SmaCross

        return SmaCross()
    raise ValueError(f"Unknown strategy '{name}'; available: {', '.join(STRATEGY_NAMES)}")
