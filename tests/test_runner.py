"""Strategy loop: one action per fresh closed bar, entries through the gate."""

from datetime import datetime, timedelta, timezone

import pytest

from bot.brokers.base import Side
from bot.brokers.paper import PaperBroker
from bot.config import load_settings
from bot.data.bars import Bar
from bot.execution import KILL_FILE, Executor
from bot.runner import StrategyRunner, pip_size
from bot.state import StateStore
from bot.strategies.base import Enter, Exit, Strategy

START = datetime(2026, 1, 14, 0, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self) -> None:
        self.now = START + timedelta(hours=10, minutes=1)

    def __call__(self) -> datetime:
        return self.now


class FeedBroker(PaperBroker):
    """Paper broker with hourly bars from START up to the clock."""

    def history(self, symbol, timeframe, start, end):
        bars, opened = [], START
        while opened < end:
            if opened >= start:
                bars.append(Bar(opened, 1.1, 1.1, 1.1, 1.1))
            opened += timedelta(hours=1)
        return bars


class Scripted(Strategy):
    name = "scripted"

    def __init__(self) -> None:
        self.next_action = None
        self.calls = []

    def on_bar(self, history, position):
        self.calls.append((history[-1].time, position))
        return self.next_action


@pytest.fixture
def rig(config_dir, tmp_path):
    clock = Clock()
    broker = FeedBroker(starting_balance=100.0, clock=clock)
    broker.connect()
    broker.set_quote("EURUSD", bid=1.1000, ask=1.1002)
    store = StateStore(tmp_path / "state.sqlite")
    limits = load_settings(env={}, config_dir=config_dir).risk
    executor = Executor(broker, store, limits, tmp_path, clock=clock)
    strategy = Scripted()
    runner = StrategyRunner(broker, executor, store, strategy, ["EURUSD"], "H1", limits, clock)
    return runner, strategy, broker, store, clock, tmp_path


def test_pip_size():
    assert pip_size("EURUSD") == 0.0001
    assert pip_size("usdjpy") == 0.01


def test_strategy_sees_only_closed_bars_and_each_bar_once(rig):
    runner, strategy, _, _, clock, _ = rig
    runner.step()
    # At 10:01 the last closed bar opened at 09:00; the 10:00 bar is still forming.
    assert [time for time, _ in strategy.calls] == [START + timedelta(hours=9)]
    runner.step()
    clock.now += timedelta(minutes=30)
    runner.step()
    assert len(strategy.calls) == 1
    clock.now = START + timedelta(hours=11, minutes=1)
    runner.step()
    assert [time for time, _ in strategy.calls][-1] == START + timedelta(hours=10)


def test_enter_opens_one_position_with_the_stop_at_the_broker(rig):
    runner, strategy, broker, store, clock, _ = rig
    strategy.next_action = Enter(Side.BUY, stop_pips=40, take_profit_pips=80)
    runner.step()
    (position,) = broker.positions()
    assert position.side is Side.BUY and position.lots == 0.01
    assert position.stop_loss == pytest.approx(1.0962)  # 40 pips under the 1.1002 ask
    assert position.take_profit == pytest.approx(1.1082)
    assert position.client_order_id == "scripted-EURUSD-H1-202601140900"
    assert store.get_order(position.client_order_id).source == "scripted"

    # Next bar: the strategy is shown its position and asks to enter again;
    # nothing new is opened.
    clock.now = START + timedelta(hours=11, minutes=1)
    runner.step()
    seen = strategy.calls[-1][1]
    assert seen.side is Side.BUY and seen.stop_price == pytest.approx(1.0962)
    assert seen.bars_held == 1
    assert len(broker.positions()) == 1


def test_exit_closes_the_strategys_own_position(rig):
    runner, strategy, broker, _, clock, _ = rig
    strategy.next_action = Enter(Side.SELL, stop_pips=40)
    runner.step()
    assert len(broker.positions()) == 1
    strategy.next_action = Exit()
    clock.now = START + timedelta(hours=11, minutes=1)
    runner.step()
    assert broker.positions() == []


def test_a_stale_bar_is_skipped(rig):
    runner, strategy, broker, _, clock, _ = rig
    strategy.next_action = Enter(Side.BUY, stop_pips=40)
    clock.now = START + timedelta(hours=10, minutes=20)  # bar closed 20 minutes ago
    runner.step()
    assert strategy.calls == [] and broker.positions() == []


def test_entry_blocked_by_the_gate_does_not_stop_the_loop(rig):
    runner, strategy, broker, _, clock, tmp_path = rig
    (tmp_path / KILL_FILE).write_text("")
    strategy.next_action = Enter(Side.BUY, stop_pips=40)
    runner.step()
    assert broker.positions() == []
    (tmp_path / KILL_FILE).unlink()
    clock.now = START + timedelta(hours=11, minutes=1)
    runner.step()
    assert len(broker.positions()) == 1
