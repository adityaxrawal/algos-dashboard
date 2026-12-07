"""M19 / QS-DATA-04 — check expiry days end to end: NSE's final settlement price against the official close the engine
settles on, and Dhan's expired-option bars on each expiry day (and the day before) for gaps and for being the right contract.

- NSE's F&O bhavcopy gives every EXPIRING option of an index the same "settle" value on its expiry day: the index's final
  settlement price. The engine settles on NSE's official close from the ``index_close`` archive (QS-DATA-07), so the two must
  be equal to the paisa, every expiry.
- Dhan serves expired options relative to spot ("ATM+1 call", expiry code 1). For the backtest to be right, on an expiry
  day those series must be the contract expiring THAT day: every strike Dhan returns must be an expiring strike in NSE's
  file, and Dhan's last close must sit near NSE's close for it. Missing series, thin days and early last bars are gaps.
"""

from __future__ import annotations

import statistics
from datetime import date, time
from typing import Any

import pandas as pd

from .fno_data import FnoData, FnoDataService
from .fno_reference import FnoReference, parse_contract_symbol

SESSION_MINUTES = 375  # 09:15 to 15:29 inclusive, one bar a minute
LATE_BAR = time(15, 25)  # a regular expiry day's last 1-min bar should be at or after this


def nse_settlement_prices(frame: pd.DataFrame, underlying: str) -> dict[date, float]:
    """{expiry date: NSE's final settlement price} from the "settle" of options expiring that day."""
    if frame.empty:
        return {}
    rows = frame[(frame["symbol"] == underlying.upper()) & (frame["instrument"] == "OPTIDX") & (frame["expiry"] == frame["trade_date"])]
    out = {}
    for day, part in rows.groupby("trade_date"):
        vals = part["settle"].dropna()
        if not vals.empty:
            out[day.date()] = float(vals.mode().iloc[0])
    return out


def check_settlement(nse: dict[date, float], closes: dict[date, float], tolerance: float = 0.005) -> dict[str, Any]:
    """NSE's final settlement price vs the official close the engine uses, per expiry."""
    out: dict[str, Any] = {"checked": 0, "missing_official_close": [], "mismatches": []}
    for d, price in sorted(nse.items()):
        if d not in closes:
            out["missing_official_close"].append(d.isoformat())
            continue
        out["checked"] += 1
        if abs(closes[d] - price) > tolerance:
            out["mismatches"].append({"expiry": d.isoformat(), "nse_settlement": price, "official_close": closes[d]})
    return out


SESSION_END = time(15, 29)  # last regular 1-min bar label; index F&O has no post-close session


def expiry_day_report(data: FnoData, expiry: date, official_close: float | None) -> dict[str, Any]:
    """Dhan's bars for one expiry (expiry day and the day before).

    - `missing`: series Dhan could not serve, per day; `thin`: days with < 90 % of the 375 session minutes in every series;
      `ends_early`: the expiry day's last in-session bar (across all series) is before 15:25.
    - `after_close`: bars stamped after 15:29 that reach the backtest, with their share of the day's volume. Dhan's raw series
      carry up to 10 (15:30-15:39); `FnoDataService` drops them (owner decision 2026-12-05), so this should stay empty.
    - `right_contract`: each contract still in the window at the close: its last in-session close vs intrinsic at the
      official close (the settlement). The expiring contract sits on intrinsic; next week's would be far above it.
    """
    rep: dict[str, Any] = {"expiry": expiry.isoformat(), "missing": dict(data.missing), "contracts": 0, "thin": [],
                           "ends_early": None, "after_close": {}, "not_this_expiry": [], "vs_intrinsic": []}
    frames = {}
    for sym, frame in data.frames.items():
        info = parse_contract_symbol(sym)
        if info is None or info["expiry"] != expiry:
            rep["not_this_expiry"].append(sym)
            continue
        rep["contracts"] += 1
        frames[sym] = (info, frame)
    days = sorted({ts.date() for _, f in frames.values() for ts in f.index})
    for d in days:
        day_parts = [f[f.index.date == d] for _, f in frames.values()]
        inside = [p[p.index.time <= SESSION_END] for p in day_parts]
        after = [p[p.index.time > SESSION_END] for p in day_parts]
        n_after = max((len(p) for p in after), default=0)
        if n_after:
            vol_all = sum(float(p["volume"].sum()) for p in day_parts)
            vol_after = sum(float(p["volume"].sum()) for p in after)
            rep["after_close"][d.isoformat()] = {"bars": n_after, "last": max(p.index[-1] for p in after if len(p)).strftime("%H:%M"),
                                                 "volume_share_pct": round(100 * vol_after / vol_all, 2) if vol_all else 0.0}
        # Series are relative to spot, so a fixed strike drifts out of the window: judge coverage on the union of minutes.
        minutes = {ts for p in inside for ts in p.index}
        if len(minutes) < 0.9 * SESSION_MINUTES:
            rep["thin"].append({"day": d.isoformat(), "session_minutes": len(minutes)})
        if d == expiry and minutes and max(minutes).time() < LATE_BAR:
            rep["ends_early"] = max(minutes).strftime("%H:%M")
    if official_close is not None:
        for sym, (info, f) in frames.items():
            on_e = f[(f.index.date == expiry) & (f.index.time <= SESSION_END)]
            if on_e.empty or on_e.index[-1].time() < LATE_BAR:
                continue  # left the window before the close: no closing price to judge
            k = float(info["strike"])
            intrinsic = max(0.0, official_close - k) if info["option_type"] == "CE" else max(0.0, k - official_close)
            rep["vs_intrinsic"].append({"contract": sym, "close": float(on_e["close"].iloc[-1]), "intrinsic": round(intrinsic, 2)})
    return rep


def run(svc: FnoDataService, ref: FnoReference, closes: dict[date, float], underlying: str, security_id: str, expiries: list[date],
        offsets: list[int], interval: int = 1, gap_rupees: float = 5.0) -> dict[str, Any]:
    """Fetch (or read from cache) each expiry day and the trading day before, and summarise."""
    per: list[dict[str, Any]] = []
    for e in expiries:
        data = svc.option_contracts(underlying=underlying, security_id=security_id, segment="NSE_FNO", instrument="OPTIDX",
                                    start=ref.cal.prev_trading_day(e), end=e, expiry_flag="WEEK", expiry_code=1, offsets=offsets,
                                    types=["CE", "PE"], interval=interval)
        per.append(expiry_day_report(data, e, closes.get(e)))
    gaps = [abs(x["close"] - x["intrinsic"]) for r in per for x in r["vs_intrinsic"]]
    shares = [v["volume_share_pct"] for r in per for v in r["after_close"].values()]
    return {
        "expiries": len(per),
        "with_missing_series": [r["expiry"] for r in per if r["missing"]],
        "with_thin_days": [r["expiry"] for r in per if r["thin"]],
        "with_early_last_bar": [r["expiry"] for r in per if r["ends_early"]],
        "with_contracts_of_another_expiry": [r["expiry"] for r in per if r["not_this_expiry"]],
        "close_vs_intrinsic": {"n": len(gaps), "median_abs_rupees": statistics.median(gaps) if gaps else None,
                               f"over_{gap_rupees:g}_rupees": [x for r in per for x in r["vs_intrinsic"] if abs(x["close"] - x["intrinsic"]) > gap_rupees]},
        "after_close_bars": {"days": len(shares), "median_volume_share_pct": statistics.median(shares) if shares else None,
                             "max_volume_share_pct": max(shares) if shares else None},
        "per_expiry": per,
    }
