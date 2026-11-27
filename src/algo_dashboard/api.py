"""FastAPI bridge serving backtest results and paper-trading state to the TS dashboard.

Run:  uvicorn algo_dashboard.api:app --reload --port 8000
Then: cd dashboard && npm install && npm run dev   (proxies /api to :8000)
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import Body, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from .config import Settings
from .data.ws_feed import MARKET_HUB, TELEMETRY_BUS

logger = logging.getLogger(__name__)

_BODY_REQ = Body(...)
_BODY_NONE = Body(default=None)
_BODY_EMPTY = Body(default={})


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    TELEMETRY_BUS.bind_loop(asyncio.get_running_loop())
    yield


app = FastAPI(title="algo-dashboard bridge", version="0.2.0", lifespan=_lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
)

_MANAGER = None
_JOBS = None
_MARKET = None


def _manager():
    global _MANAGER
    if _MANAGER is None:
        from .execution.manager import DeploymentManager

        _MANAGER = DeploymentManager(data_dir=_data_dir())
    return _MANAGER


def _jobs():
    global _JOBS
    if _JOBS is None:
        from .jobs import JobRunner

        _JOBS = JobRunner()
    return _JOBS


def _market():
    global _MARKET
    if _MARKET is None:
        from .data.dhan_market import DhanMarketService

        _MARKET = DhanMarketService()
    return _MARKET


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
    from .config import validate_safe_name

    try:
        return validate_safe_name(name, "name")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _backtest_file(name: str, suffix: str) -> Path:
    from .config import ensure_within

    safe = _safe_name(name)
    base = _data_dir() / "backtests"
    try:
        return ensure_within(base / f"{safe}{suffix}", base)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/backtests/{name}/trades")
def backtest_trades(name: str) -> list[dict]:
    path = _backtest_file(name, "-trades.csv")
    if not path.exists():
        raise HTTPException(404, f"no trade log for {name}")
    return _frame_records(_read_csv_safe(path), date_format="iso")


@app.get("/api/backtests/{name}/equity")
def backtest_equity(name: str) -> list[dict]:
    path = _backtest_file(name, "-equity.csv")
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
    path = _backtest_file(name, "-summary.json")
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


_JOURNAL_CACHE: dict[tuple[str, str], tuple[int, pd.DataFrame]] = {}


def _cached_journal_table(journal_dir: Path, filename: str, loader) -> pd.DataFrame:
    path = journal_dir / filename
    if not path.exists():
        return loader()
    mtime_ns = path.stat().st_mtime_ns
    key = (str(journal_dir), filename)
    cached = _JOURNAL_CACHE.get(key)
    if cached is not None and cached[0] == mtime_ns:
        return cached[1].copy()
    df = loader()
    _JOURNAL_CACHE[key] = (mtime_ns, df)
    return df.copy()


@app.get("/api/journal/state")
def journal_state(mode: str | None = None, limit: int = 200) -> dict:
    from .execution.journal import TradeJournal

    j_dir = _data_dir() / "journal"
    journal = TradeJournal(j_dir)
    trades = _filter_mode(_cached_journal_table(j_dir, "trades.csv", journal.trades), mode)
    fills = _filter_mode(_cached_journal_table(j_dir, "fills.csv", journal.fills), mode)
    orders = _filter_mode(_cached_journal_table(j_dir, "orders.csv", journal.orders), mode)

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


# ---- Deployments & Lifecycle Control ------------------------------------


@app.get("/api/deployments")
def list_deployments() -> list[dict]:
    return _json_safe(_manager().list_deployments())


@app.put("/api/deployments/{strategy}/{mode}/config")
def update_deployment_config(strategy: str, mode: str, patch: dict = _BODY_REQ) -> dict:
    try:
        return _json_safe(_manager().update_config(strategy, mode, patch))
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/deployments/{strategy}/{mode}/start")
def start_deployment(strategy: str, mode: str, body: dict | None = _BODY_NONE) -> dict:
    confirm_live = bool((body or {}).get("confirm_live", False))
    try:
        return _json_safe(_manager().start(strategy, mode, confirm_live=confirm_live))
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/deployments/{strategy}/{mode}/stop")
def stop_deployment(strategy: str, mode: str) -> dict:
    try:
        return _json_safe(_manager().stop(strategy, mode))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/deployments/{strategy}/{mode}/pause")
def pause_deployment(strategy: str, mode: str) -> dict:
    try:
        return _json_safe(_manager().pause(strategy, mode))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/deployments/{strategy}/{mode}/resume")
def resume_deployment(strategy: str, mode: str) -> dict:
    try:
        return _json_safe(_manager().resume(strategy, mode))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/deployments/{strategy}/{mode}/square-off")
def square_off_deployment(strategy: str, mode: str) -> dict:
    try:
        return _json_safe(_manager().square_off(strategy, mode))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/deployments/{strategy}/{mode}/reset-kill")
def reset_kill_deployment(strategy: str, mode: str) -> dict:
    try:
        return _json_safe(_manager().reset_kill_switch(strategy, mode))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/deployments/kill-all")
def kill_all_deployments() -> dict:
    return _json_safe(_manager().kill_all())


# ---- Strategy Internals & Charts ----------------------------------------


@app.get("/api/strategies/{strategy}/{mode}/telemetry")
def strategy_telemetry(strategy: str, mode: str) -> dict:
    try:
        return _json_safe(_manager().telemetry(strategy, mode))
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/strategies/{strategy}/bars")
def strategy_bars(strategy: str, symbol: str | None = None, timeframe: str | None = None, limit: int = 300) -> dict:
    from .backtest.indicators import bollinger, ema, keltner, vwap_session
    from .data.store import BarStore
    from .scenario import load_scenario

    cfg_dir = _data_dir().parent / "config"
    if not cfg_dir.exists():
        cfg_dir = Path("config")
    cfg_path = cfg_dir / f"{_safe_name(strategy)}.json"
    if not cfg_path.exists():
        raise HTTPException(404, f"unknown strategy {strategy}")
    sc = load_scenario(cfg_path)
    target_sym = symbol or sc.names()[0]
    tf = timeframe or ("daily" if sc.timeframe == "daily" else f"{sc.bar_interval_min}m")

    store = BarStore(_data_dir())
    try:
        frame = store.load(target_sym, tf)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if frame is None or frame.empty:
        return {"strategy": strategy, "symbol": target_sym, "timeframe": tf, "last_ts": None, "bars": [], "overlays": {}}

    frame = frame.tail(max(10, min(limit, 2000))).copy()
    overlays: dict[str, list[dict]] = {}
    if strategy == "s2-vwap" and tf != "daily":
        vwap_s, band_std = vwap_session(frame)
        overlays["vwap"] = _series_points(vwap_s)
        overlays["vwap_upper"] = _series_points(vwap_s + 2.0 * band_std)
        overlays["vwap_lower"] = _series_points(vwap_s - 2.0 * band_std)
    elif strategy == "s5-squeeze":
        bb = bollinger(frame["close"])
        kc = keltner(frame)
        overlays["bb_upper"] = _series_points(bb["upper"])
        overlays["bb_lower"] = _series_points(bb["lower"])
        overlays["kc_upper"] = _series_points(kc["upper"])
        overlays["kc_lower"] = _series_points(kc["lower"])
    elif strategy == "s3-momentum":
        overlays["ema_20"] = _series_points(ema(frame["close"], 20))
        overlays["ema_50"] = _series_points(ema(frame["close"], 50))

    bars_out = []
    for ts, row in frame.iterrows():
        bars_out.append({
            "time": ts.isoformat(),
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": float(row.get("volume", 0.0) or 0.0),
        })
    return _json_safe({
        "strategy": strategy,
        "symbol": target_sym,
        "timeframe": tf,
        "symbols": sc.names(),
        "last_ts": bars_out[-1]["time"] if bars_out else None,
        "bars": bars_out,
        "overlays": overlays,
    })


def _series_points(series: pd.Series) -> list[dict]:
    out: list[dict] = []
    for ts, val in series.items():
        if pd.notna(val) and math.isfinite(float(val)):
            out.append({"time": ts.isoformat(), "value": float(val)})
    return out


# ---- Background Jobs (Backtest / Compare / Validate / Data) -------------


@app.get("/api/jobs")
def list_jobs(limit: int = 30) -> list[dict]:
    return _json_safe(_jobs().list_jobs(limit=limit))


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    job = _jobs().get(job_id)
    if job is None:
        raise HTTPException(404, f"unknown job {job_id}")
    return _json_safe(job)


@app.post("/api/jobs/backtest")
def submit_backtest(body: dict = _BODY_REQ) -> dict:
    return _json_safe(_jobs().run_backtest(body))


@app.post("/api/jobs/compare")
def submit_compare(body: dict = _BODY_EMPTY) -> dict:
    return _json_safe(_jobs().run_compare(body))


@app.post("/api/jobs/validate")
def submit_validate(body: dict = _BODY_REQ) -> dict:
    return _json_safe(_jobs().run_validate(body))


@app.post("/api/jobs/data/fetch")
def submit_data_fetch(body: dict = _BODY_REQ) -> dict:
    return _json_safe(_jobs().run_data_fetch(body))


@app.post("/api/jobs/data/instruments")
def submit_instruments_refresh(body: dict = _BODY_EMPTY) -> dict:
    return _json_safe(_jobs().run_instruments_refresh(body))


# ---- Dhan Live Market & Account -----------------------------------------


@app.get("/api/dhan/status")
def dhan_status() -> dict:
    return _json_safe(_market().status())


@app.get("/api/dhan/account")
def dhan_account() -> dict:
    return _json_safe(_market().account_snapshot())


@app.get("/api/dhan/quote")
def dhan_quote(symbols: str | None = None) -> dict:
    sym_list = [s.strip() for s in symbols.split(",") if s.strip()] if symbols else None
    return _json_safe(_market().quotes(sym_list))


@app.get("/api/dhan/option-chain")
def dhan_option_chain(underlying: str = "NIFTY", expiry: str | None = None, strikes: int = 10) -> dict:
    return _json_safe(_market().option_chain(underlying=underlying, expiry=expiry, strikes_around_atm=strikes))


@app.get("/api/dhan/instruments")
def dhan_instruments(segment: str = "NSE_EQ", q: str = "", limit: int = 50) -> list[dict]:
    return _json_safe(_market().search_instruments(segment=segment, query=q, limit=limit))


# ---- Data Store & Events ------------------------------------------------


@app.get("/api/data/store")
def data_store_inventory() -> list[dict]:
    import pyarrow.parquet as pq

    from .data.store import BarStore

    store = BarStore(_data_dir())
    rows: list[dict] = []
    for tf in ("daily", "5m", "1m"):
        for sym in store.symbols(tf):
            path = store._path(sym, tf)
            n_bars = 0
            first_ts = None
            last_ts = None
            if path.exists():
                pf = pq.ParquetFile(path)
                n_bars = int(pf.metadata.num_rows)
                if n_bars > 0:
                    idx_df = pd.read_parquet(path, columns=[])
                    if len(idx_df.index) > 0:
                        first_ts = str(idx_df.index[0])
                        last_ts = str(idx_df.index[-1])
            rows.append({
                "symbol": sym,
                "timeframe": tf,
                "is_demo": sym.startswith("DEMO-"),
                "bars": n_bars,
                "first_ts": first_ts,
                "last_ts": last_ts,
                "size_kb": round(path.stat().st_size / 1024, 1) if path.exists() else 0.0,
            })
    return _json_safe(rows)


@app.get("/api/data/events")
def get_events() -> dict:
    cfg_dir = _data_dir().parent / "config"
    if not cfg_dir.exists():
        cfg_dir = Path("config")
    path = cfg_dir / "events.csv"
    if not path.exists():
        return {"rows": [], "raw": ""}
    raw = path.read_text()
    df = _read_csv_safe(path)
    return {"rows": _frame_records(df), "raw": raw}


@app.put("/api/data/events")
def put_events(body: dict = _BODY_REQ) -> dict:
    import csv
    import io

    cfg_dir = _data_dir().parent / "config"
    if not cfg_dir.exists():
        cfg_dir = Path("config")
    path = cfg_dir / "events.csv"
    raw = str(body.get("raw", ""))
    reader = csv.DictReader(io.StringIO(raw))
    if not reader.fieldnames or "date" not in [f.strip() for f in reader.fieldnames]:
        raise HTTPException(400, "events.csv must include a 'date' header column")
    for idx, row in enumerate(reader, start=2):
        d_str = (row.get("date") or "").strip()
        if not d_str:
            raise HTTPException(400, f"missing date on row {idx}")
        try:
            pd.Timestamp(d_str)
        except Exception as exc:
            raise HTTPException(400, f"invalid date {d_str!r} on row {idx}") from exc
    path.write_text(raw)
    return {"status": "saved", "bytes": len(raw)}


# ---- Logs & WebSockets --------------------------------------------------


@app.get("/api/logs")
def get_logs(worker: str | None = None, limit: int = 200) -> list[dict]:
    return _json_safe(TELEMETRY_BUS.recent_logs(worker=worker, limit=limit))


@app.websocket("/ws/market")
async def ws_market(ws: WebSocket) -> None:
    await MARKET_HUB.connect(ws)
    try:
        while True:
            msg = await ws.receive_text()
            try:
                data = json.loads(msg)
                if isinstance(data, dict) and isinstance(data.get("symbols"), list):
                    MARKET_HUB.update_subscription(ws, [str(s) for s in data["symbols"]])
            except json.JSONDecodeError:
                pass
    except WebSocketDisconnect:
        MARKET_HUB.disconnect(ws)


@app.websocket("/ws/telemetry")
async def ws_telemetry(ws: WebSocket) -> None:
    await TELEMETRY_BUS.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        TELEMETRY_BUS.disconnect(ws)
