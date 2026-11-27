"""Dhan live market data, 5-level depth, and F&O option-chain assembler."""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

import pandas as pd

from ..config import Settings
from .dhan_client import DhanClient
from .instruments import INDEX_SEEDS, InstrumentMaster, _first_col

logger = logging.getLogger(__name__)

# Default watchlist instruments shown on the Markets desk
DEFAULT_WATCHLIST = [
    {"symbol": "NIFTY", "segment": "IDX_I", "security_id": "13", "instrument": "INDEX"},
    {"symbol": "BANKNIFTY", "segment": "IDX_I", "security_id": "25", "instrument": "INDEX"},
    {"symbol": "HDFCBANK", "segment": "NSE_EQ", "security_id": "1333", "instrument": "EQUITY"},
    {"symbol": "RELIANCE", "segment": "NSE_EQ", "security_id": "2885", "instrument": "EQUITY"},
    {"symbol": "TCS", "segment": "NSE_EQ", "security_id": "11536", "instrument": "EQUITY"},
    {"symbol": "INFY", "segment": "NSE_EQ", "security_id": "1594", "instrument": "EQUITY"},
    {"symbol": "SBIN", "segment": "NSE_EQ", "security_id": "3045", "instrument": "EQUITY"},
    {"symbol": "ITC", "segment": "NSE_EQ", "security_id": "424", "instrument": "EQUITY"},
]


@dataclass
class _CacheEntry:
    ts: float
    value: Any


class DhanMarketService:
    """Cached, rate-limit-friendly market data & option chain service over DhanClient."""

    def __init__(self, settings: Settings | None = None, ttl_seconds: float = 1.5) -> None:
        self.settings = settings or Settings.load()
        self.ttl = ttl_seconds
        self._cache: dict[str, _CacheEntry] = {}
        self._master = InstrumentMaster(self.settings.data_dir / "instruments")
        self._client: DhanClient | None = None

    def _get_client(self) -> DhanClient | None:
        self.settings = Settings.load()
        if not self.settings.has_dhan_credentials:
            return None
        if self._client is None:
            self._client = DhanClient(
                self.settings.dhan_client_id,
                self.settings.dhan_access_token,
                self.settings.api_base,
            )
        return self._client

    def _cached(self, key: str, loader) -> Any:
        now = time.monotonic()
        expired = [k for k, v in self._cache.items() if (now - v.ts) >= self.ttl]
        for k in expired:
            self._cache.pop(k, None)
        entry = self._cache.get(key)
        if entry is not None:
            return entry.value
        val = loader()
        self._cache[key] = _CacheEntry(ts=now, value=val)
        return val

    def status(self) -> dict[str, Any]:
        """Return Dhan credential & connectivity status without leaking secrets."""
        self.settings = Settings.load()
        has_creds = self.settings.has_dhan_credentials
        connected = False
        error = None
        if has_creds:
            try:
                client = self._get_client()
                if client is not None:
                    client.fund_limits()
                    connected = True
            except Exception as exc:  # noqa: BLE001
                error = str(exc)
        inst_dir = self.settings.data_dir / "instruments"
        cached_segments = (
            sorted(p.stem for p in inst_dir.glob("*.csv")) if inst_dir.exists() else []
        )
        return {
            "has_credentials": has_creds,
            "connected": connected,
            "client_id_masked": (
                f"***{self.settings.dhan_client_id[-4:]}"
                if len(self.settings.dhan_client_id) >= 4
                else ("***" if has_creds else "")
            ),
            "live_trading_enabled": self.settings.live_trading_enabled,
            "cached_instruments": cached_segments,
            "error": error,
        }

    def account_snapshot(self) -> dict[str, Any]:
        """Fetch live Dhan funds, positions, holdings, and today's orders."""
        client = self._get_client()
        if client is None:
            return {
                "connected": False,
                "error": "Dhan credentials not configured in .env",
                "funds": {},
                "positions": [],
                "holdings": [],
                "orders": [],
            }
        try:
            funds_raw = client.fund_limits()
            funds = funds_raw.get("data", funds_raw) if isinstance(funds_raw, dict) else {}
            positions = client.positions()
            holdings = client.holdings()
            orders = client.order_list()
            return {
                "connected": True,
                "error": None,
                "funds": funds,
                "positions": positions,
                "holdings": holdings,
                "orders": orders,
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("Dhan account snapshot failed: %s", exc)
            return {
                "connected": False,
                "error": str(exc),
                "funds": {},
                "positions": [],
                "holdings": [],
                "orders": [],
            }

    def resolve_watchlist(self, symbols: list[str] | None = None) -> list[dict[str, str]]:
        """Resolve symbol names to {symbol, segment, security_id, instrument} dicts."""
        if not symbols:
            items = list(DEFAULT_WATCHLIST)
            # Also try adding active NIFTY / BANKNIFTY futures if NSE_FNO is cached
            for und in ("NIFTY", "BANKNIFTY"):
                try:
                    inst = self._master.find(und, "NSE_FNO", instrument_type="FUTIDX")
                    if inst is not None:
                        items.append({
                            "symbol": inst.symbol,
                            "segment": inst.segment.value,
                            "security_id": str(inst.security_id),
                            "instrument": inst.instrument_type,
                        })
                except FileNotFoundError:
                    pass
            return items

        out: list[dict[str, str]] = []
        known = {w["symbol"].upper(): w for w in DEFAULT_WATCHLIST}
        for raw in symbols:
            tok = raw.strip()
            if not tok:
                continue
            if ":" in tok:
                seg, _, sec_or_sym = tok.partition(":")
                out.append({
                    "symbol": sec_or_sym,
                    "segment": seg.upper(),
                    "security_id": sec_or_sym,
                    "instrument": "EQUITY",
                })
                continue
            up = tok.upper()
            if up in known:
                out.append(known[up])
                continue
            if up in INDEX_SEEDS:
                seed = INDEX_SEEDS[up]
                out.append({
                    "symbol": seed.symbol,
                    "segment": seed.segment.value,
                    "security_id": str(seed.security_id),
                    "instrument": seed.instrument_type,
                })
                continue
            # Try InstrumentMaster NSE_EQ then NSE_FNO
            resolved = None
            for seg in ("NSE_EQ", "NSE_FNO"):
                try:
                    resolved = self._master.find(up, seg)
                    if resolved is not None:
                        out.append({
                            "symbol": resolved.symbol,
                            "segment": resolved.segment.value,
                            "security_id": str(resolved.security_id),
                            "instrument": resolved.instrument_type,
                        })
                        break
                except FileNotFoundError:
                    continue
        return out

    def quotes(self, symbols: list[str] | None = None) -> dict[str, Any]:
        """Fetch live normalized quotes + 5-level depth for a list of symbols."""
        items = self.resolve_watchlist(symbols)
        cache_key = "quotes:" + ",".join(f"{i['segment']}:{i['security_id']}" for i in items)

        def _fetch() -> dict[str, Any]:
            client = self._get_client()
            if client is None:
                return {"connected": False, "error": "Dhan credentials missing", "quotes": []}
            req: dict[str, list[str]] = {}
            by_key: dict[tuple[str, str], dict[str, str]] = {}
            for it in items:
                req.setdefault(it["segment"], []).append(str(it["security_id"]))
                by_key[(it["segment"], str(it["security_id"]))] = it
            try:
                body = client.quote(req)
            except Exception as exc:  # noqa: BLE001
                return {"connected": False, "error": str(exc), "quotes": []}

            data = body.get("data", {}) if isinstance(body, dict) else {}
            rows: list[dict[str, Any]] = []
            for seg, entries in data.items():
                if not isinstance(entries, dict):
                    continue
                for sec_id, payload in entries.items():
                    if not isinstance(payload, dict):
                        continue
                    meta = by_key.get((seg, str(sec_id)), {"symbol": str(sec_id), "segment": seg, "instrument": ""})
                    rows.append(_normalize_quote(meta, str(sec_id), payload))
            return {"connected": True, "error": None, "quotes": rows}

        return self._cached(cache_key, _fetch)

    def search_instruments(self, segment: str = "NSE_EQ", query: str = "", limit: int = 50) -> list[dict[str, Any]]:
        """Search cached InstrumentMaster CSV for equity or F&O contracts."""
        try:
            frame = self._master._load(segment)
        except FileNotFoundError:
            return []
        sym_col = _first_col(frame, ("trading_symbol", "tradingsymbol", "sem_trading_symbol", "sem_custom_symbol"))
        sec_col = _first_col(frame, ("security_id", "securityid", "sem_smst_security_id"))
        inst_col = _first_col(frame, ("instrument", "sem_instrument_name", "instrument_type"))
        lot_col = _first_col(frame, ("lot_size", "sem_lot_units"))
        exp_col = _first_col(frame, ("expiry_date", "sem_expiry_date", "expiry"))
        if sym_col is None or sec_col is None:
            return []
        sub = frame
        if query:
            q = query.strip().upper()
            sub = frame[frame[sym_col].astype(str).str.upper().str.contains(q, na=False, regex=False)]
        sub = sub.head(limit)
        out: list[dict[str, Any]] = []
        for _, row in sub.iterrows():
            out.append({
                "symbol": str(row[sym_col]),
                "security_id": str(row[sec_col]),
                "segment": segment,
                "instrument": str(row[inst_col]) if inst_col else "",
                "lot_size": int(float(row[lot_col])) if lot_col and pd.notna(row[lot_col]) else 1,
                "expiry": str(row[exp_col]) if exp_col and pd.notna(row[exp_col]) else None,
            })
        return out

    def option_chain(
        self,
        underlying: str = "NIFTY",
        expiry: str | None = None,
        strikes_around_atm: int = 10,
    ) -> dict[str, Any]:
        """Assemble live F&O Option Chain ladder from InstrumentMaster + Dhan quotes."""
        und = underlying.upper()
        cache_key = f"oc:{und}:{expiry or 'nearest'}:{strikes_around_atm}"

        def _build() -> dict[str, Any]:
            try:
                frame = self._master._load("NSE_FNO")
            except FileNotFoundError:
                return {
                    "underlying": und,
                    "error": "NSE_FNO instrument master not cached. Run Refresh Instruments in Data Pipeline (F6).",
                    "expiries": [],
                    "strikes": [],
                }

            sym_col = _first_col(frame, ("trading_symbol", "tradingsymbol", "sem_trading_symbol", "sem_custom_symbol"))
            und_col = _first_col(frame, ("underlying_symbol", "sem_underlying_symbol", "underlying"))
            inst_col = _first_col(frame, ("instrument", "sem_instrument_name", "instrument_type"))
            exp_col = _first_col(frame, ("expiry_date", "sem_expiry_date", "expiry"))
            strike_col = _first_col(frame, ("strike_price", "sem_strike_price", "strike"))
            opt_col = _first_col(frame, ("option_type", "sem_option_type"))
            sec_col = _first_col(frame, ("security_id", "securityid", "sem_smst_security_id"))

            if not all([sym_col, exp_col, strike_col, opt_col, sec_col]):
                return {"underlying": und, "error": "NSE_FNO CSV missing required option columns", "expiries": [], "strikes": []}

            mask = frame[inst_col].astype(str).str.upper().isin(["OPTIDX", "OPTSTK"]) if inst_col else pd.Series(True, index=frame.index)
            if und_col:
                mask = mask & (frame[und_col].astype(str).str.upper() == und)
            else:
                mask = mask & frame[sym_col].astype(str).str.upper().str.startswith(und)

            opts = frame[mask].copy()
            if opts.empty:
                return {"underlying": und, "error": f"No options found for {und} in NSE_FNO", "expiries": [], "strikes": []}

            opts["_exp_date"] = pd.to_datetime(opts[exp_col], errors="coerce").dt.date
            today = date.today()
            opts = opts[opts["_exp_date"].notna() & (opts["_exp_date"] >= today)]
            expiries = sorted({d.isoformat() for d in opts["_exp_date"].unique()})
            if not expiries:
                return {"underlying": und, "error": f"No active expiries for {und}", "expiries": [], "strikes": []}

            selected_exp = expiry if expiry in expiries else expiries[0]
            chain_df = opts[opts["_exp_date"] == date.fromisoformat(selected_exp)].copy()
            chain_df["_strike"] = pd.to_numeric(chain_df[strike_col], errors="coerce")
            chain_df = chain_df.dropna(subset=["_strike"])

            # Fetch underlying spot LTP to center around ATM
            spot_ltp = self._underlying_spot(und)
            all_strikes = sorted(float(s) for s in chain_df["_strike"].unique())
            if spot_ltp and all_strikes:
                atm_strike = min(all_strikes, key=lambda s: abs(s - spot_ltp))
            elif all_strikes:
                atm_strike = all_strikes[len(all_strikes) // 2]
            else:
                atm_strike = 0.0

            atm_idx = all_strikes.index(atm_strike) if atm_strike in all_strikes else 0
            lo = max(0, atm_idx - strikes_around_atm)
            hi = min(len(all_strikes), atm_idx + strikes_around_atm + 1)
            target_strikes = all_strikes[lo:hi]
            chain_df = chain_df[chain_df["_strike"].isin(target_strikes)]

            # Batch quote calls
            sec_ids = [str(s) for s in chain_df[sec_col].tolist()]
            quotes_by_sec: dict[str, dict] = {}
            client = self._get_client()
            if client is not None and sec_ids:
                for i in range(0, len(sec_ids), 50):
                    chunk = sec_ids[i : i + 50]
                    try:
                        resp = client.quote({"NSE_FNO": chunk})
                        fno_data = (resp.get("data") or {}).get("NSE_FNO") or {}
                        if isinstance(fno_data, dict):
                            quotes_by_sec.update(fno_data)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("option chain quote chunk failed: %s", exc)

            # Group by strike
            by_strike: dict[float, dict[str, Any]] = {
                s: {"strike": s, "ce": None, "pe": None} for s in target_strikes
            }
            total_ce_oi = 0.0
            total_pe_oi = 0.0
            for _, row in chain_df.iterrows():
                s_val = float(row["_strike"])
                opt_type = str(row[opt_col]).upper()
                sec_id = str(row[sec_col])
                q = quotes_by_sec.get(sec_id, {})
                depth = q.get("depth") or {}
                buys = depth.get("buy") or []
                sells = depth.get("sell") or []
                oi = float(q.get("oi") or 0.0)
                leg = {
                    "security_id": sec_id,
                    "symbol": str(row[sym_col]),
                    "ltp": _num(q.get("last_price")),
                    "volume": _num(q.get("volume")),
                    "oi": oi,
                    "oi_change": oi - float((q.get("ohlc") or {}).get("open") or oi) if False else _num(q.get("net_change")),
                    "bid": _num(buys[0].get("price")) if buys else None,
                    "ask": _num(sells[0].get("price")) if sells else None,
                    "iv": _num(q.get("implied_volatility")),
                }
                if opt_type in ("CE", "CALL"):
                    by_strike[s_val]["ce"] = leg
                    total_ce_oi += oi
                elif opt_type in ("PE", "PUT"):
                    by_strike[s_val]["pe"] = leg
                    total_pe_oi += oi

            pcr = round(total_pe_oi / total_ce_oi, 3) if total_ce_oi > 0 else None
            max_pain = _compute_max_pain(list(by_strike.values()))
            return {
                "underlying": und,
                "spot_ltp": spot_ltp,
                "atm_strike": atm_strike,
                "selected_expiry": selected_exp,
                "expiries": expiries[:10],
                "pcr": pcr,
                "max_pain": max_pain,
                "total_ce_oi": total_ce_oi,
                "total_pe_oi": total_pe_oi,
                "strikes": [by_strike[s] for s in target_strikes],
                "ts": datetime.now(IST).isoformat(),
                "error": None,
            }

        return self._cached(cache_key, _build)

    def _underlying_spot(self, underlying: str) -> float | None:
        client = self._get_client()
        if client is None:
            return None
        seed = INDEX_SEEDS.get(underlying.upper())
        try:
            if seed is not None:
                return client.ltp_price(seed.security_id, seed.segment.value)
            inst = self._master.find(underlying, "NSE_EQ")
            if inst is not None:
                return client.ltp_price(inst.security_id, "NSE_EQ")
        except Exception:  # noqa: BLE001
            return None
        return None


def _num(val: Any) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _normalize_quote(meta: dict[str, str], sec_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    ohlc = payload.get("ohlc") or {}
    ltp = _num(payload.get("last_price") or payload.get("ltp"))
    prev_close = _num(ohlc.get("close"))
    change = (ltp - prev_close) if (ltp is not None and prev_close) else _num(payload.get("net_change"))
    change_pct = (change / prev_close * 100.0) if (change is not None and prev_close) else None
    depth = payload.get("depth") or {}
    buys = (depth.get("buy") or [])[:5]
    sells = (depth.get("sell") or [])[:5]
    return {
        "symbol": meta["symbol"],
        "segment": meta["segment"],
        "security_id": sec_id,
        "instrument": meta.get("instrument", ""),
        "ltp": ltp,
        "open": _num(ohlc.get("open")),
        "high": _num(ohlc.get("high")),
        "low": _num(ohlc.get("low")),
        "prev_close": prev_close,
        "change": change,
        "change_pct": change_pct,
        "volume": _num(payload.get("volume")),
        "oi": _num(payload.get("oi")),
        "upper_circuit": _num(payload.get("upper_circuit_limit")),
        "lower_circuit": _num(payload.get("lower_circuit_limit")),
        "best_bid": _num(buys[0].get("price")) if buys else None,
        "best_ask": _num(sells[0].get("price")) if sells else None,
        "depth": {"buy": buys, "sell": sells},
        "ts": datetime.now(IST).isoformat(),
    }


def _compute_max_pain(rows: list[dict[str, Any]]) -> float | None:
    if not rows:
        return None
    best_strike = None
    best_pain = float("inf")
    for candidate in rows:
        k = candidate["strike"]
        pain = 0.0
        for r in rows:
            s = r["strike"]
            ce_oi = (r["ce"] or {}).get("oi") or 0.0
            pe_oi = (r["pe"] or {}).get("oi") or 0.0
            if k > s:
                pain += (k - s) * ce_oi
            elif k < s:
                pain += (s - k) * pe_oi
        if pain < best_pain:
            best_pain = pain
            best_strike = k
    return best_strike
