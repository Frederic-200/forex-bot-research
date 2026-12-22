"""Manual orders through the risk gate. DEMO ONLY.

    python -m bot.tools.order status
    python -m bot.tools.order open --symbol EURUSD --side buy --stop-pips 20
    python -m bot.tools.order close --position-id 12345
    python -m bot.tools.order close --all

Every order placed here passes the same risk gate as the strategy loop and
counts toward the same limits. The tool refuses to run when MODE=live.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timezone

from bot.brokers import build_broker
from bot.brokers.base import BrokerError, OrderRequest, Side
from bot.config import ConfigError, load_settings
from bot.execution import Executor, Snapshot
from bot.guard import ModeGuardError, preflight, verify_account
from bot.risk.gate import RiskRejected
from bot.runner import pip_size
from bot.state import StateStore, data_dir

SOURCE = "manual"


def _print_status(snapshot: Snapshot, currency: str) -> None:
    print(f"Equity {snapshot.equity:.2f} {currency} (peak {snapshot.equity_peak:.2f})")
    print(f"Losing trades today: {snapshot.losses_today}")
    halts = [
        name
        for name, on in (
            ("daily halt", snapshot.daily_halted),
            ("drawdown halt", snapshot.drawdown_halted),
            ("kill switch", snapshot.kill_switch),
        )
        if on
    ]
    print("New orders: " + ("BLOCKED by " + ", ".join(halts) if halts else "allowed"))
    if not snapshot.positions:
        print("Open positions: none")
    for p in snapshot.positions:
        print(
            f"  position {p.position_id}: {p.side.value} {p.symbol} {p.lots:g} lot "
            f"at {p.entry_price:.5f}, stop {p.stop_loss:.5f}"
            + (f", target {p.take_profit:.5f}" if p.take_profit else "")
            + (f"  [{p.client_order_id}]" if p.client_order_id else "  [not opened by the bot]")
        )


def cmd_status(args, broker, executor, settings) -> None:
    _print_status(executor.sync(), broker.account_info().currency)


def cmd_open(args, broker, executor, settings) -> None:
    symbol = args.symbol.upper()
    side = Side(args.side)
    quote = broker.get_quote(symbol)
    pip = pip_size(symbol)
    direction = 1 if side is Side.BUY else -1
    entry = quote.ask if side is Side.BUY else quote.bid
    order = OrderRequest(
        symbol=symbol,
        side=side,
        lots=settings.risk.fixed_lot,
        stop_loss=round(entry - direction * args.stop_pips * pip, 5),
        client_order_id=args.id or f"manual-{datetime.now(timezone.utc):%Y%m%d%H%M%S}",
        take_profit=(
            round(entry + direction * args.target_pips * pip, 5) if args.target_pips else None
        ),
    )
    position = executor.open(order, source=SOURCE)
    print(
        f"Opened position {position.position_id}: {position.side.value} {position.symbol} "
        f"{position.lots:g} lot at {position.entry_price:.5f}, stop {position.stop_loss:.5f}"
    )


def cmd_close(args, broker, executor, settings) -> None:
    if args.all:
        ids = [p.position_id for p in broker.positions()]
        if not ids:
            print("No open positions.")
    else:
        ids = [args.position_id]
    for position_id in ids:
        trade = executor.close(position_id)
        print(f"Closed position {position_id} on {trade.symbol}: {trade.net_pnl:+.2f}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manual demo orders through the risk gate")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("status", help="show positions, equity and halts").set_defaults(
        run=cmd_status
    )

    opener = commands.add_parser("open", help="open one position at the fixed lot size")
    opener.add_argument("--symbol", default="EURUSD")
    opener.add_argument("--side", choices=["buy", "sell"], required=True)
    opener.add_argument("--stop-pips", type=float, required=True, help="stop-loss distance")
    opener.add_argument("--target-pips", type=float, help="optional take-profit distance")
    opener.add_argument("--id", help="client order ID (default: made from the time)")
    opener.set_defaults(run=cmd_open)

    closer = commands.add_parser("close", help="close a position")
    which = closer.add_mutually_exclusive_group(required=True)
    which.add_argument("--position-id")
    which.add_argument("--all", action="store_true")
    closer.set_defaults(run=cmd_close)

    args = parser.parse_args(argv)
    if getattr(args, "stop_pips", 1) <= 0:
        print("Error: --stop-pips must be greater than 0", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

    try:
        settings = load_settings()
        if settings.is_live:
            print("Error: this tool is for the demo account only (MODE=live).", file=sys.stderr)
            return 3
        preflight(settings)
        broker = build_broker(settings)
        broker.connect()
        verify_account(settings, broker.account_info())
        store = StateStore(data_dir() / "state.sqlite")
        executor = Executor(broker, store, settings.risk, data_dir())
        args.run(args, broker, executor, settings)
    except RiskRejected as reason:
        print(f"Blocked by the risk gate: {reason}", file=sys.stderr)
        return 4
    except (ConfigError, ModeGuardError, BrokerError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
