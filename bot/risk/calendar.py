"""The trading day used by the daily loss limit.

A forex trading day runs from 5pm New York time to the next 5pm, which is
when brokers roll positions over and charge swap.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")
ROLLOVER_HOUR = 17


def trading_day_start(now: datetime) -> datetime:
    """Return the most recent 5pm New York at or before `now`, in UTC."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(NEW_YORK)
    start = local.replace(hour=ROLLOVER_HOUR, minute=0, second=0, microsecond=0)
    if local < start:
        start = (start - timedelta(days=1)).replace(hour=ROLLOVER_HOUR)
    return start.astimezone(timezone.utc)
