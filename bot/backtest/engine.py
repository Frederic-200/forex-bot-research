"""Bar-by-bar backtest engine.

Rules, chosen to be conservative and free of look-ahead:

- A strategy decides at a bar's close. The decision executes at the NEXT
  bar's open. Nothing ever trades on a price it could not have seen.
- Buys fill at the ask and sells at the bid, plus slippage against you on
  market fills. With mid-price bars the ask and bid are half a spread either
  side of the bar price; with bid-price bars (`CostModel.price_basis`) the
  bid is the bar price and the ask is a full spread above it.
- A long is stopped when the bid reaches the stop; a short when the ask does.
- If a bar opens beyond the stop (a gap), the fill is at that open, which is
  worse than the stop price.
- If a bar touches both the stop and the take-profit, the stop is assumed to
  have been hit first.
- One position at a time. Profit and loss are earned in the quote currency.
  That is the account currency for EURUSD on a USD account; for a pair such
  as USDJPY (`CostModel.account_is_base`) it is converted at the exit price.
- Swap is charged at each weekday 5 pm New York rollover a position is held
  through. The rollover on `CostModel.triple_swap_weekday` counts as three
  nights, which covers the weekend.
- A position still open at the end of the data is closed at the last close.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Sequence

from bot.backtest.costs import UNITS_PER_LOT, CostModel
from bot.brokers.base import Side
from bot.data.bars import Bar, validate
from bot.risk.calendar import NEW_YORK, trading_day_start
from bot.strategies.base import Action, Enter, Exit, OpenPosition, Strategy


@dataclass(frozen=True)
class Trade:
    side: Side
    lots: float
    entry_time: datetime
    entry_price: float
    exit_time: datetime
    exit_price: float
    reason: str  # stop, gap_stop, take_profit, signal, end_of_data
    nights: int  # swap nights charged; a triple rollover counts as 3
    commission: float
    swap: float
    pnl: float  # net, after commission and swap
    # The trade's lowest unrealised result while it was open (zero or
    # negative, price move only). A winner can still have been deep under
    # water on the way.
    worst_open: float = 0.0


@dataclass
class BacktestResult:
    starting_balance: float
    trades: list[Trade] = field(default_factory=list)
    # Balance after each closed trade, starting with the opening balance
    equity: list[tuple[datetime | None, float]] = field(default_factory=list)

    @property
    def final_balance(self) -> float:
        return self.equity[-1][1] if self.equity else self.starting_balance


class _History(Sequence[Bar]):
    """Read-only view of the first `count` bars, without copying them.

    The strategy gets this instead of the full list, so it cannot see bars
    that have not closed yet.
    """

    __slots__ = ("_bars", "_count")

    def __init__(self, bars: Sequence[Bar], count: int) -> None:
        self._bars = bars
        self._count = count

    def __len__(self) -> int:
        return self._count

    def __getitem__(self, item):
        if isinstance(item, slice):
            start, stop, step = item.indices(self._count)
            return self._bars[start:stop:step]
        if item < 0:
            item += self._count
        if not 0 <= item < self._count:
            raise IndexError("bar index out of range")
        return self._bars[item]


@dataclass
class _Open:
    side: Side
    lots: float
    entry_time: datetime
    entry_price: float
    stop_price: float
    take_profit_price: float | None
    bars_held: int = 0
    nights: int = 0
    # Worst exit-side price seen while open (lowest bid for a long,
    # highest ask for a short). None until a bar has been lived through.
    worst_price: float | None = None


def swap_nights(earlier: datetime, later: datetime, triple_weekday: int | None) -> int:
    """Swap nights charged for holding a position from `earlier` to `later`.

    One for each weekday 5 pm New York rollover in (earlier, later], and three
    for the rollover on `triple_weekday`. Weekend rollovers charge nothing.
    """
    rollover, last = trading_day_start(earlier), trading_day_start(later)
    nights = 0
    while rollover < last:
        # The next 5 pm New York is 23 to 25 hours on; 30 hours lands inside it.
        rollover = trading_day_start(rollover + timedelta(hours=30))
        weekday = rollover.astimezone(NEW_YORK).weekday()
        if weekday < 5:
            nights += 3 if weekday == triple_weekday else 1
    return nights


def run_backtest(
    bars: Sequence[Bar],
    strategy: Strategy,
    cost: CostModel | None = None,
    lots: float = 0.01,
    starting_balance: float = 100.0,
) -> BacktestResult:
    if lots <= 0:
        raise ValueError("lots must be greater than 0")
    validate(bars)
    cost = cost or CostModel()
    slip, pip = cost.slippage, cost.pip_size
    to_bid, to_ask = cost.bid_offset, cost.ask_offset
    units = lots * UNITS_PER_LOT

    result = BacktestResult(starting_balance=starting_balance)
    result.equity.append((bars[0].time if bars else None, starting_balance))
    balance = starting_balance
    position: _Open | None = None
    pending: Action = None

    def close(pos: _Open, time: datetime, price: float, reason: str) -> None:
        nonlocal balance, position
        direction = 1 if pos.side is Side.BUY else -1
        # Price moves and swap are earned in the quote currency.
        to_account = 1 / price if cost.account_is_base else 1.0
        gross = (price - pos.entry_price) * direction * units * to_account
        commission = cost.commission_per_lot * pos.lots
        swap_pips = cost.swap_long_pips if pos.side is Side.BUY else cost.swap_short_pips
        swap = pos.nights * swap_pips * pip * units * to_account
        pnl = gross - commission + swap
        worst_price = price if pos.worst_price is None else pos.worst_price
        worst_move = (worst_price - pos.entry_price) * direction * units
        worst_open = min(
            0.0, gross, worst_move / worst_price if cost.account_is_base else worst_move
        )
        balance += pnl
        result.trades.append(
            Trade(
                side=pos.side,
                lots=pos.lots,
                entry_time=pos.entry_time,
                entry_price=pos.entry_price,
                exit_time=time,
                exit_price=price,
                reason=reason,
                nights=pos.nights,
                commission=commission,
                swap=swap,
                pnl=pnl,
                worst_open=worst_open,
            )
        )
        result.equity.append((time, balance))
        position = None

    for index, bar in enumerate(bars):
        opened_this_bar = False

        # Swap for every rollover passed since the previous bar.
        if position is not None and index > 0:
            position.nights += swap_nights(
                bars[index - 1].time, bar.time, cost.triple_swap_weekday
            )

        # 1. Execute the decision made at the previous bar's close.
        if isinstance(pending, Exit) and position is not None:
            price = (
                bar.open + to_bid - slip
                if position.side is Side.BUY
                else bar.open + to_ask + slip
            )
            close(position, bar.time, price, "signal")
        elif isinstance(pending, Enter) and position is None:
            if pending.stop_pips <= 0:
                raise ValueError("Enter.stop_pips must be greater than 0")
            if pending.side is Side.BUY:
                entry = bar.open + to_ask + slip
                stop = entry - pending.stop_pips * pip
                target = (
                    entry + pending.take_profit_pips * pip
                    if pending.take_profit_pips
                    else None
                )
            else:
                entry = bar.open + to_bid - slip
                stop = entry + pending.stop_pips * pip
                target = (
                    entry - pending.take_profit_pips * pip
                    if pending.take_profit_pips
                    else None
                )
            position = _Open(
                side=pending.side,
                lots=lots,
                entry_time=bar.time,
                entry_price=entry,
                stop_price=stop,
                take_profit_price=target,
            )
            opened_this_bar = True
        pending = None

        # 2. Check the stop and the take-profit inside this bar. Stop first.
        if position is not None:
            if position.side is Side.BUY:
                bid_open, bid_low, bid_high = bar.open + to_bid, bar.low + to_bid, bar.high + to_bid
                if not opened_this_bar and bid_open <= position.stop_price:
                    close(position, bar.time, bid_open - slip, "gap_stop")
                elif bid_low <= position.stop_price:
                    close(position, bar.time, position.stop_price - slip, "stop")
                else:
                    # Survived the bar's low: remember how far under water it went.
                    position.worst_price = min(position.worst_price or bid_low, bid_low)
                    if (
                        position.take_profit_price is not None
                        and bid_high >= position.take_profit_price
                    ):
                        close(position, bar.time, position.take_profit_price, "take_profit")
            else:
                ask_open, ask_low, ask_high = bar.open + to_ask, bar.low + to_ask, bar.high + to_ask
                if not opened_this_bar and ask_open >= position.stop_price:
                    close(position, bar.time, ask_open + slip, "gap_stop")
                elif ask_high >= position.stop_price:
                    close(position, bar.time, position.stop_price + slip, "stop")
                else:
                    position.worst_price = max(position.worst_price or ask_high, ask_high)
                    if (
                        position.take_profit_price is not None
                        and ask_low <= position.take_profit_price
                    ):
                        close(position, bar.time, position.take_profit_price, "take_profit")

        # 3. The bar has closed: ask the strategy what to do next.
        if position is not None:
            position.bars_held += 1
        view = (
            OpenPosition(
                side=position.side,
                entry_price=position.entry_price,
                stop_price=position.stop_price,
                take_profit_price=position.take_profit_price,
                bars_held=position.bars_held,
            )
            if position is not None
            else None
        )
        pending = strategy.on_bar(_History(bars, index + 1), view)

    # 4. Close anything still open at the last close.
    if position is not None and bars:
        last = bars[-1]
        price = last.close + to_bid if position.side is Side.BUY else last.close + to_ask
        close(position, last.time, price, "end_of_data")

    return result
