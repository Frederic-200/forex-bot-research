"""Command line: python -m bot.research.sensitivity

How much do the research results depend on the spread and slippage
placeholders? Reruns every candidate's walk-forward on the trade pair at a
ladder of cost levels, from the current placeholders down to a best case,
and shows which checks still fail at each.

It answers one question before the real costs are measured: could cheaper
costs change any verdict? It is NOT a way to pick a cost level. The level
used for decisions is the measured one.

Check 7 (the check pairs) is left out here to keep the run short, so a
candidate that clears every other check at some level is only "worth a full
run at that level", not a pass.
"""

from __future__ import annotations

import argparse
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

from bot.backtest.costs import CostModel
from bot.data.bars import DataError
from bot.research.candidates import CANDIDATES, SYMBOL_COSTS, TRADE_SYMBOL
from bot.research.checklist import FAIL, INCONCLUSIVE, REFERENCE_ACCOUNT, run_checks
from bot.research.run import TIMEFRAME_HOURS, Log, load_bars, stressed_test_trades
from bot.research.walk import make_windows, max_drawdown, net, out_of_sample, profit_factor, run_grid, walk
from bot.state import data_dir

# (spread pips, slippage pips). The first is the current placeholder pair.
LEVELS: tuple[tuple[float, float], ...] = ((1.0, 0.2), (0.5, 0.2), (0.2, 0.2), (0.1, 0.2), (0.1, 0.0))
SKIPPED_CHECK = 7


@dataclass(frozen=True)
class LevelResult:
    strategy: str
    timeframe: str
    spread: float
    slippage: float
    trades: int
    net: float
    profit_factor: float | None
    max_drawdown: float
    good_windows: int
    windows: int
    failed: tuple[int, ...]  # check numbers that fail, without check 7
    inconclusive: tuple[int, ...]

    @property
    def clears_everything_tested(self) -> bool:
        return not self.failed and not self.inconclusive


def level_cost(spread: float, slippage: float) -> CostModel:
    return replace(SYMBOL_COSTS[TRADE_SYMBOL], spread_pips=spread, slippage_pips=slippage)


def evaluate_level(
    name: str,
    timeframe: str,
    spread: float,
    slippage: float,
    directory: str,
    accounts: tuple[tuple[str, float], ...],
    train_days: int = 730,
    test_days: int = 182,
) -> LevelResult:
    candidate = CANDIDATES[name]
    bars = load_bars(Path(directory), TRADE_SYMBOL, timeframe)
    windows = make_windows(bars[0].time, bars[-1].time, train_days, test_days)
    if not windows:
        raise DataError("not enough history for one training and one test period")
    cost = level_cost(spread, slippage)
    runs = run_grid(bars, candidate, cost)
    folds = walk(runs, windows)
    stressed = stressed_test_trades(bars, candidate, folds, TRADE_SYMBOL, 0.01, cost=cost.stressed())
    checks = [
        check
        for check in run_checks(candidate, windows, folds, runs, stressed, {}, dict(accounts))
        if check.number != SKIPPED_CHECK
    ]
    trades = out_of_sample(folds)
    return LevelResult(
        strategy=name,
        timeframe=timeframe,
        spread=spread,
        slippage=slippage,
        trades=len(trades),
        net=net(trades),
        profit_factor=profit_factor(trades),
        max_drawdown=max_drawdown(trades),
        good_windows=sum(1 for fold in folds if fold.net > 0),
        windows=len(folds),
        failed=tuple(sorted({c.number for c in checks if c.status == FAIL})),
        inconclusive=tuple(sorted({c.number for c in checks if c.status == INCONCLUSIVE})),
    )


def _run(task) -> LevelResult:
    return evaluate_level(*task)


def format_results(results: list[LevelResult]) -> str:
    lines = []
    keys = sorted({(r.timeframe, r.strategy) for r in results})
    for timeframe, strategy in keys:
        lines.append(f"== {strategy} on {TRADE_SYMBOL} {timeframe} ==")
        lines.append("  spread slip  trades      net  wins/losses  drawdown  windows  checks failing")
        for r in results:
            if (r.timeframe, r.strategy) != (timeframe, strategy):
                continue
            factor = " n/a" if r.profit_factor is None else f"{r.profit_factor:4.2f}"
            failing = ", ".join(str(n) for n in r.failed) or "none"
            if r.inconclusive:
                failing += f" (inconclusive: {', '.join(str(n) for n in r.inconclusive)})"
            lines.append(
                f"  {r.spread:6.1f} {r.slippage:4.1f}  {r.trades:6d} {r.net:+8.2f}  {factor:>11}"
                f"  {r.max_drawdown:8.2f}  {r.good_windows:3d}/{r.windows}  {failing}"
            )
        lines.append("")
    clear = [r for r in results if r.clears_everything_tested]
    lines.append("== Summary ==")
    if clear:
        lines.append("Cleared every check tested here (check 7 not run) at some cost level:")
        for r in clear:
            lines.append(f"  {r.strategy} {r.timeframe} at spread {r.spread}, slippage {r.slippage}")
        lines.append("Each needs a full research run at the MEASURED costs before it means anything.")
    else:
        lines.append(
            "No candidate clears the checks at any cost level tested, including the best case. "
            "Cheaper measured costs cannot change a verdict."
        )
    profitable = sorted({(r.strategy, r.timeframe) for r in results if r.net > 0})
    lines.append(
        "In profit at one or more levels (profit alone is not a pass): "
        + (", ".join(f"{s} {t}" for s, t in profitable) or "none")
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="How results depend on spread and slippage")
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
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--log", default="research/log.csv")
    parser.add_argument("--no-log", action="store_true")
    args = parser.parse_args(argv)

    names = list(CANDIDATES) if "all" in args.strategy else list(args.strategy)
    accounts = (("reference", args.reference_account),)
    if args.live_account is not None:
        accounts += (("live", args.live_account),)
    tasks = [
        (name, timeframe, spread, slippage, str(data_dir()), accounts, args.train_days, args.test_days)
        for timeframe in args.timeframe
        for name in names
        if timeframe in CANDIDATES[name].timeframes and not CANDIDATES[name].basket
        for spread, slippage in LEVELS
    ]
    try:
        if args.workers > 1:
            with ProcessPoolExecutor(max_workers=args.workers) as pool:
                results = list(pool.map(_run, tasks))
        else:
            results = [_run(task) for task in tasks]
    except DataError as error:
        print(f"Data error: {error}", file=sys.stderr)
        return 2

    log = Log(None if args.no_log else Path(args.log))
    for r in results:
        log.write(
            strategy=r.strategy, timeframe=r.timeframe, symbol=TRADE_SYMBOL, kind="cost sensitivity",
            params="chosen per window", costs=f"spread {r.spread} slippage {r.slippage}",
            data_from="", data_to="", windows=r.windows, trades=r.trades, net=f"{r.net:.2f}",
            profit_factor="" if r.profit_factor is None else f"{r.profit_factor:.3f}",
            max_drawdown=f"{r.max_drawdown:.2f}",
            result="failing: " + (" ".join(str(n) for n in r.failed) or "none") + " (check 7 not run)",
        )
    print(format_results(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
