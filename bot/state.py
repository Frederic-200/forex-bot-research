"""Local state that must survive a restart: the order journal, closed trades,
the equity peak and the drawdown halt.

Stored in one SQLite file under data/ (git-ignored). No credentials go in it.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from bot.brokers.base import ClosedTrade, OrderRequest, Side

PENDING = "pending"  # sent or about to be sent; outcome not yet known
OPEN = "open"
CLOSED = "closed"
REJECTED = "rejected"  # the broker refused it
FAILED = "failed"  # it never appeared at the broker

_SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    client_order_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    lots REAL NOT NULL,
    stop_loss REAL NOT NULL,
    take_profit REAL,
    status TEXT NOT NULL,
    position_id TEXT,
    entry_price REAL,
    quoted_price REAL,
    note TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS trades (
    deal_id TEXT PRIMARY KEY,
    position_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    closed_at REAL NOT NULL,
    net_pnl REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def data_dir() -> Path:
    return Path(os.environ.get("DATA_DIR", "data"))


@dataclass(frozen=True)
class OrderRecord:
    client_order_id: str
    source: str
    symbol: str
    side: Side
    lots: float
    stop_loss: float
    take_profit: float | None
    status: str
    position_id: str | None
    entry_price: float | None
    note: str | None
    quoted_price: float | None
    created_at: datetime
    updated_at: datetime


def _from_ts(value: float) -> datetime:
    return datetime.fromtimestamp(value, tz=timezone.utc)


class StateStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), timeout=30.0, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)
        # Files made before the quoted price was recorded lack the column.
        columns = [row["name"] for row in self._db.execute("PRAGMA table_info(orders)")]
        if "quoted_price" not in columns:
            self._db.execute("ALTER TABLE orders ADD COLUMN quoted_price REAL")

    def close(self) -> None:
        self._db.close()

    # -- order journal ------------------------------------------------------

    def record_intent(
        self,
        order: OrderRequest,
        source: str,
        now: datetime,
        quoted_price: float | None = None,
    ) -> None:
        """Write the order down before it is sent. Fails if the ID was used before.

        `quoted_price` is the price on screen when the order went out; the gap
        between it and the fill is the slippage.
        """
        self._db.execute(
            "INSERT INTO orders (client_order_id, source, symbol, side, lots, stop_loss,"
            " take_profit, status, created_at, updated_at, quoted_price)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                order.client_order_id,
                source,
                order.symbol.upper(),
                order.side.value,
                order.lots,
                order.stop_loss,
                order.take_profit,
                PENDING,
                now.timestamp(),
                now.timestamp(),
                quoted_price,
            ),
        )

    def mark_open(
        self, client_order_id: str, position_id: str, entry_price: float, now: datetime
    ) -> None:
        self._db.execute(
            "UPDATE orders SET status=?, position_id=?, entry_price=?, updated_at=?"
            " WHERE client_order_id=?",
            (OPEN, position_id, entry_price, now.timestamp(), client_order_id),
        )

    def mark(self, client_order_id: str, status: str, now: datetime, note: str = "") -> None:
        self._db.execute(
            "UPDATE orders SET status=?, note=?, updated_at=? WHERE client_order_id=?",
            (status, note or None, now.timestamp(), client_order_id),
        )

    @staticmethod
    def _order(row: sqlite3.Row) -> OrderRecord:
        return OrderRecord(
            client_order_id=row["client_order_id"],
            source=row["source"],
            symbol=row["symbol"],
            side=Side(row["side"]),
            lots=row["lots"],
            stop_loss=row["stop_loss"],
            take_profit=row["take_profit"],
            status=row["status"],
            position_id=row["position_id"],
            entry_price=row["entry_price"],
            note=row["note"],
            quoted_price=row["quoted_price"],
            created_at=_from_ts(row["created_at"]),
            updated_at=_from_ts(row["updated_at"]),
        )

    def get_order(self, client_order_id: str) -> OrderRecord | None:
        row = self._db.execute(
            "SELECT * FROM orders WHERE client_order_id=?", (client_order_id,)
        ).fetchone()
        return self._order(row) if row else None

    def orders(self, status: str) -> list[OrderRecord]:
        rows = self._db.execute(
            "SELECT * FROM orders WHERE status=? ORDER BY created_at", (status,)
        ).fetchall()
        return [self._order(row) for row in rows]

    def filled_orders(self) -> list[OrderRecord]:
        """Orders that were filled and have a quoted price to compare with."""
        rows = self._db.execute(
            "SELECT * FROM orders WHERE entry_price IS NOT NULL AND quoted_price IS NOT NULL"
            " ORDER BY created_at"
        ).fetchall()
        return [self._order(row) for row in rows]

    def order_for_position(self, position_id: str) -> OrderRecord | None:
        row = self._db.execute(
            "SELECT * FROM orders WHERE position_id=?", (position_id,)
        ).fetchone()
        return self._order(row) if row else None

    # -- closed trades ------------------------------------------------------

    def record_trade(self, trade: ClosedTrade) -> bool:
        """Store a closing fill once. Returns True if it was new."""
        cursor = self._db.execute(
            "INSERT OR IGNORE INTO trades (deal_id, position_id, symbol, closed_at, net_pnl)"
            " VALUES (?,?,?,?,?)",
            (
                trade.deal_id,
                trade.position_id,
                trade.symbol,
                trade.closed_at.timestamp(),
                trade.net_pnl,
            ),
        )
        return cursor.rowcount == 1

    def trades_since(self, since: datetime) -> list[ClosedTrade]:
        rows = self._db.execute(
            "SELECT * FROM trades WHERE closed_at>=? ORDER BY closed_at", (since.timestamp(),)
        ).fetchall()
        return [
            ClosedTrade(
                deal_id=row["deal_id"],
                position_id=row["position_id"],
                symbol=row["symbol"],
                closed_at=_from_ts(row["closed_at"]),
                net_pnl=row["net_pnl"],
            )
            for row in rows
        ]

    def losses_since(self, since: datetime) -> int:
        return sum(1 for trade in self.trades_since(since) if trade.net_pnl < 0)

    # -- single values ------------------------------------------------------

    def get(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def set(self, key: str, value: str) -> None:
        self._db.execute(
            "INSERT INTO kv (key, value) VALUES (?,?)"
            " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    def delete(self, key: str) -> None:
        self._db.execute("DELETE FROM kv WHERE key=?", (key,))
