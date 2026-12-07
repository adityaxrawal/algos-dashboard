"""Trade journal: append-only CSV log of orders, fills, and round-turn trades.

Everything the runner and brokers do lands here so the dashboard and your
post-session review read one source of truth. Files live under data/journal/
and are safe to append to across restarts.
"""

from __future__ import annotations

import csv
import fcntl
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from ..types import Fill

FILL_FIELDS = ["ts", "strategy", "mode", "symbol", "side", "quantity", "price", "costs", "tag", "reason"]
ORDER_FIELDS = ["ts", "strategy", "mode", "symbol", "side", "quantity", "order_type", "status", "order_id", "reason"]
TRADE_FIELDS = [
    "ts", "strategy", "mode", "symbol", "tag", "side", "quantity",
    "entry_price", "exit_price", "entry_ts", "exit_ts", "gross_pnl", "costs", "net_pnl", "reason",
]


class TradeJournal:
    def __init__(self, root: str | Path = "data/journal") -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    # ---- writers ----------------------------------------------------------

    def log_order(self, strategy: str, mode: str, row: dict[str, Any]) -> None:
        self._append("orders.csv", ORDER_FIELDS, {
            "ts": _now(), "strategy": strategy, "mode": mode,
            "symbol": row.get("symbol"), "side": row.get("side"),
            "quantity": row.get("quantity"), "order_type": row.get("order_type", "MARKET"),
            "status": row.get("status"), "order_id": row.get("order_id", ""),
            "reason": row.get("reason", ""),
        })

    def log_fill(self, strategy: str, mode: str, fill: Fill, reason: str = "") -> None:
        self._append("fills.csv", FILL_FIELDS, {
            "ts": str(fill.timestamp), "strategy": strategy, "mode": mode,
            "symbol": fill.symbol, "side": fill.side.value, "quantity": fill.quantity,
            "price": fill.price, "costs": fill.total_cost, "tag": fill.tag, "reason": reason,
        })

    def log_trade(self, strategy: str, mode: str, trade: dict[str, Any]) -> None:
        self._append("trades.csv", TRADE_FIELDS, {
            "ts": _now(), "strategy": strategy, "mode": mode,
            "symbol": trade.get("symbol"), "tag": trade.get("tag"), "side": trade.get("side"),
            "quantity": trade.get("quantity"), "entry_price": trade.get("entry_price"),
            "exit_price": trade.get("exit_price"), "entry_ts": trade.get("entry_ts"),
            "exit_ts": trade.get("exit_ts"), "gross_pnl": trade.get("gross_pnl"),
            "costs": trade.get("costs"), "net_pnl": trade.get("net_pnl"),
            "reason": trade.get("reason", ""),
        })

    # ---- readers ----------------------------------------------------------

    def trades(self) -> pd.DataFrame:
        return self._read("trades.csv", TRADE_FIELDS)

    def fills(self) -> pd.DataFrame:
        return self._read("fills.csv", FILL_FIELDS)

    def orders(self) -> pd.DataFrame:
        return self._read("orders.csv", ORDER_FIELDS)

    def daily_pnl(self, strategy: str | None = None, mode: str | None = None) -> pd.DataFrame:
        trades = self.trades()
        if trades.empty:
            return trades
        if strategy is not None and "strategy" in trades.columns:
            trades = trades[trades["strategy"] == strategy]
        if mode is not None and "mode" in trades.columns:
            trades = trades[trades["mode"] == mode]
        if trades.empty:
            return trades
        trades = trades.copy()
        trades["exit_ts"] = pd.to_datetime(trades["exit_ts"])
        return trades.groupby(trades["exit_ts"].dt.date)["net_pnl"].sum().reset_index(name="net_pnl")

    # ---- internals --------------------------------------------------------

    def _append(self, filename: str, fields: list[str], row: dict[str, Any]) -> None:
        path = self.root / filename
        with self._lock, path.open("a+", newline="") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                fh.seek(0, 2)
                is_new = fh.tell() == 0
                writer = csv.DictWriter(fh, fieldnames=fields)
                if is_new:
                    writer.writeheader()
                writer.writerow({k: row.get(k, "") for k in fields})
                fh.flush()
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    def _read(self, filename: str, fields: list[str]) -> pd.DataFrame:
        path = self.root / filename
        if not path.exists() or path.stat().st_size == 0:
            return pd.DataFrame(columns=fields)
        try:
            return pd.read_csv(path)
        except pd.errors.EmptyDataError:
            return pd.DataFrame(columns=fields)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")
