"""The outside watchdog ping."""

import logging

from bot.watchdog import Watchdog, build_watchdog

URL = "https://hc.example/ping/SECRET-CHECK-ID"


def test_off_without_a_url_and_nothing_is_fetched():
    calls = []
    watchdog = Watchdog("", fetch=lambda url, timeout: calls.append(url))
    assert watchdog.enabled is False and watchdog.ping() is False and calls == []
    assert build_watchdog({}).enabled is False


def test_a_ping_fetches_the_url():
    calls = []
    watchdog = Watchdog(f"  {URL} ", fetch=lambda url, timeout: calls.append((url, timeout)))
    assert watchdog.enabled and watchdog.ping() is True
    assert calls == [(URL, 5.0)]
    assert "SECRET" not in repr(watchdog)


def test_a_failed_ping_never_raises_and_never_logs_the_url(caplog):
    state = {"down": True}

    def fetch(url, timeout):
        if state["down"]:
            raise OSError(f"could not reach {url}")

    watchdog = Watchdog(URL, fetch=fetch)
    with caplog.at_level(logging.INFO):
        assert watchdog.ping() is False
        assert watchdog.ping() is False
        state["down"] = False
        assert watchdog.ping() is True
    # One warning for the outage, one line when it recovers.
    assert caplog.text.count("Watchdog ping failed") == 1
    assert caplog.text.count("working again") == 1
    assert "SECRET" not in caplog.text and "hc.example" not in caplog.text


def test_only_https_urls_are_accepted(caplog):
    assert build_watchdog({"WATCHDOG_URL": URL}).enabled
    with caplog.at_level(logging.WARNING):
        assert build_watchdog({"WATCHDOG_URL": "http://hc.example/ping/x"}).enabled is False
    assert "https://" in caplog.text and "hc.example" not in caplog.text
