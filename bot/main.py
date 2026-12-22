"""Entry point: python -m bot.main [--once]

Loads settings, runs the mode guard, connects to the broker and reports the
account. Then, on every heartbeat, it reconciles with the broker, applies the
risk halts and the kill switch, and (in sandbox, if a strategy is configured)
feeds newly closed bars to the strategy.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime, timezone

from bot.alerts import Notifier, build_notifier
from bot.brokers import build_broker
from bot.brokers.base import BrokerError
from bot.config import ConfigError, load_settings
from bot.data.spreads import SpreadRecorder
from bot.execution import Executor, Snapshot
from bot.guard import ModeGuardError, preflight, verify_account
from bot.monitor import Monitor, token_expires_at
from bot.runner import StrategyRunner
from bot.shutdown import StopRequested, StopSignal
from bot.state import StateStore, data_dir
from bot.strategies import build_strategy
from bot.watchdog import Watchdog, build_watchdog


def setup_logging(mode: str) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format=f"%(asctime)s [{mode.upper()}] %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )


def _log_heartbeat(log: logging.Logger, snapshot: Snapshot) -> None:
    halts = [
        name
        for name, on in (
            ("daily halt", snapshot.daily_halted),
            ("drawdown halt", snapshot.drawdown_halted),
            ("kill switch", snapshot.kill_switch),
        )
        if on
    ]
    log.info(
        "heartbeat: open positions=%d equity=%.2f losses today=%d new orders=%s",
        len(snapshot.positions),
        snapshot.equity,
        snapshot.losses_today,
        "BLOCKED (" + ", ".join(halts) + ")" if halts else "allowed",
    )


def _record_spreads(broker, recorder: SpreadRecorder, symbols) -> None:
    """Save the current bid and ask of each symbol for cost measurement."""
    for symbol in symbols:
        try:
            quote = broker.get_quote(symbol)
        except BrokerError:
            continue  # no price right now, for example while the market is closed
        recorder.record(symbol, quote.bid, quote.ask, datetime.now(timezone.utc))


def run(once: bool = False, stop: StopSignal | None = None) -> int:
    try:
        settings = load_settings()
    except ConfigError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2

    setup_logging(settings.mode)
    log = logging.getLogger("bot")

    if stop is None:
        stop = StopSignal()
        stop.install()

    store = StateStore(data_dir() / "state.sqlite")
    # A one-off check (--once) sends nothing to the phone.
    monitor = Monitor(
        Notifier() if once else build_notifier(),
        store,
        settings.mode,
        token_expiry=(
            (lambda now: token_expires_at(store, os.environ, now))
            if settings.broker == "ctrader"
            else None
        ),
    )

    try:
        preflight(settings)
        broker = build_broker(settings)
        broker.connect()
        account = broker.account_info()
        verify_account(settings, account)
    except ModeGuardError as error:
        log.error("Mode guard: %s", error)
        monitor.stopped(f"did not start, mode guard: {error}")
        return 3
    except BrokerError as error:
        log.error("Broker: %s", error)
        monitor.stopped(f"did not start, broker: {error}")
        return 5

    log.info("=== p-forex started in %s mode ===", settings.mode.upper())
    log.info(
        "Broker=%s account=%s live=%s balance=%.2f %s",
        settings.broker,
        account.account_id,
        account.is_live,
        account.balance,
        account.currency,
    )
    log.info("Symbols=%s timeframes=%s", ",".join(settings.symbols), ",".join(settings.timeframes))

    executor = Executor(broker, store, settings.risk, data_dir(), notify=monitor.problem)
    log.info("Phone alerts: %s", "on" if not once and build_notifier().enabled else "off")

    runner = None
    if settings.is_live:
        log.info("Live mode: this version places no orders on live accounts.")
    elif not settings.strategy:
        log.info("No strategy is configured; nothing will be traded.")
    elif settings.broker == "paper":
        log.info("The paper broker has no price feed; the strategy loop is off.")
    else:
        runner = StrategyRunner(
            broker,
            executor,
            store,
            build_strategy(settings.strategy),
            settings.symbols,
            settings.timeframes[0],
            settings.risk,
        )
        log.info(
            "Strategy %s on %s bars; every order goes through the risk gate.",
            settings.strategy,
            settings.timeframes[0],
        )

    # Real quotes are recorded so the backtester's spread can be measured.
    recorder = SpreadRecorder(data_dir()) if settings.broker != "paper" else None

    # A one-off check (--once) must not look like a running bot.
    watchdog = Watchdog() if once else build_watchdog()
    log.info("Outside watchdog: %s", "on" if watchdog.enabled else "off")

    def beat() -> None:
        snapshot = executor.sync()
        _log_heartbeat(log, snapshot)
        # Reached only when the broker answered: tell the outside service.
        watchdog.ping()
        try:
            monitor.observe(snapshot)
        except Exception:  # reporting must never stop the bot
            log.exception("Monitor failed")

    try:
        beat()
        if once:
            return 0
        monitor.started(account.balance, account.currency)
        while True:
            # A stop request ends the wait at once; a step in progress finishes.
            with stop.waiting():
                broker.idle(settings.heartbeat_seconds)
            beat()
            if recorder is not None:
                _record_spreads(broker, recorder, settings.symbols)
            if runner is not None:
                runner.step()
    except StopRequested:
        log.info("Stop requested; shutting down.")
        monitor.stop_requested()
        broker.disconnect()
    except KeyboardInterrupt:
        log.info("Stopped by user.")
    except BrokerError as error:
        log.error("Broker: %s", error)
        monitor.stopped(f"broker: {error}")
        return 5
    except Exception as error:
        log.exception("Unexpected error")
        monitor.stopped(f"unexpected {type(error).__name__}: {error}")
        raise
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="p-forex bot")
    parser.add_argument(
        "--once",
        action="store_true",
        help="run the startup checks, print the account and exit",
    )
    args = parser.parse_args()
    sys.exit(run(once=args.once))


if __name__ == "__main__":
    main()
