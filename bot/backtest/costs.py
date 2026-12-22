"""Trading cost model used by the backtester.

Commission and overnight swap are the values the broker states for the demo
account (IC Markets Raw Spread, read with `python -m bot.tools.costs` in
November 2026). Spread and slippage are still PLACEHOLDERS: they are set on
the pessimistic side until about a week of recorded samples exists.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

UNITS_PER_LOT = 100_000
WEDNESDAY = 2  # datetime.weekday()


@dataclass(frozen=True)
class CostModel:
    # Size of one pip in price terms (0.0001 for EURUSD, 0.01 for JPY pairs)
    pip_size: float = 0.0001
    # Full bid/ask spread in pips. Half is paid on entry and half on exit.
    # PLACEHOLDER until measured.
    spread_pips: float = 1.0
    # Extra adverse movement on market and stop fills, in pips. PLACEHOLDER.
    slippage_pips: float = 0.2
    # Round-trip commission per 1.0 lot, in account currency. Measured:
    # 30 USD per 1,000,000 USD traded per side, about 6.70 on EURUSD.
    commission_per_lot: float = 6.70
    # Overnight financing per night in pips. Negative is a cost, positive is
    # paid to you. Measured on EURUSD.
    swap_long_pips: float = -0.80
    swap_short_pips: float = 0.13
    # The rollover on this weekday charges three nights (it covers the
    # weekend). None charges a single night every weekday.
    triple_swap_weekday: int | None = WEDNESDAY
    # True when the account currency is the pair's BASE currency (USDJPY on a
    # USD account). Profit is then earned in the quote currency and converted
    # at the exit price. False when it is the quote currency (EURUSD).
    account_is_base: bool = False
    # What the bars hold: "mid" (halfway between bid and ask) or "bid".
    # cTrader history is bid prices, so the ask is a full spread above it.
    price_basis: str = "mid"

    def __post_init__(self) -> None:
        if self.price_basis not in ("mid", "bid"):
            raise ValueError("price_basis must be 'mid' or 'bid'")
        if self.pip_size <= 0:
            raise ValueError("pip_size must be greater than 0")
        if self.spread_pips < 0 or self.slippage_pips < 0 or self.commission_per_lot < 0:
            raise ValueError("spread, slippage and commission cannot be negative")
        if self.triple_swap_weekday is not None and not 0 <= self.triple_swap_weekday <= 4:
            raise ValueError("triple_swap_weekday must be a weekday, 0 (Monday) to 4 (Friday)")

    @property
    def half_spread(self) -> float:
        return self.spread_pips * self.pip_size / 2

    @property
    def bid_offset(self) -> float:
        """Added to a bar price to get the bid."""
        return 0.0 if self.price_basis == "bid" else -self.half_spread

    @property
    def ask_offset(self) -> float:
        """Added to a bar price to get the ask."""
        return 2 * self.half_spread if self.price_basis == "bid" else self.half_spread

    @property
    def slippage(self) -> float:
        return self.slippage_pips * self.pip_size

    def stressed(self, factor: float = 2.0) -> "CostModel":
        """The same model with spread and slippage multiplied by `factor`."""
        return replace(
            self,
            spread_pips=self.spread_pips * factor,
            slippage_pips=self.slippage_pips * factor,
        )


ZERO_COST = CostModel(
    spread_pips=0.0,
    slippage_pips=0.0,
    commission_per_lot=0.0,
    swap_long_pips=0.0,
    swap_short_pips=0.0,
)
