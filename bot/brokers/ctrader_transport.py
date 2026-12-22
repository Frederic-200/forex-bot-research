"""Blocking connection to the cTrader Open API (Protobuf over TLS).

Wire format, as used by the official SDK: each frame is a 4-byte big-endian
length followed by a serialized ProtoMessage envelope that carries the
payload type, the payload bytes and an optional client message ID.

This module only moves messages. What they mean lives in ctrader.py.
"""

from __future__ import annotations

import socket
import ssl
import struct
import time
import uuid
from collections import deque
from typing import Any

from bot.brokers.base import BrokerError

DEMO_HOST = "demo.ctraderapi.com"
LIVE_HOST = "live.ctraderapi.com"
PORT = 5035

HEARTBEAT_SECONDS = 10
MAX_FRAME_BYTES = 15_000_000

# Payload types of the two error messages and the heartbeat
COMMON_ERROR = 50
HEARTBEAT = 51
OA_ERROR = 2142


class CTraderRefusal(BrokerError):
    """cTrader answered a request with an error message."""


def load_messages():
    """Import the Protobuf message modules from the official SDK."""
    try:
        from ctrader_open_api.messages import (
            OpenApiCommonMessages_pb2 as common,
            OpenApiMessages_pb2 as api,
        )
    except ImportError as error:
        raise BrokerError(
            "The cTrader SDK is not installed. Install it with: "
            'pip install ".[ctrader]"'
        ) from error
    return common, api


def _build_registry(common, api) -> dict[int, type]:
    """Map each payload type number to the message class that carries it."""
    registry: dict[int, type] = {}
    for module in (common, api):
        for name in dir(module):
            cls = getattr(module, name)
            descriptor = getattr(cls, "DESCRIPTOR", None)
            fields = getattr(descriptor, "fields_by_name", None)
            if not fields or "payloadType" not in fields or name == "ProtoMessage":
                continue
            registry[fields["payloadType"].default_value] = cls
    return registry


class CTraderConnection:
    def __init__(
        self,
        host: str,
        port: int = PORT,
        timeout: float = 15.0,
        sock: Any | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self._sock = sock
        self._buffer = bytearray()
        self._last_sent = time.monotonic()
        self._common, self._api = load_messages()
        self._registry = _build_registry(self._common, self._api)
        # Messages that arrived without being the answer to a request
        self.events: deque = deque()

    # -- lifecycle ----------------------------------------------------------

    def connect(self) -> None:
        if self._sock is not None:
            return
        try:
            raw = socket.create_connection((self.host, self.port), timeout=self.timeout)
            context = ssl.create_default_context()
            self._sock = context.wrap_socket(raw, server_hostname=self.host)
        except OSError as error:
            raise BrokerError(f"Could not connect to {self.host}:{self.port}: {error}") from error
        self._last_sent = time.monotonic()

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None

    # -- sending ------------------------------------------------------------

    def send(self, message, client_msg_id: str | None = None) -> None:
        if self._sock is None:
            raise BrokerError("Not connected to cTrader")
        envelope = self._common.ProtoMessage(
            payloadType=message.payloadType, payload=message.SerializeToString()
        )
        if client_msg_id:
            envelope.clientMsgId = client_msg_id
        data = envelope.SerializeToString()
        try:
            self._sock.sendall(struct.pack(">I", len(data)) + data)
        except OSError as error:
            raise BrokerError(f"Connection to cTrader lost while sending: {error}") from error
        self._last_sent = time.monotonic()

    def _heartbeat_if_due(self) -> None:
        if time.monotonic() - self._last_sent >= HEARTBEAT_SECONDS:
            self.send(self._common.ProtoHeartbeatEvent())

    # -- receiving ----------------------------------------------------------

    def _pop_frame(self) -> bytes | None:
        if len(self._buffer) < 4:
            return None
        (length,) = struct.unpack(">I", self._buffer[:4])
        if length > MAX_FRAME_BYTES:
            raise BrokerError(f"cTrader sent an oversized frame ({length} bytes)")
        if len(self._buffer) < 4 + length:
            return None
        frame = bytes(self._buffer[4 : 4 + length])
        del self._buffer[: 4 + length]
        return frame

    def _read_envelope(self, deadline: float):
        """Return the next envelope, or None if the deadline passes first."""
        if self._sock is None:
            raise BrokerError("Not connected to cTrader")
        while True:
            frame = self._pop_frame()
            if frame is not None:
                envelope = self._common.ProtoMessage()
                envelope.ParseFromString(frame)
                return envelope
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self._sock.settimeout(min(remaining, 1.0))
            try:
                chunk = self._sock.recv(65536)
            except (socket.timeout, TimeoutError):
                self._heartbeat_if_due()
                continue
            except OSError as error:
                raise BrokerError(f"Connection to cTrader lost: {error}") from error
            if not chunk:
                raise BrokerError("cTrader closed the connection")
            self._buffer.extend(chunk)

    def _parse(self, envelope):
        cls = self._registry.get(envelope.payloadType)
        if cls is None:
            return None  # a message type this client does not know; ignore it
        message = cls()
        message.ParseFromString(envelope.payload)
        return message

    @staticmethod
    def _error_text(message) -> str:
        text = getattr(message, "errorCode", "") or "UNKNOWN_ERROR"
        description = getattr(message, "description", "")
        return f"{text}: {description}" if description else text

    def request(self, message, timeout: float | None = None):
        """Send a message and wait for the reply that carries the same ID."""
        msg_id = uuid.uuid4().hex
        self.send(message, client_msg_id=msg_id)
        deadline = time.monotonic() + (timeout or self.timeout)
        while True:
            envelope = self._read_envelope(deadline)
            if envelope is None:
                raise BrokerError(
                    f"Timed out waiting for cTrader to answer {type(message).__name__}"
                )
            if envelope.payloadType == HEARTBEAT:
                continue
            parsed = self._parse(envelope)
            if envelope.clientMsgId == msg_id:
                if envelope.payloadType in (OA_ERROR, COMMON_ERROR):
                    raise CTraderRefusal(f"cTrader error: {self._error_text(parsed)}")
                return parsed
            if parsed is not None:
                self.events.append(parsed)

    def converse(self, message, is_final, timeout: float | None = None):
        """Send a message and read until `is_final(parsed, is_reply)` is true.

        Used where the answer is a series of messages, such as an order that
        is first accepted and then filled. `is_reply` tells whether a message
        carries this request's ID. Messages that are not final are queued as
        events unless they are replies.
        """
        msg_id = uuid.uuid4().hex
        self.send(message, client_msg_id=msg_id)
        deadline = time.monotonic() + (timeout or self.timeout)
        while True:
            envelope = self._read_envelope(deadline)
            if envelope is None:
                raise BrokerError(
                    f"Timed out waiting for cTrader to finish {type(message).__name__}"
                )
            if envelope.payloadType == HEARTBEAT:
                continue
            parsed = self._parse(envelope)
            is_reply = envelope.clientMsgId == msg_id
            if is_reply and envelope.payloadType in (OA_ERROR, COMMON_ERROR):
                raise CTraderRefusal(f"cTrader error: {self._error_text(parsed)}")
            if parsed is None:
                continue
            if is_final(parsed, is_reply):
                return parsed
            if not is_reply:
                self.events.append(parsed)

    def poll(self, seconds: float) -> None:
        """Read incoming events for up to `seconds`, keeping the link alive."""
        deadline = time.monotonic() + max(0.0, seconds)
        while True:
            self._heartbeat_if_due()
            envelope = self._read_envelope(deadline)
            if envelope is None:
                return
            if envelope.payloadType == HEARTBEAT:
                continue
            parsed = self._parse(envelope)
            if parsed is not None:
                self.events.append(parsed)
