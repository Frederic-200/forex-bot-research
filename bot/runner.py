"""Feeds closed bars to a strategy and sends its actions to the executor.

A bar is acted on once, and only while it is fresh: if the bot was off when
a bar closed, that bar is skipped rather than traded late. Entries go through
the risk gate; exits are always allowed.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Callable, Sequence

from bot.brokers.base import Broker, BrokerError, OrderRejected, OrderRequest, Position, Side
from bot.config import RiskLimits
from bot.data.bars import Bar
from bot.execution import Executor
from bot.risk.gate import RiskRejected
from bot.state import OPEN, StateStore
from bot.strategies.base import Enter, Exit, OpenPosition, Strategy

BAR_LENGTH = {"H1": timedelta(hours=1), "H4": timedelta(hours=4)}
# A closed bar older than this is skipped instead of traded late.
FRESH_FOR = timedelta(minutes=5)

log = logging.getLogger("bot.runner")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def pip_size(symbol: str) -> float:
    return 0.01 if symbol.upper().endswith("JPY") else 0.0001


class StrategyRunner:
    def __init__(
        self,
        broker: Broker,
        executor: Executor,
        store: StateStore,
        strategy: Strategy,
        symbols: Sequence[str],
        timeframe: str,
        limits: RiskLimits,
        clock: Callable[[], datetime] = _utc_now,
        lookback_bars: int = 300,
    ) -> None:
        if timeframe not in BAR_LENGTH:
            raise ValueError(f"The strategy loop supports {sorted(BAR_LENGTH)}, not {timeframe}")
        self._broker = broker
        self._executor = executor
        self._store = store
        self._strategy = strategy
        self._symbols = tuple(symbols)
        self._timeframe = timeframe
        self._length = BAR_LENGTH[timeframe]
        self._limits = limits
        self._clock = clock
        self._lookback = lookback_bars

    def step(self) -> None:
        """Check each symbol for a newly closed bar and act on it."""
        for symbol in self._symbols:
            self._step_symbol(symbol, self._clock())

    def _key(self, symbol: str) -> str:
        return f"last_bar:{self._strategy.name}:{symbol}:{self._timeframe}"

    def _step_symbol(self, symbol: str, now: datetime) -> None:
        seen = self._store.get(self._key(symbol))
        if seen and datetime.fromisoformat(seen) + 2 * self._length > now:
            return  # the bar after the last one seen cannot have closed yet

        # Weekends are closed, so reach back further than the bars needed.
        start = now - self._length * self._lookback * 2
        bars = [
            bar
            for bar in self._broker.history(symbol, self._timeframe, start, now)
            if bar.time + self._length <= now
        ][-self._lookback :]
        if not bars or bars[-1].time.isoformat() == seen:
            return
        last = bars[-1]
        self._store.set(self._key(symbol), last.time.isoformat())
        if now - (last.time + self._length) > FRESH_FOR:
            log.info("%s: bar %s closed too long ago to act on", symbol, last.time.isoformat())
            return
        self._act(symbol, bars)

    def _own_position(self, symbol: str) -> tuple[Position, datetime] | None:
        """This strategy's open position on a symbol, with when it was opened."""
        by_id = {p.position_id: p for p in self._broker.positions()}
        for order in self._store.orders(OPEN):
            if order.source == self._strategy.name and order.symbol == symbol.upper():
                position = by_id.get(order.position_id or "")
                if position is not None:
                    return position, order.created_at
        return None

    def _act(self, symbol: str, bars: list[Bar]) -> None:
        own = self._own_position(symbol)
        seen_by_strategy = None
        if own is not None:
            position, opened_at = own
            seen_by_strategy = OpenPosition(
                side=position.side,
                entry_price=position.entry_price,
                stop_price=position.stop_loss,
                take_profit_price=position.take_profit or None,
                bars_held=sum(1 for bar in bars if bar.time + self._length > opened_at),
            )
        action = self._strategy.on_bar(bars, seen_by_strategy)

        try:
            if isinstance(action, Exit) and own is not None:
                self._executor.close(own[0].position_id)
            elif isinstance(action, Enter) and own is None:
                self._enter(symbol, action, bars[-1])
        except RiskRejected as reason:
            log.info("%s: entry blocked by the risk gate: %s", symbol, reason)
        except OrderRejected as reason:
            log.warning("%s: the broker refused the order: %s", symbol, reason)
        except BrokerError as error:
            log.error("%s: order problem: %s", symbol, error)

    def _enter(self, symbol: str, action: Enter, bar: Bar) -> None:
        if action.stop_pips <= 0:
            raise RiskRejected("The strategy gave no stop distance")
        quote = self._broker.get_quote(symbol)
        pip = pip_size(symbol)
        buy = action.side is Side.BUY
        entry = quote.ask if buy else quote.bid
        direction = 1 if buy else -1
        target = None
        if action.take_profit_pips:
            target = round(entry + direction * action.take_profit_pips * pip, 5)
        order = OrderRequest(
            symbol=symbol.upper(),
            side=action.side,
            lots=self._limits.fixed_lot,
            stop_loss=round(entry - direction * action.stop_pips * pip, 5),
            # One ID per strategy, symbol and bar: a retry cannot open a second position.
            client_order_id=(
                f"{self._strategy.name}-{symbol.upper()}-{self._timeframe}-{bar.time:%Y%m%d%H%M}"
            ),
            take_profit=target,
        )
        self._executor.open(order, source=self._strategy.name)
