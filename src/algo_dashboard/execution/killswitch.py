"""Three-layer Kill Switch (Engine -> Direct API Fallback -> Dhan Account Kill Switch)."""

from __future__ import annotations

import logging
import time
from typing import Any

from ..db import StateRepository

logger = logging.getLogger(__name__)


def _f(item: Any, key: str, default: Any = "") -> Any:
    """Read a field from a Dhan payload that may be a dict (DhanClient) or a model object."""
    return item.get(key, default) if isinstance(item, dict) else getattr(item, key, default)


class KillSwitchCoordinator:
    """Coordinates 3 escalating emergency stop layers."""

    def __init__(self, repo: StateRepository | None = None) -> None:
        self.repo = repo

    def trigger_layer1(self, loops: list[Any], *, reason: str = "operator kill switch") -> dict[str, Any]:
        """Layer 1: tell active engine loop(s) to engage kill switch, cancel open orders, and flatten."""
        flattened: list[str] = []
        cancelled_orders = 0
        for loop in loops:
            try:
                if hasattr(loop, "risk") and hasattr(loop.risk, "engage_kill_switch"):
                    loop.risk.engage_kill_switch()
                if hasattr(loop, "broker") and hasattr(loop.broker, "open_orders"):
                    for o in loop.broker.open_orders():
                        oid = str(o.get("orderId") or o.get("order_id") or "")
                        if oid and loop.broker.cancel(oid):
                            cancelled_orders += 1
                if hasattr(loop, "square_off_all"):
                    loop.square_off_all()
                elif hasattr(loop, "square_off"):
                    loop.square_off()
                if hasattr(loop, "request_stop"):
                    loop.request_stop()
                name = getattr(getattr(loop, "cfg", None), "strategy_name", "loop")
                flattened.append(name)
            except Exception:
                logger.exception("Layer 1 kill failed on loop %s", loop)

        if self.repo is not None:
            self.repo.record_audit(
                actor="system",
                action="kill_layer_1",
                target=",".join(flattened) or "none",
                details={"reason": reason, "cancelled_orders": cancelled_orders},
            )
        return {"layer": 1, "loops": flattened, "cancelled_orders": cancelled_orders, "reason": reason}

    def trigger_layer2(
        self,
        *,
        broker=None,
        dhan_client=None,
        instruments: dict[str, Any] | None = None,
        prices: dict[str, float] | None = None,
        ack_check=None,
        ack_timeout_s: float = 3.0,
    ) -> dict[str, Any]:
        """Layer 2: Direct API fallback if engine fails to acknowledge within `ack_timeout_s`."""
        deadline = time.monotonic() + max(0.0, ack_timeout_s)
        while ack_check is not None and time.monotonic() < deadline:
            if ack_check():
                return {"layer": 2, "skipped": True, "reason": "engine acknowledged Layer 1"}
            time.sleep(0.05)

        cancelled = 0
        positions_closed = False
        if dhan_client is not None:
            for ord_item in dhan_client.get_orders():
                status = str(_f(ord_item, "orderStatus")).upper()
                oid = str(_f(ord_item, "orderId"))
                if oid and status in ("PENDING", "TRANSIT", "PART_TRADED", "TRIGGER_PENDING", "OPEN"):
                    dhan_client.cancel_order(oid)
                    cancelled += 1
            res = dhan_client.close_all_positions()
            positions_closed = res.get("status") in ("accepted", "ok") or bool(res)
        elif broker is not None:
            for o in broker.open_orders():
                oid = str(o.get("orderId") or o.get("order_id") or "")
                if oid and broker.cancel(oid):
                    cancelled += 1
            if instruments is not None:
                broker.close_all(prices or {}, instruments)
            positions_closed = True

        if self.repo is not None:
            self.repo.record_audit(
                actor="api_fallback",
                action="kill_layer_2",
                target="dhan_account",
                details={"cancelled_orders": cancelled, "positions_closed": positions_closed},
            )
        return {"layer": 2, "cancelled_orders": cancelled, "positions_closed": positions_closed}

    def trigger_layer3(
        self,
        dhan_client,
        *,
        confirmed: bool = False,
        verify_flat: bool = True,
    ) -> dict[str, Any]:
        """Layer 3: Activate Dhan's account-level kill switch (`POST /v2/killswitch?killSwitchStatus=ACTIVATE`).

        Requires explicit `confirmed=True` and checks that open positions and pending orders are clear
        (matching Dhan's rule: account kill switch disables trading for the rest of the day).
        """
        if not confirmed:
            raise PermissionError(
                "Layer 3 Dhan account kill switch disables trading for the rest of the day; pass confirmed=True"
            )
        if verify_flat:
            open_pos = [p for p in dhan_client.get_positions() if int(float(_f(p, "netQty", 0) or 0)) != 0]
            open_ord = [
                o
                for o in dhan_client.get_orders()
                if str(_f(o, "orderStatus")).upper()
                in ("PENDING", "TRANSIT", "PART_TRADED", "TRIGGER_PENDING", "OPEN")
            ]
            if open_pos or open_ord:
                raise RuntimeError(
                    f"Cannot activate Dhan Layer 3 kill switch with open positions ({len(open_pos)}) "
                    f"or pending orders ({len(open_ord)}); close via Layer 1/2 first."
                )

        resp = dhan_client.set_kill_switch("ACTIVATE")
        if self.repo is not None:
            self.repo.record_audit(
                actor="owner",
                action="kill_layer_3",
                target="dhan_account",
                details={"response": resp},
            )
        return {"layer": 3, "activated": True, "response": resp}
