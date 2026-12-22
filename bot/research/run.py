"""Command line: python -m bot.research.run

Runs every research candidate through walk-forward testing on the trade
pair and the check pairs, prints the pass checklist for each, and appends
every variant tried to research/log.csv so nothing is quietly dropped.

    python -m bot.research.run --strategy donchian --timeframe H4
    python -m bot.research.run --reference-account 500

It reads CSV bars from the data directory (python -m bot.tools.download) and
never connects to a broker.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from bot.backtest.costs import CostModel
from bot.backtest.engine import Trade, run_backtest
from bot.data.bars import Bar, DataError, load_csv, resample, resample_daily
from bot.research.candidates import CANDIDATES, CHECK_SYMBOLS, SYMBOL_COSTS, TRADE_SYMBOL, Candidate
from bot.research.checklist import REFERENCE_ACCOUNT, Check, run_checks, verdict
from bot.research.walk import (
    Fold,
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

TIMEFRAME_HOURS = {"H1": 1, "H4": 4, "D1": 24}  # D1 is a trading day, 5 pm to 5 pm New York
LOG_COLUMNS = (
    "run_at", "strategy", "timeframe", "symbol", "kind", "params", "costs",
    "data_from", "data_to", "windows", "trades", "net", "profit_factor", "max_drawdown", "result",
)


def load_bars(directory: Path, symbol: str, timeframe: str) -> list[Bar]:
    bars = load_csv(directory / f"{symbol}_H1.csv")
    if timeframe == "D1":
        return resample_daily(bars)
    hours = TIMEFRAME_HOURS[timeframe]
    return resample(bars, hours) if hours > 1 else bars


def stressed_test_trades(
    bars: Sequence[Bar],
    candidate: Candidate,
    folds: Sequence[Fold],
    symbol: str,
    lots: float,
    cost: CostModel | None = None,
) -> list[Trade]:
    """The chosen parameters' test trades again, with spread and slippage doubled."""
    cost = cost or SYMBOL_COSTS[symbol].stressed()
    runs: dict[tuple, list[Trade]] = {}
    trades: list[Trade] = []
    for fold in folds:
        if fold.params not in runs:
            strategy = candidate.factory(**dict(fold.params), pip_size=cost.pip_size)
            runs[fold.params] = run_backtest(bars, strategy, cost, lots).trades
        trades.extend(test_trades(runs[fold.params], fold.window))
    return trades


class Log:
    def __init__(self, path: Path | None) -> None:
        self._path = path
        self._run_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def write(self, **row) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        new = not self._path.exists()
        with self._path.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=LOG_COLUMNS)
            if new:
                writer.writeheader()
            writer.writerow({"run_at": self._run_at, **row})

    def trades(self, trades: Sequence[Trade], **row) -> None:
        factor = profit_factor(trades)
        self.write(
            trades=len(trades),
            net=f"{net(trades):.2f}",
            profit_factor="" if factor is None else f"{factor:.3f}",
            max_drawdown=f"{max_drawdown(trades):.2f}",
            **row,
        )


def evaluate(
    candidate: Candidate,
    timeframe: str,
    data: dict[str, list[Bar]],
    accounts: dict[str, float],
    log: Log,
    lots: float = 0.01,
    train_days: int = 730,
    test_days: int = 182,
) -> tuple[list[Window], list[Fold], list[Check]]:
    main_bars = data[TRADE_SYMBOL]
    windows = make_windows(main_bars[0].time, main_bars[-1].time, train_days, test_days)
    if not windows:
        raise DataError("not enough history for one training and one test period")
    common = {
        "strategy": candidate.name,
        "timeframe": timeframe,
        "data_from": main_bars[0].time.date().isoformat(),
        "data_to": main_bars[-1].time.date().isoformat(),
        "windows": len(windows),
    }

    folds: list[Fold] = []
    grid_trades = {}
    pair_trades: dict[str, list[Trade]] = {}
    for symbol in (TRADE_SYMBOL, *CHECK_SYMBOLS):
        if symbol not in data:
            continue
        runs = run_grid(data[symbol], candidate, SYMBOL_COSTS[symbol], lots)
        for key, trades in runs.items():
            log.trades(
                all_test_trades(trades, windows),
                symbol=symbol, kind="fixed parameters", params=json.dumps(dict(key)),
                costs="normal", result="", **common,
            )
        walked = walk(runs, windows)
        if symbol == TRADE_SYMBOL:
            folds, grid_trades = walked, runs
        else:
            pair_trades[symbol] = out_of_sample(walked)
            log.trades(
                pair_trades[symbol], symbol=symbol, kind="walk-forward", params="chosen per window",
                costs="normal", result="", **common,
            )

    stressed = stressed_test_trades(main_bars, candidate, folds, TRADE_SYMBOL, lots)
    checks = run_checks(candidate, windows, folds, grid_trades, stressed, pair_trades, accounts)
    log.trades(
        stressed, symbol=TRADE_SYMBOL, kind="walk-forward", params="chosen per window",
        costs="spread and slippage doubled", result="", **common,
    )
    log.trades(
        out_of_sample(folds), symbol=TRADE_SYMBOL, kind="walk-forward",
        params="chosen per window", costs="normal", result=verdict(checks), **common,
    )
    return windows, folds, checks


def format_report(
    candidate: Candidate, timeframe: str, folds: Sequence[Fold], checks: Sequence[Check]
) -> str:
    trades = out_of_sample(folds)
    lines = [
        f"== {candidate.name} on {TRADE_SYMBOL} {timeframe}: {verdict(checks)} ==",
        f"Out-of-sample: {len(trades)} trades, net {net(trades):+.2f} USD at 0.01 lot, "
        f"worst drawdown {max_drawdown(trades):.2f}",
    ]
    for fold in folds:
        lines.append(
            f"  {fold.window.test_start.date()} to {fold.window.test_end.date()}: "
            f"{fold.net:+7.2f} ({len(fold.trades):3d} trades)  chosen {dict(fold.params)}"
        )
    for check in checks:
        lines.append(f"  [{check.status:>12}] {check.number}. {check.name}: {check.detail}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Walk-forward research with a pass checklist")
    parser.add_argument("--strategy", nargs="+", default=["all"], choices=["all", *CANDIDATES])
    parser.add_argument("--timeframe", nargs="+", default=["H1", "H4"], choices=list(TIMEFRAME_HOURS))
    parser.add_argument(
        "--reference-account",
        type=float,
        default=REFERENCE_ACCOUNT,
        help="account size in USD that check 8 is judged against",
    )
    parser.add_argument(
        "--live-account",
        type=float,
        default=None,
        help="also judge check 8 against this deposit in USD (undecided by default)",
    )
    parser.add_argument("--train-days", type=int, default=730)
    parser.add_argument("--test-days", type=int, default=182)
    parser.add_argument("--log", default="research/log.csv", help="CSV to append every variant to")
    parser.add_argument("--no-log", action="store_true")
    args = parser.parse_args(argv)

    names = list(CANDIDATES) if "all" in args.strategy else list(args.strategy)
    accounts = {"reference": args.reference_account}
    if args.live_account is not None:
        accounts["live"] = args.live_account
    log = Log(None if args.no_log else Path(args.log))
    directory = data_dir()
    results = []
    try:
        for timeframe in args.timeframe:
            data = {}
            for symbol in (TRADE_SYMBOL, *CHECK_SYMBOLS):
                path = directory / f"{symbol}_H1.csv"
                if symbol == TRADE_SYMBOL or path.is_file():
                    data[symbol] = load_bars(directory, symbol, timeframe)
            missing = [s for s in CHECK_SYMBOLS if s not in data]
            if missing:
                print(f"NOTE: no data for {', '.join(missing)}; check 7 uses the rest.")
            for name in names:
                if CANDIDATES[name].basket:
                    if timeframe == args.timeframe[0]:
                        print(f"NOTE: {name} is judged on four pairs; run python -m bot.research.basket.\n")
                    continue
                if timeframe not in CANDIDATES[name].timeframes:
                    print(f"NOTE: {name} does not run on {timeframe} bars; skipped.\n")
                    continue
                _, folds, checks = evaluate(
                    CANDIDATES[name], timeframe, data, accounts, log,
                    train_days=args.train_days, test_days=args.test_days,
                )
                print(format_report(CANDIDATES[name], timeframe, folds, checks) + "\n", flush=True)
                results.append((name, timeframe, verdict(checks)))
    except DataError as error:
        print(f"Data error: {error}", file=sys.stderr)
        return 2

    print("== Summary ==")
    for name, timeframe, outcome in results:
        print(f"  {name:10} {timeframe}: {outcome}")
    print(
        f"{len(results)} candidates were tested in this run; research/log.csv holds every "
        "run so far. The more that are tried, the likelier one passes by luck, so a pass "
        "here is a reason to test on demo, not proof."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
