"""Executor, reconciliation, halts and kill switch, against the paper broker."""

from datetime import datetime, timedelta, timezone

import pytest

from bot.brokers.base import Approval, BrokerError, OrderRejected, OrderRequest, Side
from bot.brokers.paper import PaperBroker
from bot.config import load_settings
from bot.execution import KILL_FILE, Executor, resume_after_drawdown
from bot.risk.gate import RiskRejected
from bot.state import CLOSED, FAILED, OPEN, PENDING, REJECTED, StateStore


class Clock:
    def __init__(self) -> None:
        # A Wednesday, mid-session
        self.now = datetime(2026, 1, 14, 12, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now += timedelta(**kwargs)


@pytest.fixture
def rig(config_dir, tmp_path):
    clock = Clock()
    broker = PaperBroker(starting_balance=100.0, clock=clock)
    broker.connect()
    broker.set_quote("EURUSD", bid=1.1000, ask=1.1002)
    broker.set_quote("GBPUSD", bid=1.2500, ask=1.2502)
    broker.set_quote("AUDUSD", bid=0.6500, ask=0.6502)
    store = StateStore(tmp_path / "state.sqlite")
    limits = load_settings(env={}, config_dir=config_dir).risk
    executor = Executor(broker, store, limits, tmp_path, clock=clock)
    return executor, broker, store, clock, tmp_path


def buy(order_id: str, symbol: str = "EURUSD", stop: float | None = None) -> OrderRequest:
    stops = {"EURUSD": 1.0960, "GBPUSD": 1.2460, "AUDUSD": 0.6460}
    return OrderRequest(symbol, Side.BUY, 0.01, stop or stops[symbol], order_id)


def lose_one(executor, broker, order_id: str) -> None:
    """Open a EURUSD buy and close it 10 pips lower."""
    position = executor.open(buy(order_id), "test")
    broker.set_quote("EURUSD", bid=1.0990, ask=1.0992)
    executor.close(position.position_id)
    broker.set_quote("EURUSD", bid=1.1000, ask=1.1002)


def test_open_writes_the_journal_and_reaches_the_broker(rig):
    executor, broker, store, *_ = rig
    position = executor.open(buy("o-1"), "test")
    assert [p.position_id for p in broker.positions()] == [position.position_id]
    record = store.get_order("o-1")
    assert record.status == OPEN and record.position_id == position.position_id
    assert record.source == "test" and record.entry_price == 1.1002


def test_same_order_id_never_opens_a_second_position(rig):
    executor, broker, store, *_ = rig
    first = executor.open(buy("o-1"), "test")
    assert executor.open(buy("o-1"), "test") == first
    assert len(broker.positions()) == 1
    executor.close(first.position_id)
    with pytest.raises(RiskRejected, match="already used"):
        executor.open(buy("o-1"), "test")
    assert broker.positions() == []


def test_gate_rejection_sends_nothing_and_journals_nothing(rig):
    executor, broker, store, *_ = rig
    executor.open(buy("o-1"), "test")
    with pytest.raises(RiskRejected, match="already open on EURUSD"):
        executor.open(buy("o-2"), "test")
    assert len(broker.positions()) == 1
    assert store.get_order("o-2") is None


def test_position_limit_counts_every_position(rig):
    executor, broker, *_ = rig
    executor.open(buy("o-1"), "test")
    executor.open(buy("o-2", "GBPUSD"), "test")
    with pytest.raises(RiskRejected, match="positions are already open"):
        executor.open(buy("o-3", "AUDUSD"), "test")
    assert len(broker.positions()) == 2


def test_a_position_opened_elsewhere_counts_toward_the_limits(rig):
    executor, broker, store, *_ = rig
    order = buy("by-hand")
    broker.place_market_order(order, _approve(order))
    with pytest.raises(RiskRejected, match="already open on EURUSD"):
        executor.open(buy("o-1"), "test")
    assert store.get_order("by-hand") is None


def _approve(order):
    return Approval(order=order)


def test_close_records_the_trade_and_is_allowed_during_a_halt(rig):
    executor, broker, store, clock, _ = rig
    position = executor.open(buy("o-1"), "test")
    store.set("drawdown_halt", "{}")
    broker.set_quote("EURUSD", bid=1.1042, ask=1.1044)
    trade = executor.close(position.position_id)
    assert trade.net_pnl == pytest.approx(4.0)
    assert store.get_order("o-1").status == CLOSED
    assert [t.net_pnl for t in store.trades_since(clock.now - timedelta(hours=1))] == [4.0]


def test_three_losing_trades_halt_the_day_until_rollover(rig):
    executor, broker, store, clock, _ = rig
    for number in range(3):
        lose_one(executor, broker, f"o-{number}")
    snapshot = executor.sync()
    assert snapshot.losses_today == 3 and snapshot.daily_halted
    with pytest.raises(RiskRejected, match="Daily halt"):
        executor.open(buy("o-3"), "test")

    # Still halted just before 5pm New York (22:00 UTC in January)...
    clock.now = datetime(2026, 1, 14, 21, 59, tzinfo=timezone.utc)
    with pytest.raises(RiskRejected, match="Daily halt"):
        executor.open(buy("o-4"), "test")
    # ...and clear after it.
    clock.now = datetime(2026, 1, 14, 22, 1, tzinfo=timezone.utc)
    assert executor.sync().daily_halted is False
    executor.open(buy("o-5"), "test")


def test_winning_trades_do_not_count_toward_the_daily_halt(rig):
    executor, broker, *_ = rig
    for number in range(4):
        position = executor.open(buy(f"o-{number}"), "test")
        broker.set_quote("EURUSD", bid=1.1010, ask=1.1012)
        executor.close(position.position_id)
        broker.set_quote("EURUSD", bid=1.1000, ask=1.1002)
    assert executor.sync().losses_today == 0


def test_stop_hit_at_the_broker_is_found_by_sync(rig):
    executor, broker, store, *_ = rig
    executor.open(buy("o-1"), "test")
    broker.set_quote("EURUSD", bid=1.0950, ask=1.0952)  # through the 1.0960 stop
    assert broker.positions() == []
    snapshot = executor.sync()
    assert snapshot.losses_today == 1
    assert store.get_order("o-1").status == CLOSED


def test_drawdown_halt_survives_a_restart_and_needs_a_manual_resume(rig):
    executor, broker, store, clock, tmp_path = rig
    assert executor.sync().equity_peak == 100.0
    # Bought 0.01 lot (1,000 units) at 1.1002 with a far stop.
    executor.open(buy("o-1", stop=0.9000), "test")
    broker.set_quote("EURUSD", bid=1.0903, ask=1.0905)  # open loss 9.90
    assert executor.sync().drawdown_halted is False
    broker.set_quote("EURUSD", bid=1.0895, ask=1.0897)  # open loss 10.70
    snapshot = executor.sync()
    assert snapshot.equity == pytest.approx(89.30)
    assert snapshot.drawdown_halted

    # Halted positions stay open; only new orders are blocked.
    assert len(broker.positions()) == 1
    with pytest.raises(RiskRejected, match="Drawdown halt"):
        executor.open(buy("o-2", "GBPUSD"), "test")

    # A new executor on the same state file (a restart) is still halted,
    # even after equity recovers.
    broker.set_quote("EURUSD", bid=1.1000, ask=1.1002)
    restarted = Executor(
        broker, StateStore(tmp_path / "state.sqlite"), executor._limits, tmp_path, clock=clock
    )
    assert restarted.sync().drawdown_halted
    assert resume_after_drawdown(store) is True
    snapshot = restarted.sync()
    assert snapshot.drawdown_halted is False
    assert snapshot.equity_peak == snapshot.equity
    assert resume_after_drawdown(store) is False


def test_drawdown_is_measured_from_the_peak(rig):
    executor, broker, store, *_ = rig
    position = executor.open(buy("o-1", stop=0.9000), "test")
    broker.set_quote("EURUSD", bid=1.1502, ask=1.1504)  # +50.00
    assert executor.sync().equity_peak == pytest.approx(150.0)
    broker.set_quote("EURUSD", bid=1.1353, ask=1.1355)  # equity 135.10, 9.9% down
    assert executor.sync().drawdown_halted is False
    broker.set_quote("EURUSD", bid=1.1351, ask=1.1353)  # equity 134.90, over 10% down
    assert executor.sync().drawdown_halted is True
    assert position.position_id in [p.position_id for p in broker.positions()]


def test_kill_switch_closes_everything_and_blocks_new_orders(rig):
    executor, broker, store, clock, tmp_path = rig
    executor.open(buy("o-1"), "test")
    by_hand = buy("by-hand", "GBPUSD")
    broker.place_market_order(by_hand, _approve(by_hand))
    (tmp_path / KILL_FILE).write_text("")

    snapshot = executor.sync()
    assert snapshot.kill_switch and snapshot.positions == ()
    assert broker.positions() == []
    assert store.get_order("o-1").status == CLOSED
    with pytest.raises(RiskRejected, match="kill switch"):
        executor.open(buy("o-2"), "test")

    (tmp_path / KILL_FILE).unlink()
    executor.open(buy("o-3"), "test")


class FlakyBroker(PaperBroker):
    """Fails an order in a chosen way."""

    mode = "ok"

    def place_market_order(self, order, approval):
        if self.mode == "reject":
            raise OrderRejected("not enough margin")
        if self.mode == "lost":
            raise BrokerError("timed out")
        position = super().place_market_order(order, approval)
        if self.mode == "filled-but-lost":
            raise BrokerError("timed out")
        return position


@pytest.fixture
def flaky(config_dir, tmp_path):
    clock = Clock()
    broker = FlakyBroker(starting_balance=100.0, clock=clock)
    broker.connect()
    broker.set_quote("EURUSD", bid=1.1000, ask=1.1002)
    broker.set_quote("GBPUSD", bid=1.2500, ask=1.2502)
    store = StateStore(tmp_path / "state.sqlite")
    limits = load_settings(env={}, config_dir=config_dir).risk
    return Executor(broker, store, limits, tmp_path, clock=clock), broker, store, clock


def test_broker_rejection_is_journaled(flaky):
    executor, broker, store, _ = flaky
    broker.mode = "reject"
    with pytest.raises(OrderRejected):
        executor.open(buy("o-1"), "test")
    assert store.get_order("o-1").status == REJECTED
    broker.mode = "ok"
    executor.open(buy("o-2"), "test")  # the symbol is free again


def test_order_that_filled_but_lost_its_reply_is_adopted_not_duplicated(flaky):
    executor, broker, store, _ = flaky
    broker.mode = "filled-but-lost"
    with pytest.raises(BrokerError):
        executor.open(buy("o-1"), "test")
    assert store.get_order("o-1").status == PENDING

    broker.mode = "ok"
    executor.sync()
    assert store.get_order("o-1").status == OPEN
    retry = executor.open(buy("o-1"), "test")  # a retry returns the same position
    assert len(broker.positions()) == 1 and retry.client_order_id == "o-1"


def test_order_with_unknown_outcome_blocks_its_symbol_until_settled(flaky):
    executor, broker, store, clock = flaky
    broker.mode = "lost"
    with pytest.raises(BrokerError):
        executor.open(buy("o-1"), "test")
    broker.mode = "ok"
    # Unknown outcome: it still counts as a possible position on EURUSD.
    with pytest.raises(RiskRejected, match="already open on EURUSD"):
        executor.open(buy("o-2"), "test")
    clock.advance(minutes=3)
    executor.sync()
    assert store.get_order("o-1").status == FAILED
    executor.open(buy("o-3"), "test")
    assert len(broker.positions()) == 1
