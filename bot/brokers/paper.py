"""In-memory paper broker. Needs no account, no credentials and no network.

Simplifications, on purpose for Phase 1:
- Fills happen instantly at the current quote (buy at ask, sell at bid).
- Profit and loss assumes the quote currency equals the account currency
  (true for pairs like EURUSD on a USD account).
- No commission, swap or slippage. The backtester in Phase 2 models costs.
- A stop-loss or take-profit is checked only when a new quote is fed in,
  and fills at its own price.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from bot.brokers.base import (
    AccountInfo,
    Approval,
    Broker,
    BrokerError,
    ClosedTrade,
    OrderRejected,
    OrderRequest,
    Position,
    Quote,
    Side,
    require_approval,
)

UNITS_PER_LOT = 100_000


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PaperBroker(Broker):
    def __init__(
        self,
        starting_balance: float = 100.0,
        currency: str = "USD",
        account_id: str = "PAPER-DEMO",
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._balance = float(starting_balance)
        self._currency = currency
        self._account_id = account_id
        self._clock = clock
        self._connected = False
        self._quotes: dict[str, Quote] = {}
        self._positions: dict[str, Position] = {}
        self._by_client_id: dict[str, Position] = {}
        self._closed: list[ClosedTrade] = []
        self._next_id = 1

    # -- connection ---------------------------------------------------------

    def connect(self) -> None:
        self._connected = True

    def _require_connection(self) -> None:
        if not self._connected:
            raise BrokerError("Paper broker is not connected; call connect() first")

    # -- account and prices -------------------------------------------------

    def account_info(self) -> AccountInfo:
        self._require_connection()
        return AccountInfo(
            account_id=self._account_id,
            is_live=False,  # the paper broker is never a live account
            balance=round(self._balance, 2),
            currency=self._currency,
        )

    def equity(self) -> float:
        self._require_connection()
        open_pnl = 0.0
        for position in self._positions.values():
            quote = self.get_quote(position.symbol)
            price = quote.bid if position.side is Side.BUY else quote.ask
            open_pnl += self._pnl(position, price)
        return round(self._balance + open_pnl, 2)

    def set_quote(self, symbol: str, bid: float, ask: float) -> None:
        """Feed a price into the simulator (tests and backtests use this)."""
        if bid <= 0 or ask <= 0 or ask < bid:
            raise BrokerError(f"Invalid quote for {symbol}: bid={bid} ask={ask}")
        symbol = symbol.upper()
        self._quotes[symbol] = Quote(symbol, float(bid), float(ask))
        for position in [p for p in self._positions.values() if p.symbol == symbol]:
            self._check_exit_levels(position, bid, ask)

    def _check_exit_levels(self, position: Position, bid: float, ask: float) -> None:
        buy = position.side is Side.BUY
        price = bid if buy else ask
        stop, target = position.stop_loss, position.take_profit
        if (buy and price <= stop) or (not buy and price >= stop):
            self._settle(position, stop)
        elif target and ((buy and price >= target) or (not buy and price <= target)):
            self._settle(position, target)

    def get_quote(self, symbol: str) -> Quote:
        self._require_connection()
        quote = self._quotes.get(symbol.upper())
        if quote is None:
            raise BrokerError(f"No quote available for {symbol}")
        return quote

    # -- orders -------------------------------------------------------------

    def place_market_order(self, order: OrderRequest, approval: Approval) -> Position:
        self._require_connection()
        require_approval(order, approval)
        if not order.client_order_id:
            raise OrderRejected("client_order_id is required")

        # Idempotency: a retried order returns the original position.
        existing = self._by_client_id.get(order.client_order_id)
        if existing is not None:
            return existing

        if order.lots <= 0:
            raise OrderRejected("lots must be greater than 0")
        quote = self.get_quote(order.symbol)
        buy = order.side is Side.BUY
        entry = quote.ask if buy else quote.bid

        stop = order.stop_loss
        if stop is None or stop <= 0:
            raise OrderRejected("A stop-loss is required on every order")
        if buy and stop >= entry:
            raise OrderRejected("Stop-loss for a buy must be below the entry price")
        if not buy and stop <= entry:
            raise OrderRejected("Stop-loss for a sell must be above the entry price")
        target = order.take_profit or 0.0
        if target and ((buy and target <= entry) or (not buy and target >= entry)):
            raise OrderRejected("Take-profit is on the wrong side of the entry price")

        position = Position(
            position_id=f"P{self._next_id}",
            client_order_id=order.client_order_id,
            symbol=quote.symbol,
            side=order.side,
            lots=float(order.lots),
            entry_price=entry,
            stop_loss=float(stop),
            take_profit=float(target),
        )
        self._next_id += 1
        self._positions[position.position_id] = position
        self._by_client_id[order.client_order_id] = position
        return position

    def positions(self) -> list[Position]:
        self._require_connection()
        return list(self._positions.values())

    @staticmethod
    def _pnl(position: Position, exit_price: float) -> float:
        direction = 1 if position.side is Side.BUY else -1
        return (exit_price - position.entry_price) * direction * position.lots * UNITS_PER_LOT

    def _settle(self, position: Position, exit_price: float) -> ClosedTrade:
        del self._positions[position.position_id]
        pnl = round(self._pnl(position, exit_price), 2)
        self._balance += pnl
        trade = ClosedTrade(
            deal_id=f"D{len(self._closed) + 1}",
            position_id=position.position_id,
            symbol=position.symbol,
            closed_at=self._clock(),
            net_pnl=pnl,
        )
        self._closed.append(trade)
        return trade

    def close_position(self, position_id: str) -> ClosedTrade:
        self._require_connection()
        position = self._positions.get(position_id)
        if position is None:
            raise BrokerError(f"No open position with id {position_id}")
        quote = self.get_quote(position.symbol)
        return self._settle(position, quote.bid if position.side is Side.BUY else quote.ask)

    def closed_trades(self, since: datetime) -> list[ClosedTrade]:
        self._require_connection()
        return [trade for trade in self._closed if trade.closed_at >= since]
