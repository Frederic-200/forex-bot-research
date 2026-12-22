"""The one interface every broker adapter implements.

Strategies, the risk gate and execution only ever see these types, so the
broker can be swapped without touching them.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from enum import Enum


class BrokerError(Exception):
    """Raised when a broker call fails. The outcome of an order may be unknown."""


class OrderRejected(BrokerError):
    """Raised when the broker definitely refused an order. Nothing was opened."""


class Side(str, Enum):
    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True)
class AccountInfo:
    account_id: str
    is_live: bool  # reported by the broker, never assumed from config
    balance: float
    currency: str


@dataclass(frozen=True)
class Quote:
    symbol: str
    bid: float
    ask: float

    @property
    def spread(self) -> float:
        return self.ask - self.bid


@dataclass(frozen=True)
class Position:
    position_id: str
    client_order_id: str
    symbol: str
    side: Side
    lots: float
    entry_price: float
    stop_loss: float
    take_profit: float = 0.0


@dataclass(frozen=True)
class OrderRequest:
    """A market order someone wants to send. It is not yet allowed to go out."""

    symbol: str
    side: Side
    lots: float
    stop_loss: float  # price; required
    client_order_id: str
    take_profit: float | None = None  # price; optional


@dataclass(frozen=True)
class Approval:
    """Proof that the risk gate allowed one specific order.

    Only bot.risk.gate.RiskGate creates these. Brokers refuse an order that
    arrives without the approval made for exactly that order.
    """

    order: OrderRequest

    def require(self, order: OrderRequest) -> None:
        if order != self.order:
            raise BrokerError("This order does not match its risk gate approval")


@dataclass(frozen=True)
class ClosedTrade:
    """One closing fill, as the broker reports it."""

    deal_id: str
    position_id: str
    symbol: str
    closed_at: datetime  # timezone-aware UTC
    net_pnl: float  # after commission and swap, in account currency
    # Detail for cost measurement; brokers that do not know leave these at 0.
    lots: float = 0.0
    commission: float = 0.0  # round trip for the closed volume; negative is a cost
    swap: float = 0.0


@dataclass(frozen=True)
class SymbolCosts:
    """What the broker says a symbol costs to trade."""

    symbol: str
    pip_size: float
    swap_long_pips: float | None  # per night; negative is a cost. None if not in pips
    swap_short_pips: float | None
    triple_swap_day: str
    commission_note: str  # how the broker states its commission
    commission_per_lot: float | None  # round trip, account currency; None if unknown


def require_approval(order: OrderRequest, approval: Approval) -> None:
    if not isinstance(approval, Approval):
        raise BrokerError("Orders must be approved by the risk gate first")
    approval.require(order)


class Broker(ABC):
    @abstractmethod
    def connect(self) -> None:
        """Open the connection. Must be called before anything else."""

    def idle(self, seconds: float) -> None:
        """Wait for a while. Adapters with a live link keep it alive here."""
        time.sleep(seconds)

    def disconnect(self) -> None:
        """Close the connection, if the adapter holds one."""

    @abstractmethod
    def account_info(self) -> AccountInfo:
        """Return the account as the broker reports it, including demo or live."""

    @abstractmethod
    def equity(self) -> float:
        """Return the current balance plus profit or loss on open positions."""

    @abstractmethod
    def get_quote(self, symbol: str) -> Quote:
        """Return the latest bid and ask for a symbol."""

    def history(self, symbol: str, timeframe: str, start: datetime, end: datetime) -> list:
        """Return historical bars for [start, end). Not every broker has them."""
        raise BrokerError("This broker has no historical bars")

    @abstractmethod
    def place_market_order(self, order: OrderRequest, approval: Approval) -> Position:
        """Open a position. The same client_order_id must never open two."""

    @abstractmethod
    def positions(self) -> list[Position]:
        """Return all open positions."""

    @abstractmethod
    def close_position(self, position_id: str) -> ClosedTrade:
        """Close a position and return the closing fill."""

    @abstractmethod
    def closed_trades(self, since: datetime) -> list[ClosedTrade]:
        """Return every closing fill on the account since `since`."""
