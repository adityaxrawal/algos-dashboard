"""Continuous futures contract stitcher with explicit roll rules.

Rolls N trading days before contract expiry (default: 3 trading days, per Phase 0 Q4).
Backtests execute on the actual dated contract active on each date and track roll events
so rolling transaction/slippage costs are explicitly accounted for.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from .calendar import NSECalendar


@dataclass(frozen=True)
class FuturesContractSeries:
    contract_symbol: str
    expiry: date
    bars: pd.DataFrame


@dataclass(frozen=True)
class RollEvent:
    roll_date: date
    from_contract: str
    to_contract: str
    close_price: float
    open_price_next: float


@dataclass
class ContinuousFuturesResult:
    bars: pd.DataFrame  # columns include standard OHLCV + active_contract + active_expiry
    rolls: list[RollEvent]


def _roll_trigger_date(expiry: date, roll_days_before: int, calendar: NSECalendar) -> date:
    d = expiry
    for _ in range(max(0, roll_days_before)):
        d = calendar.prev_trading_day(d)
    return d


def build_continuous_futures(
    contracts: list[FuturesContractSeries],
    *,
    roll_days_before_expiry: int = 3,
    calendar: NSECalendar | None = None,
) -> ContinuousFuturesResult:
    """Stitch dated futures contracts into an unadjusted traded-contract timeline."""
    if not contracts:
        return ContinuousFuturesResult(
            bars=pd.DataFrame(columns=["open", "high", "low", "close", "volume", "active_contract", "active_expiry"]),
            rolls=[],
        )

    cal = calendar or NSECalendar()
    ordered = sorted(contracts, key=lambda c: c.expiry)
    all_dates = sorted({ts for c in ordered for ts in c.bars.index})

    rows: list[dict] = []
    out_index: list[pd.Timestamp] = []
    rolls: list[RollEvent] = []
    prev_contract: FuturesContractSeries | None = None

    for ts in all_dates:
        d = ts.date()
        chosen: FuturesContractSeries | None = None
        for idx_c, c in enumerate(ordered):
            if d > c.expiry:
                continue
            trig = _roll_trigger_date(c.expiry, roll_days_before_expiry, cal)
            has_next = idx_c + 1 < len(ordered) and ts in ordered[idx_c + 1].bars.index
            if d >= trig and has_next:
                continue
            if ts in c.bars.index:
                chosen = c
                break
        if chosen is None:
            for c in ordered:
                if ts in c.bars.index and d <= c.expiry:
                    chosen = c
                    break
        if chosen is None:
            continue

        row = chosen.bars.loc[ts].to_dict()
        row["active_contract"] = chosen.contract_symbol
        row["active_expiry"] = chosen.expiry.isoformat()

        if prev_contract is not None and prev_contract.contract_symbol != chosen.contract_symbol:
            prev_close = float(prev_contract.bars.loc[ts, "close"]) if ts in prev_contract.bars.index else float(row["close"])
            rolls.append(
                RollEvent(
                    roll_date=d,
                    from_contract=prev_contract.contract_symbol,
                    to_contract=chosen.contract_symbol,
                    close_price=prev_close,
                    open_price_next=float(row["open"]),
                )
            )
        prev_contract = chosen
        rows.append(row)
        out_index.append(ts)

    if not rows:
        return ContinuousFuturesResult(
            bars=pd.DataFrame(columns=["open", "high", "low", "close", "volume", "active_contract", "active_expiry"]),
            rolls=[],
        )
    frame = pd.DataFrame(rows, index=pd.DatetimeIndex(out_index, name="timestamp"))
    return ContinuousFuturesResult(bars=frame, rolls=rolls)


# ---- M25.5: from NSE F&O bhavcopy rows ------------------------------------------------------------------------------


def contracts_from_fo_bhavcopy(frame: pd.DataFrame, underlying: str, instrument: str = "FUTIDX") -> list[FuturesContractSeries]:
    """One daily series per futures expiry from parsed F&O bhavcopy rows (`fo_reference_check.load_index_fo`).

    Rows with no trade (zero contracts or no open) are dropped: NSE lists far months at zero prices. Bars are stamped at
    IST midnight of the trade date, like the daily BarStore; `volume` is the number of contracts traded."""
    from .fno_reference import format_future_symbol

    if frame.empty:
        return []
    rows = frame[(frame["symbol"] == underlying.upper()) & (frame["instrument"] == instrument)].copy()
    if "ttl_trading_vol" in rows:  # UDiFF rows: TtlTradgVol is the contract count (traded value / (vol x close) = lot)
        rows["contracts"] = rows["contracts"].fillna(rows["ttl_trading_vol"])
    rows = rows[(rows["contracts"].fillna(0) > 0) & (rows["open"].fillna(0) > 0) & (rows["close"].fillna(0) > 0)]
    out = []
    for expiry, grp in rows.groupby("expiry"):
        e = pd.Timestamp(expiry).date()
        g = grp.sort_values("trade_date").drop_duplicates("trade_date", keep="last")
        idx = pd.DatetimeIndex(pd.to_datetime(g["trade_date"]).dt.normalize()).tz_localize("Asia/Kolkata")
        bars = pd.DataFrame({"open": g["open"].to_numpy(float), "high": g["high"].to_numpy(float), "low": g["low"].to_numpy(float),
                             "close": g["close"].to_numpy(float), "volume": g["contracts"].to_numpy(float),
                             "oi": g["oi"].to_numpy(float), "settle": g["settle"].to_numpy(float)}, index=idx)
        bars.index.name = "timestamp"
        out.append(FuturesContractSeries(format_future_symbol(underlying, e), e, bars))
    return sorted(out, key=lambda c: c.expiry)


def continuous_gaps(bars: pd.DataFrame, start: date, end: date, calendar: NSECalendar | None = None) -> dict:
    """Sessions in [start, end] with no bar in the stitched series; `max_gap` = longest run of missing sessions."""
    cal = calendar or NSECalendar()
    have = {ts.date() for ts in bars.index}
    sessions = cal.trading_days_between(start, end)
    missing, run, longest = [], 0, 0
    for d in sessions:
        if d in have:
            run = 0
            continue
        missing.append(d.isoformat())
        run += 1
        longest = max(longest, run)
    return {"sessions": len(sessions), "missing": missing, "max_gap": longest}
