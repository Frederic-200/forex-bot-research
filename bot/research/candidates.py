"""The rule sets under test, their parameter grids, and each pair's costs.

The grids were fixed before any result was seen. Changing one after looking
at results is a new experiment: say so in the research log.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from typing import Any, Callable, Mapping

from bot.backtest.costs import CostModel
from bot.strategies.base import Strategy
from bot.strategies.daily_breakout import DailyBreakout
from bot.strategies.daily_reversion import DailyReversion
from bot.strategies.donchian import DonchianBreakout
from bot.strategies.ma_trend import MaTrend
from bot.strategies.pullback import TrendPullback
from bot.strategies.regime_reversion import RegimeReversion
from bot.strategies.reversion import BandReversion, RsiReversion, TimedReversion
from bot.strategies.session import SessionRule

Params = Mapping[str, Any]


@dataclass(frozen=True)
class Candidate:
    name: str
    factory: Callable[..., Strategy]
    axes: Mapping[str, tuple]  # parameter name -> values, in order
    timeframes: tuple[str, ...] = ("H1", "H4")  # bar sizes the rule can run on
    # True: judged on all four pairs together (python -m bot.research.basket),
    # never on EURUSD alone.
    basket: bool = False

    @property
    def grid(self) -> list[dict[str, Any]]:
        names = list(self.axes)
        return [dict(zip(names, values)) for values in product(*self.axes.values())]


CANDIDATES: dict[str, Candidate] = {
    candidate.name: candidate
    for candidate in (
        Candidate("ma_trend", MaTrend, {"fast": (20, 50), "slow": (100, 200), "atr_mult": (2.0, 3.0)}),
        Candidate("donchian", DonchianBreakout, {"entry_len": (20, 55, 100), "atr_mult": (2.0, 3.0)}),
        Candidate(
            "pullback",
            TrendPullback,
            {"trend_len": (100, 200), "pull_len": (10, 20), "reward": (2.0, 3.0)},
        ),
        # Second round (mean reversion), added after all of the trend-following
        # candidates above had failed. These grids were also fixed before
        # their results were seen.
        Candidate(
            "band_reversion",
            BandReversion,
            {"length": (20, 50), "width": (2.0, 2.5), "atr_mult": (2.0, 3.0)},
        ),
        Candidate(
            "rsi_reversion",
            RsiReversion,
            {"length": (7, 14), "threshold": (20.0, 30.0), "atr_mult": (2.0, 3.0)},
        ),
        Candidate(
            "timed_reversion",
            TimedReversion,
            {"length": (20, 50), "width": (2.0, 2.5), "max_bars": (12, 24)},
        ),
        # Third round (combined signals), added after all of the above had
        # failed: band reversion, allowed only while the market is ranging.
        # This grid was also fixed before its results were seen.
        Candidate(
            "regime_reversion",
            RegimeReversion,
            {"length": (20, 50), "width": (2.0, 2.5), "trend_len": (50, 100), "max_er": (0.2, 0.3)},
        ),
        # Fourth round (from published research), added after all of the above
        # had failed: trade by the New York clock, after Breedon and Ranaldo
        # (2013) and Krohn, Mueller and Whelan (2024). Short from 02:00 or
        # 03:00 to 08:00, long from 09:00 (the US session) or 11:00 (after the
        # London fixing) to 16:00. This grid was also fixed before its results
        # were seen. Hourly bars only.
        Candidate(
            "session",
            SessionRule,
            {"short_start": (2, 3), "long_start": (9, 11), "atr_mult": (2.0, 3.0)},
            timeframes=("H1",),
        ),
        # Fifth round (daily bars), added after all of the above had failed:
        # bet against a sharp move of 3 or 5 days and leave within 3 or 5
        # days. Daily bars trade less often, so costs weigh less. This grid
        # was also fixed before its results were seen. Daily bars only.
        Candidate(
            "daily_reversion",
            DailyReversion,
            {"lookback": (3, 5), "threshold": (1.5, 2.0), "max_days": (3, 5)},
            timeframes=("D1",),
        ),
        # Sixth and last round (agreed limit), added after all of the above
        # had failed: daily breakout of the closing range, traded on all four
        # pairs at once and judged on their pooled trades, with one setting
        # chosen for all pairs per period. Check 7 is applied to the four
        # traded pairs. This grid was also fixed before its results were seen.
        Candidate(
            "daily_breakout",
            DailyBreakout,
            {"entry_len": (20, 55), "exit_frac": (0.25, 0.5), "atr_mult": (2.0, 3.0)},
            timeframes=("D1",),
            basket=True,
        ),
    )
}

TRADE_SYMBOL = "EURUSD"
CHECK_SYMBOLS = ("GBPUSD", "AUDUSD", "USDJPY")

# Commission and swap as the broker stated them on the demo account on
# 2026-11-11 (python -m bot.tools.costs --symbol X). Commission is 30 USD per
# 1,000,000 USD traded per side, shown here per lot at that day's price.
# EURUSD spread is measured: the mean of the quotes recorded from 11 to 25
# November 2026, rounded up to 0.1 pip (python -m bot.tools.costs). Slippage,
# and the spread of the other pairs, keep the CostModel placeholders.
# These are TODAY's rates applied to the whole history; swap in particular
# was different in earlier years. The downloaded bars are bid prices.
SYMBOL_COSTS: dict[str, CostModel] = {
    "EURUSD": CostModel(spread_pips=0.2, price_basis="bid"),
    "GBPUSD": CostModel(
        commission_per_lot=8.01, swap_long_pips=-0.39, swap_short_pips=-0.42, price_basis="bid"
    ),
    "AUDUSD": CostModel(
        commission_per_lot=4.13, swap_long_pips=0.10, swap_short_pips=-0.23, price_basis="bid"
    ),
    "USDJPY": CostModel(
        pip_size=0.01,
        commission_per_lot=6.00,
        swap_long_pips=0.82,
        swap_short_pips=-1.70,
        account_is_base=True,
        price_basis="bid",
    ),
}
