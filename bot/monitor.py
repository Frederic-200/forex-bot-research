"""Decides what is worth a message, and keeps the latest status on disk.

Problems only: a halt switching on, the kill switch, an order that went
wrong, the bot starting or stopping. Plus one summary per trading day, which
doubles as the sign that the bot is alive, and a reply to /status.

What has already been reported is kept in the state file, so a restart does
not repeat it. The same message is not sent twice within THROTTLE, so a bot
stuck in a restart loop cannot flood the phone.

Nothing here can place, close or change an order.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Callable, Mapping

from bot.alerts import Notifier
from bot.execution import Snapshot
from bot.risk.calendar import trading_day_start
from bot.state import StateStore

THROTTLE = timedelta(minutes=30)
LAST_SNAPSHOT = "last_snapshot"
SUMMARY_DAY = "summary_day"
TELEGRAM_OFFSET = "telegram_offset"
TOKEN_SEEN = "token_seen"
TOKEN_REMINDED = "token_reminded"
# cTrader access tokens last about 30 days from the login or refresh.
TOKEN_LIFETIME = timedelta(days=30)
REMIND_WITHIN = timedelta(days=7)

log = logging.getLogger("bot.monitor")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def redact(text: str) -> str:
    """Hide long digit runs (account and position numbers) and trim the text."""
    return re.sub(r"\d{6,}", "[number]", str(text))[:500]


def token_expires_at(store: StateStore, env: Mapping[str, str], now: datetime) -> datetime | None:
    """When the broker access token is expected to stop working.

    CTRADER_TOKEN_EXPIRES (a date, YYYY-MM-DD) wins if it is set. Otherwise
    it is an estimate: 30 days after the bot first saw this token. Only a
    short fingerprint of the token is stored, never the token. The real
    expiry is earlier than the estimate by however long the token existed
    before the bot first ran with it.
    """
    explicit = (env.get("CTRADER_TOKEN_EXPIRES") or "").strip()
    if explicit:
        try:
            return datetime.fromisoformat(explicit).replace(tzinfo=timezone.utc)
        except ValueError:
            log.warning("CTRADER_TOKEN_EXPIRES is not a date like 2026-12-10; ignoring it")
    token = (env.get("CTRADER_ACCESS_TOKEN") or "").strip()
    if not token:
        return None
    mark = hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]
    try:
        seen = json.loads(store.get(TOKEN_SEEN) or "{}")
    except ValueError:
        seen = {}
    if seen.get("mark") != mark:
        seen = {"mark": mark, "at": now.isoformat()}
        store.set(TOKEN_SEEN, json.dumps(seen))
    return datetime.fromisoformat(seen["at"]) + TOKEN_LIFETIME


def token_line(expires: datetime | None, now: datetime) -> str | None:
    if expires is None:
        return None
    days = (expires - now).total_seconds() / 86400
    if days <= 0:
        return f"Broker token: may have EXPIRED (expected around {expires:%d %b})"
    return f"Broker token: about {days:.0f} days left (renew by {expires:%d %b})"


def snapshot_dict(snapshot: Snapshot, now: datetime, mode: str) -> dict:
    return {
        "at": now.isoformat(),
        "mode": mode,
        "equity": snapshot.equity,
        "equity_peak": snapshot.equity_peak,
        "losses_today": snapshot.losses_today,
        "daily_halted": snapshot.daily_halted,
        "drawdown_halted": snapshot.drawdown_halted,
        "kill_switch": snapshot.kill_switch,
        "positions": [
            {
                "symbol": p.symbol,
                "side": p.side.value,
                "lots": p.lots,
                "entry_price": p.entry_price,
                "stop_loss": p.stop_loss,
                "take_profit": p.take_profit,
                "client_order_id": p.client_order_id,
            }
            for p in snapshot.positions
        ],
    }


def orders_line(snapshot: Snapshot) -> str:
    halts = [
        name
        for name, on in (
            ("daily halt", snapshot.daily_halted),
            ("drawdown halt", snapshot.drawdown_halted),
            ("kill switch", snapshot.kill_switch),
        )
        if on
    ]
    return "New orders: " + ("BLOCKED (" + ", ".join(halts) + ")" if halts else "allowed")


def status_text(snapshot: Snapshot) -> str:
    lines = [
        f"Equity {snapshot.equity:.2f} (peak {snapshot.equity_peak:.2f})",
        f"Losing trades today: {snapshot.losses_today}",
        orders_line(snapshot),
        f"Open positions: {len(snapshot.positions)}",
    ]
    for p in snapshot.positions:
        lines.append(
            f"  {p.side.value} {p.symbol} {p.lots:.2f} lot at {p.entry_price:.5f}, "
            f"stop {p.stop_loss:.5f}"
        )
    return "\n".join(lines)


class Monitor:
    def __init__(
        self,
        notifier: Notifier,
        store: StateStore,
        mode: str,
        clock: Callable[[], datetime] = _utc_now,
        token_expiry: Callable[[datetime], datetime | None] | None = None,
    ) -> None:
        self._notifier = notifier
        self._token_expiry = token_expiry
        self._store = store
        self._mode = mode
        self._clock = clock
        self._token_line: str | None = None

    # -- sending ------------------------------------------------------------

    def _send(self, text: str) -> bool:
        return self._notifier.send(f"[{self._mode.upper()}] {text}")

    def alert(self, key: str, text: str) -> bool:
        """Send unless the same `key` was sent within THROTTLE."""
        now = self._clock()
        stamp = f"alert_at:{key}"
        last = self._store.get(stamp)
        if last is not None and now - datetime.fromisoformat(last) < THROTTLE:
            return False
        self._store.set(stamp, now.isoformat())
        return self._send(text)

    def problem(self, text: str) -> None:
        """An order or position needs a look. Passed to the executor as its hook."""
        clean = redact(text)
        key = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:12]
        self.alert(f"problem:{key}", f"PROBLEM: {clean}")

    def started(self, balance: float, currency: str) -> None:
        self.alert("started", f"Bot started. Balance {balance:.2f} {currency}.")

    def stopped(self, reason: str) -> None:
        self.alert("stopped", f"BOT STOPPED: {redact(reason)}")

    def stop_requested(self) -> None:
        """A deliberate stop (docker stop, a server reboot). Not throttled."""
        self._send(
            "Bot stopped on request (a stop signal from Docker or the server). "
            "Open positions keep their stops at the broker."
        )

    # -- each heartbeat -----------------------------------------------------

    def observe(self, snapshot: Snapshot) -> None:
        now = self._clock()
        expires = self._token_expiry(now) if self._token_expiry else None
        self._token_line = token_line(expires, now)
        record = snapshot_dict(snapshot, now, self._mode)
        record["token"] = self._token_line
        self._store.set(LAST_SNAPSHOT, json.dumps(record))
        self._token_reminder(expires, now)
        self._flag(
            "daily_halt",
            snapshot.daily_halted,
            f"DAILY HALT: {snapshot.losses_today} losing trades today. No new orders until "
            "the next trading day (5pm New York). Open positions keep their stops.",
        )
        self._flag(
            "drawdown_halt",
            snapshot.drawdown_halted,
            f"DRAWDOWN HALT: equity {snapshot.equity:.2f} against a peak of "
            f"{snapshot.equity_peak:.2f}. No new orders until you run: "
            "python -m bot.tools.risk resume",
            "Drawdown halt cleared. New orders are allowed again.",
        )
        self._flag(
            "kill_switch",
            snapshot.kill_switch,
            "KILL SWITCH is on: positions are being closed and new orders are blocked.",
            "Kill switch is off.",
        )
        self._daily_summary(snapshot, now)
        self._answer_commands(snapshot)

    def _token_reminder(self, expires: datetime | None, now: datetime) -> None:
        """Once a day in the last week before the broker token runs out."""
        if expires is None or expires - now > REMIND_WITHIN:
            return
        today = now.date().isoformat()
        if self._store.get(TOKEN_REMINDED) == today:
            return
        self._store.set(TOKEN_REMINDED, today)
        self._send(
            f"{self._token_line}.\nAt the laptop run: python -m bot.tools.ctrader_auth refresh\n"
            "then put the new tokens in .env and restart the bot. When the token expires the "
            "bot can no longer connect; open positions keep their stops at the broker."
        )

    def _flag(self, name: str, on: bool, on_text: str, off_text: str | None = None) -> None:
        key = f"flag:{name}"
        was_on = self._store.get(key) == "1"
        if on == was_on:
            return
        self._store.set(key, "1" if on else "0")
        if on:
            self._send(on_text)
        elif off_text:
            self._send(off_text)

    def _daily_summary(self, snapshot: Snapshot, now: datetime) -> None:
        day = trading_day_start(now)
        previous = self._store.get(SUMMARY_DAY)
        if previous == day.isoformat():
            return
        self._store.set(SUMMARY_DAY, day.isoformat())
        if previous is None:
            return  # first run: nothing to summarise yet
        trades = [
            t
            for t in self._store.trades_since(datetime.fromisoformat(previous))
            if t.closed_at < day
        ]
        won = sum(1 for t in trades if t.net_pnl > 0)
        lost = sum(1 for t in trades if t.net_pnl < 0)
        self._send(
            f"Daily summary, trading day ended {day:%d %b %H:%M} UTC\n"
            f"Closed trades: {len(trades)} ({won} won, {lost} lost), "
            f"net {sum(t.net_pnl for t in trades):+.2f}\n"
            f"Equity {snapshot.equity:.2f} (peak {snapshot.equity_peak:.2f})\n"
            f"Open positions: {len(snapshot.positions)}\n"
            + orders_line(snapshot)
            + (f"\n{self._token_line}" if self._token_line else "")
        )

    def _answer_commands(self, snapshot: Snapshot) -> None:
        """Reply to /status from the owner's chat. Everything else is ignored."""
        if not self._notifier.enabled:
            return
        stored = self._store.get(TELEGRAM_OFFSET)
        offset = int(stored) if stored is not None else 0
        asked = False
        for message in self._notifier.incoming(offset):
            offset = max(offset, message.update_id + 1)
            if message.chat_id != self._notifier.chat_id:
                continue
            if message.text.strip().lower().startswith("/status"):
                asked = True
        self._store.set(TELEGRAM_OFFSET, str(offset))
        # Messages that were waiting before the first run are skipped, not answered.
        if asked and stored is not None:
            extra = f"\n{self._token_line}" if self._token_line else ""
            self._send("Status\n" + status_text(snapshot) + extra)
