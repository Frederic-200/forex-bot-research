"""Phone alerts, the monitor that decides what to send, and the status page."""

import logging
from datetime import datetime, timedelta, timezone

import pytest

from bot import dashboard
from bot.alerts import Incoming, Notifier, TelegramNotifier, build_notifier
from bot.brokers.base import BrokerError, ClosedTrade, OrderRejected, OrderRequest, Position, Side
from bot.brokers.paper import PaperBroker
from bot.config import load_settings
from bot.execution import KILL_FILE, Executor, Snapshot
from bot.monitor import Monitor, redact, status_text
from bot.state import StateStore
from bot.tools import alert as alert_tool

TOKEN = "123456:SECRET-TOKEN"
NOW = datetime(2026, 1, 14, 12, 0, tzinfo=timezone.utc)  # a Wednesday


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


class FakeNotifier(Notifier):
    enabled = True
    chat_id = "42"

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.inbox: list[Incoming] = []
        self.offsets: list[int] = []

    def send(self, text: str) -> bool:
        self.sent.append(text)
        return True

    def incoming(self, offset: int) -> list[Incoming]:
        self.offsets.append(offset)
        waiting = [m for m in self.inbox if m.update_id >= offset]
        return waiting


def snap(**changes) -> Snapshot:
    values = dict(
        positions=(),
        equity=200.0,
        equity_peak=200.0,
        losses_today=0,
        daily_halted=False,
        drawdown_halted=False,
        kill_switch=False,
    )
    values.update(changes)
    return Snapshot(**values)


POSITION = Position("P1", "o-1", "EURUSD", Side.SELL, 0.01, 1.11653, 1.12054)


@pytest.fixture
def rig(tmp_path):
    notifier, clock = FakeNotifier(), Clock()
    store = StateStore(tmp_path / "state.sqlite")
    return Monitor(notifier, store, "sandbox", clock), notifier, store, clock


# -- the Telegram client ----------------------------------------------------------


def test_send_posts_to_the_bot_api():
    calls = []

    def post(url, payload, timeout):
        calls.append((url, payload))
        return {"ok": True, "result": {}}

    notifier = TelegramNotifier(TOKEN, 42, post=post)
    assert notifier.send("hello") is True
    url, payload = calls[0]
    assert url == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert payload["chat_id"] == "42" and payload["text"] == "hello"
    assert notifier.send("x" * 9000) and len(calls[1][1]["text"]) == 4000
    assert TOKEN not in repr(notifier)


def test_a_failed_send_never_raises_and_never_logs_the_token(caplog):
    def broken(url, payload, timeout):
        raise OSError(f"could not reach {url}")

    with caplog.at_level(logging.WARNING):
        assert TelegramNotifier(TOKEN, 42, post=broken).send("hello") is False
        assert TelegramNotifier(TOKEN, 42, post=lambda *a: {"ok": False}).send("hello") is False
    assert "failed" in caplog.text and "refused" in caplog.text
    assert TOKEN not in caplog.text and "SECRET" not in caplog.text


def test_incoming_messages_are_parsed():
    reply = {
        "ok": True,
        "result": [
            {"update_id": 7, "message": {"chat": {"id": 42}, "text": "/status"}},
            {"update_id": 8, "message": {"chat": {"id": 99}}},
            {"update_id": 9},
        ],
    }
    messages = TelegramNotifier(TOKEN, 42, post=lambda *a: reply).incoming(0)
    assert messages == [Incoming(7, "42", "/status"), Incoming(8, "99", ""), Incoming(9, "", "")]


def test_alerts_are_off_unless_both_values_are_set():
    assert build_notifier({}).enabled is False
    assert build_notifier({"TELEGRAM_BOT_TOKEN": TOKEN}).enabled is False
    assert build_notifier({"TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_CHAT_ID": " 42 "}).enabled
    assert Notifier().send("anything") is False


def test_the_setup_tool_reports_missing_settings(monkeypatch, capsys):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert alert_tool.main(["test"]) == 2
    assert alert_tool.main(["chat-id"]) == 2
    assert "TELEGRAM_BOT_TOKEN" in capsys.readouterr().err


# -- the monitor ------------------------------------------------------------------


def test_a_halt_is_reported_once_when_it_switches_on(rig):
    monitor, notifier, store, clock = rig
    monitor.observe(snap())
    assert notifier.sent == []
    monitor.observe(snap(daily_halted=True, losses_today=3))
    monitor.observe(snap(daily_halted=True, losses_today=3))
    assert len(notifier.sent) == 1
    assert notifier.sent[0].startswith("[SANDBOX] DAILY HALT: 3 losing trades")
    # A restart (a new monitor on the same state file) does not repeat it.
    Monitor(notifier, store, "sandbox", clock).observe(snap(daily_halted=True, losses_today=3))
    assert len(notifier.sent) == 1
    # It clears silently at the next trading day; the summary covers that.
    monitor.observe(snap())
    assert len(notifier.sent) == 1


def test_drawdown_halt_and_kill_switch_report_on_and_off(rig):
    monitor, notifier, *_ = rig
    monitor.observe(snap(drawdown_halted=True, equity=179.0))
    monitor.observe(snap(drawdown_halted=True, equity=179.0, kill_switch=True))
    monitor.observe(snap())
    texts = "\n".join(notifier.sent)
    assert "DRAWDOWN HALT: equity 179.00 against a peak of 200.00" in texts
    assert "KILL SWITCH is on" in texts
    assert "Drawdown halt cleared" in texts and "Kill switch is off" in texts
    assert len(notifier.sent) == 4


def test_the_same_alert_is_not_repeated_within_the_throttle(rig):
    monitor, notifier, _, clock = rig
    monitor.stopped("broker: connection lost")
    monitor.stopped("broker: connection lost")
    monitor.started(200.0, "USD")
    assert len(notifier.sent) == 2
    clock.now += timedelta(minutes=31)
    monitor.stopped("broker: connection lost")
    assert len(notifier.sent) == 3
    assert notifier.sent[0] == "[SANDBOX] BOT STOPPED: broker: connection lost"


def test_account_and_position_numbers_are_kept_out_of_messages(rig):
    monitor, notifier, *_ = rig
    assert redact("account 12345678 refused") == "account [number] refused"
    assert redact("stop at 1.12054, 40 pips") == "stop at 1.12054, 40 pips"
    monitor.problem("Position 987654321 has no stop")
    monitor.problem("Position 987654321 has no stop")
    assert notifier.sent == ["[SANDBOX] PROBLEM: Position [number] has no stop"]


def test_one_summary_is_sent_when_the_trading_day_rolls_over(rig):
    monitor, notifier, store, clock = rig
    monitor.observe(snap())  # first run: nothing to summarise
    store.record_trade(ClosedTrade("D1", "P1", "EURUSD", NOW + timedelta(hours=1), -0.08))
    store.record_trade(ClosedTrade("D2", "P2", "EURUSD", NOW + timedelta(hours=2), 0.30))
    clock.now = datetime(2026, 1, 14, 21, 59, tzinfo=timezone.utc)
    monitor.observe(snap())
    assert notifier.sent == []
    # 5pm New York is 22:00 UTC in January.
    clock.now = datetime(2026, 1, 14, 22, 1, tzinfo=timezone.utc)
    store.record_trade(ClosedTrade("D3", "P3", "EURUSD", clock.now, -5.0))  # next day's trade
    monitor.observe(snap(equity=200.22, equity_peak=200.39, positions=(POSITION,)))
    monitor.observe(snap(equity=200.22, equity_peak=200.39, positions=(POSITION,)))
    (summary,) = notifier.sent
    assert "Daily summary, trading day ended 14 Jan 22:00 UTC" in summary
    assert "Closed trades: 2 (1 won, 1 lost), net +0.22" in summary
    assert "Equity 200.22 (peak 200.39)" in summary and "Open positions: 1" in summary
    assert "New orders: allowed" in summary


def test_status_is_answered_only_for_the_owners_chat(rig):
    monitor, notifier, *_ = rig
    notifier.inbox = [Incoming(5, "42", "/status")]
    monitor.observe(snap())  # messages waiting before the first run are skipped
    assert notifier.sent == []
    notifier.inbox += [Incoming(6, "999", "/status"), Incoming(7, "42", "hello")]
    monitor.observe(snap())
    assert notifier.sent == [] and notifier.offsets[-1] == 6
    notifier.inbox.append(Incoming(8, "42", " /Status please"))
    monitor.observe(snap(positions=(POSITION,), losses_today=2))
    (reply,) = notifier.sent
    assert reply.startswith("[SANDBOX] Status\nEquity 200.00")
    assert "sell EURUSD 0.01 lot at 1.11653, stop 1.12054" in reply
    monitor.observe(snap())
    assert len(notifier.sent) == 1 and notifier.offsets[-1] == 9


def test_status_text_names_the_halts():
    text = status_text(snap(daily_halted=True, kill_switch=True, losses_today=3))
    assert "New orders: BLOCKED (daily halt, kill switch)" in text


def test_nothing_is_polled_or_sent_when_alerts_are_off(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    monitor = Monitor(Notifier(), store, "sandbox", Clock())
    monitor.observe(snap(drawdown_halted=True))
    monitor.problem("something")
    assert store.get("telegram_offset") is None
    assert store.get("last_snapshot") is not None


# -- the executor's hook ----------------------------------------------------------


class FlakyBroker(PaperBroker):
    mode = "ok"

    def place_market_order(self, order, approval):
        if self.mode == "reject":
            raise OrderRejected("not enough margin")
        if self.mode == "lost":
            raise BrokerError("timed out")
        return super().place_market_order(order, approval)


def test_the_executor_reports_order_problems_and_survives_a_broken_hook(config_dir, tmp_path):
    clock, problems = Clock(), []
    broker = FlakyBroker(starting_balance=100.0, clock=clock)
    broker.connect()
    broker.set_quote("EURUSD", bid=1.1000, ask=1.1002)
    store = StateStore(tmp_path / "state.sqlite")
    limits = load_settings(env={}, config_dir=config_dir).risk
    executor = Executor(broker, store, limits, tmp_path, clock=clock, notify=problems.append)

    broker.mode = "reject"
    with pytest.raises(OrderRejected):
        executor.open(OrderRequest("EURUSD", Side.BUY, 0.01, 1.0960, "o-1"), "test")
    assert problems == ["The broker refused a EURUSD order: not enough margin"]

    broker.mode = "lost"
    with pytest.raises(BrokerError):
        executor.open(OrderRequest("EURUSD", Side.BUY, 0.01, 1.0960, "o-2"), "test")
    clock.now += timedelta(minutes=3)
    executor.sync()
    assert "unknown outcome" in problems[1] and "never appeared" in problems[2]

    def broken(text):
        raise RuntimeError("telegram down")

    quiet = Executor(broker, store, limits, tmp_path, clock=clock, notify=broken)
    broker.mode = "reject"
    with pytest.raises(OrderRejected):
        quiet.open(OrderRequest("EURUSD", Side.BUY, 0.01, 1.0960, "o-3"), "test")


# -- the status page --------------------------------------------------------------


def test_the_page_shows_the_last_heartbeat_positions_trades_and_orders(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    monitor = Monitor(Notifier(), store, "sandbox", Clock())
    monitor.observe(snap(positions=(POSITION,), losses_today=2, equity=199.65, equity_peak=200.39))
    store.record_trade(ClosedTrade("D1", "P0", "EURUSD", NOW, -0.08))
    store.record_intent(OrderRequest("EURUSD", Side.SELL, 0.01, 1.12054, "o-1"), "sma_cross", NOW)
    store.mark_open("o-1", "P1", 1.11653, NOW)
    store.close()

    state = dashboard.read_state(tmp_path)
    html = dashboard.render(state, NOW + timedelta(minutes=1), ["EURUSD: 10 samples"])
    for expected in ("SANDBOX", "199.65", "200.39", "allowed", "1.11653", "1.12054",
                     "-0.08", "sma_cross", "EURUSD: 10 samples"):
        assert expected in html
    assert "may be stopped" not in html
    assert dashboard.page(tmp_path).startswith("<!doctype html>")


def test_the_page_warns_when_the_bot_has_gone_quiet_or_is_halted(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    Monitor(Notifier(), store, "sandbox", Clock()).observe(snap(drawdown_halted=True))
    store.close()
    (tmp_path / KILL_FILE).write_text("")
    html = dashboard.render(dashboard.read_state(tmp_path), NOW + timedelta(minutes=17))
    assert "last reported 17 minutes ago" in html
    assert "BLOCKED (drawdown halt)" in html and "kill switch file is present" in html


def test_the_page_never_writes_and_escapes_what_it_shows(tmp_path):
    assert "has not run" in dashboard.render(dashboard.read_state(tmp_path), NOW)
    assert not (tmp_path / "state.sqlite").exists()

    store = StateStore(tmp_path / "state.sqlite")
    order = OrderRequest("EURUSD", Side.BUY, 0.01, 1.09, "o-1")
    store.record_intent(order, "<script>alert(1)</script>", NOW)
    store.close()
    before = (tmp_path / "state.sqlite").read_bytes()
    html = dashboard.render(dashboard.read_state(tmp_path), NOW)
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "No heartbeat recorded yet" in html
    assert (tmp_path / "state.sqlite").read_bytes() == before
# -- broker token expiry ----------------------------------------------------------


def test_token_expiry_is_estimated_from_when_the_token_was_first_seen(tmp_path):
    from bot.monitor import token_expires_at, token_line

    store = StateStore(tmp_path / "state.sqlite")
    env = {"CTRADER_ACCESS_TOKEN": "secret-access-token"}
    assert token_expires_at(store, env, NOW) == NOW + timedelta(days=30)
    # Later readings keep the first date; the token itself is never stored.
    assert token_expires_at(store, env, NOW + timedelta(days=9)) == NOW + timedelta(days=30)
    assert "secret-access-token" not in store.get("token_seen")
    # A renewed token starts a new 30 days.
    later = NOW + timedelta(days=25)
    assert token_expires_at(store, {"CTRADER_ACCESS_TOKEN": "new"}, later) == later + timedelta(days=30)
    # An explicit date wins; a bad one is ignored; no token means nothing to track.
    dated = {**env, "CTRADER_TOKEN_EXPIRES": "2026-02-01"}
    assert token_expires_at(store, dated, NOW) == datetime(2026, 2, 1, tzinfo=timezone.utc)
    assert token_expires_at(store, {**env, "CTRADER_TOKEN_EXPIRES": "soon"}, NOW) is not None
    assert token_expires_at(store, {}, NOW) is None

    assert token_line(NOW + timedelta(days=12), NOW) == (
        "Broker token: about 12 days left (renew by 26 Jan)"
    )
    assert "EXPIRED" in token_line(NOW - timedelta(days=1), NOW)
    assert token_line(None, NOW) is None


def test_a_reminder_is_sent_once_a_day_in_the_last_week(tmp_path):
    notifier, clock = FakeNotifier(), Clock()
    store = StateStore(tmp_path / "state.sqlite")
    expires = NOW + timedelta(days=30)
    monitor = Monitor(notifier, store, "sandbox", clock, token_expiry=lambda now: expires)

    monitor.observe(snap())
    clock.now = NOW + timedelta(days=22, hours=23)  # still more than 7 days out
    monitor.observe(snap())
    assert [t for t in notifier.sent if "Broker token" in t and "refresh" in t] == []

    clock.now = NOW + timedelta(days=23, hours=1)
    monitor.observe(snap())
    monitor.observe(snap())
    reminders = [t for t in notifier.sent if "ctrader_auth refresh" in t]
    assert len(reminders) == 1 and "about 7 days left (renew by 13 Feb)" in reminders[0]

    clock.now += timedelta(days=1)
    monitor.observe(snap())
    assert len([t for t in notifier.sent if "ctrader_auth refresh" in t]) == 2
    # The daily summary and the saved status carry the line too.
    assert any("Daily summary" in t and "Broker token: about" in t for t in notifier.sent)
    assert "Broker token" in store.get("last_snapshot")

    clock.now = expires + timedelta(hours=1)
    monitor.observe(snap())
    assert "may have EXPIRED" in notifier.sent[-1]


def test_the_page_shows_the_token_line(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    expires = NOW + timedelta(days=12)
    Monitor(Notifier(), store, "sandbox", Clock(), token_expiry=lambda now: expires).observe(snap())
    store.close()
    html = dashboard.render(dashboard.read_state(tmp_path), NOW)
    assert "Broker token" in html and "about 12 days left (renew by 26 Jan)" in html
