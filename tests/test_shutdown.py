"""Stopping on request: at once while waiting, after the step otherwise."""

import os
import shutil
import signal
import time

import pytest

from bot import dashboard, main
from bot.alerts import Notifier
from bot.brokers.paper import PaperBroker
from bot.shutdown import StopRequested, StopSignal


def test_a_stop_while_waiting_ends_the_wait_at_once():
    stop = StopSignal()
    with pytest.raises(StopRequested):
        with stop.waiting():
            stop._handle(signal.SIGTERM, None)
            pytest.fail("the wait should have been cut short")
    assert stop.requested


def test_a_stop_during_a_step_waits_for_the_next_safe_point():
    stop = StopSignal()
    stop._handle(signal.SIGTERM, None)  # mid-step: nothing is raised
    assert stop.requested
    with pytest.raises(StopRequested):
        with stop.waiting():
            pytest.fail("the wait should not have started")


def test_stop_requested_is_not_caught_as_an_ordinary_error():
    assert not issubclass(StopRequested, Exception)


@pytest.mark.skipif(os.name == "nt", reason="needs POSIX signals")
def test_a_real_stop_signal_interrupts_a_sleep():
    stop = StopSignal()
    previous = signal.getsignal(signal.SIGTERM)
    stop.install()
    try:
        began = time.monotonic()
        with pytest.raises(StopRequested):
            with stop.waiting():
                os.kill(os.getpid(), signal.SIGTERM)
                time.sleep(5)
        assert time.monotonic() - began < 2
    finally:
        signal.signal(signal.SIGTERM, previous)


class FakeNotifier(Notifier):
    enabled = True
    chat_id = "42"

    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, text: str) -> bool:
        self.sent.append(text)
        return True


class StoppingBroker(PaperBroker):
    """Receives a stop request during its second wait between heartbeats."""

    def __init__(self, stop: StopSignal) -> None:
        super().__init__()
        self._stop = stop
        self.waits = 0
        self.disconnected = False

    def idle(self, seconds: float) -> None:
        self.waits += 1
        if self.waits == 2:
            self._stop._handle(signal.SIGTERM, None)

    def disconnect(self) -> None:
        self.disconnected = True


def test_the_bot_stops_cleanly_and_says_so(tmp_path, monkeypatch, config_dir, caplog):
    config = tmp_path / "config"
    config.mkdir()
    shutil.copy(config_dir / "risk.yaml", config / "risk.yaml")
    (config / "sandbox.yaml").write_text(
        "broker: paper\nsymbols: [EURUSD]\ntimeframes: [H1]\nheartbeat_seconds: 60\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MODE", "sandbox")
    monkeypatch.setenv("CONFIG_DIR", str(config))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    # The real alert and watchdog settings must never be used by a test.
    for name in ("WATCHDOG_URL", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "CONFIRM_LIVE"):
        monkeypatch.delenv(name, raising=False)

    stop = StopSignal()
    broker = StoppingBroker(stop)
    notifier = FakeNotifier()
    monkeypatch.setattr(main, "build_broker", lambda settings: broker)
    monkeypatch.setattr(main, "build_notifier", lambda: notifier)

    with caplog.at_level("INFO"):
        assert main.run(stop=stop) == 0

    assert broker.waits == 2 and broker.disconnected
    assert "Stop requested; shutting down." in caplog.text
    # One full heartbeat ran between the two waits before the stop.
    assert caplog.text.count("heartbeat:") == 2
    assert notifier.sent[-1].startswith("[SANDBOX] Bot stopped on request")
    assert not any("BOT STOPPED" in text for text in notifier.sent)


def test_the_dashboard_stop_handler_ends_the_server_loop():
    with pytest.raises(KeyboardInterrupt):
        dashboard._stop(signal.SIGTERM, None)
