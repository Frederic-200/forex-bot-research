"""Read-only status page: python -m bot.dashboard

One page with the bot's last heartbeat, open positions, halts, and recent
orders and trades. It opens the state file read-only, has no credentials and
no way to place, close or change an order. Run it as its own container with
the data folder mounted read-only (see docker-compose.yml).
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from bot.data.spreads import load_spreads, spread_path, spread_stats
from bot.state import data_dir

STALE_AFTER = timedelta(minutes=5)
ROWS = 20
KILL_FILE = "KILL"


def read_state(directory: Path) -> dict:
    """Everything the page shows, read from disk. Never writes."""
    state: dict = {"snapshot": None, "orders": [], "trades": [], "error": None}
    path = directory / "state.sqlite"
    state["kill_file"] = (directory / KILL_FILE).exists()
    if not path.is_file():
        state["error"] = "No state file yet. The bot has not run."
        return state
    try:
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5.0)
        db.row_factory = sqlite3.Row
        try:
            row = db.execute("SELECT value FROM kv WHERE key='last_snapshot'").fetchone()
            state["snapshot"] = json.loads(row["value"]) if row else None
            state["orders"] = [
                dict(r)
                for r in db.execute(
                    "SELECT client_order_id, source, symbol, side, lots, status, entry_price,"
                    " stop_loss, note, created_at FROM orders ORDER BY created_at DESC LIMIT ?",
                    (ROWS,),
                )
            ]
            state["trades"] = [
                dict(r)
                for r in db.execute(
                    "SELECT symbol, closed_at, net_pnl FROM trades ORDER BY closed_at DESC LIMIT ?",
                    (ROWS,),
                )
            ]
        finally:
            db.close()
    except (sqlite3.Error, ValueError) as error:
        state["error"] = f"The state file could not be read just now ({type(error).__name__})."
    return state


def _time(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%d %b %H:%M")


def _table(headers: list[str], rows: list[list[str]], empty: str) -> str:
    if not rows:
        return f"<p class='muted'>{escape(empty)}</p>"
    head = "".join(f"<th>{escape(h)}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(str(cell))}</td>" for cell in row) + "</tr>" for row in rows
    )
    return f"<div class='scroll'><table><tr>{head}</tr>{body}</table></div>"


def render(state: dict, now: datetime, spread_lines: list[str] | None = None) -> str:
    snapshot = state.get("snapshot")
    parts = ["<h1>p-forex</h1>"]
    if state.get("error"):
        parts.append(f"<p class='bad'>{escape(state['error'])}</p>")

    if snapshot:
        age = now - datetime.fromisoformat(snapshot["at"])
        if age > STALE_AFTER:
            parts.append(
                f"<p class='bad'>The bot last reported {int(age.total_seconds() // 60)} minutes "
                "ago. It may be stopped.</p>"
            )
        halts = [
            name
            for name, key in (
                ("daily halt", "daily_halted"),
                ("drawdown halt", "drawdown_halted"),
                ("kill switch", "kill_switch"),
            )
            if snapshot.get(key)
        ]
        orders = (
            f"<span class='bad'>BLOCKED ({escape(', '.join(halts))})</span>"
            if halts
            else "<span class='good'>allowed</span>"
        )
        parts.append(
            "<div class='cards'>"
            f"<div><b>Mode</b>{escape(str(snapshot.get('mode', '')).upper())}</div>"
            f"<div><b>Equity</b>{snapshot['equity']:.2f}</div>"
            f"<div><b>Peak</b>{snapshot['equity_peak']:.2f}</div>"
            f"<div><b>Losing trades today</b>{snapshot['losses_today']}</div>"
            f"<div><b>New orders</b>{orders}</div>"
            f"<div><b>Last heartbeat (UTC)</b>{escape(snapshot['at'][:19].replace('T', ' '))}</div>"
            + (
                f"<div><b>Broker token</b>{escape(snapshot['token'].removeprefix('Broker token: '))}</div>"
                if snapshot.get("token")
                else ""
            )
            +
            "</div>"
        )
        parts.append("<h2>Open positions</h2>")
        parts.append(
            _table(
                ["Symbol", "Side", "Lots", "Entry", "Stop", "Order"],
                [
                    [
                        p["symbol"], p["side"], f"{p['lots']:.2f}", f"{p['entry_price']:.5f}",
                        f"{p['stop_loss']:.5f}", p.get("client_order_id") or "not the bot's",
                    ]
                    for p in snapshot.get("positions", [])
                ],
                "None.",
            )
        )
    elif not state.get("error"):
        parts.append("<p class='muted'>No heartbeat recorded yet.</p>")

    if state.get("kill_file") and not (snapshot or {}).get("kill_switch"):
        parts.append("<p class='bad'>The kill switch file is present.</p>")

    parts.append("<h2>Recent closed trades</h2>")
    parts.append(
        _table(
            ["Closed (UTC)", "Symbol", "Result"],
            [[_time(t["closed_at"]), t["symbol"], f"{t['net_pnl']:+.2f}"] for t in state["trades"]],
            "None yet.",
        )
    )
    parts.append("<h2>Recent orders</h2>")
    parts.append(
        _table(
            ["Created (UTC)", "Symbol", "Side", "Lots", "Status", "Entry", "From", "Note"],
            [
                [
                    _time(o["created_at"]), o["symbol"], o["side"], f"{o['lots']:.2f}", o["status"],
                    "" if o["entry_price"] is None else f"{o['entry_price']:.5f}",
                    o["source"], o["note"] or "",
                ]
                for o in state["orders"]
            ],
            "None yet.",
        )
    )
    if spread_lines:
        parts.append("<h2>Recorded spread (pips)</h2>")
        parts.append("<ul>" + "".join(f"<li>{escape(line)}</li>" for line in spread_lines) + "</ul>")
    parts.append(f"<p class='muted'>Page built {now:%d %b %H:%M:%S} UTC. Refreshes every minute.</p>")

    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<meta http-equiv='refresh' content='60'><title>p-forex</title><style>"
        "body{font-family:system-ui,sans-serif;margin:16px;background:#f6f7f9;color:#1c2330}"
        "@media (prefers-color-scheme: dark){body{background:#14181f;color:#e6e9ee}"
        ".cards div,table{background:#1d232d !important}th{background:#252c38 !important}}"
        "h1{font-size:1.3rem}h2{font-size:1rem;margin-top:1.4rem}"
        ".cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px}"
        ".cards div{background:#fff;border-radius:8px;padding:10px}"
        ".cards b{display:block;font-size:.75rem;font-weight:600;opacity:.7}"
        ".scroll{overflow-x:auto}table{border-collapse:collapse;background:#fff;width:100%}"
        "th,td{text-align:left;padding:6px 10px;font-size:.85rem;white-space:nowrap}"
        "th{background:#eceef2}.bad{color:#c62828;font-weight:600}.good{color:#2e7d32}"
        ".muted{opacity:.65;font-size:.85rem}"
        "</style></head><body>" + "".join(parts) + "</body></html>"
    )


def spread_summary(directory: Path, symbols: list[str]) -> list[str]:
    lines = []
    for symbol in symbols:
        pip = 0.01 if symbol.upper().endswith("JPY") else 0.0001
        stats = spread_stats(load_spreads(spread_path(directory, symbol)), pip)
        if stats is not None:
            lines.append(
                f"{symbol}: {stats.count} samples, median {stats.median:.2f}, "
                f"95% under {stats.p95:.2f}, highest {stats.highest:.2f}"
            )
    return lines


def page(directory: Path) -> str:
    state = read_state(directory)
    symbols = sorted(p.stem.removeprefix("spread_") for p in directory.glob("spread_*.csv"))
    return render(state, datetime.now(timezone.utc), spread_summary(directory, symbols))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 (name set by the base class)
        if self.path == "/health":
            body, status = b"ok", 200
        elif self.path in ("/", "/index.html"):
            body, status = page(data_dir()).encode("utf-8"), 200
        else:
            body, status = b"not found", 404
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8" if status == 200 else "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass  # one line per page load is noise


def _stop(signum, frame) -> None:
    raise KeyboardInterrupt


def main() -> int:
    port = int(os.environ.get("DASHBOARD_PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"Dashboard on port {port}, reading {data_dir()}", flush=True)
    # As process 1 in a container, a stop signal is ignored unless handled.
    signal.signal(signal.SIGTERM, _stop)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
