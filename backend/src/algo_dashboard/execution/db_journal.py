"""DbJournal: TradeJournal that also mirrors orders/fills/trades into SQLite.

The loop only knows the journal interface, so subclassing keeps TradingLoop
untouched. Rows are keyed by ``run_id = deployment_id`` (DATA_MODEL: orders.run_id
→ deployment). DB failures never break trading: they are logged and the CSV
journal (the source of truth for post-session review) still gets the row.
"""

from __future__ import annotations

import itertools
import json
import logging
import uuid
from pathlib import Path
from typing import Any

from ..clock import bar_ts_iso, utc_iso
from ..db import Database
from ..db.money import to_db
from ..types import Fill, Instrument
from .journal import TradeJournal

logger = logging.getLogger(__name__)


def _bar_ts(value: Any) -> str | None:
    """A fill/trade time in the one stored format (M32.9); text that is not a timestamp is kept as given, so the mirror
    never drops a row over a bad stamp."""
    try:
        return bar_ts_iso(value)
    except (TypeError, ValueError):
        return None if value is None else str(value)

_STATE = {"filled": "filled", "pending": "submitted", "rejected": "rejected", "error": "rejected"}


def _ts() -> str:
    return utc_iso()


class DbJournal(TradeJournal):
    def __init__(
        self,
        root: str | Path,
        *,
        db: Database,
        deployment_id: str,
        instruments: dict[str, Instrument],
    ) -> None:
        super().__init__(root)
        self.db = db
        self.deployment_id = deployment_id
        self.instruments = instruments
        self._seq = itertools.count(1)
        self._last_uid: dict[str, str] = {}

    # ---- mirrors ----------------------------------------------------------

    def log_order(self, strategy: str, mode: str, row: dict[str, Any]) -> None:
        super().log_order(strategy, mode, row)
        try:
            self._mirror_order(row)
        except Exception:
            logger.exception("db mirror of order failed")

    def log_fill(self, strategy: str, mode: str, fill: Fill, reason: str = "") -> None:
        super().log_fill(strategy, mode, fill, reason=reason)
        try:
            uid = self._last_uid.get(fill.symbol)
            if uid is None:
                uid = self._mirror_order(
                    {"symbol": fill.symbol, "side": fill.side.value, "quantity": fill.quantity, "status": "filled"}
                )
            with self.db.transaction() as conn:
                conn.execute(
                    "INSERT INTO fills (fill_id, order_uid, run_id, symbol, side, qty, price, costs_json, "
                    "broker_trade_id, ts_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)",
                    (
                        f"fill-{uuid.uuid4().hex[:12]}", uid, self.deployment_id, fill.symbol, fill.side.value,
                        int(fill.quantity), to_db(fill.price), json.dumps({**(fill.costs or {}), **({'_ref_price': fill.ref_price} if fill.ref_price else {}), **({'_touch': 1} if getattr(fill, 'touch', False) else {})}), _bar_ts(fill.timestamp),
                    ),
                )
        except Exception:
            logger.exception("db mirror of fill failed")

    def log_trade(self, strategy: str, mode: str, trade: dict[str, Any]) -> None:
        super().log_trade(strategy, mode, trade)
        try:
            with self.db.transaction() as conn:
                conn.execute(
                    "INSERT INTO trades (trade_id, run_id, symbol, side, qty, entry_price, exit_price, entry_ts, "
                    "exit_ts, gross_pnl, costs, net_pnl, branch, tag, reason) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)",
                    (
                        f"tr-{uuid.uuid4().hex[:12]}", self.deployment_id, trade.get("symbol"), str(trade.get("side")),
                        int(trade.get("quantity") or 0), to_db(trade.get("entry_price") or 0), to_db(trade.get("exit_price") or 0),
                        _bar_ts(trade.get("entry_ts")), _bar_ts(trade.get("exit_ts")), to_db(trade.get("gross_pnl") or 0),
                        to_db(trade.get("costs") or 0), to_db(trade.get("net_pnl") or 0), trade.get("tag"), trade.get("reason"),
                    ),
                )
        except Exception:
            logger.exception("db mirror of trade failed")

    # ---- internals ----------------------------------------------------------

    def _mirror_order(self, row: dict[str, Any]) -> str:
        oid = str(row.get("order_id") or "")
        uid = f"{self.deployment_id}:{oid}" if oid else f"{self.deployment_id}:r{next(self._seq)}"
        symbol = str(row.get("symbol") or "")
        inst = self.instruments.get(symbol)
        state = _STATE.get(str(row.get("status")), "submitted")
        qty = int(row.get("quantity") or 0)
        filled = qty if state == "filled" else 0
        reason = (row.get("reason") or None) if state == "rejected" else None
        now = _ts()
        with self.db.transaction() as conn:
            prev = conn.execute("SELECT state FROM orders WHERE order_uid = ?", (uid,)).fetchone()
            if prev is None:
                lg = str(row.get("leg_group") or (row.get("meta") or {}).get("leg_group") or "") or None
                conn.execute(
                    "INSERT INTO orders (order_uid, run_id, correlation_id, broker_order_id, symbol, security_id, segment, "
                    "side, order_type, product, qty, filled_qty, remaining_qty, state, reject_reason, leg_group_id, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '-', ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        uid, self.deployment_id, uid, oid or None, symbol,
                        inst.security_id if inst else "", inst.segment.value if inst else "",
                        str(row.get("side") or ""), str(row.get("order_type") or "MARKET"),
                        qty, filled, qty - filled, state, reason, lg, now, now,
                    ),
                )
                conn.execute(
                    "INSERT INTO order_transitions (order_uid, from_state, to_state, reason, ts_utc) VALUES (?, NULL, ?, ?, ?)",
                    (uid, state, reason, now),
                )
            elif prev["state"] != state:
                conn.execute(
                    "UPDATE orders SET state=?, filled_qty=?, remaining_qty=?, reject_reason=?, updated_at=? WHERE order_uid=?",
                    (state, filled, qty - filled, reason, now, uid),
                )
                conn.execute(
                    "INSERT INTO order_transitions (order_uid, from_state, to_state, reason, ts_utc) VALUES (?, ?, ?, ?, ?)",
                    (uid, prev["state"], state, reason, now),
                )
        if state != "rejected":  # rejected orders never receive fills
            self._last_uid[symbol] = uid
        self._emit_order(uid, row, state, qty, filled, reason, now)
        if prev is None or prev["state"] != state:
            if state == "rejected":
                self._mail("order_reject", "error", f"Order rejected {symbol}", f"{self.deployment_id}: {symbol} {row.get('side')} x{qty} rejected: {reason}")
            elif state == "filled":
                self._mail("fill", "info", f"Fill {symbol}", f"{self.deployment_id}: {symbol} {row.get('side')} x{qty} filled")
        return uid

    def _mail(self, event: str, severity: str, subject: str, body: str) -> None:
        try:
            from ..config import Settings
            from .email_outbox import AlertOutbox

            AlertOutbox(self.db, Settings.load()).enqueue(severity=severity, subject=subject, body=body, event=event)
        except Exception:
            logger.debug("alert enqueue failed", exc_info=True)

    def _emit_order(self, uid: str, row: dict[str, Any], state: str, qty: int, filled: int, reason: str | None, now: str) -> None:
        try:
            from ..data.ws_feed import TELEMETRY_BUS

            TELEMETRY_BUS.emit(
                "orders",
                {
                    "deployment_id": self.deployment_id,
                    "order": {
                        "order_id": uid, "symbol": str(row.get("symbol") or ""), "side": str(row.get("side") or ""),
                        "qty": qty, "filled_qty": filled, "state": state, "reject_reason": reason, "updated_at": now,
                    },
                },
                worker=f"deployment:{self.deployment_id}",
            )
        except Exception:
            logger.debug("order telemetry emit failed", exc_info=True)
