"""The risk gate. Pure logic: it talks to no broker and stores nothing.

Given an order someone wants to send and the current state, it either
returns an Approval or raises RiskRejected with the reason. Closing a
position never needs the gate.
"""

from __future__ import annotations

from dataclasses import dataclass

from bot.brokers.base import Approval, OrderRequest, Quote, Side
from bot.config import RiskLimits


class RiskRejected(Exception):
    """Raised when an order breaks a risk limit. Nothing was sent."""


@dataclass(frozen=True)
class GateState:
    # Symbols of every position that is open or may be open (orders whose
    # outcome is still unknown count too). One entry per position.
    open_symbols: tuple[str, ...]
    losses_today: int
    drawdown_halted: bool
    kill_switch: bool


class RiskGate:
    def __init__(self, limits: RiskLimits) -> None:
        self._limits = limits

    def daily_halted(self, losses_today: int) -> bool:
        return losses_today >= self._limits.daily_max_losing_trades

    def check(self, order: OrderRequest, state: GateState, quote: Quote) -> Approval:
        limits = self._limits
        symbol = order.symbol.upper()

        if state.kill_switch:
            raise RiskRejected("The kill switch is on")
        if state.drawdown_halted:
            raise RiskRejected(
                f"Drawdown halt: equity fell {limits.max_drawdown_pct:g}% below its peak. "
                "Clear it with: python -m bot.tools.risk resume"
            )
        if self.daily_halted(state.losses_today):
            raise RiskRejected(
                f"Daily halt: {state.losses_today} losing trades today "
                f"(limit {limits.daily_max_losing_trades})"
            )

        if not order.client_order_id:
            raise RiskRejected("The order has no client order ID")
        if abs(order.lots - limits.fixed_lot) > 1e-9:
            raise RiskRejected(f"Lot size must be exactly {limits.fixed_lot:g}, got {order.lots:g}")

        if len(state.open_symbols) >= limits.max_open_positions:
            raise RiskRejected(
                f"{len(state.open_symbols)} positions are already open "
                f"(limit {limits.max_open_positions})"
            )
        on_symbol = sum(1 for name in state.open_symbols if name.upper() == symbol)
        if on_symbol >= limits.max_positions_per_symbol:
            raise RiskRejected(
                f"{on_symbol} position(s) already open on {symbol} "
                f"(limit {limits.max_positions_per_symbol})"
            )

        if quote.symbol.upper() != symbol or quote.bid <= 0 or quote.ask < quote.bid:
            raise RiskRejected(f"No usable price for {symbol}")
        buy = order.side is Side.BUY
        stop = order.stop_loss
        if limits.require_stop_loss and (stop is None or stop <= 0):
            raise RiskRejected("A stop-loss is required on every order")
        if stop and ((buy and stop >= quote.bid) or (not buy and stop <= quote.ask)):
            raise RiskRejected("The stop-loss is on the wrong side of the current price")
        target = order.take_profit
        if target is not None and (
            target <= 0 or (buy and target <= quote.ask) or (not buy and target >= quote.bid)
        ):
            raise RiskRejected("The take-profit is on the wrong side of the current price")

        return Approval(order=order)
