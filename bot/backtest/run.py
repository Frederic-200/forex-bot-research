"""Command line: python -m bot.backtest.run --csv data/EURUSD_H1.csv

Runs the example moving-average strategy over a CSV of bars (or over
synthetic data with --synthetic) and prints a summary. With --walk-forward
it also tunes and scores the strategy fold by fold.
"""

from __future__ import annotations

import argparse
import sys

from bot.backtest.costs import CostModel
from bot.backtest.engine import run_backtest
from bot.backtest.metrics import format_summary, summarize
from bot.backtest.walkforward import walk_forward
from bot.data.bars import DataError, load_csv, resample
from bot.data.synthetic import random_walk
from bot.strategies.sma_cross import SmaCross


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backtest the example SMA strategy")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--csv", help="CSV of bars: time,open,high,low,close,volume")
    source.add_argument(
        "--synthetic",
        action="store_true",
        help="use a seeded random walk (plumbing check only, not market data)",
    )
    parser.add_argument("--resample-hours", type=int, default=0, help="e.g. 4 for H4 bars")
    parser.add_argument("--fast", type=int, default=20)
    parser.add_argument("--slow", type=int, default=50)
    parser.add_argument("--stop-pips", type=float, default=40.0)
    parser.add_argument("--lots", type=float, default=0.01)
    parser.add_argument("--balance", type=float, default=100.0)
    parser.add_argument("--spread-pips", type=float, default=1.0)
    parser.add_argument("--slippage-pips", type=float, default=0.2)
    parser.add_argument("--commission-per-lot", type=float, default=6.70)
    parser.add_argument("--pip-size", type=float, default=0.0001)
    parser.add_argument(
        "--bid-bars",
        action="store_true",
        help="the CSV holds bid prices (cTrader downloads), not mid prices",
    )
    parser.add_argument("--walk-forward", action="store_true")
    parser.add_argument("--folds", type=int, default=4)
    args = parser.parse_args(argv)

    try:
        bars = random_walk() if args.synthetic else load_csv(args.csv)
        if args.resample_hours:
            bars = resample(bars, args.resample_hours)
    except DataError as error:
        print(f"Data error: {error}", file=sys.stderr)
        return 2

    if not bars:
        print("Data error: no bars to test", file=sys.stderr)
        return 2

    cost = CostModel(
        pip_size=args.pip_size,
        spread_pips=args.spread_pips,
        slippage_pips=args.slippage_pips,
        commission_per_lot=args.commission_per_lot,
        price_basis="bid" if args.bid_bars else "mid",
    )
    if args.synthetic:
        print("NOTE: synthetic random-walk data. Results mean nothing about real markets.\n")
    print(f"Bars: {len(bars)}  from {bars[0].time.isoformat()} to {bars[-1].time.isoformat()}")

    strategy = SmaCross(fast=args.fast, slow=args.slow, stop_pips=args.stop_pips)
    result = run_backtest(bars, strategy, cost, args.lots, args.balance)
    print(format_summary(summarize(result), f"sma_cross {args.fast}/{args.slow}"))

    if args.walk_forward:
        grid = [
            {"fast": fast, "slow": slow, "stop_pips": args.stop_pips}
            for fast in (10, 20, 30)
            for slow in (50, 100)
        ]
        outcome = walk_forward(
            bars, SmaCross, grid, cost, args.lots, args.balance, n_folds=args.folds
        )
        print("\n== Walk-forward (only the test column counts as evidence) ==")
        for fold in outcome.folds:
            params = f"{fold.best_params['fast']}/{fold.best_params['slow']}"
            print(
                f"Fold {fold.index + 1}: best {params:>6}  "
                f"train {fold.train.net_profit:+8.2f}  "
                f"test {fold.test.net_profit:+8.2f} ({fold.test.trades} trades)"
            )
        print(
            f"Out-of-sample net: {outcome.out_of_sample_net:+.2f} over "
            f"{outcome.out_of_sample_trades} trades; "
            f"{outcome.profitable_folds}/{len(outcome.folds)} folds profitable"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
