"""Tell an outside service the bot is alive ("dead man's switch").

The bot's own alerts cannot report a machine that has died, lost power or
lost its network. So after every healthy heartbeat the bot fetches one URL
at a service outside this machine. That service sends an alert when the
fetches STOP arriving for longer than a grace period it is configured with.

Set WATCHDOG_URL in .env to turn it on (for example a healthchecks.io ping
URL). The URL identifies the check, so it is treated as a secret: it is never
logged. Nothing about the account or its trades is sent, only the request
itself. A failed fetch is logged and otherwise ignored; it never stops
trading.
"""

from __future__ import annotations

import logging
import os
import urllib.request
from typing import Callable, Mapping

TIMEOUT_SECONDS = 5.0

log = logging.getLogger("bot.watchdog")


def _fetch(url: str, timeout: float) -> None:
    with urllib.request.urlopen(url, timeout=timeout) as reply:
        reply.read(64)


class Watchdog:
    def __init__(self, url: str = "", fetch: Callable[[str, float], None] = _fetch) -> None:
        self._url = url.strip()
        self._fetch = fetch
        self._was_failing = False

    @property
    def enabled(self) -> bool:
        return bool(self._url)

    def __repr__(self) -> str:
        return f"Watchdog(enabled={self.enabled})"

    def ping(self) -> bool:
        """Report "alive". Returns False when off or when the fetch failed."""
        if not self.enabled:
            return False
        try:
            self._fetch(self._url, TIMEOUT_SECONDS)
        except Exception as error:  # network, timeout, bad URL: never fatal
            if not self._was_failing:  # one line per outage, not one per minute
                log.warning("Watchdog ping failed (%s); will keep trying", type(error).__name__)
            self._was_failing = True
            return False
        if self._was_failing:
            log.info("Watchdog ping is working again")
        self._was_failing = False
        return True


def build_watchdog(env: Mapping[str, str] | None = None) -> Watchdog:
    env = os.environ if env is None else env
    url = (env.get("WATCHDOG_URL") or "").strip()
    if url and not url.lower().startswith("https://"):
        log.warning("WATCHDOG_URL must start with https://; the watchdog is off")
        url = ""
    return Watchdog(url)
