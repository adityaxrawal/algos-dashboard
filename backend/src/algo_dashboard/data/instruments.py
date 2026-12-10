"""Instrument master: security IDs, lot sizes, freeze quantities, tick normalization.

Source of truth: Dhan's instrument list (CSV per exchange segment) —
`GET /instrument/{exchange_segment}`. Cached locally after first download.
Never hardcode security IDs for F&O contracts (they change every expiry).
"""

from __future__ import annotations

import io
import threading
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import requests

from ..clock import RealClock
from ..errors import atomic_write_text
from ..types import Instrument, Segment
from .dhan_client import DhanAPIError, DhanAuthError

INSTRUMENT_URL = "https://api.dhan.co/v2/instrument/{segment}"

# Well-known spot index security IDs published by Dhan (IDX_I segment, data-only).
# Lot sizes updated per NSE Circular NSE/FAOP/70616 (NIFTY=65, BANKNIFTY=30, FINNIFTY=60, MIDCPNIFTY=120).
INDEX_SEEDS = {
    "NIFTY": Instrument("13", "NIFTY", Segment.IDX_I, "INDEX", lot_size=65, margin_pct=0.12),
    "BANKNIFTY": Instrument("25", "BANKNIFTY", Segment.IDX_I, "INDEX", lot_size=30, margin_pct=0.12),
    "FINNIFTY": Instrument("27", "FINNIFTY", Segment.IDX_I, "INDEX", lot_size=60, margin_pct=0.12),
    "MIDCPNIFTY": Instrument("442", "MIDCPNIFTY", Segment.IDX_I, "INDEX", lot_size=120, margin_pct=0.12),
}


# Indices that are data only (no F&O on them here): kept current by the data sync like the tradable ones.
REFERENCE_INDICES = {"INDIAVIX": "21"}


class InstrumentResolutionError(LookupError):
    """Raised when a symbol cannot be resolved unambiguously."""


@dataclass(frozen=True)
class InstrumentDetails:
    instrument: Instrument
    underlying_symbol: str = ""
    expiry_date: date | None = None
    strike_price: float | None = None
    option_type: str = ""
    freeze_qty: int = 0
    asm_gsm_flag: str = "N"


def normalize_tick_size(raw_tick: float, instrument_type: str) -> float:
    """Convert Dhan CSV F&O paise ticks (e.g. 5.0 -> ₹0.05) to rupees."""
    if raw_tick <= 0:
        return 0.05
    if instrument_type.upper() in ("FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK") and raw_tick >= 1.0:
        return round(raw_tick / 100.0, 4)
    return round(raw_tick, 4)


def _normalize_freeze_qty(raw_freeze: float | None) -> int:
    if raw_freeze is None or pd.isna(raw_freeze):
        return 0
    val = int(float(raw_freeze))
    if val <= 0:
        return 0
    # Dhan CSV sm_freeze_qty stores (max_order_qty + 1) e.g. 1756, 901, 1801, 2761.
    return val - 1 if val % 5 == 1 and val > 100 else val


class InstrumentMaster:
    def __init__(self, cache_dir: str | Path = "data/instruments") -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._frames: dict[str, pd.DataFrame] = {}
        self._lock = threading.RLock()

    def refresh(
        self,
        segment: str,
        access_token: str,
        client_id: str,
        *,
        base_url: str = "https://api.dhan.co/v2",
        max_retries: int = 3,
    ) -> pd.DataFrame:
        """Download the instrument CSV for a segment and cache it atomically."""
        url = f"{base_url.rstrip('/')}/instrument/{segment}"
        last_err: Exception | None = None
        resp: requests.Response | None = None
        for attempt in range(max_retries):
            try:
                resp = requests.get(url, headers={"access-token": access_token, "client-id": client_id}, timeout=60)
                if resp.status_code in (401, 403):
                    raise DhanAuthError(
                        f"Auth error HTTP {resp.status_code} on /instrument/{segment}: {resp.text[:200]}",
                        http_status=resp.status_code,
                    )
                if resp.status_code == 429 or resp.status_code >= 500:
                    raise DhanAPIError(
                        f"HTTP {resp.status_code} on /instrument/{segment}: {resp.text[:200]}",
                        http_status=resp.status_code,
                        retryable=True,
                    )
                if resp.status_code >= 400:
                    raise DhanAPIError(
                        f"HTTP {resp.status_code} on /instrument/{segment}: {resp.text[:200]}",
                        http_status=resp.status_code,
                        retryable=False,
                    )
                break
            except DhanAPIError as exc:
                if not exc.retryable or attempt >= max_retries - 1:
                    raise
                last_err = exc
            except requests.RequestException as exc:
                last_err = exc
                if attempt >= max_retries - 1:
                    raise DhanAPIError(
                        f"Instrument master download failed for {segment}: {exc}",
                        retryable=True,
                        cause=exc,
                    ) from exc
            time.sleep(1.0 * (attempt + 1))
        if resp is None:
            raise DhanAPIError(f"Instrument master download failed for {segment}: {last_err}", cause=last_err)
        frame = pd.read_csv(io.StringIO(resp.text), low_memory=False)
        frame.columns = [c.strip().lower().replace(" ", "_") for c in frame.columns]
        with self._lock:
            atomic_write_text(self.cache_dir / f"{segment}.csv", frame.to_csv(index=False))
            self._frames[segment] = frame
        return frame

    def _load(self, segment: str) -> pd.DataFrame:
        with self._lock:
            if segment in self._frames:
                return self._frames[segment]
            path = self.cache_dir / f"{segment}.csv"
            if not path.exists():
                raise FileNotFoundError(
                    f"No cached instrument list for {segment}. Run: "
                    f"InstrumentMaster().refresh('{segment}', token, client_id)"
                )
            frame = pd.read_csv(path, low_memory=False)
            frame.columns = [c.strip().lower().replace(" ", "_") for c in frame.columns]
            self._frames[segment] = frame
            return frame

    def find(
        self,
        trading_symbol: str,
        segment: str = "NSE_FNO",
        instrument_type: str | None = None,
        as_of: date | None = None,
    ) -> Instrument | None:
        details = self.find_details(
            trading_symbol,
            segment=segment,
            instrument_type=instrument_type,
            as_of=as_of,
        )
        return details.instrument if details is not None else None

    def resolve_strict(
        self,
        trading_symbol: str,
        segment: str = "NSE_FNO",
        instrument_type: str | None = None,
        as_of: date | None = None,
    ) -> InstrumentDetails:
        details = self.find_details(
            trading_symbol,
            segment=segment,
            instrument_type=instrument_type,
            as_of=as_of,
            fail_on_ambiguous=True,
        )
        if details is None:
            raise InstrumentResolutionError(
                f"Instrument not found: symbol={trading_symbol!r}, segment={segment}, type={instrument_type}"
            )
        return details

    def find_details(
        self,
        trading_symbol: str,
        segment: str = "NSE_FNO",
        instrument_type: str | None = None,
        as_of: date | None = None,
        *,
        fail_on_ambiguous: bool = False,
    ) -> InstrumentDetails | None:
        frame = self._load(segment)
        sym_col = _first_col(
            frame,
            ("trading_symbol", "tradingsymbol", "symbol_name", "sem_trading_symbol", "sem_custom_symbol"),
        )
        if sym_col is None:
            return None

        target = trading_symbol.strip().upper()
        inst_col = _first_col(frame, ("instrument", "sem_instrument_name", "instrument_type"))
        exp_col = _first_col(frame, ("sm_expiry_date", "expiry_date", "sem_expiry_date", "expiry"))

        rows = frame[frame[sym_col].astype(str).str.upper() == target]
        if rows.empty and segment == "NSE_FNO":
            und_col = _first_col(frame, ("underlying_symbol", "sem_underlying_symbol", "underlying"))
            if und_col is not None:
                mask = frame[und_col].astype(str).str.upper() == target
            else:
                mask = frame[sym_col].astype(str).str.upper().str.match(rf"^{target}(?:[-_\s]|$)")
            if instrument_type and inst_col is not None:
                mask = mask & (frame[inst_col].astype(str).str.upper() == instrument_type.upper())
            rows = frame[mask]
        elif fail_on_ambiguous and len(rows) > 1 and not instrument_type:
            raise InstrumentResolutionError(
                f"Ambiguous symbol {trading_symbol!r} in {segment}: matched {len(rows)} rows"
            )

        if rows.empty:
            return None

        row = _pick_nearest_contract(rows, exp_col, as_of or RealClock().today_ist())
        sec_col = _first_col(frame, ("security_id", "securityid", "sem_smst_security_id"))
        lot_col = _first_col(frame, ("lot_size", "sem_lot_units"))
        tick_col = _first_col(frame, ("tick_size", "sem_tick_size"))
        freeze_col = _first_col(frame, ("sm_freeze_qty", "freeze_qty"))
        strike_col = _first_col(frame, ("strike_price", "sem_strike_price"))
        opt_col = _first_col(frame, ("option_type", "sem_option_type"))
        asm_col = _first_col(frame, ("asm_gsm_flag",))
        und_col = _first_col(frame, ("underlying_symbol", "sem_underlying_symbol"))

        sec_val = str(row[sec_col]) if sec_col else ""
        inst_val = str(row[inst_col]).upper() if inst_col else (instrument_type or "EQUITY").upper()
        lot_val = int(float(row[lot_col])) if lot_col and pd.notna(row[lot_col]) and float(row[lot_col]) > 0 else 1
        raw_tick = float(row[tick_col]) if tick_col and pd.notna(row[tick_col]) and float(row[tick_col]) > 0 else 0.05
        tick_val = normalize_tick_size(raw_tick, inst_val)

        exp_val: date | None = None
        if exp_col and pd.notna(row[exp_col]) and str(row[exp_col]).strip():
            parsed = pd.to_datetime(row[exp_col], errors="coerce")
            if pd.notna(parsed):
                exp_val = parsed.date()

        strike_val: float | None = None
        if strike_col and pd.notna(row[strike_col]):
            try:
                sv = float(row[strike_col])
                if sv > 0:
                    strike_val = sv
            except (TypeError, ValueError):
                pass

        margin_val = 0.12 if inst_val in ("FUTIDX", "FUTSTK") else 1.0
        inst = Instrument(
            security_id=sec_val,
            symbol=str(row[sym_col]),
            segment=Segment(segment),
            instrument_type=inst_val,
            lot_size=lot_val,
            margin_pct=margin_val,
            tick_size=tick_val,
        )
        return InstrumentDetails(
            instrument=inst,
            underlying_symbol=str(row[und_col]).upper() if und_col and pd.notna(row[und_col]) else "",
            expiry_date=exp_val,
            strike_price=strike_val,
            option_type=str(row[opt_col]).upper() if opt_col and pd.notna(row[opt_col]) else "",
            freeze_qty=_normalize_freeze_qty(row[freeze_col]) if freeze_col else 0,
            asm_gsm_flag=str(row[asm_col]).upper() if asm_col and pd.notna(row[asm_col]) else "N",
        )

    def index(self, name: str) -> Instrument:
        try:
            return INDEX_SEEDS[name.upper()]
        except KeyError:
            raise KeyError(f"{name} not in INDEX_SEEDS; add it or load from the master") from None

    def lot_size(self, trading_symbol: str, segment: str = "NSE_FNO") -> int:
        inst = self.find(trading_symbol, segment)
        return inst.lot_size if inst else 1

    def cached_segments(self) -> list[str]:
        with self._lock:
            return sorted(p.stem for p in self.cache_dir.glob("*.csv"))

    def search(
        self,
        query: str = "",
        *,
        segments: tuple[str, ...] | list[str] = ("NSE_EQ", "NSE_FNO"),
        instrument_types: tuple[str, ...] | list[str] | None = None,
        mode: str = "all",  # "all" | "logical" | "contract"
        limit: int = 50,
        as_of: date | None = None,
    ) -> list[dict[str, Any]]:
        """Search cached InstrumentMaster CSVs + logical index seeds.

        Supports both logical underlyings (e.g. `NIFTY` FUTIDX, `RELIANCE` FUTSTK
        with empty `security_id` resolved to nearest expiry at runtime) and
        specific dated F&O / equity contracts.
        """
        q = query.strip().upper()
        allowed_types = {t.upper() for t in instrument_types} if instrument_types else None
        today = as_of or RealClock().today_ist()
        results: list[dict[str, Any]] = []
        seen: set[tuple[str, str, str, str]] = set()

        def _add(item: dict[str, Any]) -> None:
            key = (
                str(item["symbol"]),
                str(item["segment"]),
                str(item["instrument"]),
                str(item.get("security_id") or ""),
            )
            if key in seen:
                return
            seen.add(key)
            results.append(item)

        # 1) Logical index futures/options seeds (always available even before CSV refresh)
        if mode in ("all", "logical") and "NSE_FNO" in segments:
            for sym, seed in INDEX_SEEDS.items():
                if q and q not in sym:
                    continue
                if allowed_types is None or "FUTIDX" in allowed_types:
                    _add({
                        "symbol": sym,
                        "segment": "NSE_FNO",
                        "instrument": "FUTIDX",
                        "security_id": "",
                        "lot_size": seed.lot_size,
                        "margin_pct": 0.12,
                        "tick_size": seed.tick_size,
                        "expiry": None,
                        "strike": None,
                        "option_type": "",
                        "underlying": sym,
                        "kind": "logical",
                    })

        # 2) Cached CSVs (NSE_EQ / NSE_FNO)
        for seg in segments:
            try:
                frame = self._load(seg)
            except FileNotFoundError:
                continue
            sym_col = _first_col(
                frame,
                ("trading_symbol", "tradingsymbol", "symbol_name", "sem_trading_symbol", "sem_custom_symbol"),
            )
            if sym_col is None:
                continue
            inst_col = _first_col(frame, ("instrument", "sem_instrument_name", "instrument_type"))
            sec_col = _first_col(frame, ("security_id", "securityid", "sem_smst_security_id"))
            lot_col = _first_col(frame, ("lot_size", "sem_lot_units"))
            tick_col = _first_col(frame, ("tick_size", "sem_tick_size"))
            exp_col = _first_col(frame, ("sm_expiry_date", "expiry_date", "sem_expiry_date", "expiry"))
            strike_col = _first_col(frame, ("strike_price", "sem_strike_price"))
            opt_col = _first_col(frame, ("option_type", "sem_option_type"))
            und_col = _first_col(frame, ("underlying_symbol", "sem_underlying_symbol", "underlying"))

            sub = frame
            if allowed_types and inst_col is not None:
                sub = sub[sub[inst_col].astype(str).str.upper().isin(allowed_types)]
            if sub.empty:
                continue

            if seg == "NSE_FNO" and exp_col is not None:
                parsed_exp = pd.to_datetime(sub[exp_col], errors="coerce").dt.date
                sub = sub[parsed_exp.isna() | (parsed_exp >= today)]
                if sub.empty:
                    continue

            # Logical underlyings from NSE_FNO (FUTIDX / FUTSTK)
            if seg == "NSE_FNO" and mode in ("all", "logical") and und_col is not None and inst_col is not None:
                fut_mask = sub[inst_col].astype(str).str.upper().isin(("FUTIDX", "FUTSTK"))
                fut_rows = sub[fut_mask]
                if q:
                    fut_rows = fut_rows[fut_rows[und_col].astype(str).str.upper().str.contains(q, regex=False, na=False)]
                for und_val, grp in fut_rows.groupby(fut_rows[und_col].astype(str).str.upper()):
                    if not und_val or und_val == "NAN":
                        continue
                    row = grp.iloc[0]
                    inst_val = str(row[inst_col]).upper()
                    if allowed_types and inst_val not in allowed_types:
                        continue
                    lot_val = int(float(row[lot_col])) if lot_col and pd.notna(row[lot_col]) and float(row[lot_col]) > 0 else 1
                    raw_tick = float(row[tick_col]) if tick_col and pd.notna(row[tick_col]) and float(row[tick_col]) > 0 else 0.05
                    _add({
                        "symbol": und_val,
                        "segment": "NSE_FNO",
                        "instrument": inst_val,
                        "security_id": "",
                        "lot_size": lot_val,
                        "margin_pct": 0.12,
                        "tick_size": normalize_tick_size(raw_tick, inst_val),
                        "expiry": None,
                        "strike": None,
                        "option_type": "",
                        "underlying": und_val,
                        "kind": "logical",
                    })
                    if len(results) >= limit * 2:
                        break

            if mode not in ("all", "contract"):
                continue

            sym_series = sub[sym_col].astype(str).str.upper()
            mask = sym_series.str.contains(q, regex=False, na=False) if q else pd.Series(True, index=sub.index)
            if q and und_col is not None:
                mask = mask | sub[und_col].astype(str).str.upper().str.contains(q, regex=False, na=False)
            matches = sub[mask]
            if matches.empty:
                continue

            # Rank prefix matches first, then nearest expiry
            exact = matches[matches[sym_col].astype(str).str.upper().str.startswith(q)] if q else matches.iloc[0:0]
            rest = matches.drop(index=exact.index)
            ordered = pd.concat([exact, rest]).head(max(limit * 2, 100))

            for _, row in ordered.iterrows():
                inst_val = str(row[inst_col]).upper() if inst_col else "EQUITY"
                if inst_val == "INDEX":
                    continue
                if allowed_types and inst_val not in allowed_types:
                    continue
                sym_val = str(row[sym_col]).strip()
                if not sym_val:
                    continue
                sec_val = str(row[sec_col]).strip() if sec_col and pd.notna(row[sec_col]) else ""
                lot_val = int(float(row[lot_col])) if lot_col and pd.notna(row[lot_col]) and float(row[lot_col]) > 0 else 1
                raw_tick = float(row[tick_col]) if tick_col and pd.notna(row[tick_col]) and float(row[tick_col]) > 0 else 0.05
                exp_str = None
                if exp_col and pd.notna(row[exp_col]) and str(row[exp_col]).strip():
                    p_exp = pd.to_datetime(row[exp_col], errors="coerce")
                    if pd.notna(p_exp):
                        exp_str = p_exp.date().isoformat()
                strike_val = None
                if strike_col and pd.notna(row[strike_col]):
                    try:
                        sv = float(row[strike_col])
                        if sv > 0:
                            strike_val = sv
                    except (TypeError, ValueError):
                        pass
                opt_val = str(row[opt_col]).upper() if opt_col and pd.notna(row[opt_col]) else ""
                und_val = str(row[und_col]).upper() if und_col and pd.notna(row[und_col]) else ""
                margin_val = 0.12 if inst_val in ("FUTIDX", "FUTSTK") else 1.0
                _add({
                    "symbol": sym_val,
                    "segment": seg,
                    "instrument": inst_val,
                    "security_id": sec_val,
                    "lot_size": lot_val,
                    "margin_pct": margin_val,
                    "tick_size": normalize_tick_size(raw_tick, inst_val),
                    "expiry": exp_str,
                    "strike": strike_val,
                    "option_type": opt_val,
                    "underlying": und_val,
                    "kind": "contract",
                })
                if len(results) >= limit * 3:
                    break

        results.sort(
            key=lambda r: (
                0 if (q and str(r["symbol"]).upper() == q) else (1 if (q and str(r["symbol"]).upper().startswith(q)) else 2),
                0 if r["kind"] == "logical" else 1,
                str(r.get("expiry") or "9999-12-31"),
                str(r["symbol"]),
            )
        )
        return results[:limit]


def _first_col(frame: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    for col in candidates:
        if col in frame.columns:
            return col
    return None


def _pick_nearest_contract(rows: pd.DataFrame, exp_col: str | None, as_of: date) -> pd.Series:
    if exp_col is None or len(rows) == 1:
        return rows.iloc[-1]
    parsed = pd.to_datetime(rows[exp_col], errors="coerce").dt.date
    valid = rows[parsed.notna() & (parsed >= as_of)]
    if not valid.empty:
        nearest_idx = parsed.loc[valid.index].idxmin()
        return rows.loc[nearest_idx]
    return rows.iloc[-1]
