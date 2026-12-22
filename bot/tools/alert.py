"""Set up and test phone alerts.

    python -m bot.tools.alert chat-id   # show the chat ID to put in .env
    python -m bot.tools.alert test      # send one test message

Setting up:
 1. In Telegram, talk to @BotFather, send /newbot and follow the prompts.
    Put the token it gives you in .env as TELEGRAM_BOT_TOKEN.
 2. Open your new bot's chat and send it any message.
 3. Run `chat-id` and put the number in .env as TELEGRAM_CHAT_ID.
 4. Run `test`.
"""

from __future__ import annotations

import argparse
import os
import sys

from bot.alerts import TelegramNotifier, build_notifier


def cmd_chat_id() -> int:
    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if not token:
        print("Set TELEGRAM_BOT_TOKEN in .env first.", file=sys.stderr)
        return 2
    chats = {m.chat_id for m in TelegramNotifier(token, "").incoming(0) if m.chat_id}
    if not chats:
        print("No messages found. Send your bot a message in Telegram, then run this again.")
        return 1
    for chat in sorted(chats):
        print(f"TELEGRAM_CHAT_ID={chat}")
    if len(chats) > 1:
        print("More than one chat has written to this bot. Use your own.")
    return 0


def cmd_test() -> int:
    notifier = build_notifier()
    if not notifier.enabled:
        print("Alerts are off: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env.", file=sys.stderr)
        return 2
    if notifier.send("p-forex test message. Alerts are working."):
        print("Sent. Check your phone.")
        return 0
    print("Could not send. Check the token and the chat ID.", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phone alerts")
    parser.add_argument("command", choices=["chat-id", "test"])
    args = parser.parse_args(argv)
    return cmd_chat_id() if args.command == "chat-id" else cmd_test()


if __name__ == "__main__":
    sys.exit(main())
