"""Command line: python -m bot.research.basket

Walk-forward research for a rule traded on all four pairs at once (EURUSD,
GBPUSD, AUDUSD, USDJPY), judged on their pooled trades:

- each pair is backtested with its own costs (SYMBOL_COSTS);
- in each training period ONE parameter set is chosen for all four pairs,
  the one with the best combined training result;
- checks 1 to 6 and 8 are judged on the pooled out-of-sample trades;
- check 7 is applied to the four traded pairs: at most one of them may have
  gross wins below 0.9 times gross losses (same threshold as for check pairs).

    python -m bot.research.basket
    python -m bot.research.basket --no-log

Limit: the drawdown is measured on the pooled trades in closing order, so
open losses of positions held at the same time on different pairs are not
added together. The real worst losing run can be somewhat larger.

It reads CSV bars from the data directory and never connects to a broker.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Mapping, Sequence

from bot.backtest.engine import Trade
from bot.data.bars import Bar, DataError
from bot.research.candidates import CANDIDATES, CHECK_SYMBOLS, SYMBOL_COSTS, TRADE_SYMBOL, Candidate
from bot.research.checklist import REFERENCE_ACCOUNT, Check, run_checks, verdict
from bot.research.run import Log, load_bars, stressed_test_trades
from bot.research.walk import (
    Fold,
    ParamKey,
    Window,
    all_test_trades,
    make_windows,
    max_drawdown,
    net,
    out_of_sample,
    profit_factor,
    run_grid,
    test_trades,
    walk,
)
from bot.state import data_dir

PAIRS = (TRADE_SYMBOL, *CHECK_SYMBOLS)
BASKET_LABEL = "+".join(PAIRS)


def pool(per_pair: Mapping[str, Mapping[ParamKey, Sequence[Trade]]]) -> dict[ParamKey, list[Trade]]:
    """All pairs' trades for each parameter set, in closing order."""
    keys = next(iter(per_pair.values())).keys()
    return {
        key: sorted((t for runs in per_pair.values() for t in runs[key]), key=lambda t: t.exit_time)
        for key in keys
    }


def pair_test_trades(runs: Mapping[ParamKey, Sequence[Trade]], folds: Sequence[Fold]) -> list[Trade]:
    """One pair's test trades under the parameters the pooled walk chose."""
    trades = [t for fold in folds for t in test_trades(runs[fold.params], fold.window)]
    return sorted(trades, key=lambda t: t.exit_time)


def evaluate_basket(
    candidate: Candidate,
    data: Mapping[str, Sequence[Bar]],
    accounts: Mapping[str, float],
    log: Log,
    lots: float = 0.01,
    train_days: int = 730,
    test_days: int = 182,
) -> tuple[list[Window], list[Fold], list[Check], dict[str, list[Trade]]]:
    missing = [symbol for symbol in PAIRS if symbol not in data]
    if missing:
        raise DataError(f"no data for {', '.join(missing)}; the basket needs all four pairs")
    main_bars = data[TRADE_SYMBOL]
    windows = make_windows(main_bars[0].time, main_bars[-1].time, train_days, test_days)
    if not windows:
        raise DataError("not enough history for one training and one test period")
    common = {
        "strategy": candidate.name,
        "timeframe": "D1",
        "data_from": main_bars[0].time.date().isoformat(),
        "data_to": main_bars[-1].time.date().isoformat(),
        "windows": len(windows),
    }

    per_pair = {symbol: run_grid(data[symbol], candidate, SYMBOL_COSTS[symbol], lots) for symbol in PAIRS}
    for symbol, runs in per_pair.items():
        for key, trades in runs.items():
            log.trades(
                all_test_trades(trades, windows),
                symbol=symbol, kind="fixed parameters", params=json.dumps(dict(key)),
                costs="normal", result="", **common,
            )

    pooled = pool(per_pair)
    folds = walk(pooled, windows)
    by_pair = {symbol: pair_test_trades(runs, folds) for symbol, runs in per_pair.items()}
    for symbol, trades in by_pair.items():
        log.trades(
            trades, symbol=symbol, kind="walk-forward (basket)", params="chosen per window",
            costs="normal", result="", **common,
        )

    stressed = sorted(
        (
            t
            for symbol in PAIRS
            for t in stressed_test_trades(data[symbol], candidate, folds, symbol, lots)
        ),
        key=lambda t: t.exit_time,
    )
    checks = run_checks(candidate, windows, folds, pooled, stressed, by_pair, accounts)
    log.trades(
        stressed, symbol=BASKET_LABEL, kind="walk-forward", params="chosen per window",
        costs="spread and slippage doubled", result="", **common,
    )
    log.trades(
        out_of_sample(folds), symbol=BASKET_LABEL, kind="walk-forward",
        params="chosen per window", costs="normal", result=verdict(checks), **common,
    )
    return windows, folds, checks, by_pair


def format_report(
    candidate: Candidate,
    folds: Sequence[Fold],
    checks: Sequence[Check],
    by_pair: Mapping[str, Sequence[Trade]],
) -> str:
    trades = out_of_sample(folds)
    lines = [
        f"== {candidate.name} on {BASKET_LABEL} D1: {verdict(checks)} ==",
        f"Out-of-sample: {len(trades)} trades, net {net(trades):+.2f} USD at 0.01 lot per pair, "
        f"worst drawdown {max_drawdown(trades):.2f}",
    ]
    for symbol, pair in by_pair.items():
        factor = profit_factor(pair)
        lines.append(
            f"  {symbol}: {len(pair):3d} trades, net {net(pair):+8.2f}, wins/losses "
            f"{'n/a' if factor is None else f'{factor:.2f}'}"
        )
    for fold in folds:
        lines.append(
            f"  {fold.window.test_start.date()} to {fold.window.test_end.date()}: "
            f"{fold.net:+7.2f} ({len(fold.trades):3d} trades)  chosen {dict(fold.params)}"
        )
    for check in checks:
        name = check.name
        if check.number == 7:
            name = "Not a clear loser on the traded pairs (at most one under 0.9)"
        lines.append(f"  [{check.status:>12}] {check.number}. {name}: {check.detail}")
    lines.append(
        "Drawdown is measured on the pooled trades in closing order; open losses on different "
        "pairs at the same time are not added together, so the real figure can be larger."
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    basket = [name for name, candidate in CANDIDATES.items() if candidate.basket]
    parser = argparse.ArgumentParser(description="Walk-forward research on four pairs together")
    parser.add_argument("--strategy", nargs="+", default=basket, choices=basket)
    parser.add_argument("--reference-account", type=float, default=REFERENCE_ACCOUNT)
    parser.add_argument("--live-account", type=float, default=None)
    parser.add_argument("--train-days", type=int, default=730)
    parser.add_argument("--test-days", type=int, default=182)
    parser.add_argument("--log", default="research/log.csv", help="CSV to append every variant to")
    parser.add_argument("--no-log", action="store_true")
    args = parser.parse_args(argv)

    accounts = {"reference": args.reference_account}
    if args.live_account is not None:
        accounts["live"] = args.live_account
    log = Log(None if args.no_log else Path(args.log))
    directory = data_dir()
    try:
        data = {
            symbol: load_bars(directory, symbol, "D1")
            for symbol in PAIRS
            if (directory / f"{symbol}_H1.csv").is_file()
        }
        for name in args.strategy:
            candidate = CANDIDATES[name]
            _, folds, checks, by_pair = evaluate_basket(
                candidate, data, accounts, log,
                train_days=args.train_days, test_days=args.test_days,
            )
            print(format_report(candidate, folds, checks, by_pair) + "\n", flush=True)
    except DataError as error:
        print(f"Data error: {error}", file=sys.stderr)
        return 2
    print(
        "A pass here is a reason to test on demo, not proof. research/log.csv holds every run."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
