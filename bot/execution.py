"""Order execution. The only place that calls a broker's order methods.

Opening: sync with the broker, ask the risk gate, write the order to the
journal, send it, record the result. Closing is always allowed.

sync() is also the reconciliation step. It runs before every order and on
every heartbeat, and it is where the halts and the kill switch take effect.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from bot.brokers.base import (
    Broker,
    BrokerError,
    ClosedTrade,
    OrderRejected,
    OrderRequest,
    Position,
    Side,
)
from bot.config import RiskLimits
from bot.risk.calendar import trading_day_start
from bot.risk.gate import GateState, RiskGate, RiskRejected
from bot.state import CLOSED, FAILED, OPEN, PENDING, REJECTED, StateStore

KILL_FILE = "KILL"
EQUITY_PEAK = "equity_peak"
DRAWDOWN_HALT = "drawdown_halt"

# An order whose outcome is unknown is given this long to show up at the broker.
PENDING_GRACE = timedelta(seconds=120)
# How far back closed trades are looked up after the bot has been off.
MAX_LOOKBACK = timedelta(days=6)

log = logging.getLogger("bot.execution")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Snapshot:
    positions: tuple[Position, ...]
    equity: float
    equity_peak: float
    losses_today: int
    daily_halted: bool
    drawdown_halted: bool
    kill_switch: bool

    @property
    def blocked(self) -> bool:
        return self.daily_halted or self.drawdown_halted or self.kill_switch


class Executor:
    def __init__(
        self,
        broker: Broker,
        store: StateStore,
        limits: RiskLimits,
        data_dir: str | Path,
        clock: Callable[[], datetime] = _utc_now,
        notify: Callable[[str], None] | None = None,
    ) -> None:
        self._broker = broker
        self._store = store
        self._limits = limits
        self._gate = RiskGate(limits)
        self._kill_file = Path(data_dir) / KILL_FILE
        self._clock = clock
        self._reported_foreign: set[str] = set()
        # Called with a short text when an order or position needs a look.
        self._notify = notify

    def _problem(self, text: str) -> None:
        if self._notify is None:
            return
        try:
            self._notify(text)
        except Exception:  # an alert must never break order handling
            log.exception("Could not send an alert")

    # -- reconciliation -----------------------------------------------------

    def kill_switch_on(self) -> bool:
        return self._kill_file.exists()

    def sync(self) -> Snapshot:
        """Bring the journal in line with the broker and apply halts."""
        now = self._clock()
        day_start = trading_day_start(now)
        positions = self._broker.positions()

        self._resolve_pending(positions, now)
        self._collect_closed_trades(day_start, now)
        self._close_finished_orders(positions, now)
        self._report_foreign(positions)

        equity = self._broker.equity()
        peak = max(float(self._store.get(EQUITY_PEAK) or equity), equity)
        self._store.set(EQUITY_PEAK, repr(peak))
        halted = self._store.get(DRAWDOWN_HALT) is not None
        if not halted and equity <= peak * (1 - self._limits.max_drawdown_pct / 100):
            self._store.set(
                DRAWDOWN_HALT,
                json.dumps({"at": now.isoformat(), "equity": equity, "peak": peak}),
            )
            halted = True
            log.error(
                "DRAWDOWN HALT: equity %.2f is %.1f%% below its peak %.2f. No new orders "
                "until you run: python -m bot.tools.risk resume",
                equity,
                (1 - equity / peak) * 100,
                peak,
            )

        kill = self.kill_switch_on()
        if kill and positions:
            log.error("KILL SWITCH is on: closing %d open position(s)", len(positions))
            for position in positions:
                try:
                    self.close(position.position_id)
                except BrokerError as error:
                    log.error("Could not close position %s: %s", position.position_id, error)
                    self._problem(
                        f"Kill switch could not close a {position.symbol} position: {error}"
                    )
            positions = self._broker.positions()

        losses = self._store.losses_since(day_start)
        return Snapshot(
            positions=tuple(positions),
            equity=equity,
            equity_peak=peak,
            losses_today=losses,
            daily_halted=self._gate.daily_halted(losses),
            drawdown_halted=halted,
            kill_switch=kill,
        )

    def _resolve_pending(self, positions: list[Position], now: datetime) -> None:
        by_label = {p.client_order_id: p for p in positions if p.client_order_id}
        for order in self._store.orders(PENDING):
            position = by_label.get(order.client_order_id)
            if position is not None:
                self._store.mark_open(
                    order.client_order_id, position.position_id, position.entry_price, now
                )
                log.warning("Order %s was found open at the broker", order.client_order_id)
                self._problem(
                    f"An order on {order.symbol} whose reply was lost turned out to be open. "
                    "It is now tracked."
                )
            elif now - order.created_at > PENDING_GRACE:
                self._store.mark(
                    order.client_order_id, FAILED, now, "never appeared at the broker"
                )
                log.warning("Order %s never appeared at the broker", order.client_order_id)
                self._problem(f"An order on {order.symbol} never appeared at the broker.")

    def _collect_closed_trades(self, day_start: datetime, now: datetime) -> None:
        since = day_start
        for order in self._store.orders(OPEN):
            since = min(since, order.created_at)
        since = max(since, now - MAX_LOOKBACK)
        for trade in self._broker.closed_trades(since):
            if self._store.record_trade(trade):
                log.info(
                    "Closed trade on %s: %+.2f (position %s)",
                    trade.symbol,
                    trade.net_pnl,
                    trade.position_id,
                )

    def _close_finished_orders(self, positions: list[Position], now: datetime) -> None:
        open_ids = {p.position_id for p in positions}
        for order in self._store.orders(OPEN):
            if order.position_id not in open_ids:
                self._store.mark(order.client_order_id, CLOSED, now)

    def _report_foreign(self, positions: list[Position]) -> None:
        for position in positions:
            if position.position_id in self._reported_foreign:
                continue
            known = position.client_order_id and self._store.get_order(position.client_order_id)
            if not known:
                self._reported_foreign.add(position.position_id)
                log.warning(
                    "Position %s on %s was not opened by this bot. It counts toward the "
                    "position limits but the bot will not manage it.",
                    position.position_id,
                    position.symbol,
                )
                self._problem(
                    f"A {position.symbol} position is open that this bot did not open. "
                    "It counts toward the limits but is not managed."
                )

    # -- orders -------------------------------------------------------------

    def open(self, order: OrderRequest, source: str) -> Position:
        """Send one market order through the risk gate.

        Raises RiskRejected if a limit blocks it, OrderRejected if the broker
        refuses it, and BrokerError if the outcome is unknown (the next sync
        settles it).
        """
        snapshot = self.sync()

        earlier = self._store.get_order(order.client_order_id)
        if earlier is not None:
            if earlier.status == OPEN:
                for position in snapshot.positions:
                    if position.position_id == earlier.position_id:
                        return position
            raise RiskRejected(
                f"Order ID {order.client_order_id} was already used (status: {earlier.status})"
            )

        waiting = tuple(o.symbol for o in self._store.orders(PENDING))
        state = GateState(
            open_symbols=tuple(p.symbol for p in snapshot.positions) + waiting,
            losses_today=snapshot.losses_today,
            drawdown_halted=snapshot.drawdown_halted,
            kill_switch=snapshot.kill_switch,
        )
        quote = self._broker.get_quote(order.symbol)
        approval = self._gate.check(order, state, quote)

        quoted = quote.ask if order.side is Side.BUY else quote.bid
        self._store.record_intent(order, source, self._clock(), quoted_price=quoted)
        try:
            position = self._broker.place_market_order(order, approval)
        except OrderRejected as error:
            self._store.mark(order.client_order_id, REJECTED, self._clock(), str(error))
            self._problem(f"The broker refused a {order.symbol} order: {error}")
            raise
        except BrokerError as error:
            # Outcome unknown: the journal entry stays pending and still counts
            # as an open position until a sync finds or dismisses it.
            log.error("Order %s: outcome unknown (%s)", order.client_order_id, error)
            self._problem(f"A {order.symbol} order has an unknown outcome: {error}")
            raise
        self._store.mark_open(
            order.client_order_id, position.position_id, position.entry_price, self._clock()
        )
        log.info(
            "Opened %s %s %.2f lot at %.5f, stop %.5f (order %s, position %s)",
            position.side.value,
            position.symbol,
            position.lots,
            position.entry_price,
            position.stop_loss,
            order.client_order_id,
            position.position_id,
        )
        return position

    def close(self, position_id: str) -> ClosedTrade:
        """Close a position. Never blocked by the gate, a halt or the kill switch."""
        trade = self._broker.close_position(position_id)
        self._store.record_trade(trade)
        order = self._store.order_for_position(position_id)
        if order is not None:
            self._store.mark(order.client_order_id, CLOSED, self._clock())
        log.info("Closed position %s on %s: %+.2f", position_id, trade.symbol, trade.net_pnl)
        return trade

    # -- halts --------------------------------------------------------------

    def drawdown_halt(self) -> dict | None:
        raw = self._store.get(DRAWDOWN_HALT)
        return json.loads(raw) if raw else None


def resume_after_drawdown(store: StateStore) -> bool:
    """Clear the drawdown halt. The peak restarts from the next equity reading."""
    if store.get(DRAWDOWN_HALT) is None:
        return False
    store.delete(DRAWDOWN_HALT)
    store.delete(EQUITY_PEAK)
    return True
