from dataclasses import replace
from datetime import datetime, timezone

import pytest

from bot.brokers.base import Approval, OrderRequest, Quote, Side
from bot.config import load_settings
from bot.risk.calendar import trading_day_start
from bot.risk.gate import GateState, RiskGate, RiskRejected

QUOTE = Quote("EURUSD", bid=1.1000, ask=1.1002)
CLEAR = GateState(open_symbols=(), losses_today=0, drawdown_halted=False, kill_switch=False)


@pytest.fixture
def gate(config_dir):
    return RiskGate(load_settings(env={}, config_dir=config_dir).risk)


def buy(**changes) -> OrderRequest:
    order = OrderRequest("EURUSD", Side.BUY, 0.01, 1.0960, "o-1")
    return replace(order, **changes)


def test_a_clean_order_is_approved_for_exactly_that_order(gate):
    order = buy()
    approval = gate.check(order, CLEAR, QUOTE)
    assert isinstance(approval, Approval)
    approval.require(order)
    with pytest.raises(Exception):
        approval.require(replace(order, lots=0.02))


def test_kill_switch_blocks(gate):
    with pytest.raises(RiskRejected, match="kill switch"):
        gate.check(buy(), replace(CLEAR, kill_switch=True), QUOTE)


def test_drawdown_halt_blocks(gate):
    with pytest.raises(RiskRejected, match="Drawdown halt"):
        gate.check(buy(), replace(CLEAR, drawdown_halted=True), QUOTE)


def test_third_losing_trade_halts_the_day(gate):
    gate.check(buy(), replace(CLEAR, losses_today=2), QUOTE)
    with pytest.raises(RiskRejected, match="Daily halt"):
        gate.check(buy(), replace(CLEAR, losses_today=3), QUOTE)


@pytest.mark.parametrize("lots", [0.02, 0.1, 0.009, 0.0])
def test_only_the_fixed_lot_is_allowed(gate, lots):
    with pytest.raises(RiskRejected, match="Lot size"):
        gate.check(buy(lots=lots), CLEAR, QUOTE)


def test_one_position_per_symbol(gate):
    with pytest.raises(RiskRejected, match="already open on EURUSD"):
        gate.check(buy(), replace(CLEAR, open_symbols=("EURUSD",)), QUOTE)


def test_two_positions_at_most(gate):
    state = replace(CLEAR, open_symbols=("GBPUSD",))
    gate.check(buy(), state, QUOTE)
    with pytest.raises(RiskRejected, match="positions are already open"):
        gate.check(buy(), replace(CLEAR, open_symbols=("GBPUSD", "USDJPY")), QUOTE)


@pytest.mark.parametrize("stop", [0.0, -1.0])
def test_stop_loss_is_required(gate, stop):
    with pytest.raises(RiskRejected, match="stop-loss is required"):
        gate.check(buy(stop_loss=stop), CLEAR, QUOTE)


def test_stop_loss_must_be_on_the_losing_side(gate):
    with pytest.raises(RiskRejected, match="wrong side"):
        gate.check(buy(stop_loss=1.1050), CLEAR, QUOTE)
    sell = OrderRequest("EURUSD", Side.SELL, 0.01, 1.0950, "o-2")
    with pytest.raises(RiskRejected, match="wrong side"):
        gate.check(sell, CLEAR, QUOTE)
    gate.check(replace(sell, stop_loss=1.1050), CLEAR, QUOTE)


def test_take_profit_must_be_on_the_winning_side(gate):
    gate.check(buy(take_profit=1.1080), CLEAR, QUOTE)
    with pytest.raises(RiskRejected, match="take-profit"):
        gate.check(buy(take_profit=1.0990), CLEAR, QUOTE)


def test_missing_order_id_and_wrong_quote_are_rejected(gate):
    with pytest.raises(RiskRejected, match="client order ID"):
        gate.check(buy(client_order_id=""), CLEAR, QUOTE)
    with pytest.raises(RiskRejected, match="No usable price"):
        gate.check(buy(), CLEAR, Quote("GBPUSD", 1.25, 1.2502))


# -- trading day ----------------------------------------------------------------


def utc(*args) -> datetime:
    return datetime(*args, tzinfo=timezone.utc)


def test_trading_day_starts_at_5pm_new_york_in_winter():
    # Winter: New York is UTC-5, so 5pm is 22:00 UTC.
    assert trading_day_start(utc(2026, 1, 14, 21, 59)) == utc(2026, 1, 13, 22, 0)
    assert trading_day_start(utc(2026, 1, 14, 22, 0)) == utc(2026, 1, 14, 22, 0)


def test_trading_day_follows_daylight_saving():
    # Summer: New York is UTC-4, so 5pm is 21:00 UTC.
    assert trading_day_start(utc(2026, 7, 15, 20, 59)) == utc(2026, 7, 14, 21, 0)
    assert trading_day_start(utc(2026, 7, 15, 21, 0)) == utc(2026, 7, 15, 21, 0)
