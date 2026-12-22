"""Synthetic price data for trying the tools without real history.

This is a seeded random walk. It is NOT market data and says nothing about
whether a strategy works. Use it only to check that the plumbing runs.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from bot.data.bars import Bar


def random_walk(
    n_bars: int = 2000,
    start_price: float = 1.1000,
    step: float = 0.0008,
    seed: int = 7,
    start: datetime | None = None,
    hours: int = 1,
) -> list[Bar]:
    rng = random.Random(seed)
    time = start or datetime(2025, 1, 6, tzinfo=timezone.utc)
    price = start_price
    bars: list[Bar] = []
    for _ in range(n_bars):
        open_price = price
        close = max(0.0001, open_price + rng.gauss(0.0, step))
        high = max(open_price, close) + abs(rng.gauss(0.0, step / 2))
        low = max(0.00005, min(open_price, close) - abs(rng.gauss(0.0, step / 2)))
        bars.append(
            Bar(
                time=time,
                open=round(open_price, 5),
                high=round(max(high, open_price, close), 5),
                low=round(min(low, open_price, close), 5),
                close=round(close, 5),
                volume=float(rng.randint(100, 2000)),
            )
        )
        price = round(close, 5)
        time += timedelta(hours=hours)
    return bars
