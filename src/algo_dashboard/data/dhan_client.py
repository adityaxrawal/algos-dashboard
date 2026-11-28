"""Thin REST wrapper over the Dhan v2 API (historical + market feed).

Uses the official `dhanhq` SDK when available for anything that mutates state
(orders live in execution/dhan_live.py); this module is read-only market data
and is safe to use from backtest/data-collection scripts.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import pandas as pd
import requests

logger = logging.getLogger(__name__)

# Dhan minute-history window: the API only serves the last 5 trading days.
INTRADAY_HISTORY_LIMIT_DAYS = 5


class DhanAPIError(RuntimeError):
    pass


class DhanClient:
    def __init__(
        self,
        client_id: str,
        access_token: str,
        base_url: str = "https://api.dhan.co/v2",
        timeout: float = 15.0,
        max_retries: int = 3,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update(
            {"access-token": access_token, "client-id": client_id, "Content-Type": "application/json"}
        )
        self.timeout = timeout
        self.max_retries = max_retries

    # ---- low level -------------------------------------------------------

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        last_err: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                resp = self.session.request(method, url, json=payload, timeout=self.timeout)
                if resp.status_code in (401, 403):
                    raise DhanAPIError(f"Auth error HTTP {resp.status_code} on {path}: {resp.text[:200]}")
                if resp.status_code == 429 or resp.status_code >= 500:
                    raise DhanAPIError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                resp.raise_for_status()
                body = resp.json()
                if isinstance(body, dict) and body.get("status") == "failure":
                    raise DhanAPIError(f"{path} failed: {body.get('remarks', body)}")
                return body
            except DhanAPIError as exc:
                if "Auth error HTTP 401" in str(exc) or "Auth error HTTP 403" in str(exc):
                    raise
                last_err = exc
                if attempt < self.max_retries - 1:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                break
            except requests.RequestException as exc:
                last_err = exc
                if attempt < self.max_retries - 1:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                break
        raise DhanAPIError(f"request to {path} failed after retries: {last_err}")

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
        """Daily OHLCV(+OI) candles. Long history available."""
        body = self._request(
            "POST",
            "/charts/historical",
            {
                "securityId": str(security_id),
                "exchangeSegment": exchange_segment,
                "instrument": instrument,
                "expiryCode": expiry_code,
                "oi": oi,
                "fromDate": from_date,
                "toDate": to_date,
            },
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
        """Minute candles. NOTE: Dhan serves only the last 5 trading days."""
        if interval not in (1, 5, 15, 25, 60):
            raise ValueError("interval must be one of 1, 5, 15, 25, 60")
        from_dt = f"{from_date} 09:15:00" if len(from_date.strip()) == 10 else from_date
        to_dt = f"{to_date} 15:30:00" if len(to_date.strip()) == 10 else to_date
        body = self._request(
            "POST",
            "/charts/intraday",
            {
                "securityId": str(security_id),
                "exchangeSegment": exchange_segment,
                "instrument": instrument,
                "interval": interval,
                "oi": oi,
                "fromDate": from_dt,
                "toDate": to_dt,
            },
        )
        return _candles_to_frame(body)

    # ---- live snapshots ----------------------------------------------------

    def _marketfeed(self, endpoint: str, securities: dict[str, list[str]]) -> dict[str, Any]:
        payload = {seg: [str(s) for s in ids] for seg, ids in securities.items()}
        return self._request("POST", f"/marketfeed/{endpoint}", payload)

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
        """Historical rolling option data (`POST /charts/rollingoption`)."""
        payload = {
            "exchangeSegment": exchange_segment,
            "interval": str(interval),
            "securityId": int(security_id) if str(security_id).isdigit() else str(security_id),
            "instrument": instrument,
            "expiryFlag": expiry_flag,
            "expiryCode": expiry_code,
            "strike": strike,
            "drvOptionType": drv_option_type,
            "requiredData": required_data or ["open", "high", "low", "close", "volume", "oi", "iv", "spot"],
            "fromDate": from_date,
            "toDate": to_date,
        }
        return self._request("POST", "/charts/rollingoption", payload)

    # ---- read-only account endpoints --------------------------------------

    def fund_limits(self) -> dict[str, Any]:
        """Fetch Dhan account fund limits (`GET /fundlimit`)."""
        return self._request("GET", "/fundlimit")

    def positions(self) -> list[dict[str, Any]]:
        """Fetch Dhan open/day positions (`GET /positions`)."""
        body = self._request("GET", "/positions")
        if isinstance(body, list):
            return body
        data = body.get("data", []) if isinstance(body, dict) else []
        return data if isinstance(data, list) else []

    def holdings(self) -> list[dict[str, Any]]:
        """Fetch Dhan demat holdings (`GET /holdings`)."""
        body = self._request("GET", "/holdings")
        if isinstance(body, list):
            return body
        data = body.get("data", []) if isinstance(body, dict) else []
        return data if isinstance(data, list) else []

    def order_list(self) -> list[dict[str, Any]]:
        """Fetch today's Dhan order book (`GET /orders`)."""
        body = self._request("GET", "/orders")
        if isinstance(body, list):
            return body
        data = body.get("data", []) if isinstance(body, dict) else []
        return data if isinstance(data, list) else []


def _candles_to_frame(body: dict[str, Any]) -> pd.DataFrame:
    """Normalize Dhan candle payloads to an OHLCV DataFrame indexed by IST.

    CR-11: timestamps are unix epochs — normalized to tz-aware Asia/Kolkata
    (with IST-as-UTC feed correction) so session gates compare wall-clock IST,
    and the rows are validated (dedupe/sort/drop impossible values).
    """
    from .quality import ist_index_from_epoch, validate_ohlcv

    data = body.get("data") if isinstance(body.get("data"), dict) else body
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
    if data.get("oi"):
        frame["oi"] = pd.to_numeric(data.get("oi"), errors="coerce")
    frame.index = ist_index_from_epoch(ts)
    frame.index.name = "timestamp"
    return validate_ohlcv(frame)
