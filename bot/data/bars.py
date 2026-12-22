"""Price bars and CSV storage.

CSV format (header required, times in UTC, ISO 8601):

    time,open,high,low,close,volume
    2026-01-05T00:00:00+00:00,1.1000,1.1012,1.0995,1.1008,1250

Prices are treated as mid prices. The backtester adds the spread itself.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Sequence

from bot.risk.calendar import NEW_YORK, trading_day_start

CSV_COLUMNS = ("time", "open", "high", "low", "close", "volume")


class DataError(Exception):
    """Raised when price data is missing, malformed or out of order."""


@dataclass(frozen=True)
class Bar:
    time: datetime  # bar open time, always timezone-aware UTC
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


def _parse_time(text: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError as error:
        raise DataError(f"Bad timestamp '{text}'") from error
    if parsed.tzinfo is None:
        # Timestamps without a zone are taken as UTC, never local time.
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def validate(bars: Sequence[Bar]) -> None:
    """Check bars are sane and strictly increasing in time."""
    previous: datetime | None = None
    for bar in bars:
        if bar.low > bar.high:
            raise DataError(f"Bar at {bar.time.isoformat()} has low above high")
        if not bar.low <= bar.open <= bar.high or not bar.low <= bar.close <= bar.high:
            raise DataError(f"Bar at {bar.time.isoformat()} has open/close outside high/low")
        if min(bar.open, bar.high, bar.low, bar.close) <= 0:
            raise DataError(f"Bar at {bar.time.isoformat()} has a non-positive price")
        if previous is not None and bar.time <= previous:
            raise DataError(f"Bars out of order or duplicated at {bar.time.isoformat()}")
        previous = bar.time


def load_csv(path: str | Path) -> list[Bar]:
    path = Path(path)
    if not path.is_file():
        raise DataError(f"Data file not found: {path}")
    bars: list[Bar] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in CSV_COLUMNS[:5] if c not in (reader.fieldnames or [])]
        if missing:
            raise DataError(f"{path} is missing columns: {', '.join(missing)}")
        for row in reader:
            try:
                bars.append(
                    Bar(
                        time=_parse_time(row["time"]),
                        open=float(row["open"]),
                        high=float(row["high"]),
                        low=float(row["low"]),
                        close=float(row["close"]),
                        volume=float(row.get("volume") or 0.0),
                    )
                )
            except (TypeError, ValueError) as error:
                raise DataError(f"Bad row in {path}: {row}") from error
    validate(bars)
    return bars


def save_csv(bars: Iterable[Bar], path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_COLUMNS)
        for bar in bars:
            writer.writerow(
                [bar.time.isoformat(), bar.open, bar.high, bar.low, bar.close, bar.volume]
            )


def _combine(bars: Sequence[Bar], start_of: Callable[[datetime], datetime]) -> list[Bar]:
    """Merge consecutive bars that share the same `start_of(bar.time)`."""
    out: list[Bar] = []
    bucket_start: datetime | None = None
    group: list[Bar] = []

    def flush() -> None:
        if group and bucket_start is not None:
            out.append(
                Bar(
                    time=bucket_start,
                    open=group[0].open,
                    high=max(b.high for b in group),
                    low=min(b.low for b in group),
                    close=group[-1].close,
                    volume=sum(b.volume for b in group),
                )
            )

    for bar in bars:
        start = start_of(bar.time)
        if start != bucket_start:
            flush()
            bucket_start = start
            group = []
        group.append(bar)
    flush()
    return out


def resample(bars: Sequence[Bar], hours: int) -> list[Bar]:
    """Combine bars into larger bars of `hours` hours, aligned to UTC.

    For example 1-hour bars with hours=4 give bars opening at 00, 04, 08...
    """
    if hours < 1 or 24 % hours != 0:
        raise DataError("hours must divide 24 (1, 2, 3, 4, 6, 8, 12 or 24)")
    return _combine(
        bars,
        lambda time: time.replace(
            hour=(time.hour // hours) * hours, minute=0, second=0, microsecond=0
        ),
    )


def _session_start(time: datetime) -> datetime:
    """The 5 pm New York that opened the trading day `time` belongs to.

    Hours stamped between Friday 5 pm and Sunday 5 pm (a market that opened
    an hour early) are counted with Monday's session.
    """
    start = trading_day_start(time)
    after_friday = start.astimezone(NEW_YORK).weekday() - 3  # Friday 1, Saturday 2
    if after_friday in (1, 2):
        start = trading_day_start(start + timedelta(days=3 - after_friday, hours=6))
    return start


def resample_daily(bars: Sequence[Bar]) -> list[Bar]:
    """Combine bars into forex trading days, which end at 5 pm New York.

    Each bar's time is the 5 pm New York that opened it, in UTC, so the hour
    moves with daylight saving. Sunday evening's hours belong to Monday's
    bar, which gives five bars a week.
    """
    return _combine(bars, _session_start)
