"""Local Fake DhanHQ v2.6 REST + WebSocket server with fault injection."""

from __future__ import annotations

import asyncio
import json
import socket
import struct
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, ClassVar, Self

import uvicorn
from fastapi import (
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import JSONResponse

from ..clock import ist_now


@dataclass
class FaultConfig:
    """Fault-injection switches for Section 11 & 12 tests."""

    force_401: bool = False
    force_429_remaining: int = 0
    force_500_remaining: int = 0
    ip_mismatch: bool = False
    reject_next_order_reason: str = ""
    partial_fill_ratio: float | None = None  # e.g. 0.5 fills half on submit, rest on next trigger
    auto_fill_market: bool = True
    insufficient_margin: bool = False
    freeze_qty_limit: int = 1800
    circuit_locked_securities: set[str] = field(default_factory=set)
    cancel_loses_race_to_fill: bool = False
    delay_rest_ack_after_ws_fill_s: float = 0.0
    duplicate_ws_events: bool = False
    out_of_order_ws_events: bool = False
    corrupt_schema_path: str = ""
    force_dh904_remaining: int = 0  # Dhan "rate limit exceeded" (HTTP 429, errorCode DH-904)
    enforce_rate_limits: bool = False  # server-side token buckets with Dhan's published limits
    place_order_delay_s: float = 0.0  # slow order ack (kill-switch-mid-order fault injection)


class FakeDhanState:
    def __init__(self, client_id: str = "1000000001", access_token: str = "fake-jwt-token") -> None:
        self.client_id = client_id
        self.access_token = access_token
        self.available_balance: float = 300_000.0
        self.token_validity: str | None = None  # dd/mm/yyyy HH:MM; None = the legacy fixed value
        self.utilized_amount: float = 0.0
        self.kill_switch_status: str = "INACTIVE"
        self.primary_ip: str = "127.0.0.1"
        self.secondary_ip: str = ""
        self.faults = FaultConfig()
        self.rate_limited_responses = 0  # 429s this server actually returned
        self._buckets: dict[str, tuple[float, float]] = {}  # category -> (tokens, last_monotonic)

        self._lock = threading.RLock()
        self._order_seq = 1000
        self._trade_seq = 5000
        self.orders: dict[str, dict[str, Any]] = {}
        self.correlation_index: dict[str, str] = {}
        self.trades: list[dict[str, Any]] = []
        self.positions: dict[tuple[str, str], dict[str, Any]] = {}
        self.holdings: list[dict[str, Any]] = []
        self.quote_tick = 0.05  # M31.4: /marketfeed/quote depth levels sit this far apart around the LTP
        self.ltp_map: dict[tuple[str, str], float] = {
            ("IDX_I", "13"): 25600.0,
            ("IDX_I", "25"): 52000.0,
            ("NSE_EQ", "1333"): 857.25,
            ("NSE_EQ", "11536"): 3900.0,
            ("NSE_FNO", "49081"): 25650.0,
        }
        self.option_expiries: list[str] = []  # tests set these (+ option_chains[expiry] = Dhan's `data` payload)
        self.option_chains: dict[str, dict[str, Any]] = {}
        self.instrument_csv: dict[str, str] = {
            "NSE_FNO": (
                "exch_id,segment,security_id,instrument,underlying_symbol,symbol_name,"
                "display_name,lot_size,sm_expiry_date,strike_price,option_type,tick_size,sm_freeze_qty,asm_gsm_flag\n"
                "NSE,D,49081,FUTIDX,NIFTY,NIFTY-DEC2026-FUT,NIFTY DEC FUT,65,2026-12-29,0,,5.0,1756,N\n"
                "NSE,D,49082,OPTIDX,NIFTY,NIFTY-DEC2026-25600-CE,NIFTY 25600 CE,65,2026-12-22,25600,CE,5.0,1756,N\n"
                "NSE,D,49083,FUTIDX,BANKNIFTY,BANKNIFTY-DEC2026-FUT,BANKNIFTY DEC FUT,30,2026-12-29,0,,5.0,901,N\n"
            ),
            "NSE_EQ": (
                "exch_id,segment,security_id,instrument,underlying_symbol,symbol_name,"
                "display_name,lot_size,sm_expiry_date,strike_price,option_type,tick_size,sm_freeze_qty,asm_gsm_flag\n"
                "NSE,E,1333,EQUITY,HDFCBANK,HDFCBANK,HDFCBANK LTD,1,,0,,0.05,0,N\n"
                "NSE,E,11536,EQUITY,TCS,TCS,TCS LTD,1,,0,,0.05,0,N\n"
            ),
        }
        self._order_ws_subscribers: set[WebSocket] = set()
        self._ws_loop: asyncio.AbstractEventLoop | None = None

    # Dhan v2.6 published limits (docs/reference/dhan-api-docs.md): orders 10/s, data 5/s, others 20/s
    _LIMITS: ClassVar[dict[str, float]] = {"orders": 10.0, "data": 5.0, "non_trading": 20.0}

    def over_limit(self, path: str, method: str) -> bool:
        if path.startswith("/v2/orders") and method in ("POST", "PUT", "DELETE"):
            cat = "orders"
        elif path.startswith("/v2/charts"):
            cat = "data"
        else:
            cat = "non_trading"
        rate = self._LIMITS[cat]
        now = time.monotonic()
        with self._lock:
            tokens, last = self._buckets.get(cat, (rate, now))
            tokens = min(rate, tokens + (now - last) * rate)
            if tokens < 1.0:
                self._buckets[cat] = (tokens, now)
                return True
            self._buckets[cat] = (tokens - 1.0, now)
            return False

    def next_order_id(self) -> str:
        with self._lock:
            self._order_seq += 1
            return f"9000{self._order_seq}"

    def next_trade_id(self) -> str:
        with self._lock:
            self._trade_seq += 1
            return f"TRD{self._trade_seq}"

    def emit_order_ws(self, order: dict[str, Any]) -> None:
        if self._ws_loop is None or not self._ws_loop.is_running() or not self._order_ws_subscribers:
            return
        payloads = [self._to_order_alert(order)]
        if self.faults.duplicate_ws_events:
            payloads.append(self._to_order_alert(order))
        if self.faults.out_of_order_ws_events and order.get("orderStatus") == "TRADED":
            stale = self._to_order_alert({**order, "orderStatus": "PENDING", "filledQty": 0})
            payloads.append(stale)
        for p in payloads:
            txt = json.dumps(p)
            for ws in list(self._order_ws_subscribers):
                asyncio.run_coroutine_threadsafe(ws.send_text(txt), self._ws_loop)

    @staticmethod
    def _to_order_alert(order: dict[str, Any]) -> dict[str, Any]:
        return {
            "Type": "order_alert",
            "Data": {
                "ClientId": order.get("dhanClientId", ""),
                "OrderNo": order.get("orderId", ""),
                "ExchangeOrderNo": order.get("exchangeOrderId", ""),
                "CorrelationId": order.get("correlationId", ""),
                "SecurityId": order.get("securityId", ""),
                "TxnType": "B" if order.get("transactionType") == "BUY" else "S",
                "OrderType": order.get("orderType", ""),
                "Quantity": order.get("quantity", 0),
                "TradedQty": order.get("filledQty", 0),
                "RemainingQuantity": order.get("remainingQuantity", 0),
                "Price": order.get("price", 0.0),
                "TriggerPrice": order.get("triggerPrice", 0.0),
                "TradedPrice": order.get("averageTradedPrice", 0.0),
                "AvgTradedPrice": order.get("averageTradedPrice", 0.0),
                "Status": order.get("orderStatus", "PENDING"),
                "ReasonDescription": order.get("omsErrorDescription", ""),
                "AlgoId": order.get("algoId", "0"),
            },
        }

    def apply_fill(self, order: dict[str, Any], fill_qty: int, fill_price: float) -> None:
        sec_id = str(order["securityId"])
        seg = str(order["exchangeSegment"])
        side = str(order["transactionType"])
        signed = fill_qty if side == "BUY" else -fill_qty
        key = (seg, sec_id)

        pos = self.positions.get(key) or {
            "securityId": sec_id,
            "tradingSymbol": order.get("tradingSymbol", sec_id),
            "exchangeSegment": seg,
            "productType": order["productType"],
            "positionType": "LONG" if signed > 0 else "SHORT",
            "netQty": 0,
            "buyAvg": 0.0,
            "sellAvg": 0.0,
            "costPrice": 0.0,
            "realizedProfit": 0.0,
            "unrealizedProfit": 0.0,
        }
        new_qty = int(pos["netQty"]) + signed
        pos["netQty"] = new_qty
        pos["costPrice"] = fill_price
        if side == "BUY":
            pos["buyAvg"] = fill_price
        else:
            pos["sellAvg"] = fill_price
        pos["positionType"] = "CLOSED" if new_qty == 0 else ("LONG" if new_qty > 0 else "SHORT")
        self.positions[key] = pos

        filled_so_far = int(order.get("filledQty", 0)) + fill_qty
        total_qty = int(order["quantity"])
        order["filledQty"] = filled_so_far
        order["remainingQuantity"] = max(0, total_qty - filled_so_far)
        order["averageTradedPrice"] = fill_price
        order["tradedPrice"] = fill_price
        order["tradedQuantity"] = filled_so_far
        order["orderStatus"] = "TRADED" if order["remainingQuantity"] == 0 else "PART_TRADED"
        order["updateTime"] = ist_now().strftime("%Y-%m-%d %H:%M:%S")  # Dhan answers in IST

        self.trades.append(
            {
                "dhanClientId": self.client_id,
                "orderId": order["orderId"],
                "exchangeOrderId": order.get("exchangeOrderId", "11000001"),
                "exchangeTradeId": self.next_trade_id(),
                "transactionType": side,
                "exchangeSegment": seg,
                "productType": order["productType"],
                "orderType": order["orderType"],
                "tradingSymbol": order.get("tradingSymbol", sec_id),
                "securityId": sec_id,
                "tradedQuantity": fill_qty,
                "tradedPrice": fill_price,
                "exchangeTime": order["updateTime"],
            }
        )

    def complete_partial_order(self, order_id: str) -> dict[str, Any] | None:
        with self._lock:
            order = self.orders.get(order_id)
            if not order or int(order.get("remainingQuantity", 0)) <= 0:
                return None
            rem = int(order["remainingQuantity"])
            price = self.ltp_map.get((order["exchangeSegment"], str(order["securityId"])), 100.0)
            self.apply_fill(order, rem, price)
            self.emit_order_ws(order)
            return order


def create_fake_dhan_app(state: FakeDhanState | None = None) -> tuple[FastAPI, FakeDhanState]:
    st = state or FakeDhanState()
    app = FastAPI(title="Fake DhanHQ v2.6 Server")

    @app.middleware("http")
    async def _fault_and_auth(request: Request, call_next):
        path = request.url.path
        if path.startswith("/ws"):
            return await call_next(request)
        if st.faults.corrupt_schema_path and path.endswith(st.faults.corrupt_schema_path):
            return JSONResponse({"unexpected_field": True}, status_code=200)
        if st.faults.enforce_rate_limits and st.over_limit(path, request.method):
            st.rate_limited_responses += 1
            return JSONResponse(
                {"status": "failure", "errorType": "Rate_Limit", "errorCode": "DH-904", "errorMessage": "Too many requests"},
                status_code=429,
            )
        if st.faults.force_dh904_remaining > 0:
            st.faults.force_dh904_remaining -= 1
            st.rate_limited_responses += 1
            return JSONResponse(
                {"status": "failure", "errorType": "Rate_Limit", "errorCode": "DH-904", "errorMessage": "Too many requests"},
                status_code=429,
            )
        if st.faults.force_401:
            return JSONResponse(
                {"errorType": "Invalid Authentication", "errorCode": "DH-901", "errorMessage": "Access token expired"},
                status_code=401,
            )
        if st.faults.force_429_remaining > 0:
            st.faults.force_429_remaining -= 1
            return JSONResponse(
                {"status": "failure", "errorType": "RATE_LIMIT_ERROR", "errorCode": "RL001", "errorMessage": "Too many requests"},
                status_code=429,
            )
        if st.faults.force_500_remaining > 0:
            st.faults.force_500_remaining -= 1
            return JSONResponse(
                {"errorType": "Internal Server Error", "errorCode": "DH-908", "errorMessage": "Transient server fault"},
                status_code=500,
            )
        return await call_next(request)

    def _require_auth(access_token: str | None) -> None:
        if not access_token or (st.access_token and access_token != st.access_token):
            raise HTTPException(401, "Invalid access token")

    @app.get("/v2/profile")
    def profile(access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        return {
            "dhanClientId": st.client_id,
            "tokenValidity": st.token_validity or "28/11/2026 23:59",
            "activeSegment": "E, D, C, M, ",
            "ddpi": "Deactive",
            "mtf": "Deactive",
            "dataPlan": "Active",
            "dataValidity": "2026-12-28 23:59:59.0",
        }

    @app.get("/v2/fundlimit")
    def fundlimit(access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        return {
            "dhanClientId": st.client_id,
            "availabelBalance": st.available_balance,
            "sodLimit": st.available_balance + st.utilized_amount,
            "collateralAmount": 0.0,
            "receiveableAmount": 0.0,
            "utilizedAmount": st.utilized_amount,
            "blockedPayoutAmount": 0.0,
            "withdrawableBalance": st.available_balance,
        }

    @app.get("/v2/positions")
    def get_positions(access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        with st._lock:
            return [p for p in st.positions.values() if p.get("netQty", 0) != 0]

    @app.delete("/v2/positions")
    def exit_all_positions(access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        if st.faults.ip_mismatch:
            return JSONResponse({"errorType": "Input_Exception", "errorCode": "DH-905", "errorMessage": "Invalid IP"}, status_code=400)
        with st._lock:
            for order in st.orders.values():
                if order["orderStatus"] in ("PENDING", "TRANSIT", "PART_TRADED", "TRIGGERED"):
                    order["orderStatus"] = "CANCELLED"
                    order["remainingQuantity"] = 0
            for pos in list(st.positions.values()):
                if pos["netQty"] != 0:
                    pos["netQty"] = 0
                    pos["positionType"] = "CLOSED"
        return Response(status_code=202)

    @app.get("/v2/holdings")
    def get_holdings(access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        if not st.holdings:
            return JSONResponse(
                {"errorType": "HOLDING_ERROR", "errorCode": "DH-1111", "errorMessage": "No holdings available"},
                status_code=500,
            )
        return st.holdings

    @app.get("/v2/orders")
    def get_orders(access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        with st._lock:
            return list(st.orders.values())

    @app.get("/v2/orders/{order_id}")
    def get_order_by_id(order_id: str, access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        with st._lock:
            order = st.orders.get(order_id)
            if not order:
                raise HTTPException(404, "Order not found")
            return order

    @app.get("/v2/orders/external/{correlation_id}")
    def get_order_by_cid(correlation_id: str, access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        with st._lock:
            oid = st.correlation_index.get(correlation_id)
            if not oid or oid not in st.orders:
                raise HTTPException(404, "Order not found")
            return st.orders[oid]

    @app.post("/v2/orders")
    async def place_order(body: dict[str, Any], access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        if st.faults.place_order_delay_s:
            await asyncio.sleep(st.faults.place_order_delay_s)
        if st.faults.ip_mismatch:
            return JSONResponse({"errorType": "Input_Exception", "errorCode": "DH-905", "errorMessage": "Invalid IP"}, status_code=400)
        if st.kill_switch_status == "ACTIVE":
            return JSONResponse({"errorType": "Order Error", "errorCode": "DH-906", "errorMessage": "Kill switch active"}, status_code=400)
        if body.get("productType") not in ("CNC", "INTRADAY", "MARGIN", "MTF"):
            return JSONResponse({"errorType": "Input_Exception", "errorCode": "DH-905", "errorMessage": "Invalid productType"}, status_code=400)
        if st.faults.insufficient_margin:
            return JSONResponse({"errorType": "Order Error", "errorCode": "DH-906", "errorMessage": "Insufficient margin"}, status_code=400)
        if str(body.get("securityId")) in st.faults.circuit_locked_securities:
            return JSONResponse({"errorType": "Order Error", "errorCode": "DH-906", "errorMessage": "Circuit limit hit"}, status_code=400)
        if int(body.get("quantity", 0)) > st.faults.freeze_qty_limit:
            return JSONResponse({"errorType": "Order Error", "errorCode": "DH-906", "errorMessage": "Quantity exceeds freeze limit"}, status_code=400)

        cid = str(body.get("correlationId") or "")
        with st._lock:
            if cid and cid in st.correlation_index:
                existing = st.orders[st.correlation_index[cid]]
                return {"orderId": existing["orderId"], "orderStatus": existing["orderStatus"]}

            oid = st.next_order_id()
            qty = int(body["quantity"])
            now_s = ist_now().strftime("%Y-%m-%d %H:%M:%S")
            order = {
                "dhanClientId": st.client_id,
                "orderId": oid,
                "exchangeOrderId": f"1100{oid}",
                "correlationId": cid,
                "orderStatus": "PENDING",
                "transactionType": body["transactionType"],
                "exchangeSegment": body["exchangeSegment"],
                "productType": body["productType"],
                "orderType": body["orderType"],
                "validity": body.get("validity", "DAY"),
                "tradingSymbol": body.get("tradingSymbol", str(body["securityId"])),
                "securityId": str(body["securityId"]),
                "quantity": qty,
                "disclosedQuantity": int(body.get("disclosedQuantity", 0)),
                "price": float(body.get("price", 0.0)),
                "triggerPrice": float(body.get("triggerPrice", 0.0)),
                "afterMarketOrder": bool(body.get("afterMarketOrder", False)),
                "remainingQuantity": qty,
                "filledQty": 0,
                "averageTradedPrice": 0.0,
                "omsErrorCode": "",
                "omsErrorDescription": "",
                "algoId": str(body.get("algoId") or "0"),
                "createTime": now_s,
                "updateTime": now_s,
            }
            if st.faults.reject_next_order_reason:
                order["orderStatus"] = "REJECTED"
                order["omsErrorDescription"] = st.faults.reject_next_order_reason
                order["remainingQuantity"] = 0
                st.faults.reject_next_order_reason = ""
            elif body["orderType"] == "MARKET" and st.faults.auto_fill_market:
                px = st.ltp_map.get((body["exchangeSegment"], str(body["securityId"])), 100.0)
                if st.faults.partial_fill_ratio is not None and 0 < st.faults.partial_fill_ratio < 1.0:
                    fill_qty = max(1, int(qty * st.faults.partial_fill_ratio))
                else:
                    fill_qty = qty
                st.apply_fill(order, fill_qty, px)

            st.orders[oid] = order
            if cid:
                st.correlation_index[cid] = oid
            st.emit_order_ws(order)

        if st.faults.delay_rest_ack_after_ws_fill_s > 0:
            await asyncio.sleep(st.faults.delay_rest_ack_after_ws_fill_s)
        return {"orderId": oid, "orderStatus": order["orderStatus"]}

    @app.put("/v2/orders/{order_id}")
    def modify_order(order_id: str, body: dict[str, Any], access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        with st._lock:
            order = st.orders.get(order_id)
            if not order:
                raise HTTPException(404, "Order not found")
            if order["orderStatus"] in ("TRADED", "CANCELLED", "REJECTED", "EXPIRED"):
                return JSONResponse(
                    {"errorType": "Order Error", "errorCode": "DH-906", "errorMessage": f"Order already {order['orderStatus']}"},
                    status_code=400,
                )
            for k in ("orderType", "quantity", "price", "triggerPrice", "validity"):
                if k in body and body[k] is not None:
                    order[k] = body[k]
            order["remainingQuantity"] = max(0, int(order["quantity"]) - int(order["filledQty"]))
            order["orderStatus"] = "PENDING"
            st.emit_order_ws(order)
            return {"orderId": order_id, "orderStatus": order["orderStatus"]}

    @app.delete("/v2/orders/{order_id}")
    def cancel_order(order_id: str, access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        with st._lock:
            order = st.orders.get(order_id)
            if not order:
                raise HTTPException(404, "Order not found")
            if st.faults.cancel_loses_race_to_fill and order["orderStatus"] in ("PENDING", "PART_TRADED"):
                px = st.ltp_map.get((order["exchangeSegment"], str(order["securityId"])), 100.0)
                st.apply_fill(order, int(order["remainingQuantity"]), px)
                st.emit_order_ws(order)
                return JSONResponse(
                    {"errorType": "Order Error", "errorCode": "DH-906", "errorMessage": "Order already TRADED"},
                    status_code=400,
                )
            if order["orderStatus"] in ("TRADED", "CANCELLED", "REJECTED"):
                return JSONResponse(
                    {"errorType": "Order Error", "errorCode": "DH-906", "errorMessage": f"Cannot cancel {order['orderStatus']}"},
                    status_code=400,
                )
            order["orderStatus"] = "CANCELLED"
            order["remainingQuantity"] = 0
            st.emit_order_ws(order)
            return {"orderId": order_id, "orderStatus": "CANCELLED"}

    @app.get("/v2/trades")
    def get_trades(access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        with st._lock:
            return list(st.trades)

    @app.get("/v2/killswitch")
    def get_killswitch(access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        return {"dhanClientId": st.client_id, "killSwitchStatus": st.kill_switch_status}

    @app.post("/v2/killswitch")
    def post_killswitch(
        killSwitchStatus: str = Query(...),
        access_token: str | None = Header(default=None, alias="access-token"),
    ):
        _require_auth(access_token)
        if st.faults.ip_mismatch:
            return JSONResponse({"errorType": "Input_Exception", "errorCode": "DH-905", "errorMessage": "Invalid IP"}, status_code=400)
        if killSwitchStatus == "ACTIVATE":
            with st._lock:
                has_pos = any(p["netQty"] != 0 for p in st.positions.values())
                has_open = any(o["orderStatus"] in ("PENDING", "PART_TRADED", "TRANSIT") for o in st.orders.values())
                if has_pos or has_open:
                    return JSONResponse(
                        {"errorType": "Order Error", "errorCode": "DH-906", "errorMessage": "Close positions and pending orders first"},
                        status_code=400,
                    )
            st.kill_switch_status = "ACTIVE"
            return {"killSwitchStatus": "ACTIVATE"}
        st.kill_switch_status = "INACTIVE"
        return {"killSwitchStatus": "DEACTIVATE"}

    @app.get("/v2/ip/getIP")
    def get_ip(access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        if not st.primary_ip:
            return [{"message": "Something went wrong", "status": "ERROR"}]
        return [
            {
                "primaryIP": st.primary_ip,
                "secondaryIP": st.secondary_ip,
                "modifyDatePrimary": "2026-11-20",
                "modifyDateSecondary": "2026-11-20",
            }
        ]

    @app.post("/v2/super/orders")
    async def place_super_order(body: dict[str, Any], access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        long = str(body.get("transactionType")) == "BUY"
        try:
            px, tgt, stop = float(body["price"]), float(body["targetPrice"]), float(body["stopLossPrice"])
        except (KeyError, TypeError, ValueError):
            return JSONResponse({"errorType": "Input_Exception", "errorCode": "DH-905", "errorMessage": "price, targetPrice, stopLossPrice required"}, status_code=400)
        if (long and not stop < px < tgt) or (not long and not tgt < px < stop):
            return JSONResponse({"errorType": "Input_Exception", "errorCode": "DH-905", "errorMessage": "Invalid super order levels"}, status_code=400)
        plain = {k: v for k, v in body.items() if k not in ("targetPrice", "stopLossPrice", "trailingJump")}
        return await place_order(plain, access_token)

    @app.post("/v2/margincalculator")
    def margin_calc(body: dict[str, Any], access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        qty = int(body.get("quantity", 1))
        px = float(body.get("price", 100.0))
        seg = str(body.get("exchangeSegment", "NSE_EQ"))
        prod = str(body.get("productType", "INTRADAY"))
        notional = qty * px
        mult = 0.12 if seg == "NSE_FNO" else (0.20 if prod == "INTRADAY" else 1.0)
        req = round(notional * mult, 2)
        insuff = max(0.0, round(req - st.available_balance, 2))
        return {
            "totalMargin": req,
            "spanMargin": round(req * 0.7, 2) if seg == "NSE_FNO" else 0.0,
            "exposureMargin": round(req * 0.3, 2) if seg == "NSE_FNO" else 0.0,
            "availableBalance": st.available_balance,
            "variableMargin": round(req * 0.1, 2),
            "insufficientBalance": insuff,
            "brokerage": 20.0 if seg == "NSE_FNO" or prod == "INTRADAY" else 0.0,
            "leverage": "5.00X" if prod == "INTRADAY" else "1.00X",
        }

    @app.post("/v2/margincalculator/multi")
    def margin_calc_multi(body: dict[str, Any], access_token: str | None = Header(default=None, alias="access-token")):
        """Fake basket margin: 12 % of notional per F&O SELL leg, cut to 30 % when the basket also BUYS F&O (a hedge);
        BUY legs pay their premium. Deterministic, for tests only."""
        _require_auth(access_token)
        legs = body.get("scripList") or []
        fno = [x for x in legs if str(x.get("exchangeSegment")) == "NSE_FNO"]
        sells = sum(int(x.get("quantity", 0)) * float(x.get("price", 0.0)) * 0.12 for x in fno if x.get("transactionType") == "SELL")
        buys = sum(int(x.get("quantity", 0)) * float(x.get("price", 0.0)) for x in legs if x.get("transactionType") == "BUY")
        hedged = any(x.get("transactionType") == "BUY" for x in fno)
        total = round(buys + sells * (0.3 if hedged else 1.0), 2)
        return {"clientId": "fake", "totalMargin": total, "spanMargin": round(total * 0.7, 2), "exposure": round(total * 0.3, 2),
                "equityMargin": 0.0, "foMargin": total, "commodity": 0.0, "currency": 0.0}

    @app.post("/v2/charts/historical")
    def charts_historical(body: dict[str, Any], access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        start_d = date.fromisoformat(body["fromDate"])
        end_d = date.fromisoformat(body["toDate"])
        epochs, o, h, l_col, c, vol, oi = [], [], [], [], [], [], []
        cur = start_d
        px = 25000.0 if body.get("securityId") == "13" else 1000.0
        while cur < end_d:
            if cur.weekday() < 5:
                dt = datetime(cur.year, cur.month, cur.day, 0, 0, tzinfo=timezone.utc)
                epochs.append(float(int(dt.timestamp())))
                o.append(px)
                h.append(px + 20.0)
                l_col.append(px - 15.0)
                c.append(px + 5.0)
                vol.append(1_000_000.0)
                oi.append(50_000.0)
                px += 5.0
            cur += timedelta(days=1)
        out: dict[str, Any] = {"open": o, "high": h, "low": l_col, "close": c, "volume": vol, "timestamp": epochs}
        if str(body.get("oi")).lower() == "true" or body.get("oi") is True:
            out["open_interest"] = oi
        return out

    @app.post("/v2/charts/intraday")
    def charts_intraday(body: dict[str, Any], access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        from_d = date.fromisoformat(str(body["fromDate"])[:10])
        to_d = date.fromisoformat(str(body["toDate"])[:10])
        if (to_d - from_d).days > 90:
            return JSONResponse(
                {"errorType": "Input_Exception", "errorCode": "DH-905", "errorMessage": "Max 90 days per intraday request"},
                status_code=400,
            )
        interval = int(body.get("interval", 5))
        epochs, o, h, l_col, c, vol = [], [], [], [], [], []
        cur = from_d
        px = 25500.0 if body.get("securityId") == "13" else 1000.0
        while cur <= to_d:
            if cur.weekday() < 5:
                # Emit 09:15..09:30 sample bars in IST converted to UTC epoch
                for m in range(0, 60, interval):
                    dt_ist = datetime(cur.year, cur.month, cur.day, 9, 15, tzinfo=timezone(timedelta(hours=5, minutes=30))) + timedelta(minutes=m)
                    epochs.append(float(int(dt_ist.timestamp())))
                    o.append(px)
                    h.append(px + 5.0)
                    l_col.append(px - 4.0)
                    c.append(px + 2.0)
                    vol.append(25_000.0)
                    px += 1.0
            cur += timedelta(days=1)
        return {"open": o, "high": h, "low": l_col, "close": c, "volume": vol, "timestamp": epochs}

    @app.post("/v2/charts/rollingoption")
    def charts_rollingoption(body: dict[str, Any], access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        from_d = date.fromisoformat(body["fromDate"])
        to_d = date.fromisoformat(body["toDate"])
        if (to_d - from_d).days > 1:
            return JSONResponse(
                {"errorType": "Input_Exception", "errorCode": "DH-905", "errorMessage": "Max 1 day per rollingoption call"},
                status_code=400,
            )
        dt_ist = datetime(from_d.year, from_d.month, from_d.day, 9, 15, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        leg = {
            "open": [142.5, 140.1],
            "high": [145.0, 141.8],
            "low": [139.6, 138.9],
            "close": [140.2, 139.4],
            "volume": [185400.0, 112650.0],
            "iv": [13.8, 13.7],
            "oi": [6234500.0, 6301250.0],
            "spot": [25812.4, 25806.9],
            "strike": [25800.0, 25800.0],
            "timestamp": [float(int(dt_ist.timestamp())), float(int((dt_ist + timedelta(minutes=5)).timestamp()))],
        }
        is_call = str(body.get("drvOptionType", "CALL")).upper() == "CALL"
        return {"data": {"ce": leg if is_call else None, "pe": None if is_call else leg}}

    @app.post("/v2/optionchain/expirylist")
    def option_expiries(body: dict[str, Any], access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        return {"data": list(st.option_expiries), "status": "success"}

    @app.post("/v2/optionchain")
    def option_chain(body: dict[str, Any], access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        chain = st.option_chains.get(str(body.get("Expiry")))
        if chain is None:
            raise HTTPException(400, "unknown expiry")
        return {"data": chain, "status": "success"}

    @app.post("/v2/marketfeed/{kind}")
    def marketfeed(kind: str, body: dict[str, list[Any]], access_token: str | None = Header(default=None, alias="access-token")):
        _require_auth(access_token)
        data: dict[str, dict[str, Any]] = {}
        for seg, ids in body.items():
            seg_map: dict[str, Any] = {}
            for sid in ids:
                px = st.ltp_map.get((seg, str(sid)), 100.0)
                if kind == "ltp":
                    seg_map[str(sid)] = {"last_price": px}
                elif kind == "ohlc":
                    seg_map[str(sid)] = {"last_price": px, "ohlc": {"open": px, "high": px + 5, "low": px - 5, "close": px}}
                else:  # quote: 5-level depth a tick apart around the LTP (M31.4 paper touch fills)
                    tick = st.quote_tick
                    seg_map[str(sid)] = {
                        "last_price": px, "volume": 10000, "oi": 5000,
                        "depth": {"buy": [{"price": round(px - tick * k, 2), "quantity": 500, "orders": 3} for k in range(1, 6)],
                                  "sell": [{"price": round(px + tick * k, 2), "quantity": 500, "orders": 3} for k in range(1, 6)]},
                    }
            data[seg] = seg_map
        return {"data": data, "status": "success"}

    @app.get("/v2/instrument/{segment}")
    def get_instruments(segment: str):
        csv_text = st.instrument_csv.get(segment)
        if csv_text is None:
            raise HTTPException(404, f"Unknown segment {segment}")
        return Response(content=csv_text, media_type="text/csv")

    @app.get("/v2/RenewToken")
    def renew_token(
        access_token: str | None = Header(default=None, alias="access-token"),
        dhan_cid: str | None = Header(default=None, alias="dhanClientId"),
    ):
        _require_auth(access_token)
        if not dhan_cid:
            raise HTTPException(400, "Missing dhanClientId header")
        return {
            "dhanClientId": st.client_id,
            "dhanClientName": "TEST TRADER",
            "dhanClientUcc": "TEST001",
            "givenPowerOfAttorney": False,
            "accessToken": st.access_token,
            "expiryTime": (ist_now() + timedelta(hours=24)).replace(tzinfo=None).isoformat(timespec="seconds"),
        }

    @app.websocket("/ws/order-update")
    async def ws_order_update(ws: WebSocket):
        await ws.accept()
        st._ws_loop = asyncio.get_running_loop()
        try:
            auth_raw = await ws.receive_text()
            auth = json.loads(auth_raw)
            token = (auth.get("LoginReq") or {}).get("Token")
            if token != st.access_token:
                await ws.close(code=4001)
                return
            st._order_ws_subscribers.add(ws)
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            st._order_ws_subscribers.discard(ws)

    @app.websocket("/ws/marketfeed")
    async def ws_marketfeed(ws: WebSocket):
        await ws.accept()
        try:
            sub_raw = await ws.receive_text()
            sub = json.loads(sub_raw)
            items = sub.get("InstrumentList") or []
            for item in items:
                seg_str = item.get("ExchangeSegment", "NSE_EQ")
                seg_code = {"IDX_I": 0, "NSE_EQ": 1, "NSE_FNO": 2}.get(seg_str, 1)
                sec_id = int(item.get("SecurityId", 13))
                px = st.ltp_map.get((seg_str, str(sec_id)), 100.0)
                # Little-endian 8-byte header (code=2 Ticker, len=16, seg, sec_id) + float32 LTP + int32 LTT
                pkt = struct.pack("<BhBi", 2, 16, seg_code, sec_id) + struct.pack("<fi", px, int(time.time()))
                await ws.send_bytes(pkt)
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass

    return app, st


class FakeDhanServer:
    """Runs `create_fake_dhan_app` on an ephemeral localhost port for HTTP/WS integration tests."""

    def __init__(self, state: FakeDhanState | None = None) -> None:
        self.app, self.state = create_fake_dhan_app(state)
        self.port = _free_port()
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def v2_url(self) -> str:
        return f"{self.base_url}/v2"

    def start(self) -> FakeDhanServer:
        cfg = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="error")
        self._server = uvicorn.Server(cfg)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if self._server.started:
                break
            time.sleep(0.02)
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=3.0)

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *_exc) -> None:
        self.stop()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
