"""The pass checklist. A candidate passes only if every check passes.

 1. At least 100 out-of-sample trades (fewer is INCONCLUSIVE, not a fail).
 2. Gross wins at least 1.2 times gross losses, after costs.
 3. Still profitable with spread and slippage doubled.
 4. Profitable in at least 60% of the test windows.
 5. The neighbours of the most-chosen parameter set are profitable too.
 6. At least break-even with the best 5% of trades removed.
 7. Not a clear loser on the check pairs: at most one of them has gross
    wins below 0.9 times gross losses.
 8. Worst out-of-sample drawdown within 10% of a reference account. The
    live deposit is undecided, so the report also states the smallest
    account each result would fit in.

The thresholds were fixed before any result was seen.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from typing import Mapping, Sequence

from bot.backtest.engine import Trade
from bot.research.candidates import Candidate
from bot.research.walk import (
    Fold,
    ParamKey,
    Window,
    all_test_trades,
    key_of,
    max_drawdown,
    net,
    out_of_sample,
    profit_factor,
)

PASS, FAIL, INCONCLUSIVE = "PASS", "FAIL", "INCONCLUSIVE"

MIN_TRADES = 100
MIN_PROFIT_FACTOR = 1.2
MIN_WINDOW_SHARE = 0.60
BEST_SHARE_REMOVED = 0.05
CHECK_PAIR_FLOOR = 0.9
DRAWDOWN_SHARE = 0.10
# Account size check 8 is judged against, in USD: the demo balance.
REFERENCE_ACCOUNT = 200.0


@dataclass(frozen=True)
class Check:
    number: int
    name: str
    status: str
    detail: str


def _factor_text(value: float | None) -> str:
    return "no losing trades" if value is None else f"{value:.2f}"


def most_chosen(folds: Sequence[Fold]) -> ParamKey:
    return Counter(fold.params for fold in folds).most_common(1)[0][0]


def neighbours(candidate: Candidate, key: ParamKey) -> list[ParamKey]:
    """Grid entries one step away from `key` along exactly one parameter."""
    params = dict(key)
    found = []
    for name, values in candidate.axes.items():
        position = values.index(params[name])
        for step in (-1, 1):
            if 0 <= position + step < len(values):
                found.append(key_of({**params, name: values[position + step]}))
    return found


def run_checks(
    candidate: Candidate,
    windows: Sequence[Window],
    folds: Sequence[Fold],
    grid_trades: Mapping[ParamKey, Sequence[Trade]],
    stressed_trades: Sequence[Trade],
    check_pairs: Mapping[str, Sequence[Trade]],
    accounts: Mapping[str, float],
) -> list[Check]:
    trades = out_of_sample(folds)
    checks: list[Check] = []

    def add(number: int, name: str, passed: bool | None, detail: str) -> None:
        status = INCONCLUSIVE if passed is None else (PASS if passed else FAIL)
        checks.append(Check(number, name, status, detail))

    add(
        1,
        f"At least {MIN_TRADES} out-of-sample trades",
        True if len(trades) >= MIN_TRADES else None,
        f"{len(trades)} trades",
    )

    factor = profit_factor(trades)
    add(
        2,
        f"Gross wins at least {MIN_PROFIT_FACTOR} times gross losses",
        bool(trades) and (factor is None or factor >= MIN_PROFIT_FACTOR),
        f"{_factor_text(factor)}, net {net(trades):+.2f}" if trades else "no trades",
    )

    add(
        3,
        "Profitable with spread and slippage doubled",
        net(stressed_trades) > 0,
        f"net {net(stressed_trades):+.2f} over {len(stressed_trades)} trades",
    )

    good = sum(1 for fold in folds if fold.net > 0)
    add(
        4,
        f"Profitable in at least {MIN_WINDOW_SHARE:.0%} of test windows",
        bool(folds) and good / len(folds) >= MIN_WINDOW_SHARE,
        f"{good} of {len(folds)} windows",
    )

    if folds:
        chosen = most_chosen(folds)
        around = {
            key: net(all_test_trades(grid_trades[key], windows))
            for key in neighbours(candidate, chosen)
        }
        text = ", ".join(f"{dict(key)}: {value:+.2f}" for key, value in around.items())
        add(
            5,
            "Neighbouring parameter values also profitable",
            all(value > 0 for value in around.values()) if around else None,
            f"around {dict(chosen)} -> {text or 'no neighbours'}",
        )
    else:
        add(5, "Neighbouring parameter values also profitable", None, "no windows")

    removed = math.ceil(len(trades) * BEST_SHARE_REMOVED)
    rest = sorted(trades, key=lambda t: t.pnl, reverse=True)[removed:]
    add(
        6,
        f"Break-even without the best {BEST_SHARE_REMOVED:.0%} of trades",
        bool(trades) and net(rest) >= 0,
        f"net {net(rest):+.2f} after removing the best {removed}",
    )

    factors = {symbol: profit_factor(pair) for symbol, pair in check_pairs.items()}
    weak = [
        symbol
        for symbol, pair in check_pairs.items()
        if pair and factors[symbol] is not None and factors[symbol] < CHECK_PAIR_FLOOR
    ]
    text = ", ".join(
        f"{symbol} {_factor_text(factors[symbol]) if pair else 'no trades'} "
        f"(net {net(pair):+.2f}, {len(pair)} trades)"
        for symbol, pair in check_pairs.items()
    )
    add(7, "Not a clear loser on the check pairs", len(weak) <= 1 if check_pairs else None, text)

    worst = max_drawdown(trades)
    for name, balance in accounts.items():
        limit = balance * DRAWDOWN_SHARE
        add(
            8,
            f"Drawdown within {DRAWDOWN_SHARE:.0%} of the {name} account ({balance:.2f})",
            bool(trades) and worst <= limit,
            f"worst drawdown {worst:.2f} against a limit of {limit:.2f}; "
            f"smallest account this fits in: {worst / DRAWDOWN_SHARE:.2f}",
        )
    return checks


def verdict(checks: Sequence[Check]) -> str:
    """FAIL if any check fails, else INCONCLUSIVE if any is, else PASS."""
    statuses = {check.status for check in checks}
    if FAIL in statuses:
        return FAIL
    return INCONCLUSIVE if INCONCLUSIVE in statuses else PASS
