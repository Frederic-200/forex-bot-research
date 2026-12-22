"""Broker adapters. Everything else talks to brokers through base.Broker."""

from __future__ import annotations

from bot.brokers.base import Broker
from bot.config import ConfigError, Settings


def build_broker(settings: Settings) -> Broker:
    """Create the broker adapter named in the settings."""
    if settings.broker == "paper":
        from bot.brokers.paper import PaperBroker

        return PaperBroker(
            starting_balance=settings.paper_starting_balance,
            currency=settings.paper_currency,
        )
    if settings.broker == "ctrader":
        from bot.brokers.ctrader import CTraderBroker

        return CTraderBroker(settings)
    raise ConfigError(f"Unknown broker '{settings.broker}'")
