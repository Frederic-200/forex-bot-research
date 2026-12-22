import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from bot.brokers.base import ClosedTrade, OrderRequest, Side
from bot.config import ConfigError, load_settings
from bot.state import OPEN, PENDING, StateStore

NOW = datetime(2026, 1, 14, 12, 0, tzinfo=timezone.utc)
ORDER = OrderRequest("EURUSD", Side.BUY, 0.01, 1.0960, "o-1", take_profit=1.1080)


def test_journal_survives_reopening_the_file(tmp_path):
    path = tmp_path / "nested" / "state.sqlite"
    store = StateStore(path)
    store.record_intent(ORDER, "test", NOW)
    assert store.get_order("o-1").status == PENDING
    store.mark_open("o-1", "P1", 1.1002, NOW + timedelta(seconds=1))
    store.set("equity_peak", "123.45")
    store.close()

    reopened = StateStore(path)
    record = reopened.get_order("o-1")
    assert record.status == OPEN and record.position_id == "P1"
    assert record.side is Side.BUY and record.take_profit == 1.1080
    assert record.created_at == NOW
    assert reopened.order_for_position("P1").client_order_id == "o-1"
    assert reopened.get("equity_peak") == "123.45"
    reopened.delete("equity_peak")
    assert reopened.get("equity_peak") is None


def test_an_order_id_can_be_written_only_once(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    store.record_intent(ORDER, "test", NOW)
    with pytest.raises(sqlite3.IntegrityError):
        store.record_intent(replace(ORDER, lots=0.02), "test", NOW)


def test_a_closing_fill_is_counted_once(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    loss = ClosedTrade("D1", "P1", "EURUSD", NOW, -3.0)
    assert store.record_trade(loss) is True
    assert store.record_trade(loss) is False
    store.record_trade(ClosedTrade("D2", "P2", "EURUSD", NOW + timedelta(hours=1), 5.0))
    store.record_trade(ClosedTrade("D3", "P3", "EURUSD", NOW - timedelta(days=1), -1.0))
    assert store.losses_since(NOW) == 1
    assert store.losses_since(NOW - timedelta(days=2)) == 2
    assert [t.deal_id for t in store.trades_since(NOW)] == ["D1", "D2"]


def test_strategy_setting_is_validated(config_dir, tmp_path):
    for name in ("sandbox.yaml", "live.yaml", "risk.yaml"):
        (tmp_path / name).write_text((config_dir / name).read_text())
    sandbox = tmp_path / "sandbox.yaml"
    assert load_settings(env={}, config_dir=tmp_path).strategy in (None, "sma_cross")

    lines = [l for l in sandbox.read_text().splitlines() if not l.startswith("strategy:")]
    sandbox.write_text("\n".join(lines) + "\n")
    assert load_settings(env={}, config_dir=tmp_path).strategy is None
    sandbox.write_text("\n".join(lines) + "\nstrategy: martingale\n")
    with pytest.raises(ConfigError, match="strategy"):
        load_settings(env={}, config_dir=tmp_path)
    # The shipped live config names no strategy.
    assert load_settings(env={"MODE": "live"}, config_dir=config_dir).strategy is None
