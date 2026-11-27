"""Live broker backed by Dhan's official `dhanhq` SDK.

Only import `dhanhq` here (optional extra: pip install algo-dashboard[live]).
Orders are sent with the venue `security_id` and `exchange_segment` from the
`Instrument`, and our `correlationId` (= `OrderIntent.tag`) so an order can be
reconciled without guessing. After submission the broker polls order status for
a bounded window and returns a `Fill` with the actual traded price/quantity —
the trading loop must only update portfolio state from real fills.

Note: `IDX_I` spot indices are not tradable on Dhan; index *derivatives*
(`FUTIDX`/`OPTIDX`) route to `NSE_FNO`, which is what the scenario configs use.
"""

from __future__ import annotations

import logging
import time

import pandas as pd

from ..backtest.costs import CostModel
from ..data.instruments import INDEX_SEEDS
from ..types import Fill, Instrument, OrderIntent, OrderType, ProductType, Segment, Side
from .broker import Broker, OrderResult

logger = logging.getLogger(__name__)

_ORDER_TYPE = {
    OrderType.MARKET: "MARKET",
    OrderType.LIMIT: "LIMIT",
    OrderType.STOP_MARKET: "STOP_LOSS_MARKET",
    OrderType.STOP_LIMIT: "STOP_LOSS",
}

_FILLED_STATUSES = {"TRADED", "EXECUTED", "COMPLETED", "FILLED"}
_REJECTED_STATUSES = {"REJECTED", "CANCELLED", "EXPIRED", "FAILED"}


class DhanBroker(Broker):
    def __init__(
        self,
        client_id: str,
        access_token: str,
        default_product: ProductType = ProductType.INTRADAY,
        cost_model: CostModel | None = None,
        fill_timeout_s: float = 5.0,
        fill_poll_s: float = 0.5,
        instruments: dict[str, Instrument] | None = None,
        _client=None,
    ) -> None:
        if _client is not None:
            self._dhan = _client
        else:
            try:
                from dhanhq import DhanContext, dhanhq  # type: ignore
            except ImportError as exc:  # pragma: no cover
                raise RuntimeError("pip install dhanhq (or algo-dashboard[live]) to use DhanBroker") from exc
            self._dhan = dhanhq(DhanContext(client_id, access_token))
        self.default_product = default_product
        self.costs = cost_model or CostModel()
        self.fill_timeout_s = fill_timeout_s
        self.fill_poll_s = fill_poll_s
        self.instruments = instruments or {}
        self._sec_to_sym = {str(inst.security_id): sym for sym, inst in self.instruments.items()}
        self._dp_charged: set[tuple[object, str]] = set()

    # ---- Broker interface -------------------------------------------------

    def place(
        self,
        intent: OrderIntent,
        instrument: Instrument,
        ref_price: float,
        timeout_s: float | None = None,
    ) -> OrderResult:
        if instrument.segment == Segment.IDX_I or instrument.instrument_type.upper() == "INDEX":
            return OrderResult(
                False,
                "",
                f"spot index {instrument.symbol} ({instrument.segment.value}) is data-only and not tradable; "
                f"resolve an NSE_FNO contract via InstrumentMaster",
            )
        seed = INDEX_SEEDS.get(instrument.symbol.upper())
        if (
            instrument.segment == Segment.NSE_FNO
            and seed is not None
            and str(instrument.security_id) == str(seed.security_id)
        ):
            return OrderResult(
                False,
                "",
                f"spot index security_id {instrument.security_id} cannot be placed on NSE_FNO; "
                f"resolve an active contract via InstrumentMaster",
            )
        segment = self._segment_for(instrument)
        order_type = _ORDER_TYPE.get(intent.order_type, "MARKET")
        # Dhan requires price=0 for MARKET and STOP_LOSS_MARKET (SL-M) orders.
        price = (
            0.0
            if order_type in ("MARKET", "STOP_LOSS_MARKET")
            else float(intent.limit_price or ref_price)
        )
        trigger = float(intent.stop_price or 0)

        try:
            raw = self._dhan.place_order(
                security_id=str(instrument.security_id),
                exchange_segment=segment,
                transaction_type=intent.side.value,
                quantity=int(intent.quantity),
                order_type=order_type,
                product_type=intent.product.value,
                price=price,
                trigger_price=trigger,
                validity="DAY",
                tag=intent.tag or None,
            )
        except Exception as exc:  # SDK raises on transport errors
            logger.exception("Dhan order failed")
            return OrderResult(False, "", f"transport error: {exc}")

        status = raw.get("status") if isinstance(raw, dict) else "failure"
        order_id = str((raw.get("data") or {}).get("orderId", "")) if isinstance(raw, dict) else ""
        message = str(raw.get("remarks", "")) if isinstance(raw, dict) else str(raw)
        if status != "success":
            logger.error("Dhan rejected order: %s", message)
            return OrderResult(False, order_id, message or "order rejected")

        logger.info(
            "Dhan order placed id=%s %s %s (%s) x%d",
            order_id, intent.side.value, intent.symbol, instrument.security_id, intent.quantity,
        )
        fill = self._await_fill(order_id, intent, instrument, timeout_s=timeout_s)
        if fill is not None:
            return OrderResult(True, order_id, "filled", fill=fill)
        return OrderResult(True, order_id, "submitted, fill pending")

    def cancel(self, order_id: str) -> bool:
        raw = self._dhan.cancel_order(order_id)
        return isinstance(raw, dict) and raw.get("status") == "success"

    def open_orders(self) -> list[dict]:
        raw = self._dhan.get_order_list()
        data = raw.get("data") if isinstance(raw, dict) else None
        if not isinstance(data, list):
            return []
        return [o for o in data if str(o.get("orderStatus", "")).upper() in ("PENDING", "TRIGGER PENDING", "OPEN")]

    def positions(self) -> dict[str, int]:
        return {d["symbol"]: d["quantity"] for d in self.position_details()}

    def position_details(self) -> list[dict]:
        """Return broker positions mapped to strategy symbols with productType and avg_price."""
        raw = self._dhan.get_positions() if hasattr(self._dhan, "get_positions") else {}
        data = raw.get("data") if isinstance(raw, dict) else None
        out: list[dict] = []
        if isinstance(data, list):
            for row in data:
                sec_id = str(row.get("securityId") or "")
                sym = self._sec_to_sym.get(sec_id) or str(row.get("tradingSymbol") or sec_id)
                qty = int(float(row.get("netQty") or row.get("quantity") or 0))
                if not sym or not qty:
                    continue
                prod_raw = str(row.get("productType") or self.default_product.value).upper()
                try:
                    product = ProductType(prod_raw)
                except ValueError:
                    product = self.default_product
                avg = _first_float(row, ("costPrice", "buyAvg", "sellAvg", "netAvg")) or 0.0
                out.append({"symbol": sym, "security_id": sec_id, "quantity": qty, "product": product, "avg_price": avg})
        return out

    def check_order(self, order_id: str, intent: OrderIntent, instrument: Instrument) -> tuple[str, Fill | None, str]:
        """Query current venue state for a pending order: ('filled'|'rejected'|'pending', fill, reason)."""
        order = self._order_status(order_id)
        if not order:
            return "pending", None, ""
        state = str(order.get("orderStatus", "")).upper()
        if state in _FILLED_STATUSES:
            fill = self._build_fill(order, intent, instrument)
            if fill is None:
                return "pending", None, "filled status missing valid tradedPrice or quantity"
            return "filled", fill, ""
        if state in _REJECTED_STATUSES:
            return "rejected", None, str(order.get("rejectionReason", "") or state)
        return "pending", None, ""

    def funds(self) -> dict:
        raw = self._dhan.get_fund_limits() if hasattr(self._dhan, "get_fund_limits") else {}
        return raw.get("data", {}) if isinstance(raw, dict) else {}

    def reconcile(self, correlation_id: str) -> dict:
        """Fetch order status by our correlationId (idempotency check)."""
        raw = self._dhan.get_order_by_correlationID(correlation_id)
        return raw.get("data", {}) if isinstance(raw, dict) else {}

    # ---- internals --------------------------------------------------------

    @staticmethod
    def _segment_for(instrument: Instrument) -> str:
        if instrument.segment == Segment.IDX_I:
            raise ValueError(f"spot index segment IDX_I ({instrument.symbol}) is not tradable")
        if instrument.segment == Segment.NSE_FNO:
            return "NSE_FNO"
        return "NSE_EQ"

    def _await_fill(
        self, order_id: str, intent: OrderIntent, instrument: Instrument, timeout_s: float | None = None
    ) -> Fill | None:
        """Bounded poll of order status; returns a Fill once the venue reports it."""
        wait = self.fill_timeout_s if timeout_s is None else max(0.0, float(timeout_s))
        deadline = time.monotonic() + wait
        while time.monotonic() <= deadline:
            order = self._order_status(order_id)
            if order:
                state = str(order.get("orderStatus", "")).upper()
                if state in _FILLED_STATUSES:
                    return self._build_fill(order, intent, instrument)
                if state in _REJECTED_STATUSES:
                    logger.error("Dhan order %s ended %s: %s", order_id, state, order.get("rejectionReason", ""))
                    return None
            if wait <= 0 or self.fill_poll_s <= 0:
                break
            time.sleep(min(self.fill_poll_s, max(0.0, deadline - time.monotonic())))
        logger.warning("Dhan order %s fill not confirmed within %.2fs (tracking asynchronously)", order_id, wait)
        return None

    def _order_status(self, order_id: str) -> dict:
        try:
            raw = self._dhan.get_order_by_id(order_id)
        except Exception:  # noqa: BLE001 - transient; keep polling
            return {}
        if not isinstance(raw, dict):
            return {}
        data = raw.get("data")
        return data if isinstance(data, dict) else {}

    def _build_fill(self, order: dict, intent: OrderIntent, instrument: Instrument) -> Fill | None:
        price = _first_float(order, ("tradedPrice", "averageTradedPrice", "avgTradedPrice", "price"))
        if price is None or price <= 0:
            logger.error("Dhan order fill missing valid tradedPrice: %s", order)
            return None
        qty = _first_float(order, ("tradedQuantity", "filledQuantity", "filledQty"))
        remaining = _first_float(order, ("remainingQuantity",))
        if qty is None or qty <= 0:
            if remaining is None:
                logger.error("Dhan order fill missing valid tradedQuantity/remainingQuantity: %s", order)
                return None
            qty = max(float(intent.quantity) - remaining, 0.0)
        qty_i = int(qty)
        if qty_i <= 0:
            logger.error("Dhan order fill resolved to zero quantity: %s", order)
            return None

        ts = _order_ts(order)
        dp_key = (ts.date(), intent.symbol)
        charge_dp = (not instrument.is_deriv) and intent.product == ProductType.CNC and intent.side == Side.SELL and (dp_key not in self._dp_charged)
        breakdown = self.costs.fill_cost(
            price, qty_i, intent.side.value, intent.product,
            instrument.segment, instrument.instrument_type,
            charge_dp=charge_dp,
        )
        if charge_dp and breakdown.get("dp_charge", 0.0) > 0:
            self._dp_charged.add(dp_key)
        return Fill(
            symbol=intent.symbol,
            side=intent.side,
            quantity=qty_i,
            price=price,
            timestamp=ts,
            costs=breakdown,
            tag=intent.tag,
        )


def _first_float(row: dict, keys: tuple[str, ...]) -> float | None:
    for key in keys:
        if key in row and row[key] is not None:
            try:
                return float(row[key])
            except (TypeError, ValueError):
                continue
    return None


def _order_ts(order: dict) -> pd.Timestamp:
    for key in ("orderDateTime", "orderTime", "updatedTime", "exchangeTime"):
        if order.get(key):
            try:
                return pd.Timestamp(order[key])
            except (TypeError, ValueError):
                continue
    return pd.Timestamp.now(tz="Asia/Kolkata")
