"""Messages to the owner's phone, through a Telegram bot.

Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env to turn alerts on. With
either missing, alerts are off and the bot runs as before.

Sending never raises: if Telegram cannot be reached the failure is logged and
trading carries on. The bot token is a secret and is kept out of every log
line and error message.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Mapping

API = "https://api.telegram.org"
MAX_TEXT = 4000  # Telegram's limit is 4096 characters

log = logging.getLogger("bot.alerts")


@dataclass(frozen=True)
class Incoming:
    update_id: int
    chat_id: str
    text: str


class Notifier:
    """Alerts switched off. Also the interface the real one follows."""

    enabled = False
    chat_id = ""

    def send(self, text: str) -> bool:
        return False

    def incoming(self, offset: int) -> list[Incoming]:
        return []


def _post_json(url: str, payload: dict, timeout: float) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            return json.loads(reply.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            description = json.loads(error.read().decode("utf-8")).get("description", "")
        except (ValueError, OSError):
            description = ""
        # Raised without the URL, which contains the token.
        raise RuntimeError(f"HTTP {error.code} {description}".strip()) from None


class TelegramNotifier(Notifier):
    enabled = True

    def __init__(
        self,
        token: str,
        chat_id: str,
        post: Callable[[str, dict, float], dict] = _post_json,
        timeout: float = 10.0,
    ) -> None:
        self._token = token
        self.chat_id = str(chat_id)
        self._post = post
        self._timeout = timeout

    def __repr__(self) -> str:
        return "TelegramNotifier(token=<hidden>)"

    def _call(self, method: str, payload: dict) -> dict | None:
        try:
            reply = self._post(f"{API}/bot{self._token}/{method}", payload, self._timeout)
        except Exception as error:  # network, timeout, bad reply: never fatal
            reason = str(error).replace(self._token, "<token>")
            log.warning("Telegram %s failed: %s: %s", method, type(error).__name__, reason)
            return None
        if not isinstance(reply, dict) or not reply.get("ok"):
            log.warning("Telegram %s was refused", method)
            return None
        return reply

    def send(self, text: str) -> bool:
        payload = {
            "chat_id": self.chat_id,
            "text": text[:MAX_TEXT],
            "disable_web_page_preview": True,
        }
        return self._call("sendMessage", payload) is not None

    def incoming(self, offset: int) -> list[Incoming]:
        """Text messages sent to the bot since `offset`, from any chat."""
        reply = self._call(
            "getUpdates", {"offset": offset, "timeout": 0, "allowed_updates": ["message"]}
        )
        messages = []
        for update in (reply or {}).get("result", []):
            message = update.get("message") or {}
            messages.append(
                Incoming(
                    update_id=int(update["update_id"]),
                    chat_id=str((message.get("chat") or {}).get("id", "")),
                    text=str(message.get("text") or ""),
                )
            )
        return messages


def build_notifier(env: Mapping[str, str] | None = None) -> Notifier:
    env = os.environ if env is None else env
    token = (env.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (env.get("TELEGRAM_CHAT_ID") or "").strip()
    if token and chat_id:
        return TelegramNotifier(token, chat_id)
    return Notifier()
