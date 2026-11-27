"""FastAPI bridge serving backtest results and paper-trading state to the TS dashboard.

Run:  uvicorn algo_dashboard.api:app --reload --port 8000
Then: cd dashboard && npm install && npm run dev   (proxies /api to :8000)
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from .config import Settings

logger = logging.getLogger(__name__)

app = FastAPI(title="algo-dashboard bridge", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["GET"],
    allow_headers=["*"],
)


def _data_dir() -> Path:
    return Settings.load().data_dir


# mtime_ns -> (mtime_ns, latest_ts_str) cache for BarStore parquet tails
_PARQUET_TAIL_CACHE: dict[Path, tuple[int, str | None]] = {}


def _json_safe(obj: Any) -> Any:
    """Recursively convert non-finite floats (inf/-inf/NaN) to None for RFC-8259 JSON."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_safe(v) for v in obj]
    return obj


def _read_csv_safe(path: Path, **kwargs) -> pd.DataFrame:
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame()
    try:
        return pd.read_csv(path, **kwargs)
    except pd.errors.EmptyDataError:
        return pd.DataFrame()


def _frame_records(frame: pd.DataFrame, date_format: str | None = None) -> list[dict]:
    if frame.empty:
        return []
    kw = {"orient": "records"}
    if date_format:
        kw["date_format"] = date_format
    return _json_safe(json.loads(frame.to_json(**kw)))


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/backtests")
def list_backtests() -> list[str]:
    folder = _data_dir() / "backtests"
    if not folder.exists():
        return []
    names = {p.name.removesuffix("-trades.csv") for p in folder.glob("*-trades.csv")}
    return sorted(names)


def _safe_name(name: str) -> str:
    import re

    if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
        raise HTTPException(400, "invalid backtest name")
    return name


@app.get("/api/backtests/{name}/trades")
def backtest_trades(name: str) -> list[dict]:
    name = _safe_name(name)
    path = _data_dir() / "backtests" / f"{name}-trades.csv"
    if not path.exists():
        raise HTTPException(404, f"no trade log for {name}")
    return _frame_records(_read_csv_safe(path), date_format="iso")


@app.get("/api/backtests/{name}/equity")
def backtest_equity(name: str) -> list[dict]:
    name = _safe_name(name)
    path = _data_dir() / "backtests" / f"{name}-equity.csv"
    if not path.exists():
        raise HTTPException(404, f"no equity curve for {name}")
    frame = _read_csv_safe(path, parse_dates=True)
    if frame.empty:
        return []
    frame.columns = ["timestamp", "equity"][: len(frame.columns)]
    return _frame_records(frame, date_format="iso")


@app.get("/api/journal/trades")
def journal_trades() -> list[dict]:
    from .execution.journal import TradeJournal

    frame = TradeJournal(_data_dir() / "journal").trades()
    return _frame_records(frame, date_format="iso")


@app.get("/api/journal/daily-pnl")
def journal_daily_pnl() -> list[dict]:
    from .execution.journal import TradeJournal

    frame = TradeJournal(_data_dir() / "journal").daily_pnl()
    return _frame_records(frame, date_format="iso")


@app.get("/api/backtests/{name}/summary")
def backtest_summary(name: str) -> dict:
    name = _safe_name(name)
    path = _data_dir() / "backtests" / f"{name}-summary.json"
    if not path.exists():
        raise HTTPException(404, f"no summary for {name}")
    return _json_safe(json.loads(path.read_text()))


@app.get("/api/comparison")
def comparison() -> list[dict]:
    folder = _data_dir() / "backtests"
    files = sorted(folder.glob("comparison-*.csv")) if folder.exists() else []
    if not files:
        return []
    return _frame_records(_read_csv_safe(files[-1]))


@app.get("/api/validation")
def validation_reports() -> list[dict]:
    """Return all saved walk-forward / regime / stress validation reports (newest first)."""
    folder = _data_dir() / "backtests"
    files = sorted(folder.glob("validation-*.json"), reverse=True) if folder.exists() else []
    out: list[dict] = []
    for path in files:
        try:
            payload = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("skipping unreadable validation report %s: %s", path.name, exc)
            continue
        if isinstance(payload, dict):
            out.append({"name": path.stem, **_json_safe(payload)})
    return out


@app.get("/api/strategies")
def strategies() -> list[dict]:
    """Return configured strategy scenarios from config/s*.json for the UI overview."""
    from .scenario import load_scenario

    cfg_dir = _data_dir().parent / "config"
    if not cfg_dir.exists():
        cfg_dir = Path("config")
    out: list[dict] = []
    for path in sorted(cfg_dir.glob("s*.json")):
        try:
            sc = load_scenario(path)
        except (ValueError, KeyError, OSError) as exc:
            logger.warning("skipping unreadable scenario %s: %s", path.name, exc)
            continue
        out.append({
            "config_file": path.name,
            "strategy": sc.strategy,
            "mode": sc.mode,
            "timeframe": sc.timeframe,
            "capital": sc.capital,
            "bar_interval_min": sc.bar_interval_min,
            "entry_start": sc.entry_start.strftime("%H:%M"),
            "entry_end": sc.entry_end.strftime("%H:%M"),
            "square_off": sc.square_off.strftime("%H:%M"),
            "allow_overnight": sc.allow_overnight,
            "max_notional_per_trade": sc.max_notional_per_trade,
            "max_loss_per_day_inr": sc.max_loss_per_day_inr,
            "max_positions": sc.max_positions,
            "max_order_qty": sc.max_order_qty,
            "symbols": [
                {"symbol": s.symbol, "segment": s.segment, "instrument": s.instrument,
                 "lot_size": s.lot_size, "margin_pct": s.margin_pct}
                for s in sc.symbols
            ],
            "params": sc.params,
        })
    return out


def _filter_mode(frame: pd.DataFrame, mode: str | None) -> pd.DataFrame:
    if frame.empty or not mode or mode == "all":
        return frame
    if "mode" not in frame.columns:
        return frame.iloc[0:0]
    return frame[frame["mode"] == mode]


def _daily_pnl_from_trades(trades: pd.DataFrame) -> pd.DataFrame:
    if trades.empty or "exit_ts" not in trades.columns or "net_pnl" not in trades.columns:
        return pd.DataFrame(columns=["exit_ts", "net_pnl"])
    frame = trades.copy()
    frame["exit_ts"] = pd.to_datetime(frame["exit_ts"], errors="coerce")
    frame = frame.dropna(subset=["exit_ts"])
    if frame.empty:
        return pd.DataFrame(columns=["exit_ts", "net_pnl"])
    frame["net_pnl"] = pd.to_numeric(frame["net_pnl"], errors="coerce").fillna(0.0)
    daily = frame.groupby(frame["exit_ts"].dt.floor("D"))["net_pnl"].sum().reset_index()
    return daily.sort_values("exit_ts")


@app.get("/api/journal/state")
def journal_state(mode: str | None = None, limit: int = 200) -> dict:
    from .execution.journal import TradeJournal

    journal = TradeJournal(_data_dir() / "journal")
    trades = _filter_mode(journal.trades(), mode)
    fills = _filter_mode(journal.fills(), mode)
    orders = _filter_mode(journal.orders(), mode)

    n_trades = len(trades)
    if n_trades:
        net_col = pd.to_numeric(trades["net_pnl"], errors="coerce").fillna(0.0) if "net_pnl" in trades else pd.Series(dtype=float)
        gross_col = pd.to_numeric(trades["gross_pnl"], errors="coerce").fillna(0.0) if "gross_pnl" in trades else pd.Series(dtype=float)
        cost_col = pd.to_numeric(trades["costs"], errors="coerce").fillna(0.0) if "costs" in trades else pd.Series(dtype=float)
        wins = int((net_col > 0).sum()) if len(net_col) else 0
        kpis = {
            "n_trades": n_trades,
            "wins": wins,
            "win_rate_pct": float(wins / n_trades * 100.0),
            "net_pnl": float(net_col.sum()),
            "gross_pnl": float(gross_col.sum()),
            "total_costs": float(cost_col.sum()),
        }
    else:
        kpis = {"n_trades": 0, "wins": 0, "win_rate_pct": 0.0, "net_pnl": 0.0, "gross_pnl": 0.0, "total_costs": 0.0}

    t_out = trades.tail(limit) if limit > 0 else trades
    f_out = fills.tail(limit) if limit > 0 else fills
    o_out = orders.tail(limit) if limit > 0 else orders
    return {
        "trades": _frame_records(t_out, date_format="iso"),
        "fills": _frame_records(f_out, date_format="iso"),
        "orders": _frame_records(o_out, date_format="iso"),
        "daily_pnl": _frame_records(_daily_pnl_from_trades(trades), date_format="iso"),
        "counts": {"trades": len(trades), "fills": len(fills), "orders": len(orders)},
        "kpis": _json_safe(kpis),
    }


def _extract_stop_from_state(state_payload: dict | None, symbol: str) -> float | None:
    if not isinstance(state_payload, dict):
        return None
    inner = state_payload.get("strategy_state")
    if not isinstance(inner, dict):
        return None
    held = inner.get("held")
    if isinstance(held, dict) and isinstance(held.get(symbol), dict):
        val = held[symbol].get("stop")
        return float(val) if isinstance(val, (int, float)) else None
    st = inner.get("state")
    if isinstance(st, dict) and isinstance(st.get("stop"), (int, float)):
        return float(st["stop"])
    return None


@app.get("/api/positions")
def positions(mode: str | None = None) -> dict:
    """Return active loop heartbeats and open paper/live positions from journal snapshots."""
    jdir = _data_dir() / "journal"
    if not jdir.exists():
        return {"heartbeats": [], "positions": []}

    heartbeats: list[dict] = []
    pos_rows: list[dict] = []
    for hb_path in sorted(jdir.glob("heartbeat-*.json")):
        try:
            hb = json.loads(hb_path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("skipping corrupt heartbeat %s: %s", hb_path.name, exc)
            continue
        if not isinstance(hb, dict):
            continue
        hb_mode = hb.get("mode")
        if mode and mode != "all" and hb_mode != mode:
            continue
        strategy_name = str(hb.get("strategy", ""))
        heartbeats.append({
            "strategy": strategy_name,
            "mode": hb_mode,
            "status": hb.get("status"),
            "pid": hb.get("pid"),
            "ts": hb.get("ts"),
            "cash": hb.get("cash"),
            "equity": hb.get("equity"),
            "daily_pnl": hb.get("daily_pnl"),
            "kill_switch": bool(hb.get("kill_switch", False)),
            "pending_orders": int(hb.get("pending_orders", 0) or 0),
        })
        state_path = jdir / f"state-{strategy_name}-{hb_mode}.json"
        state_payload = None
        if state_path.exists():
            try:
                state_payload = json.loads(state_path.read_text())
            except (OSError, json.JSONDecodeError):
                state_payload = None
        hb_positions = hb.get("positions")
        if isinstance(hb_positions, dict):
            for sym, info in hb_positions.items():
                if not isinstance(info, dict):
                    continue
                pos_rows.append({
                    "strategy": strategy_name,
                    "mode": hb_mode,
                    "symbol": sym,
                    "quantity": info.get("quantity"),
                    "avg_price": info.get("avg_price"),
                    "ltp": info.get("ltp"),
                    "unrealized_pnl": info.get("unrealized_pnl"),
                    "product": info.get("product"),
                    "tag": info.get("tag"),
                    "stop": _extract_stop_from_state(state_payload, sym),
                })

    heartbeats.sort(key=lambda r: str(r.get("ts") or ""), reverse=True)
    return _json_safe({"heartbeats": heartbeats, "positions": pos_rows})


@app.get("/api/status")
def status() -> dict:
    """Operational status: journal activity + data freshness from the BarStore."""
    from .data.store import BarStore
    from .execution.journal import TradeJournal

    data_dir = _data_dir()
    journal = TradeJournal(data_dir / "journal")
    trades = journal.trades()
    orders = journal.orders()
    store = BarStore(data_dir)
    latest: dict[str, str] = {}
    for tf in ("daily", "5m", "1m"):
        for sym in store.symbols(tf):
            path = store._path(sym, tf)
            mtime_ns = path.stat().st_mtime_ns if path.exists() else 0
            cached = _PARQUET_TAIL_CACHE.get(path)
            if cached is not None and cached[0] == mtime_ns:
                if cached[1] is not None:
                    latest[f"{sym}@{tf}"] = cached[1]
                continue
            frame = store.load(sym, tf)
            ts_str = str(frame.index[-1]) if (frame is not None and not frame.empty) else None
            _PARQUET_TAIL_CACHE[path] = (mtime_ns, ts_str)
            if ts_str is not None:
                latest[f"{sym}@{tf}"] = ts_str
    rejected_df = orders[orders["status"] == "rejected"] if len(orders) else pd.DataFrame()
    return {
        "last_trade_ts": str(trades["exit_ts"].iloc[-1]) if len(trades) else None,
        "n_trades": len(trades),
        "data_latest": latest,
        "rejections": len(rejected_df),
        "recent_rejections": _frame_records(rejected_df.tail(10), date_format="iso"),
    }
