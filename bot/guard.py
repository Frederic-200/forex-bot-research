"""Mode guard: makes it hard to trade live by accident.

Live trading needs three things to agree:
1. MODE=live
2. CONFIRM_LIVE=yes
3. The broker reports a live account whose ID is in config/live.yaml

Sandbox refuses to run against an account the broker reports as live.
"""

from __future__ import annotations

from bot.brokers.base import AccountInfo
from bot.config import Settings


class ModeGuardError(Exception):
    """Raised when the configured mode and reality do not agree."""


def preflight(settings: Settings) -> None:
    """Checks that need no broker connection. Run before connecting."""
    if not settings.is_live:
        return
    if not settings.confirm_live:
        raise ModeGuardError("MODE=live requires CONFIRM_LIVE=yes. Refusing to start.")
    if settings.broker == "paper":
        raise ModeGuardError("MODE=live cannot use the paper broker. Refusing to start.")
    if not settings.allowed_account_ids:
        raise ModeGuardError(
            "MODE=live requires at least one account ID in "
            "config/live.yaml allowed_account_ids. Refusing to start."
        )


def verify_account(settings: Settings, account: AccountInfo) -> None:
    """Check what the broker reports against the configured mode."""
    if settings.is_live:
        if not account.is_live:
            raise ModeGuardError(
                "MODE=live but the broker reports a demo account. Refusing to start."
            )
        if account.account_id not in settings.allowed_account_ids:
            raise ModeGuardError(
                f"Live account {account.account_id} is not in the allowlist "
                "in config/live.yaml. Refusing to start."
            )
        return

    if account.is_live:
        raise ModeGuardError(
            "MODE=sandbox but the broker reports a LIVE account. Refusing to start."
        )
