"""Recorded bid/ask samples, used to measure the real spread.

The running bot appends one line per heartbeat to data/spread_SYMBOL.csv:

    time,bid,ask
    2026-11-11T01:00:20+00:00,1.11653,1.11654
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

COLUMNS = ("time", "bid", "ask")


@dataclass(frozen=True)
class SpreadSample:
    time: datetime  # timezone-aware UTC
    bid: float
    ask: float


def spread_path(data_dir: str | Path, symbol: str) -> Path:
    return Path(data_dir) / f"spread_{symbol.upper()}.csv"


class SpreadRecorder:
    """Appends quotes to a CSV, skipping a quote identical to the last one.

    An unchanged quote usually means the market is closed and the price is
    stale, which would otherwise fill the file with weekend samples.
    """

    def __init__(self, data_dir: str | Path) -> None:
        self._dir = Path(data_dir)
        self._last: dict[str, tuple[float, float]] = {}

    def record(self, symbol: str, bid: float, ask: float, now: datetime) -> bool:
        symbol = symbol.upper()
        if bid <= 0 or ask < bid or self._last.get(symbol) == (bid, ask):
            return False
        self._last[symbol] = (bid, ask)
        path = spread_path(self._dir, symbol)
        path.parent.mkdir(parents=True, exist_ok=True)
        new_file = not path.exists()
        with path.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            if new_file:
                writer.writerow(COLUMNS)
            writer.writerow([now.astimezone(timezone.utc).isoformat(timespec="seconds"), bid, ask])
        return True


def load_spreads(path: str | Path) -> list[SpreadSample]:
    path = Path(path)
    if not path.is_file():
        return []
    samples = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            try:
                samples.append(
                    SpreadSample(
                        time=datetime.fromisoformat(row["time"]).astimezone(timezone.utc),
                        bid=float(row["bid"]),
                        ask=float(row["ask"]),
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue  # a half-written last line, for example
    return samples


@dataclass(frozen=True)
class SpreadStats:
    count: int
    mean: float
    median: float
    p90: float
    p95: float
    highest: float


def _percentile(ordered: Sequence[float], fraction: float) -> float:
    """Nearest-rank percentile of an already sorted list."""
    index = max(0, min(len(ordered) - 1, math.ceil(fraction * len(ordered) - 1e-9) - 1))
    return ordered[index]


def spread_stats(samples: Sequence[SpreadSample], pip_size: float) -> SpreadStats | None:
    """Spread statistics in pips, or None if there are no samples."""
    if not samples:
        return None
    pips = sorted((s.ask - s.bid) / pip_size for s in samples)
    return SpreadStats(
        count=len(pips),
        mean=sum(pips) / len(pips),
        median=_percentile(pips, 0.5),
        p90=_percentile(pips, 0.9),
        p95=_percentile(pips, 0.95),
        highest=pips[-1],
    )


def stats_by_hour(samples: Sequence[SpreadSample], pip_size: float) -> dict[int, SpreadStats]:
    """Spread statistics for each UTC hour of the day that has samples."""
    hours: dict[int, list[SpreadSample]] = {}
    for sample in samples:
        hours.setdefault(sample.time.hour, []).append(sample)
    return {hour: spread_stats(group, pip_size) for hour, group in sorted(hours.items())}
