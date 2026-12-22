"""Measured trading costs next to the backtester's current numbers. Read-only.

    python -m bot.tools.costs                  # EURUSD
    python -m bot.tools.costs --symbol EURUSD --days 7
    python -m bot.tools.costs --offline        # spread and slippage only, no broker

Sources:
- spread: data/spread_SYMBOL.csv, written by the running bot every heartbeat
- commission and swap: the broker's symbol specification, and what the real
  fills of the last days were charged
- slippage: the bot's own orders (quoted price against fill price)

Demo fills and spreads can be better than live ones. Nothing here changes
bot/backtest/costs.py; that is edited by hand once the numbers are trusted.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone

from bot.backtest.costs import CostModel
from bot.brokers import build_broker
from bot.brokers.base import BrokerError, ClosedTrade, Side, SymbolCosts
from bot.config import ConfigError, load_settings
from bot.data.spreads import SpreadSample, load_spreads, spread_path, spread_stats, stats_by_hour
from bot.guard import ModeGuardError, preflight, verify_account
from bot.runner import pip_size
from bot.state import OrderRecord, StateStore, data_dir

# Fewer samples than this are reported but flagged as too few to rely on.
ENOUGH_SPREAD_SAMPLES = 5000  # about a trading week at one per minute would be 7,200
ENOUGH_FILLS = 30


def spread_report(samples: list[SpreadSample], pip: float) -> list[str]:
    overall = spread_stats(samples, pip)
    if overall is None:
        return ["  No samples yet. The running bot records one per heartbeat."]
    first, last = samples[0].time, samples[-1].time
    lines = [
        f"  {overall.count} samples from {first:%Y-%m-%d %H:%M} to {last:%Y-%m-%d %H:%M} UTC",
        f"  mean {overall.mean:.2f}  median {overall.median:.2f}  90% under {overall.p90:.2f}"
        f"  95% under {overall.p95:.2f}  highest {overall.highest:.2f}   (pips)",
    ]
    if overall.count < ENOUGH_SPREAD_SAMPLES:
        lines.append(
            f"  TOO FEW SAMPLES to rely on (under {ENOUGH_SPREAD_SAMPLES}); keep the bot running."
        )
    lines.append("  By hour (UTC):  hour  samples  mean  95% under")
    for hour, stats in stats_by_hour(samples, pip).items():
        lines.append(f"                  {hour:02d}    {stats.count:6d}  {stats.mean:5.2f}  {stats.p95:5.2f}")
    return lines


def slippage_pips(orders: list[OrderRecord], symbol: str, pip: float) -> list[float]:
    """Slippage of each filled order in pips. Positive means a worse fill."""
    result = []
    for order in orders:
        if order.symbol != symbol.upper():
            continue
        direction = 1 if order.side is Side.BUY else -1
        result.append((order.entry_price - order.quoted_price) * direction / pip)
    return result


def slippage_report(values: list[float]) -> list[str]:
    if not values:
        return ["  No fills with a recorded quote yet."]
    ordered = sorted(values)
    lines = [
        f"  {len(values)} fills: mean {sum(values) / len(values):+.2f}  "
        f"best {ordered[0]:+.2f}  worst {ordered[-1]:+.2f}   (pips, + is a worse fill)"
    ]
    if len(values) < ENOUGH_FILLS:
        lines.append(f"  TOO FEW FILLS to rely on (under {ENOUGH_FILLS}).")
    return lines


def commission_report(spec: SymbolCosts | None, trades: list[ClosedTrade]) -> list[str]:
    lines = []
    if spec is not None:
        lines.append(f"  Broker states: {spec.commission_note}")
        if spec.commission_per_lot is not None:
            lines.append(
                f"  That is about {spec.commission_per_lot:.2f} per 1.0 lot round trip "
                "at the current price."
            )
    charged = [t for t in trades if t.lots > 0]
    if charged:
        per_lot = [-t.commission / t.lots for t in charged]
        lines.append(
            f"  Charged on {len(charged)} real round trip(s): "
            f"{sum(per_lot) / len(per_lot):.2f} per 1.0 lot on average "
            f"(lowest {min(per_lot):.2f}, highest {max(per_lot):.2f})"
        )
        lines.append("  Small trades are rounded to the cent per side, so this can sit a little off.")
    elif spec is not None:
        lines.append("  No closed trades in the period to check it against.")
    return lines or ["  Not available offline."]


def swap_report(spec: SymbolCosts | None, trades: list[ClosedTrade]) -> list[str]:
    if spec is None:
        return ["  Not available offline."]
    if spec.swap_long_pips is None:
        return ["  The broker states swap as a percentage, not in pips; not converted here."]
    lines = [
        f"  Broker states: long {spec.swap_long_pips:+.2f}, short {spec.swap_short_pips:+.2f} "
        f"pips per night (negative is a cost); triple on {spec.triple_swap_day}"
    ]
    held = [t for t in trades if t.swap]
    if held:
        lines.append(f"  {len(held)} closed trade(s) in the period were charged or paid swap.")
    return lines


def _triple_day(model: CostModel) -> str:
    days = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
    day = model.triple_swap_weekday
    return "none" if day is None else days[day]


def model_report(model: CostModel) -> list[str]:
    return [
        f"  spread_pips        {model.spread_pips:g}",
        f"  slippage_pips      {model.slippage_pips:g}",
        f"  commission_per_lot {model.commission_per_lot:g}",
        f"  swap_long_pips     {model.swap_long_pips:g}",
        f"  swap_short_pips    {model.swap_short_pips:g}",
        f"  triple swap        {_triple_day(model)}",
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measured trading costs")
    parser.add_argument("--symbol", default="EURUSD")
    parser.add_argument("--days", type=int, default=7, help="how far back to read real fills")
    parser.add_argument("--offline", action="store_true", help="do not connect to the broker")
    args = parser.parse_args(argv)
    symbol = args.symbol.upper()
    if not 1 <= args.days <= 7:
        print("Error: --days must be between 1 and 7", file=sys.stderr)
        return 2

    spec, trades = None, []
    if not args.offline:
        try:
            settings = load_settings()
            preflight(settings)
            broker = build_broker(settings)
            if not hasattr(broker, "symbol_costs"):
                print("Error: this broker has no cost data; use --offline.", file=sys.stderr)
                return 1
            broker.connect()
            verify_account(settings, broker.account_info())
            spec = broker.symbol_costs(symbol)
            since = datetime.now(timezone.utc) - timedelta(days=args.days)
            trades = [t for t in broker.closed_trades(since) if t.symbol == symbol]
        except (ConfigError, ModeGuardError, BrokerError) as error:
            print(f"Error: {error}", file=sys.stderr)
            return 1

    pip = spec.pip_size if spec else pip_size(symbol)
    samples = load_spreads(spread_path(data_dir(), symbol))
    store = StateStore(data_dir() / "state.sqlite")

    print(f"Trading costs for {symbol}\n")
    print("Spread, from recorded quotes")
    print("\n".join(spread_report(samples, pip)))
    print("\nCommission")
    print("\n".join(commission_report(spec, trades)))
    print("\nOvernight swap")
    print("\n".join(swap_report(spec, trades)))
    print("\nSlippage, from the bot's own orders")
    print("\n".join(slippage_report(slippage_pips(store.filled_orders(), symbol, pip))))
    print("\nWhat the backtester uses now (bot/backtest/costs.py)")
    print("\n".join(model_report(CostModel())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
