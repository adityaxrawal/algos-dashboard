"""Explicit Order State Machine (`OrderFSM`) for Dhan v2.6 and paper execution."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from ..errors import ExecutionError


class OrderState(str, Enum):
    INTENT = "INTENT"
    RISK_APPROVED = "RISK_APPROVED"
    SUBMITTED = "SUBMITTED"
    ACKED = "ACKED"  # PENDING / TRANSIT at exchange
    PART_TRADED = "PART_TRADED"
    FILLED = "FILLED"  # TRADED
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    MODIFY_REQUESTED = "MODIFY_REQUESTED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


TERMINAL_STATES = frozenset({
    OrderState.FILLED,
    OrderState.CANCELLED,
    OrderState.REJECTED,
    OrderState.EXPIRED,
})

ALLOWED_TRANSITIONS: dict[OrderState, frozenset[OrderState]] = {
    OrderState.INTENT: frozenset({OrderState.RISK_APPROVED, OrderState.REJECTED, OrderState.CANCELLED}),
    OrderState.RISK_APPROVED: frozenset({OrderState.SUBMITTED, OrderState.REJECTED, OrderState.CANCELLED}),
    OrderState.SUBMITTED: frozenset({
        OrderState.ACKED,
        OrderState.PART_TRADED,
        OrderState.FILLED,
        OrderState.REJECTED,
        OrderState.CANCELLED,
        OrderState.EXPIRED,
        OrderState.CANCEL_REQUESTED,
    }),
    OrderState.ACKED: frozenset({
        OrderState.ACKED,
        OrderState.PART_TRADED,
        OrderState.FILLED,
        OrderState.CANCEL_REQUESTED,
        OrderState.MODIFY_REQUESTED,
        OrderState.CANCELLED,
        OrderState.REJECTED,
        OrderState.EXPIRED,
    }),
    OrderState.PART_TRADED: frozenset({
        OrderState.PART_TRADED,
        OrderState.FILLED,
        OrderState.CANCEL_REQUESTED,
        OrderState.MODIFY_REQUESTED,
        OrderState.CANCELLED,
        OrderState.EXPIRED,
    }),
    OrderState.MODIFY_REQUESTED: frozenset({
        OrderState.ACKED,
        OrderState.PART_TRADED,
        OrderState.FILLED,
        OrderState.CANCELLED,
        OrderState.REJECTED,
        OrderState.CANCEL_REQUESTED,
    }),
    OrderState.CANCEL_REQUESTED: frozenset({
        OrderState.CANCELLED,
        OrderState.FILLED,
        OrderState.PART_TRADED,
        OrderState.REJECTED,
    }),
    OrderState.FILLED: frozenset(),
    OrderState.CANCELLED: frozenset(),
    OrderState.REJECTED: frozenset(),
    OrderState.EXPIRED: frozenset(),
}


class InvalidOrderTransition(ExecutionError, ValueError):
    """Raised on any illegal state transition in `OrderStateMachine`."""

    default_code = "INVALID_ORDER_TRANSITION"
    default_retryable = False


def map_dhan_status(raw_status: str) -> OrderState:
    """Normalize Dhan v2.6 `orderStatus` strings onto `OrderState`."""
    s = (raw_status or "").strip().upper()
    if s in ("TRADED", "EXECUTED", "COMPLETED", "FILLED"):
        return OrderState.FILLED
    if s == "PART_TRADED":
        return OrderState.PART_TRADED
    if s in ("PENDING", "TRANSIT", "OPEN", "TRIGGER_PENDING", "TRIGGER PENDING"):
        return OrderState.ACKED
    if s == "CANCELLED":
        return OrderState.CANCELLED
    if s in ("REJECTED", "FAILED"):
        return OrderState.REJECTED
    if s == "EXPIRED":
        return OrderState.EXPIRED
    return OrderState.ACKED


def make_correlation_id(run_id: str, seq: int, tag: str = "") -> str:
    """Build a deterministic Dhan correlationId strictly `<= 30` chars."""
    prefix = "".join(ch for ch in (run_id or "algo") if ch.isalnum() or ch in ("-", "_"))[:16]
    suffix = f"-{seq}"
    if tag:
        clean_tag = "".join(ch for ch in tag if ch.isalnum() or ch in ("-", "_"))
        room = 30 - len(prefix) - len(suffix) - 1
        if room > 0 and clean_tag:
            return f"{prefix}-{clean_tag[:room]}{suffix}"[:30]
    return f"{prefix}{suffix}"[:30]


@dataclass
class OrderRecord:
    order_uid: str
    run_id: str
    correlation_id: str
    symbol: str
    side: str
    quantity: int
    order_type: str
    product: str
    state: OrderState = OrderState.INTENT
    broker_order_id: str = ""
    filled_qty: int = 0
    remaining_qty: int = 0
    avg_price: float = 0.0
    is_protective_stop: bool = False
    parent_order_uid: str = ""
    last_error: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.remaining_qty == 0 and self.filled_qty == 0:
            self.remaining_qty = self.quantity
        if not self.history:
            self.history.append({
                "state": self.state.value,
                "ts": datetime.now(timezone.utc).isoformat(),
                "reason": "created",
            })

    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["state"] = self.state.value
        return d


class OrderStateMachine:
    """In-memory + serializable registry enforcing explicit order lifecycle transitions."""

    def __init__(self, run_id: str = "run") -> None:
        self.run_id = run_id
        self._seq = 0
        self.orders: dict[str, OrderRecord] = {}
        self._by_broker_id: dict[str, str] = {}
        self._by_corr_id: dict[str, str] = {}

    def next_correlation_id(self, tag: str = "") -> str:
        self._seq += 1
        return make_correlation_id(self.run_id, self._seq, tag=tag)

    def create(
        self,
        *,
        symbol: str,
        side: str,
        quantity: int,
        order_type: str,
        product: str,
        correlation_id: str | None = None,
        is_protective_stop: bool = False,
        parent_order_uid: str = "",
    ) -> OrderRecord:
        self._seq += 1
        uid = f"{self.run_id}-{self._seq}"
        cid = (correlation_id or make_correlation_id(self.run_id, self._seq))[:30]
        rec = OrderRecord(
            order_uid=uid,
            run_id=self.run_id,
            correlation_id=cid,
            symbol=symbol,
            side=side,
            quantity=quantity,
            order_type=order_type,
            product=product,
            is_protective_stop=is_protective_stop,
            parent_order_uid=parent_order_uid,
        )
        self.orders[uid] = rec
        self._by_corr_id[cid] = uid
        return rec

    def transition(
        self,
        order_uid: str,
        target: OrderState,
        *,
        broker_order_id: str | None = None,
        reason: str = "",
        error: str = "",
    ) -> OrderRecord:
        rec = self.orders[order_uid]
        allowed = ALLOWED_TRANSITIONS[rec.state]
        if target not in allowed:
            raise InvalidOrderTransition(
                f"Illegal transition for {order_uid} ({rec.symbol}): {rec.state.value} -> {target.value}"
            )
        rec.state = target
        if broker_order_id:
            rec.broker_order_id = broker_order_id
            self._by_broker_id[broker_order_id] = order_uid
        if error:
            rec.last_error = error
        rec.history.append({
            "state": target.value,
            "ts": datetime.now(timezone.utc).isoformat(),
            "reason": reason,
            "filled_qty": rec.filled_qty,
        })
        return rec

    def apply_dhan_update(
        self,
        order_uid: str,
        raw_status: str,
        *,
        broker_order_id: str | None = None,
        filled_qty: int | None = None,
        remaining_qty: int | None = None,
        avg_price: float | None = None,
        reason: str = "",
    ) -> tuple[OrderRecord, int]:
        """Apply a REST/WS broker order update; return `(record, delta_filled_qty)`.

        Handles out-of-order / duplicate status notifications cleanly by returning
        `delta_filled_qty == 0` if `filled_qty` has not strictly increased.
        """
        rec = self.orders[order_uid]
        target = map_dhan_status(raw_status)
        if broker_order_id and not rec.broker_order_id:
            rec.broker_order_id = broker_order_id
            self._by_broker_id[broker_order_id] = order_uid

        if rec.is_terminal and rec.state == target:
            return rec, 0

        prev_filled = rec.filled_qty
        new_filled = prev_filled
        if filled_qty is not None:
            new_filled = max(prev_filled, min(rec.quantity, int(filled_qty)))
        elif remaining_qty is not None:
            computed = max(0, rec.quantity - int(remaining_qty))
            new_filled = max(prev_filled, min(rec.quantity, computed))
        elif target == OrderState.FILLED:
            new_filled = rec.quantity

        delta = max(0, new_filled - prev_filled)
        rec.filled_qty = new_filled
        rec.remaining_qty = max(0, rec.quantity - new_filled)
        if avg_price is not None and avg_price > 0:
            rec.avg_price = float(avg_price)

        if target == rec.state and target in (OrderState.ACKED, OrderState.PART_TRADED):
            if delta > 0:
                rec.history.append({
                    "state": target.value,
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "reason": reason or "partial_delta",
                    "filled_qty": rec.filled_qty,
                })
            return rec, delta

        self.transition(order_uid, target, broker_order_id=broker_order_id, reason=reason, error=reason if target == OrderState.REJECTED else "")
        return rec, delta

    def find_by_broker_id(self, broker_order_id: str) -> OrderRecord | None:
        uid = self._by_broker_id.get(broker_order_id)
        return self.orders.get(uid) if uid else None

    def find_by_correlation_id(self, correlation_id: str) -> OrderRecord | None:
        uid = self._by_corr_id.get(correlation_id)
        return self.orders.get(uid) if uid else None

    def active_orders(self) -> list[OrderRecord]:
        return [rec for rec in self.orders.values() if not rec.is_terminal]

    def dump_state(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "seq": self._seq,
            "orders": [r.as_dict() for r in self.orders.values()],
        }

    def load_state(self, payload: dict[str, Any]) -> None:
        self._seq = int(payload.get("seq", 0))
        self.orders.clear()
        self._by_broker_id.clear()
        self._by_corr_id.clear()
        for row in payload.get("orders", []):
            rec = OrderRecord(
                order_uid=row["order_uid"],
                run_id=row["run_id"],
                correlation_id=row["correlation_id"],
                symbol=row["symbol"],
                side=row["side"],
                quantity=int(row["quantity"]),
                order_type=row["order_type"],
                product=row["product"],
                state=OrderState(row["state"]),
                broker_order_id=str(row.get("broker_order_id", "")),
                filled_qty=int(row.get("filled_qty", 0)),
                remaining_qty=int(row.get("remaining_qty", 0)),
                avg_price=float(row.get("avg_price", 0.0)),
                is_protective_stop=bool(row.get("is_protective_stop", False)),
                parent_order_uid=str(row.get("parent_order_uid", "")),
                last_error=str(row.get("last_error", "")),
                history=list(row.get("history", [])),
            )
            self.orders[rec.order_uid] = rec
            if rec.broker_order_id:
                self._by_broker_id[rec.broker_order_id] = rec.order_uid
            self._by_corr_id[rec.correlation_id] = rec.order_uid
