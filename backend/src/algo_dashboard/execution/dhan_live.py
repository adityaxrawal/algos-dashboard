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
import uuid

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
_PARTIAL_STATUSES = {"PART_TRADED"}
_OPEN_STATUSES = {"PENDING", "TRANSIT", "TRIGGER_PENDING", "TRIGGER PENDING", "OPEN", "PART_TRADED"}
_REJECTED_STATUSES = {"REJECTED", "CANCELLED", "EXPIRED", "FAILED"}


def slice_by_freeze_qty(quantity: int, freeze_qty: int, lot_size: int = 1) -> list[int]:
    """Split an order exceeding NSE `freeze_qty` into freeze-compliant lot multiples."""
    qty = int(quantity)
    step = max(int(lot_size or 1), 1)
    if freeze_qty <= 0 or qty <= freeze_qty:
        return [qty] if qty > 0 else []
    max_slice = max((freeze_qty // step) * step, step)
    slices: list[int] = []
    rem = qty
    while rem > 0:
        chunk = min(rem, max_slice)
        slices.append(chunk)
        rem -= chunk
    return slices


class DhanHttpAdapter:
    """Adapts `DhanClient` REST methods to the `DhanBroker` SDK surface."""

    def __init__(self, client) -> None:
        self.client = client

    def place_order(
        self,
        *,
        security_id: str,
        exchange_segment: str,
        transaction_type: str,
        quantity: int,
        order_type: str,
        product_type: str,
        price: float,
        trigger_price: float,
        validity: str = "DAY",
        tag: str | None = None,
    ) -> dict:
        payload = {
            "transactionType": transaction_type,
            "exchangeSegment": exchange_segment,
            "productType": product_type,
            "orderType": order_type,
            "validity": validity,
            "securityId": str(security_id),
            "quantity": int(quantity),
            "price": float(price),
            "triggerPrice": float(trigger_price),
        }
        if tag:
            payload["correlationId"] = str(tag)[:30]
        raw = self.client.place_order(payload)
        return {"status": "success", "data": raw} if "orderId" in raw else raw

    def place_super_order(
        self,
        *,
        security_id: str,
        exchange_segment: str,
        transaction_type: str,
        quantity: int,
        order_type: str,
        product_type: str,
        price: float,
        target_price: float,
        stop_loss_price: float,
        trailing_jump: float = 0.0,
        tag: str | None = None,
    ) -> dict:
        payload = {
            "transactionType": transaction_type,
            "exchangeSegment": exchange_segment,
            "productType": product_type,
            "orderType": order_type,
            "securityId": str(security_id),
            "quantity": int(quantity),
            "price": float(price),
            "targetPrice": float(target_price),
            "stopLossPrice": float(stop_loss_price),
            "trailingJump": float(trailing_jump),
        }
        if tag:
            payload["correlationId"] = str(tag)[:30]
        raw = self.client.place_super_order(payload)
        return {"status": "success", "data": raw} if "orderId" in raw else raw

    def modify_order(
        self,
        *,
        order_id: str,
        order_type: str,
        leg_name: str,
        quantity: int,
        price: float,
        trigger_price: float,
        disclosed_quantity: int = 0,
        validity: str = "DAY",
    ) -> dict:
        raw = self.client.modify_order(
            order_id,
            {
                "orderType": order_type,
                "legName": leg_name,
                "quantity": int(quantity),
                "price": float(price),
                "triggerPrice": float(trigger_price),
                "disclosedQuantity": int(disclosed_quantity),
                "validity": validity,
            },
        )
        return {"status": "success", "data": raw} if "orderId" in raw else raw

    def cancel_order(self, order_id: str) -> dict:
        raw = self.client.cancel_order(order_id)
        return {"status": "success", "data": raw} if "status" not in raw else raw

    def get_order_by_id(self, order_id: str) -> dict:
        raw = self.client.get_order_by_id(order_id)
        return {"status": "success", "data": raw} if "orderStatus" in raw else raw

    def get_order_by_correlationID(self, correlation_id: str) -> dict:
        raw = self.client.get_order_by_correlation_id(correlation_id)
        return {"status": "success", "data": raw} if "orderId" in raw or "orderStatus" in raw else raw

    def get_order_list(self) -> dict:
        return {"status": "success", "data": self.client.order_list()}

    def get_positions(self) -> dict:
        return {"status": "success", "data": self.client.positions()}

    def get_fund_limits(self) -> dict:
        return {"status": "success", "data": self.client.fund_limits()}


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
        fsm=None,
        margin_client=None,
    ) -> None:
        self._margin = margin_client  # a DhanClient (margin_calculator); None disables the pre-entry margin check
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
        self.fsm = fsm

    def register_instruments(self, items: dict[str, Instrument]) -> None:
        """Option contracts discovered after start: map their security ids back to symbols for fills and reconciliation."""
        self.instruments.update(items)
        self._sec_to_sym.update({str(i.security_id): sym for sym, i in items.items()})

    @classmethod
    def from_dhan_client(
        cls,
        client,
        *,
        default_product: ProductType = ProductType.INTRADAY,
        cost_model: CostModel | None = None,
        fill_timeout_s: float = 5.0,
        fill_poll_s: float = 0.5,
        instruments: dict[str, Instrument] | None = None,
        fsm=None,
    ) -> DhanBroker:
        return cls(
            client_id=client.client_id,
            access_token="",  # nosec B106 - empty placeholder; auth lives in the wrapped DhanClient
            default_product=default_product,
            cost_model=cost_model,
            fill_timeout_s=fill_timeout_s,
            fill_poll_s=fill_poll_s,
            instruments=instruments,
            _client=DhanHttpAdapter(client),
            fsm=fsm,
            margin_client=client,
        )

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
        if instrument.instrument_type.upper().startswith("OPT") and intent.order_type == OrderType.STOP_MARKET:
            return OrderResult(
                False,
                "",
                "SL-M (STOP_LOSS_MARKET) is disallowed on NSE options; use STOP_LOSS (STOP_LIMIT) with limit band",
            )
        if (blocked := self._margin_gate(intent, instrument, ref_price, segment)) is not None:
            return OrderResult(False, "", blocked)
        use_super = self.supports_super_order(intent)
        levels: tuple[float, float, float] | None = None
        if use_super:
            checked = self._super_levels(intent, float(intent.limit_price or ref_price))
            if isinstance(checked, str):
                return OrderResult(False, "", checked)  # never send a nonsensical bracket
            levels = checked
        # Dhan de-duplicates on correlationId, so it must be unique per ORDER (strategy tags repeat across an
        # entry and its exit — reusing the tag made the exit a silent no-op that echoed the entry). It stays
        # stable across the retries/reconcile lookups inside this one place() call, which is what makes
        # a timed-out submit safe to recover.
        corr_id = f"{(intent.tag or 'o')[:17]}-{uuid.uuid4().hex[:12]}"
        order_type = _ORDER_TYPE.get(intent.order_type, "MARKET")
        # Dhan requires price=0 for MARKET and STOP_LOSS_MARKET (SL-M) orders.
        price = (
            0.0
            if order_type in ("MARKET", "STOP_LOSS_MARKET")
            else float(intent.limit_price or ref_price)
        )
        trigger = float(intent.stop_price or 0)

        try:
            if use_super and levels is not None:
                raw = self._dhan.place_super_order(
                    security_id=str(instrument.security_id), exchange_segment=segment, transaction_type=intent.side.value,
                    quantity=int(intent.quantity), order_type="LIMIT" if order_type == "LIMIT" else "MARKET",
                    product_type=intent.product.value, price=float(intent.limit_price or ref_price), target_price=levels[0],
                    stop_loss_price=levels[1], trailing_jump=levels[2], tag=corr_id,
                )
            else:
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
                    tag=corr_id,
                )
        except Exception as exc:  # SDK raises on transport errors; check correlationId before retry
            if corr_id and hasattr(self._dhan, "get_order_by_correlationID"):
                try:
                    existing = self.reconcile(corr_id)
                    if existing and existing.get("orderId"):
                        oid = str(existing["orderId"])
                        logger.warning("Recovered timed-out submit via correlationId=%s -> orderId=%s", corr_id, oid)
                        fill = self._await_fill(oid, intent, instrument, timeout_s=timeout_s)
                        if fill is not None:
                            return OrderResult(True, oid, "filled (reconciled)", fill=fill)
                        return OrderResult(True, oid, "submitted (reconciled), fill pending")
                except Exception as rec_exc:  # noqa: BLE001
                    logger.debug("reconcile after place error failed for %s: %s", corr_id, rec_exc)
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

    def supports_super_order(self, intent: OrderIntent) -> bool:
        """True when this entry carries a bracket and the client can place a Dhan Super Order (entry + target + stop + trail).
        The loop then does NOT emulate the exits itself — the exchange side owns them."""
        return bool((intent.meta or {}).get("bracket")) and hasattr(self._dhan, "place_super_order") and intent.order_type in (OrderType.MARKET, OrderType.LIMIT)

    def _super_levels(self, intent: OrderIntent, price: float) -> tuple[float, float, float] | str:
        """(target, stop, trailing jump) or a reason the bracket cannot be sent."""
        br = (intent.meta or {}).get("bracket") or {}
        try:
            stop, target, trail = float(br["stop"]), float(br["target"]), float(br.get("trail") or 0)
        except (KeyError, TypeError, ValueError):
            return "invalid bracket: needs numeric stop and target"
        long = intent.side == Side.BUY
        if trail < 0 or (long and not stop < price < target) or (not long and not target < price < stop):
            return "invalid bracket: stop and target must sit on opposite sides of the entry price, in the trade's direction"
        return target, stop, trail

    def _margin_gate(self, intent: OrderIntent, instrument: Instrument, ref_price: float, segment: str) -> str | None:
        """For F&O orders that open or grow exposure, ask Dhan's margin calculator and refuse when the account is short.
        Risk-reducing orders are never blocked; if the calculator cannot be reached the ENTRY is refused (fail closed)."""
        if self._margin is None or segment != "NSE_FNO":
            return None
        if (intent.meta or {}).get("margin_prechecked"):
            return None  # a leg of a group whose whole basket passed `group_margin_check` (QS-STR-06)
        try:
            held = self.positions().get(intent.symbol, 0)
        except Exception:  # noqa: BLE001 - unknown position: treat as no position, so the check still runs
            held = 0
        if held and held * intent.side.sign < 0 and abs(held) >= intent.quantity:
            return None
        try:
            m = self._margin.margin_calculator(
                security_id=str(instrument.security_id), exchange_segment=segment, transaction_type=intent.side.value,
                quantity=int(intent.quantity), product_type=intent.product.value,
                price=float(intent.limit_price or ref_price), trigger_price=float(intent.stop_price or 0),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("margin calculator failed for %s: %s", intent.symbol, exc)
            return f"margin check unavailable ({exc}); entry refused"
        if m.insufficientBalance > 0:
            return (f"Insufficient margin: need ₹{m.totalMargin:,.0f}, available ₹{m.availableBalance:,.0f} "
                    f"(short by ₹{m.insufficientBalance:,.0f})")
        return None

    def group_margin_check(self, legs: list[OrderIntent], instruments: dict[str, Instrument], prices: dict[str, float]) -> str | None:
        """Margin for a leg group as ONE basket (Dhan `/margincalculator/multi`, existing positions included, so a hedge
        counts) against the account's available balance. Fails closed: if either call fails the group is refused."""
        if self._margin is None:
            return None
        scrips = [{
            "securityId": str(instruments[leg.symbol].security_id), "exchangeSegment": self._segment_for(instruments[leg.symbol]),
            "transactionType": leg.side.value, "quantity": int(leg.quantity), "productType": leg.product.value,
            "price": float(leg.limit_price or prices.get(leg.symbol, 0.0)), "triggerPrice": float(leg.stop_price or 0),
        } for leg in legs]
        try:
            need = self._margin.margin_calculator_multi(scrips, include_position=True)
            funds = self._margin.fund_limits()
            available = float(funds.get("availabelBalance", funds.get("availableBalance")))  # Dhan's spelling first
        except Exception as exc:  # noqa: BLE001
            logger.warning("group margin check failed: %s", exc)
            return f"margin check unavailable ({exc}); group refused"
        if need > available:
            return f"Insufficient margin for the group: need ₹{need:,.0f}, available ₹{available:,.0f}"
        return None

    def cancel(self, order_id: str) -> bool:
        raw = self._dhan.cancel_order(order_id)
        return isinstance(raw, dict) and raw.get("status") == "success"

    def modify(
        self,
        order_id: str,
        *,
        order_type: OrderType,
        quantity: int,
        price: float = 0.0,
        trigger_price: float = 0.0,
        validity: str = "DAY",
    ) -> bool:
        dhan_ot = _ORDER_TYPE.get(order_type, "MARKET")
        if hasattr(self._dhan, "modify_order"):
            raw = self._dhan.modify_order(
                order_id=str(order_id),
                order_type=dhan_ot,
                leg_name="ENTRY_LEG",
                quantity=int(quantity),
                price=float(price),
                trigger_price=float(trigger_price),
                disclosed_quantity=0,
                validity=validity,
            )
            return isinstance(raw, dict) and raw.get("status") == "success"
        return False

    def open_orders(self) -> list[dict]:
        raw = self._dhan.get_order_list()
        data = raw.get("data") if isinstance(raw, dict) else None
        if not isinstance(data, list):
            return []
        return [o for o in data if str(o.get("orderStatus", "")).upper() in _OPEN_STATUSES]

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
        """Query current venue state for a pending order: ('filled'|'part_traded'|'rejected'|'pending', fill, reason)."""
        order = self._order_status(order_id)
        if not order:
            return "pending", None, ""
        state = str(order.get("orderStatus", "")).upper()
        if state in _FILLED_STATUSES:
            fill = self._build_fill(order, intent, instrument)
            if fill is None:
                return "pending", None, "filled status missing valid tradedPrice or quantity"
            return "filled", fill, ""
        if state in _PARTIAL_STATUSES:
            fill = self._build_fill(order, intent, instrument)
            if fill is not None:
                return "part_traded", fill, ""
            return "pending", None, "part_traded missing tradedPrice or quantity"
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
