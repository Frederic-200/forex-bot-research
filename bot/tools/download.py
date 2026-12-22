"""Download historical bars from cTrader into a CSV for backtesting.

    python -m bot.tools.download --symbol EURUSD --timeframe H1 --days 730

Writes data/EURUSD_H1.csv by default. Uses the demo server unless MODE=live.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bot.brokers.base import BrokerError
from bot.brokers.ctrader import CTraderBroker
from bot.config import ConfigError, load_settings
from bot.data.bars import save_csv, validate
from bot.guard import ModeGuardError, preflight, verify_account


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download historical bars from cTrader")
    parser.add_argument("--symbol", default="EURUSD")
    parser.add_argument("--timeframe", default="H1")
    parser.add_argument("--days", type=int, default=365, help="how far back to go")
    parser.add_argument("--out", help="output CSV path (default data/SYMBOL_TIMEFRAME.csv)")
    args = parser.parse_args(argv)

    if args.days < 1:
        print("Error: --days must be at least 1", file=sys.stderr)
        return 2

    symbol, timeframe = args.symbol.upper(), args.timeframe.upper()
    out = Path(args.out or f"data/{symbol}_{timeframe}.csv")
    # Stop at the start of the current hour so no unfinished bar is saved.
    end = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(days=args.days)

    try:
        settings = load_settings()
        preflight(settings)
        broker = CTraderBroker(settings)
        broker.connect()
        verify_account(settings, broker.account_info())
        print(f"Downloading {symbol} {timeframe} from {start.date()} to {end.date()} ...")
        bars = broker.history(symbol, timeframe, start, end)
        validate(bars)
    except (ConfigError, ModeGuardError, BrokerError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    if not bars:
        print("No bars were returned for that range.", file=sys.stderr)
        return 1
    save_csv(bars, out)
    print(f"Saved {len(bars)} bars to {out} ({bars[0].time.date()} to {bars[-1].time.date()})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
