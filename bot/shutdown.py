"""Stopping on request (docker stop, a server reboot) without being killed.

Inside a container the bot is process 1, and Linux ignores a stop signal sent
to process 1 unless the program handles it. Without this, Docker waits out
its grace period and kills the process.

A stop request is honoured only at a safe point. While the bot is waiting
between heartbeats it stops at once. In the middle of a heartbeat or an order
it finishes that step first, so no order is abandoned halfway.
"""

from __future__ import annotations

import signal
from contextlib import contextmanager
from typing import Iterator


class StopRequested(BaseException):
    """Raised at a safe point after a stop signal.

    A BaseException, so that "except Exception" around reporting code cannot
    swallow it.
    """


class StopSignal:
    def __init__(self) -> None:
        self.requested = False
        self._waiting = False

    def install(self) -> None:
        signal.signal(signal.SIGTERM, self._handle)

    def _handle(self, signum, frame) -> None:
        self.requested = True
        if self._waiting:
            raise StopRequested

    @contextmanager
    def waiting(self) -> Iterator[None]:
        """Wrap a wait that may be cut short by a stop request."""
        # Set before the check, so a signal between the two is not missed.
        self._waiting = True
        try:
            if self.requested:
                raise StopRequested
            yield
        finally:
            self._waiting = False
