"""Typed REST wrapper over the DhanHQ v2.6 API (historical, marketfeed, account).

Uses `DhanRateLimiter` and strict Pydantic v2 models (`dhan_models.py`) so schema
drift or unexpected errors fail loudly. Read-only calls retry with backoff + jitter;
intraday minute fetches chunk automatically into <= 90-day windows (up to 5 years),
and rolling option fetches chunk 1 day per call as required by Dhan v2.6.
"""

from __future__ import annotations

import logging
import math
import random
import threading
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd
import requests
from pydantic import ValidationError

from ..clock import Clock, RealClock
from ..errors import AuthError, ExternalAPIError
from .dhan_models import (
    CandlePayload,
    FundLimitResponse,
    IpGetItem,
    KillSwitchResponse,
    MarginCalculatorResponse,
    MarketFeedResponse,
    OrderBookItem,
    PositionItem,
    ProfileResponse,
    RollingOptionResponse,
    TradeItem,
)
from .rate_limiter import DhanRateLimiter

logger = logging.getLogger(__name__)

# DhanHQ v2.2+ serves up to 5 years of minute candles, max 90 days per request.
INTRADAY_CHUNK_DAYS = 90
INTRADAY_MAX_HISTORY_YEARS = 5
INTRADAY_HISTORY_LIMIT_DAYS = INTRADAY_CHUNK_DAYS


class DhanAPIError(ExternalAPIError):
    default_code = "DHAN_API_ERROR"
    default_status = 502
    default_category = "external_api"


class DhanAuthError(DhanAPIError, AuthError):
    """Raised when Dhan rejects credentials or token is invalid/expired (HTTP 401/403)."""

    default_code = "DHAN_AUTH_ERROR"
    default_status = 401
    default_category = "auth"
    default_retryable = False


class DhanSchemaError(DhanAPIError):
    """Raised when Dhan returns an unexpected or malformed payload schema."""

    default_code = "DHAN_SCHEMA_ERROR"
    default_status = 502
    default_category = "external_api"
    default_retryable = False


_LIMITER_LOCK = threading.Lock()
_SHARED_LIMITERS: dict[str, DhanRateLimiter] = {}


def _shared_rate_limiter(base_url: str, client_id: str) -> DhanRateLimiter:
    key = f"{base_url.rstrip('/')}:{client_id}"
    with _LIMITER_LOCK:
        limiter = _SHARED_LIMITERS.get(key)
        if limiter is None:
            limiter = DhanRateLimiter()
            _SHARED_LIMITERS[key] = limiter
        return limiter


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else f


class DhanClient:
    # A background job (bulk/sync lane) keeps retrying 429s: Dhan can throttle an account for minutes even under its
    # published limits (data-dhan 2026-12-10: ~3 min, TECHNOE dropped after three tries). Each 429 also starts the
    # shared 30 s cooldown, so this many tries outlasts ~5 min. Interactive callers keep `max_retries`.
    BACKGROUND_RATE_LIMIT_ATTEMPTS = 10
    MAX_BACKOFF_S = 15.0

    def __init__(
        self,
        client_id: str,
        access_token: str,
        base_url: str = "https://api.dhan.co/v2",
        timeout: float = 15.0,
        max_retries: int = 3,
        rate_limiter: DhanRateLimiter | None = None,
        clock: Clock | None = None,
    ) -> None:
        self.client_id = client_id
        self.access_token = access_token
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update(
            {"access-token": access_token, "client-id": client_id, "Content-Type": "application/json"}
        )
        self.timeout = timeout
        self.max_retries = max_retries
        self.clock = clock or RealClock()
        if rate_limiter is not None:
            self.rate_limiter = rate_limiter
        elif clock is not None:
            self.rate_limiter = DhanRateLimiter(clock=self.clock)
        else:
            self.rate_limiter = _shared_rate_limiter(self.base_url, self.client_id)

    # ---- low level -------------------------------------------------------

    def _rate_limit_attempts(self) -> int:
        """How many 429s a request tolerates: more for background lanes (bulk/sync), `max_retries` otherwise."""
        from . import dhan_budget

        _, lane = dhan_budget.current()
        if lane in dhan_budget.BACKGROUND:
            return max(self.max_retries, self.BACKGROUND_RATE_LIMIT_ATTEMPTS)
        return self.max_retries

    def _request(
        self,
        method: str,
        path: str,
        payload: dict | None = None,
        *,
        category: str = "data",
        allow_empty_202: bool = False,
        allow_dh1111_empty: bool = False,
    ) -> Any:
        url = f"{self.base_url}{path}"
        last_err: Exception | None = None
        rate_limit_cap = self._rate_limit_attempts()
        failures = throttled = 0
        while True:
            self.rate_limiter.acquire(category)
            try:
                resp = self.session.request(method, url, json=payload, timeout=self.timeout)
                if resp.status_code in (401, 403):
                    raise DhanAuthError(
                        f"Auth error HTTP {resp.status_code} on {path}: {resp.text[:200]}",
                        http_status=resp.status_code,
                        details={"path": path, "status_code": resp.status_code},
                    )
                if allow_dh1111_empty and resp.status_code == 500:
                    try:
                        err_body = resp.json()
                        if isinstance(err_body, dict) and err_body.get("errorCode") == "DH-1111":
                            return []
                    except ValueError as exc:
                        logger.debug("Non-JSON 500 response from %s: %s", path, exc)
                if resp.status_code == 429:
                    limited = getattr(self.rate_limiter, "rate_limited", None)
                    if callable(limited):  # M32.2: every process on this data dir waits the cooldown out
                        limited(category, reason=f"HTTP 429 on {path}")
                    raise DhanAPIError(
                        f"HTTP 429: {resp.text[:200]}",
                        error_code="DHAN_RATE_LIMIT",
                        http_status=429,
                        retryable=True,
                        details={"path": path, "status_code": 429},
                    )
                if resp.status_code >= 500:
                    raise DhanAPIError(
                        f"HTTP {resp.status_code}: {resp.text[:200]}",
                        error_code="DHAN_UPSTREAM_5XX",
                        http_status=resp.status_code,
                        retryable=True,
                        details={"path": path, "status_code": resp.status_code},
                    )
                if resp.status_code >= 400:
                    raise DhanAPIError(
                        f"HTTP {resp.status_code} on {path}: {resp.text[:200]}",
                        error_code="DHAN_BAD_REQUEST",
                        http_status=resp.status_code,
                        retryable=False,
                        details={"path": path, "status_code": resp.status_code},
                    )
                if allow_empty_202 and resp.status_code in (200, 202) and not resp.text.strip():
                    return {"status": "accepted"}
                try:
                    body = resp.json()
                except ValueError as exc:
                    raise DhanSchemaError(f"Non-JSON response on {path}: {exc}", cause=exc) from exc
                if isinstance(body, dict) and body.get("status") == "failure":
                    raise DhanAPIError(
                        f"{path} failed: {body.get('remarks', body)}",
                        error_code="DHAN_REQUEST_FAILED",
                        http_status=400,
                        retryable=False,
                        details={"path": path},
                    )
                return body
            except DhanAPIError as exc:
                if not exc.retryable:
                    raise
                last_err = exc
                if exc.http_status == 429:
                    throttled += 1
                    tries, cap = throttled, rate_limit_cap
                else:
                    failures += 1
                    tries, cap = failures, self.max_retries
            except requests.RequestException as exc:
                last_err = exc
                failures += 1
                tries, cap = failures, self.max_retries
            if tries >= cap:
                break
            jitter = random.uniform(0.05, 0.35)  # nosec B311 - retry-backoff jitter, not security
            self.clock.sleep(min(1.5 * tries, self.MAX_BACKOFF_S) + jitter)
        raise DhanAPIError(
            f"request to {path} failed after retries: {last_err}",
            error_code="DHAN_UNAVAILABLE",
            http_status=502,
            retryable=True,
            cause=last_err,
        )

    # ---- historical ------------------------------------------------------

    def historical_daily(
        self,
        security_id: str,
        exchange_segment: str,
        instrument: str,
        from_date: str,
        to_date: str,
        expiry_code: int = 0,
        oi: bool = False,
    ) -> pd.DataFrame:
        """Daily OHLCV(+open_interest) candles. Available from scrip inception (supports 5Y/10Y+)."""
        start_d = date.fromisoformat(from_date.strip()[:10])
        end_d = date.fromisoformat(to_date.strip()[:10])
        if end_d < start_d:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume", "oi"])
        body = self._request(
            "POST",
            "/charts/historical",
            {
                "securityId": str(security_id),
                "exchangeSegment": exchange_segment,
                "instrument": instrument,
                "expiryCode": expiry_code,
                "oi": oi,
                "fromDate": start_d.isoformat(),
                "toDate": end_d.isoformat(),
            },
            category="data",
        )
        return _candles_to_frame(body)

    def intraday_minute(
        self,
        security_id: str,
        exchange_segment: str,
        instrument: str,
        from_date: str,
        to_date: str,
        interval: int = 5,
        oi: bool = False,
    ) -> pd.DataFrame:
        """Minute candles (1/5/15/25/60m) up to 5 years, chunked automatically in <=90-day blocks."""
        if interval not in (1, 5, 15, 25, 60):
            raise ValueError("interval must be one of 1, 5, 15, 25, 60")

        start_d = date.fromisoformat(from_date.strip()[:10])
        end_d = date.fromisoformat(to_date.strip()[:10])
        if end_d < start_d:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume", "oi"])

        # DhanHQ v2.2+ serves up to 5 years of minute candles from today (IST, from the injected clock).
        today = self.clock.today_ist()
        try:
            min_allowed = today.replace(year=today.year - INTRADAY_MAX_HISTORY_YEARS)
        except ValueError:
            # Feb 29 leap-day fallback
            min_allowed = today.replace(year=today.year - INTRADAY_MAX_HISTORY_YEARS, day=28)
        was_clamped = False
        if start_d < min_allowed:
            logger.warning(
                "Clamping intraday_minute from_date %s to Dhan %dY limit %s",
                start_d.isoformat(),
                INTRADAY_MAX_HISTORY_YEARS,
                min_allowed.isoformat(),
            )
            start_d = min_allowed
            was_clamped = True
            if end_d < start_d:
                return pd.DataFrame(columns=["open", "high", "low", "close", "volume", "oi"])

        # Single <=90-day request preserves exact caller date-time format if supplied
        if (end_d - start_d).days <= INTRADAY_CHUNK_DAYS:
            from_dt = (
                f"{start_d.isoformat()} 09:00:00"
                if was_clamped or len(from_date.strip()) == 10
                else from_date
            )
            to_dt = f"{to_date} 15:30:00" if len(to_date.strip()) == 10 else to_date
            body = self._request(
                "POST",
                "/charts/intraday",
                {
                    "securityId": str(security_id),
                    "exchangeSegment": exchange_segment,
                    "instrument": instrument,
                    "interval": str(interval),
                    "oi": oi,
                    "fromDate": from_dt,
                    "toDate": to_dt,
                },
                category="data",
            )
            return _candles_to_frame(body)

        frames: list[pd.DataFrame] = []
        cur = start_d
        while cur <= end_d:
            chunk_end = min(end_d, cur + timedelta(days=INTRADAY_CHUNK_DAYS - 1))
            body = self._request(
                "POST",
                "/charts/intraday",
                {
                    "securityId": str(security_id),
                    "exchangeSegment": exchange_segment,
                    "instrument": instrument,
                    "interval": str(interval),
                    "oi": oi,
                    "fromDate": f"{cur.isoformat()} 09:00:00",
                    "toDate": f"{chunk_end.isoformat()} 15:30:00",
                },
                category="data",
            )
            chunk_df = _candles_to_frame(body)
            if not chunk_df.empty:
                frames.append(chunk_df)
            cur = chunk_end + timedelta(days=1)

        if not frames:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume", "oi"])
        combined = pd.concat(frames).sort_index()
        combined = combined[~combined.index.duplicated(keep="last")]
        return combined

    # ---- live snapshots ----------------------------------------------------

    def _marketfeed(self, endpoint: str, securities: dict[str, list[str]]) -> dict[str, Any]:
        # Dhan's marketfeed wants NUMERIC security ids ({"IDX_I": [13]}); string ids are rejected with 814 "Invalid Request".
        payload = {seg: [int(s) if str(s).isdigit() else str(s) for s in ids] for seg, ids in securities.items()}
        body = self._request("POST", f"/marketfeed/{endpoint}", payload, category="marketfeed")
        try:
            MarketFeedResponse.model_validate(body)
        except ValidationError as exc:
            raise DhanSchemaError(f"Invalid /marketfeed/{endpoint} response: {exc}") from exc
        return body

    def ltp(self, securities: dict[str, list[str]]) -> dict[str, Any]:
        return self._marketfeed("ltp", securities)

    def ohlc(self, securities: dict[str, list[str]]) -> dict[str, Any]:
        return self._marketfeed("ohlc", securities)

    def quote(self, securities: dict[str, list[str]]) -> dict[str, Any]:
        return self._marketfeed("quote", securities)

    def ltp_price(self, security_id: str, segment: str) -> float | None:
        """Convenience: single-instrument LTP as float, or None if unavailable."""
        body = self.ltp({segment: [security_id]})
        data = body.get("data", {}) or {}
        seg_data = data.get(segment, {})
        entry = seg_data.get(str(security_id)) if isinstance(seg_data, dict) else None
        if isinstance(entry, dict):
            for key in ("last_price", "ltp", "LTP"):
                if key in entry:
                    return float(entry[key])
        return None

    def rolling_option(
        self,
        security_id: str,
        exchange_segment: str,
        instrument: str,
        from_date: str,
        to_date: str,
        interval: int = 5,
        expiry_flag: str = "WEEK",
        expiry_code: int = 1,
        strike: str = "ATM",
        drv_option_type: str = "CALL",
        required_data: list[str] | None = None,
    ) -> dict[str, Any]:
        """Single-day historical rolling option query (`POST /charts/rollingoption`).

        Per Dhan v2.6 docs (`L1899`, `L2011`), max 1 day may be requested per call,
        and `ATM±10` is supported only for near-expiry Index Options (`ATM±3` otherwise).
        """
        _validate_rolling_strike(strike, instrument, expiry_code)
        payload = {
            "exchangeSegment": exchange_segment,
            "interval": str(interval),
            "securityId": str(security_id),
            "instrument": instrument,
            "expiryFlag": expiry_flag,
            "expiryCode": str(expiry_code),
            "strike": strike,
            "drvOptionType": drv_option_type,
            "requiredData": required_data or ["open", "high", "low", "close", "volume", "oi", "iv", "spot", "strike"],
            "fromDate": from_date,
            "toDate": to_date,
        }
        body = self._request("POST", "/charts/rollingoption", payload, category="data")
        try:
            RollingOptionResponse.model_validate(body)
        except ValidationError as exc:
            raise DhanSchemaError(f"Invalid /charts/rollingoption response: {exc}") from exc
        return body

    def rolling_option_range(
        self,
        security_id: str,
        exchange_segment: str,
        instrument: str,
        from_date: str,
        to_date: str,
        *,
        interval: int = 5,
        expiry_flag: str = "WEEK",
        expiry_code: int = 1,
        strike: str = "ATM",
        drv_option_type: str = "CALL",
    ) -> tuple[pd.DataFrame, list[str]]:
        """Fetch rolling option bars across a multi-day range by chunking 1 day/request.

        Returns `(frame, missing_dates)` — never fabricates missing option bars.
        """
        from .calendar import NSECalendar
        from .quality import ist_index_from_epoch, validate_ohlcv

        cal = NSECalendar()
        start_d = date.fromisoformat(from_date)
        end_d = date.fromisoformat(to_date)
        leg_key = "ce" if drv_option_type.upper() == "CALL" else "pe"

        frames: list[pd.DataFrame] = []
        missing_days: list[str] = []
        for d in cal.trading_days_between(start_d, end_d):
            ds = d.isoformat()
            try:
                body = self.rolling_option(
                    security_id=security_id,
                    exchange_segment=exchange_segment,
                    instrument=instrument,
                    from_date=ds,
                    to_date=ds,
                    interval=interval,
                    expiry_flag=expiry_flag,
                    expiry_code=expiry_code,
                    strike=strike,
                    drv_option_type=drv_option_type,
                )
            except DhanAPIError:
                missing_days.append(ds)
                continue
            leg = (body.get("data") or {}).get(leg_key)
            if not isinstance(leg, dict) or not leg.get("timestamp"):
                missing_days.append(ds)
                continue
            df = pd.DataFrame(
                {
                    "open": pd.to_numeric(pd.Series(leg.get("open", [])), errors="coerce"),
                    "high": pd.to_numeric(pd.Series(leg.get("high", [])), errors="coerce"),
                    "low": pd.to_numeric(pd.Series(leg.get("low", [])), errors="coerce"),
                    "close": pd.to_numeric(pd.Series(leg.get("close", [])), errors="coerce"),
                    "volume": pd.to_numeric(pd.Series(leg.get("volume", [])), errors="coerce").fillna(0.0),
                    "oi": pd.to_numeric(pd.Series(leg.get("oi", [])), errors="coerce").fillna(0.0),
                    "spot": pd.to_numeric(pd.Series(leg.get("spot", [])), errors="coerce"),
                    "strike": pd.to_numeric(pd.Series(leg.get("strike", [])), errors="coerce"),
                    "iv": pd.to_numeric(pd.Series(leg.get("iv", [])), errors="coerce"),
                }
            )
            df.index = ist_index_from_epoch(leg["timestamp"])
            df.index.name = "timestamp"
            df = validate_ohlcv(df)
            if df.empty:
                missing_days.append(ds)
            else:
                frames.append(df)

        if not frames:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume", "oi", "spot", "strike", "iv"]), missing_days
        merged = pd.concat(frames).sort_index()
        merged = merged[~merged.index.duplicated(keep="last")]
        return merged, missing_days

    # ---- read-only account & preflight endpoints -------------------------

    def profile(self) -> ProfileResponse:
        body = self._request("GET", "/profile", category="non_trading")
        try:
            return ProfileResponse.model_validate(body)
        except ValidationError as exc:
            raise DhanSchemaError(f"Invalid /profile response: {exc}") from exc

    def fund_limits(self) -> dict[str, Any]:
        """Fetch Dhan account fund limits (`GET /fundlimit`)."""
        body = self._request("GET", "/fundlimit", category="non_trading")
        try:
            FundLimitResponse.model_validate(body)
        except ValidationError as exc:
            raise DhanSchemaError(f"Invalid /fundlimit response: {exc}") from exc
        return body

    def positions(self) -> list[dict[str, Any]]:
        """Fetch Dhan open/day positions (`GET /positions`)."""
        body = self._request("GET", "/positions", category="non_trading")
        items = body if isinstance(body, list) else (body.get("data", []) if isinstance(body, dict) else [])
        if not isinstance(items, list):
            raise DhanSchemaError("Invalid /positions response: expected list")
        for item in items:
            try:
                PositionItem.model_validate(item)
            except ValidationError as exc:
                raise DhanSchemaError(f"Invalid /positions item: {exc}") from exc
        return items

    def holdings(self) -> list[dict[str, Any]]:
        """Fetch Dhan demat holdings (`GET /holdings`). Treats Dhan DH-1111 (no holdings) as []."""
        body = self._request("GET", "/holdings", category="non_trading", allow_dh1111_empty=True)
        if isinstance(body, list):
            return body
        data = body.get("data", []) if isinstance(body, dict) else []
        return data if isinstance(data, list) else []

    def order_list(self) -> list[dict[str, Any]]:
        """Fetch today's Dhan order book (`GET /orders`)."""
        body = self._request("GET", "/orders", category="non_trading")
        items = body if isinstance(body, list) else (body.get("data", []) if isinstance(body, dict) else [])
        if not isinstance(items, list):
            raise DhanSchemaError("Invalid /orders response: expected list")
        for item in items:
            try:
                OrderBookItem.model_validate(item)
            except ValidationError as exc:
                raise DhanSchemaError(f"Invalid /orders item: {exc}") from exc
        return items

    def trades(self) -> list[dict[str, Any]]:
        body = self._request("GET", "/trades", category="non_trading")
        items = body if isinstance(body, list) else (body.get("data", []) if isinstance(body, dict) else [])
        if not isinstance(items, list):
            raise DhanSchemaError("Invalid /trades response: expected list")
        for item in items:
            try:
                TradeItem.model_validate(item)
            except ValidationError as exc:
                raise DhanSchemaError(f"Invalid /trades item: {exc}") from exc
        return items

    def kill_switch_status(self) -> KillSwitchResponse:
        body = self._request("GET", "/killswitch", category="non_trading")
        try:
            return KillSwitchResponse.model_validate(body)
        except ValidationError as exc:
            raise DhanSchemaError(f"Invalid /killswitch response: {exc}") from exc

    def get_ip(self) -> list[IpGetItem]:
        body = self._request("GET", "/ip/getIP", category="non_trading")
        items = body if isinstance(body, list) else [body]
        try:
            return [IpGetItem.model_validate(x) for x in items]
        except ValidationError as exc:
            raise DhanSchemaError(f"Invalid /ip/getIP response: {exc}") from exc

    def option_chain_expiries(self, underlying_scrip: str, underlying_seg: str) -> list[str]:
        """Active option expiries (YYYY-MM-DD) for an underlying — the Data API's own list, not our rules."""
        body = self._request("POST", "/optionchain/expirylist",
                             {"UnderlyingScrip": int(underlying_scrip), "UnderlyingSeg": underlying_seg}, category="optionchain")
        data = body.get("data") if isinstance(body, dict) else None
        return [str(d) for d in data] if isinstance(data, list) else []

    def option_chain(self, underlying_scrip: str, underlying_seg: str, expiry: str) -> dict[str, Any]:
        """One expiry's chain as plain data: `{spot, strikes: {strike: {CE|PE: {security_id, last_price, oi, iv, volume, bid, ask, delta}}}}`.
        Dhan allows ONE unique request per 3 s (the shared limiter's `optionchain` bucket enforces it)."""
        body = self._request("POST", "/optionchain",
                             {"UnderlyingScrip": int(underlying_scrip), "UnderlyingSeg": underlying_seg, "Expiry": expiry}, category="optionchain")
        data = (body.get("data") if isinstance(body, dict) else None) or {}
        strikes: dict[float, dict[str, dict[str, Any]]] = {}
        for k, legs in (data.get("oc") or {}).items():
            try:
                strike = float(k)
            except (TypeError, ValueError):
                continue
            row: dict[str, dict[str, Any]] = {}
            for key, typ in (("ce", "CE"), ("pe", "PE")):
                leg = (legs or {}).get(key)
                if not isinstance(leg, dict) or leg.get("security_id") is None:
                    continue
                row[typ] = {
                    "security_id": str(int(leg["security_id"])), "last_price": _num(leg.get("last_price")), "oi": _num(leg.get("oi")),
                    "iv": _num(leg.get("implied_volatility")), "volume": _num(leg.get("volume")),
                    "bid": _num(leg.get("top_bid_price")), "ask": _num(leg.get("top_ask_price")),
                    "delta": _num((leg.get("greeks") or {}).get("delta")),
                }
            if row:
                strikes[strike] = row
        return {"spot": _num(data.get("last_price")), "strikes": strikes}

    def margin_calculator(
        self,
        *,
        security_id: str,
        exchange_segment: str,
        transaction_type: str,
        quantity: int,
        product_type: str,
        price: float,
        trigger_price: float = 0.0,
    ) -> MarginCalculatorResponse:
        body = self._request(
            "POST",
            "/margincalculator",
            {
                "dhanClientId": self.client_id,
                "exchangeSegment": exchange_segment,
                "transactionType": transaction_type,
                "quantity": int(quantity),
                "productType": product_type,
                "securityId": str(security_id),
                "price": float(price),
                "triggerPrice": float(trigger_price),
            },
            category="non_trading",
        )
        try:
            return MarginCalculatorResponse.model_validate(body)
        except ValidationError as exc:
            raise DhanSchemaError(f"Invalid /margincalculator response: {exc}") from exc

    def margin_calculator_multi(self, scrips: list[dict[str, Any]], *, include_position: bool = True) -> float:
        """Combined margin of several orders WITH hedge benefit (`POST /margincalculator/multi`): returns `totalMargin`.
        Each scrip: {securityId, exchangeSegment, transactionType, quantity, productType, price, triggerPrice}."""
        body = self._request(
            "POST",
            "/margincalculator/multi",
            {"dhanClientId": self.client_id, "includePosition": "true" if include_position else "false", "includeOrder": "false",
             "scripList": scrips},
            category="non_trading",
        )
        try:
            return float(body["totalMargin"])
        except (KeyError, TypeError, ValueError) as exc:
            raise DhanSchemaError(f"Invalid /margincalculator/multi response: {body!r:.200}") from exc

    # ---- trading / kill-switch / token lifecycle --------------------------

    def get_orders(self) -> list[dict[str, Any]]:
        return self.order_list()

    def get_positions(self) -> list[dict[str, Any]]:
        return self.positions()

    def place_order(self, payload: dict[str, Any]) -> dict[str, Any]:
        req = {"dhanClientId": self.client_id, **payload}
        body = self._request("POST", "/orders", req, category="orders")
        return body if isinstance(body, dict) else {"data": body}

    def place_super_order(self, payload: dict[str, Any]) -> dict[str, Any]:
        """`POST /super/orders`: entry + target + stop-loss (+ trailing jump) as ONE order, managed by the exchange side."""
        req = {"dhanClientId": self.client_id, **payload}
        body = self._request("POST", "/super/orders", req, category="orders")
        return body if isinstance(body, dict) else {"data": body}

    def modify_order(self, order_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        req = {"dhanClientId": self.client_id, "orderId": str(order_id), **payload}
        body = self._request("PUT", f"/orders/{order_id}", req, category="orders")
        return body if isinstance(body, dict) else {"data": body}

    def cancel_order(self, order_id: str) -> dict[str, Any]:
        body = self._request("DELETE", f"/orders/{order_id}", category="orders")
        return body if isinstance(body, dict) else {"status": "success"}

    def get_order_by_id(self, order_id: str) -> dict[str, Any]:
        body = self._request("GET", f"/orders/{order_id}", category="non_trading")
        return body if isinstance(body, dict) else {}

    def get_order_by_correlation_id(self, correlation_id: str) -> dict[str, Any]:
        body = self._request("GET", f"/orders/external/{correlation_id}", category="non_trading")
        return body if isinstance(body, dict) else {}

    def close_all_positions(self) -> dict[str, Any]:
        body = self._request("DELETE", "/positions", category="orders", allow_empty_202=True)
        return body if isinstance(body, dict) else {"status": "accepted"}

    def set_kill_switch(self, status: str = "ACTIVATE") -> dict[str, Any]:
        norm = status.strip().upper()
        if norm not in ("ACTIVATE", "DEACTIVATE"):
            raise ValueError(f"kill switch status must be ACTIVATE or DEACTIVATE, got {status!r}")
        body = self._request("POST", f"/killswitch?killSwitchStatus={norm}", category="non_trading")
        return body if isinstance(body, dict) else {"killSwitchStatus": norm}

    def renew_token(self) -> dict[str, Any]:
        body = self._request("GET", "/RenewToken", category="non_trading")
        return body if isinstance(body, dict) else {}


def _validate_rolling_strike(strike: str, instrument: str, expiry_code: int) -> None:
    s = strike.strip().upper()
    if s == "ATM":
        return
    if s.startswith(("ATM+", "ATM-")):
        try:
            offset = int(s[4:])
        except ValueError as exc:
            raise ValueError(f"Invalid rolling option strike: {strike!r}") from exc
        max_offset = 10 if (instrument.upper() == "OPTIDX" and int(expiry_code) == 1) else 3
        if not (1 <= offset <= max_offset):
            raise ValueError(
                f"Strike {strike!r} exceeds Dhan limit ATM±{max_offset} for instrument={instrument}, expiryCode={expiry_code}"
            )
        return
    raise ValueError(f"Invalid rolling option strike: {strike!r}")


def _candles_to_frame(body: dict[str, Any]) -> pd.DataFrame:
    """Normalize Dhan candle payloads to an OHLCV DataFrame indexed by IST."""
    from .quality import ist_index_from_epoch, validate_ohlcv

    data = body.get("data") if isinstance(body.get("data"), dict) else body
    if isinstance(data, dict) and any(k in data for k in ("open", "high", "low", "close", "timestamp")):
        try:
            CandlePayload.model_validate({k: v for k, v in data.items() if k != "start_Time"})
        except ValidationError as exc:
            raise DhanSchemaError(f"Invalid candle payload: {exc}") from exc

    ts = (data.get("timestamp") or data.get("start_Time") or []) if isinstance(data, dict) else []
    if not ts:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume", "oi"])
    frame = pd.DataFrame(
        {
            "open": pd.to_numeric(pd.Series(data.get("open", [])), errors="coerce"),
            "high": pd.to_numeric(pd.Series(data.get("high", [])), errors="coerce"),
            "low": pd.to_numeric(pd.Series(data.get("low", [])), errors="coerce"),
            "close": pd.to_numeric(pd.Series(data.get("close", [])), errors="coerce"),
            "volume": pd.to_numeric(pd.Series(data.get("volume", [])), errors="coerce").fillna(0.0),
        }
    )
    oi_series = data.get("open_interest") or data.get("oi")
    if oi_series:
        frame["oi"] = pd.to_numeric(oi_series, errors="coerce")
    frame.index = ist_index_from_epoch(ts)
    frame.index.name = "timestamp"
    return validate_ohlcv(frame)


def parse_dhan_datetime(raw: str) -> datetime:
    """Parse Dhan profile/token validity dates ('DD/MM/YYYY HH:MM' or ISO)."""
    for fmt in ("%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(raw.strip(), fmt)
        except ValueError:
            continue
    return datetime.fromisoformat(raw.strip())
