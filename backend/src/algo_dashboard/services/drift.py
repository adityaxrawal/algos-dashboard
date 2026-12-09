"""Backtest-vs-paper/live drift (M10): do real fills behave like the backtest assumed?

`drift_report` compares a deployment's recorded trades and fills with a finished backtest over the SAME calendar
window and raises plain-language flags when slippage, costs, trade count, win rate or expectancy diverge. It never
judges a sample smaller than MIN_TRADES — it says so instead.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..db import Database
from ..errors import AppError
from . import backtest as bt

MIN_TRADES = 5
SLIPPAGE_WARN_BPS, SLIPPAGE_WARN_RATIO = 3.0, 1.5
SLIPPAGE_BAD_BPS, SLIPPAGE_BAD_RATIO = 10.0, 2.0
COST_WARN_RATIO = 1.25
COUNT_LOW, COUNT_HIGH = 0.7, 1.3
WIN_RATE_DROP_PP = 10.0
EXPECTANCY_WARN_RATIO = 0.5


def _days(series: pd.Series) -> pd.Series:
    return pd.to_datetime(series, utc=True, errors="coerce").dt.tz_convert(None).dt.normalize()


def side_metrics(trades: pd.DataFrame, fills: pd.DataFrame, capital: float | None = None) -> dict[str, Any]:
    n = len(trades)
    out: dict[str, Any] = {
        "n_trades": n, "win_rate_pct": None, "avg_net_pnl": None, "avg_gross_pnl": None, "avg_cost": None,
        "trading_days": 0, "trades_per_day": None, "avg_slippage_bps": None, "es_95_pct": None, "n_fills": len(fills),
    }
    if n:
        from decimal import Decimal

        from ..backtest.analytics import expected_shortfall_95

        days = int(_days(trades["exit_ts"]).nunique())
        daily_pnl = trades.groupby(_days(trades["exit_ts"]))["net_pnl"].sum()
        # ES as % of the side's own capital (deployment capital / backtest initial_capital); unknown capital -> no ES
        es = expected_shortfall_95(daily_pnl / capital) if len(daily_pnl) and capital and capital > 0 else None
        out.update(
            win_rate_pct=float((trades["net_pnl"] > 0).mean() * 100),
            avg_net_pnl=f"{Decimal(str(float(trades['net_pnl'].mean()))):.2f}",
            avg_gross_pnl=f"{Decimal(str(float(trades['gross_pnl'].mean()))):.2f}",
            avg_cost=f"{Decimal(str(float(trades['costs'].mean()))):.2f}",
            trading_days=days,
            trades_per_day=float(n / days) if days else None,
            es_95_pct=es,
        )
    if len(fills) and {"ref_price", "price", "side"} <= set(fills.columns):
        f = fills[fills["ref_price"].notna() & (fills["ref_price"] > 0)]
        if len(f):
            sign = np.where(f["side"].astype(str).str.upper().str.endswith("BUY"), 1.0, -1.0)
            out["avg_slippage_bps"] = float(np.mean(sign * (f["price"] - f["ref_price"]) / f["ref_price"] * 1e4))
    return out


def compare_sides(live: dict[str, Any], base: dict[str, Any]) -> list[dict[str, str]]:
    """Flags where `live` (paper/live) diverges from `base` (backtest). Levels: info < warn < bad."""
    if live["n_trades"] < MIN_TRADES:
        return [{"id": "sample", "level": "info",
                 "text": f"Only {live['n_trades']} trades so far — need at least {MIN_TRADES} before drift can be judged."}]
    flags: list[dict[str, str]] = []

    ls, bs = live["avg_slippage_bps"], base["avg_slippage_bps"]
    if ls is not None and bs is not None:
        diff = ls - bs
        ratio = ls / bs if bs > 0 else float("inf")
        if diff >= SLIPPAGE_BAD_BPS and ratio >= SLIPPAGE_BAD_RATIO:
            flags.append({"id": "slippage", "level": "bad", "text": f"Fills are {ls:.1f} bps worse than the reference vs {bs:.1f} bps modelled — the backtest is too optimistic."})
        elif diff >= SLIPPAGE_WARN_BPS and ratio >= SLIPPAGE_WARN_RATIO:
            flags.append({"id": "slippage", "level": "warn", "text": f"Slippage {ls:.1f} bps vs {bs:.1f} bps modelled — raise the backtest's slippage/spread."})

    lac = float(live["avg_cost"]) if live["avg_cost"] is not None else None
    bac = float(base["avg_cost"]) if base["avg_cost"] is not None else None
    if lac and bac and lac > COST_WARN_RATIO * bac:
        flags.append({"id": "costs", "level": "warn", "text": f"Average charges per trade ₹{lac:.2f} vs ₹{bac:.2f} in the backtest — check the cost model against a contract note."})

    if base["n_trades"]:
        ratio = live["n_trades"] / base["n_trades"]
        if ratio < COUNT_LOW:
            flags.append({"id": "trade_count", "level": "warn", "text": f"{live['n_trades']} trades vs {base['n_trades']} in the backtest — signals are being missed or rejected (risk limits, rejects, feed gaps)."})
        elif ratio > COUNT_HIGH:
            flags.append({"id": "trade_count", "level": "warn", "text": f"{live['n_trades']} trades vs {base['n_trades']} in the backtest — more activity than modelled."})

    if live["win_rate_pct"] is not None and base["win_rate_pct"] is not None and live["win_rate_pct"] - base["win_rate_pct"] <= -WIN_RATE_DROP_PP:
        flags.append({"id": "win_rate", "level": "warn", "text": f"Win rate {live['win_rate_pct']:.0f}% vs {base['win_rate_pct']:.0f}% in the backtest."})

    le = float(live["avg_net_pnl"]) if live["avg_net_pnl"] is not None else None
    be = float(base["avg_net_pnl"]) if base["avg_net_pnl"] is not None else None
    if le is not None and be is not None and be > 0:
        if le < 0:
            flags.append({"id": "expectancy", "level": "bad", "text": f"Average trade is ₹{le:.2f} (a loss) where the backtest expected ₹{be:.2f}."})
        elif le < EXPECTANCY_WARN_RATIO * be:
            flags.append({"id": "expectancy", "level": "warn", "text": f"Average trade ₹{le:.2f} is under half the backtest's ₹{be:.2f}."})
    return flags


# ---- report ------------------------------------------------------------------------------------------


def _read_csv(path: Path) -> pd.DataFrame:
    try:
        return pd.read_csv(path)
    except (FileNotFoundError, pd.errors.EmptyDataError):
        return pd.DataFrame()


def _live_frames(db: Database, deployment_id: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    with db.connection() as conn:
        trades = pd.DataFrame([dict(r) for r in conn.execute(
            "SELECT symbol, side, qty AS quantity, entry_price, exit_price, entry_ts, exit_ts, gross_pnl, costs, net_pnl "
            "FROM trades WHERE run_id = ? ORDER BY exit_ts", (deployment_id,))])
        for col in ("entry_price", "exit_price", "gross_pnl", "costs", "net_pnl"):  # M32.8: stored as decimal strings
            if col in trades:
                trades[col] = pd.to_numeric(trades[col])
        rows = [dict(r) for r in conn.execute(
            "SELECT side, qty, price, costs_json, ts_utc FROM fills WHERE run_id = ? ORDER BY ts_utc", (deployment_id,))]
    recs = []
    for r in rows:
        raw = json.loads(r["costs_json"] or "{}")
        ref = raw.pop("_ref_price", None)
        touch = bool(raw.pop("_touch", False))
        recs.append({"side": r["side"], "quantity": r["qty"], "price": float(r["price"]), "ref_price": ref, "touch": touch,
                     "costs": float(sum(v for k, v in raw.items() if not k.startswith("_") and isinstance(v, (int, float)))),
                     "ts": r["ts_utc"]})
    fills = pd.DataFrame(recs, columns=["side", "quantity", "price", "ref_price", "touch", "costs", "ts"])
    return trades, fills


def _in_window(frame: pd.DataFrame, col: str, lo: pd.Timestamp, hi: pd.Timestamp) -> pd.DataFrame:
    if frame.empty or col not in frame:
        return frame
    d = _days(frame[col])
    return frame[(d >= lo) & (d <= hi)]


def _capital(raw: Any) -> float | None:
    try:
        v = float(Decimal(str(raw)))
    except (ArithmeticError, ValueError, TypeError):
        return None
    return v if v > 0 else None


def drift_report(db: Database, data_dir: Path, deployment_id: str, run_id: str) -> dict[str, Any]:
    with db.connection() as conn:
        dep = conn.execute("SELECT deployment_id, strategy_id, mode, state, capital FROM deployments WHERE deployment_id = ?", (deployment_id,)).fetchone()
    if dep is None:
        raise AppError(f"Unknown deployment {deployment_id!r}", error_code="NOT_FOUND", http_status=404)
    manifest = bt.load_manifest(data_dir, run_id)  # 404 for unknown runs

    base_out: dict[str, Any] = {
        "deployment": {"deployment_id": deployment_id, "strategy_id": dep["strategy_id"], "mode": dep["mode"], "state": dep["state"]},
        "backtest": None, "live": None, "window": None, "flags": [], "comparable": False, "reason": None,
        "run_id": run_id, "strategy_matches": (manifest.get("config") or {}).get("strategy_id") == dep["strategy_id"],
    }
    live_trades, live_fills = _live_frames(db, deployment_id)
    if live_trades.empty:
        return {**base_out, "reason": "The deployment has no trades yet — nothing to compare."}

    lo = _days(live_trades["entry_ts"]).min()
    hi = _days(live_trades["exit_ts"]).max()
    bt_trades = _in_window(_read_csv(bt._artifact(data_dir, run_id, "-trades.csv")), "exit_ts", lo, hi)
    bt_fills = _in_window(_read_csv(bt._artifact(data_dir, run_id, "-fills.csv")), "ts", lo, hi)
    window = {"from": lo.date().isoformat(), "to": hi.date().isoformat()}
    if bt_trades.empty:
        return {**base_out, "window": window,
                "reason": f"The backtest has no trades in the deployment's window ({window['from']} → {window['to']}) — run it over that period to compare."}

    live_m = side_metrics(live_trades, live_fills, _capital(dep["capital"]))
    bt_m = side_metrics(bt_trades, bt_fills, _capital((manifest.get("config") or {}).get("initial_capital")))
    flags = compare_sides(live_m, bt_m)
    if not base_out["strategy_matches"]:
        flags.insert(0, {"id": "strategy", "level": "warn", "text": "The backtest was run for a different strategy than this deployment."})
    return {**base_out, "live": live_m, "backtest": bt_m, "window": window, "flags": flags, "comparable": True}
