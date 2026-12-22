"""Inspect and clear risk halts. Needs no broker connection.

    python -m bot.tools.risk status
    python -m bot.tools.risk resume    # clear the drawdown halt

The daily halt clears itself at 5pm New York. The kill switch is the file
data/KILL: create it to stop trading and close everything, delete it to resume.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone

from bot.config import ConfigError, load_settings
from bot.execution import DRAWDOWN_HALT, EQUITY_PEAK, KILL_FILE, resume_after_drawdown
from bot.risk.calendar import trading_day_start
from bot.state import StateStore, data_dir


def cmd_status(store: StateStore, limits) -> None:
    now = datetime.now(timezone.utc)
    day_start = trading_day_start(now)
    trades = store.trades_since(day_start)
    losses = sum(1 for trade in trades if trade.net_pnl < 0)
    print(f"Trading day began {day_start:%Y-%m-%d %H:%M} UTC")
    print(f"Closed trades today: {len(trades)}, losing: {losses}")
    limit = limits.daily_max_losing_trades
    print(f"Daily halt (at {limit} losses): {'ON' if losses >= limit else 'off'}")
    peak = store.get(EQUITY_PEAK)
    print(f"Equity peak on record: {float(peak):.2f}" if peak else "Equity peak: none yet")
    halt = store.get(DRAWDOWN_HALT)
    if halt:
        info = json.loads(halt)
        print(
            f"Drawdown halt: ON since {info['at']} "
            f"(equity {info['equity']:.2f}, peak {info['peak']:.2f})"
        )
    else:
        print(f"Drawdown halt (at {limits.max_drawdown_pct:g}% below peak): off")
    print(f"Kill switch: {'ON' if (data_dir() / KILL_FILE).exists() else 'off'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Risk halts")
    parser.add_argument("command", choices=["status", "resume"])
    args = parser.parse_args(argv)
    try:
        limits = load_settings().risk
    except ConfigError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2
    store = StateStore(data_dir() / "state.sqlite")
    if args.command == "status":
        cmd_status(store, limits)
    elif resume_after_drawdown(store):
        print("Drawdown halt cleared. The equity peak restarts from the current equity.")
    else:
        print("No drawdown halt is active. Nothing was changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
