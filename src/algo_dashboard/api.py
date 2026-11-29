"""FastAPI bridge serving backtest results and paper-trading state to the TS dashboard.

Run:  uvicorn algo_dashboard.api:app --reload --port 8000
Then: cd dashboard && npm install && npm run dev   (proxies /api to :8000)
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
from fastapi import (
    Body,
    FastAPI,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from .config import Settings
from .data.ws_feed import TELEMETRY_BUS
from .db import Database, StateRepository
from .errors import (
    AppError,
    atomic_write_text,
    classify_exception,
    report_critical_error,
    sanitize_details,
    sanitize_text,
)
from .logging_setup import log_context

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
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
)

_ALLOWED_ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:8000", "http://127.0.0.1:8000"}


def _request_id(request: Request) -> str:
    rid = getattr(request.state, "request_id", None)
    if not rid:
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        request.state.request_id = rid
    return str(rid)


def _unexpected_error_response(request: Request, exc: BaseException) -> JSONResponse:
    rid = _request_id(request)
    app_err = classify_exception(exc)
    logger.exception("Unhandled API error on %s %s [%s] (req=%s)", request.method, request.url.path, app_err.error_code, rid)
    try:
        data_dir = _data_dir()
    except Exception:  # noqa: BLE001
        data_dir = None
    report_critical_error(
        source=f"api:{request.method}:{request.url.path}",
        exc=app_err,
        data_dir=data_dir,
        worker="api",
        dedupe_key=f"api-{request.method}-{request.url.path}-{app_err.error_code}",
        details={"method": request.method, "path": request.url.path, "request_id": rid},
    )
    if app_err.http_status >= 500:
        public_msg = f"Internal server error: {sanitize_text(str(exc), 180)}"
    else:
        public_msg = app_err.message
    resp = JSONResponse(
        status_code=app_err.http_status,
        content=app_err.to_payload(request_id=rid, public_message=public_msg),
    )
    resp.headers["X-Request-ID"] = rid
    return resp


@app.middleware("http")
async def _security_middleware(request: Request, call_next):
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    request.state.request_id = rid
    with log_context(correlation_id=rid):
        origin = request.headers.get("origin")
        if origin and origin not in _ALLOWED_ORIGINS and not origin.startswith("http://127.0.0.1:") and not origin.startswith("http://localhost:"):
            resp = JSONResponse(
                status_code=403,
                content={
                    "error_code": "FORBIDDEN_ORIGIN",
                    "message": "Origin not allowed",
                    "detail": "Origin not allowed",
                    "details": {"origin": origin},
                    "request_id": rid,
                },
            )
            resp.headers["X-Request-ID"] = rid
            return resp
        if request.method in ("POST", "PUT", "DELETE"):
            settings = Settings.load()
            if settings.api_token:
                auth = request.headers.get("authorization", "")
                tok_hdr = request.headers.get("x-algo-token", "")
                bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
                if bearer != settings.api_token and tok_hdr != settings.api_token:
                    resp = JSONResponse(
                        status_code=401,
                        content={
                            "error_code": "UNAUTHORIZED",
                            "message": "Invalid or missing API token",
                            "detail": "Invalid or missing API token",
                            "details": {},
                            "request_id": rid,
                        },
                    )
                    resp.headers["X-Request-ID"] = rid
                    return resp
        try:
            resp = await call_next(request)
        except Exception as exc:  # noqa: BLE001
            return _unexpected_error_response(request, exc)
        resp.headers["X-Request-ID"] = rid
        return resp


@app.exception_handler(AppError)
async def _app_error_handler(request: Request, exc: AppError):
    rid = _request_id(request)
    if exc.http_status >= 500:
        return _unexpected_error_response(request, exc)
    resp = JSONResponse(status_code=exc.http_status, content=exc.to_payload(request_id=rid))
    resp.headers["X-Request-ID"] = rid
    return resp


@app.exception_handler(HTTPException)
async def _http_exception_handler(request: Request, exc: HTTPException):
    rid = _request_id(request)
    msg = sanitize_text(str(exc.detail))
    resp = JSONResponse(
        status_code=exc.status_code,
        content={
            "error_code": f"HTTP_{exc.status_code}",
            "message": msg,
            "detail": exc.detail,
            "details": {},
            "request_id": rid,
        },
    )
    resp.headers["X-Request-ID"] = rid
    return resp


@app.exception_handler(RequestValidationError)
async def _validation_exception_handler(request: Request, exc: RequestValidationError):
    rid = _request_id(request)
    errors = sanitize_details(exc.errors())
    resp = JSONResponse(
        status_code=422,
        content={
            "error_code": "VALIDATION_ERROR",
            "message": "Request validation failed",
            "detail": "Request validation failed",
            "details": {"errors": errors},
            "request_id": rid,
        },
    )
    resp.headers["X-Request-ID"] = rid
    return resp


@app.exception_handler(Exception)
async def _global_exception_handler(request: Request, exc: Exception):
    return _unexpected_error_response(request, exc)


_SINGLETON_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_MANAGER = None
_JOBS = None
_MARKET = None


def _manager():
    global _MANAGER
    if _MANAGER is None:
        with _SINGLETON_LOCK:
            if _MANAGER is None:
                from .execution.manager import DeploymentManager

                _MANAGER = DeploymentManager(data_dir=_data_dir())
    return _MANAGER


def _jobs():
    global _JOBS
    if _JOBS is None:
        with _SINGLETON_LOCK:
            if _JOBS is None:
                from .jobs import JobRunner

                _JOBS = JobRunner()
    return _JOBS


def _market():
    global _MARKET
    if _MARKET is None:
        with _SINGLETON_LOCK:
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


def _db() -> Database:
    return Database(_data_dir() / "algo.db")


@app.get("/api/health")
def health() -> dict:
    from .execution.email_outbox import AlertOutbox

    settings = Settings.load()
    db_ok = True
    outbox_pending = 0
    try:
        outbox_pending = AlertOutbox(_db(), settings).pending_count()
    except Exception:  # noqa: BLE001
        db_ok = False
    manager_ok = True
    workers_running = 0
    try:
        workers_running = sum(1 for d in _manager().list_deployments() if d.get("is_running"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("health check: manager unavailable: %s", exc)
        manager_ok = False
    return {
        "status": "ok" if (db_ok and manager_ok) else "degraded",
        "server_time_ist": datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(),
        "utc_time": datetime.now(timezone.utc).isoformat(),
        "db_ok": db_ok,
        "manager_ok": manager_ok,
        "live_trading_enabled": settings.live_trading_enabled,
        "dhan_credentials_configured": settings.has_dhan_credentials,
        "workers_running": workers_running,
        "outbox_pending": outbox_pending,
    }


@app.get("/api/backtests")
def list_backtests() -> list[str]:
    folder = _data_dir() / "backtests"
    if not folder.exists():
        return []
    names = {p.name.removesuffix("-trades.csv") for p in folder.glob("*-trades.csv")}
    return sorted(names)


@app.get("/api/backtests/context")
def backtest_context(
    strategy: str,
    timeframe: str | None = None,
    mode: str | None = None,
    symbols: str | None = None,
) -> dict:
    from .config import validate_safe_name
    from .data.instruments import InstrumentMaster
    from .data.store import BarStore
    from .scenario import load_effective_scenario

    try:
        strategy_key = validate_safe_name(strategy, "strategy")
        if timeframe:
            validate_safe_name(timeframe, "timeframe")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    cfg_dir = _data_dir().parent / "config"
    if not cfg_dir.exists():
        cfg_dir = Path("config")
    master = InstrumentMaster(_data_dir() / "instruments")
    sym_override = [s.strip() for s in symbols.split(",") if s.strip()] if symbols else None
    sc = load_effective_scenario(cfg_dir, strategy_key, mode=mode, symbols_override=sym_override, master=master)
    tf = timeframe or ("daily" if sc.timeframe == "daily" else f"{sc.bar_interval_min}m")
    sym_names = sc.names()
    store = BarStore(_data_dir())

    available: list[str] = []
    missing: list[str] = []
    min_dates: list[str] = []
    max_dates: list[str] = []
    total_bars = 0

    for sym in sym_names:
        path = store._path(sym, tf)
        if not path.exists():
            missing.append(sym)
            continue
        idx_df = pd.read_parquet(path, columns=["close"])
        if idx_df.empty:
            missing.append(sym)
            continue
        available.append(sym)
        total_bars += len(idx_df)
        ts_idx = pd.to_datetime(idx_df.index)
        min_dates.append(ts_idx.min().strftime("%Y-%m-%d"))
        max_dates.append(ts_idx.max().strftime("%Y-%m-%d"))

    demo_available_syms = [
        sym for sym in sym_names if store._path(f"DEMO-{sym}" if not sym.startswith("DEMO-") else sym, tf).exists()
    ]
    settings = Settings.load()
    return _json_safe({
        "strategy": strategy_key,
        "timeframe": tf,
        "symbols": sym_names,
        "available_symbols": available,
        "missing_symbols": missing,
        "has_data": len(available) > 0,
        "demo_available": len(demo_available_syms) > 0,
        "min_date": min(min_dates) if min_dates else None,
        "max_date": max(max_dates) if max_dates else None,
        "total_bars": total_bars,
        "has_dhan_credentials": settings.has_dhan_credentials,
        "max_intraday_years": 5,
        "supports_10y": tf == "daily",
    })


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


@app.get("/api/backtests/{name}/summary")
def backtest_summary(name: str) -> dict:
    path = _backtest_file(name, "-summary.json")
    if not path.exists():
        raise HTTPException(404, f"no summary for {name}")
    payload = json.loads(path.read_text())
    if isinstance(payload, dict) and isinstance(payload.get("metrics"), dict) and "total_return_pct" not in payload:
        payload = {**payload["metrics"], **payload}
    return _json_safe(payload)


def _assert_backtest_exists(name: str) -> None:
    if not (
        _backtest_file(name, "-trades.csv").exists()
        or _backtest_file(name, "-summary.json").exists()
        or _backtest_file(name, "-equity.csv").exists()
    ):
        raise HTTPException(404, f"unknown backtest {name}")


@app.get("/api/backtests/{name}/orders")
def backtest_orders(name: str) -> list[dict]:
    _assert_backtest_exists(name)
    path = _backtest_file(name, "-orders.csv")
    if not path.exists():
        return []
    return _frame_records(_read_csv_safe(path), date_format="iso")


@app.get("/api/backtests/{name}/fills")
def backtest_fills(name: str) -> list[dict]:
    _assert_backtest_exists(name)
    path = _backtest_file(name, "-fills.csv")
    if not path.exists():
        return []
    return _frame_records(_read_csv_safe(path), date_format="iso")


@app.get("/api/backtests/{name}/diagnostics")
def backtest_diagnostics(name: str) -> dict:
    _assert_backtest_exists(name)
    path = _backtest_file(name, "-diagnostics.json")
    if not path.exists():
        return {
            "available": False,
            "run_id": name,
            "skipped_trades": {},
            "rejected_count": 0,
            "rejection_reasons": {},
            "orders_total": 0,
            "orders_filled": 0,
            "orders_rejected": 0,
            "orders_expired": 0,
            "fills_total": 0,
        }
    return _json_safe(json.loads(path.read_text()))


@app.get("/api/orb/runs")
def orb_runs(limit: int = 50) -> list[dict]:
    """ORB runs — backtest summaries carrying the ORB analytics report (newest first)."""
    folder = _data_dir() / "backtests"
    if not folder.exists():
        return []
    out: list[dict] = []
    for path in sorted(folder.glob("*-summary.json"), reverse=True):
        try:
            payload = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("skipping unreadable ORB summary %s: %s", path.name, exc)
            continue
        if not (isinstance(payload, dict) and "cagr_status" in payload):
            continue
        out.append({"name": path.name.removesuffix("-summary.json"), **_json_safe(payload)})
        if len(out) >= max(int(limit), 1):
            break
    return out


@app.get("/api/orb/runs/{name}/report")
def orb_run_report(name: str) -> dict:
    """Full ORB analytics report for a run (CAGR, DD, periods, risk & sizing)."""
    path = _backtest_file(name, "-summary.json")
    if not path.exists():
        raise HTTPException(404, f"no report for {name}")
    payload = json.loads(path.read_text())
    if not (isinstance(payload, dict) and "cagr_status" in payload):
        raise HTTPException(404, f"{name} is not an ORB run")
    return _json_safe(payload)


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
    with _CACHE_LOCK:
        cached = _JOURNAL_CACHE.get(key)
        if cached is not None and cached[0] == mtime_ns:
            return cached[1].copy()
    df = loader()
    with _CACHE_LOCK:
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
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/deployments/{strategy}/{mode}/start")
def start_deployment(strategy: str, mode: str, body: dict | None = _BODY_NONE) -> dict:
    payload = body or {}
    confirm_text = str(payload.get("confirm_text") or "").strip().upper()
    confirm_live = bool(payload.get("confirm_live", False))
    if mode == "live" and "confirm_text" in payload and confirm_text != "LIVE":
        raise HTTPException(403, "Live deployment requires typing LIVE in confirm_text")
    try:
        return _json_safe(_manager().start(strategy, mode, confirm_live=confirm_live))
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (ValueError, TypeError) as exc:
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
    db = _db()
    repo = StateRepository(db)
    res = _manager().kill_all()
    repo.append_event("kill_switch_l1", res, severity="critical")
    repo.record_audit(actor="api", action="kill_all_layer1", target="fleet", details=res)
    return _json_safe(res)


@app.post("/api/kill-switch/layer2")
def kill_switch_layer2() -> dict:
    from .data.dhan_client import DhanClient

    settings = Settings.load()
    client = (
        DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)
        if settings.has_dhan_credentials
        else None
    )
    repo = StateRepository(_db())
    res = _manager().kill_all_layered(dhan_client=client, confirm_dhan_killswitch=False)
    repo.append_event("kill_switch_l2", res, severity="critical")
    return _json_safe(res)


@app.post("/api/kill-switch/layer3")
def kill_switch_layer3(body: dict = _BODY_REQ) -> dict:
    from .data.dhan_client import DhanClient
    from .execution.killswitch import KillSwitchCoordinator

    confirm_text = str(body.get("confirm_text") or "").strip().upper()
    if confirm_text != "KILL" and not bool(body.get("confirmed", False)):
        raise HTTPException(403, "Layer 3 Dhan account kill switch requires confirm_text='KILL'")
    settings = Settings.load()
    if not settings.has_dhan_credentials:
        raise HTTPException(400, "Dhan credentials required for Layer 3 kill switch")
    client = DhanClient(settings.dhan_client_id, settings.dhan_access_token, settings.api_base)
    coord = KillSwitchCoordinator(StateRepository(_db()))
    try:
        res = coord.trigger_layer3(client, confirmed=True, verify_flat=bool(body.get("verify_flat", True)))
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return _json_safe(res)


# ---- Phase 5: Specs, Capability, Repro Runs, Reconcile, Outbox & Events ----


@app.get("/api/instruments/search")
def search_instruments(
    q: str = "",
    strategy: str | None = None,
    segment: str | None = None,
    mode: str = "all",
    limit: int = 50,
) -> dict[str, Any]:
    from .data.instruments import InstrumentMaster
    from .data.store import BarStore
    from .strategies import STRATEGY_SPECS

    supported_types: tuple[str, ...] | None = None
    if strategy:
        if strategy not in STRATEGY_SPECS:
            raise HTTPException(404, f"Unknown strategy {strategy!r}")
        supported_types = tuple(t for t in STRATEGY_SPECS[strategy].supported_instruments if t != "INDEX")

    segs: tuple[str, ...]
    if segment:
        segs = (segment.strip().upper(),)
    elif supported_types is not None:
        seg_list: list[str] = []
        if "EQUITY" in supported_types:
            seg_list.append("NSE_EQ")
        if any(t in supported_types for t in ("FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK")):
            seg_list.append("NSE_FNO")
        segs = tuple(seg_list) or ("NSE_EQ", "NSE_FNO")
    else:
        segs = ("NSE_EQ", "NSE_FNO")

    master = InstrumentMaster(_data_dir() / "instruments")
    items = master.search(
        q,
        segments=segs,
        instrument_types=supported_types,
        mode=mode if mode in ("all", "logical", "contract") else "all",
        limit=max(1, min(limit, 100)),
    )

    store = BarStore(_data_dir())
    stored_daily = set(store.symbols("daily"))
    stored_5m = set(store.symbols("5m"))
    stored_1m = set(store.symbols("1m"))

    # Also include BarStore-only symbols when InstrumentMaster CSVs are not yet cached
    q_up = q.strip().upper()
    seen_keys = {(str(it["symbol"]).upper(), str(it["segment"]), str(it["instrument"])) for it in items}
    if not master.cached_segments():
        for sym in sorted(stored_daily | stored_5m | stored_1m):
            if sym.startswith("DEMO-"):
                continue
            if q_up and q_up not in sym.upper():
                continue
            if supported_types and "EQUITY" not in supported_types:
                continue
            key = (sym.upper(), "NSE_EQ", "EQUITY")
            if key not in seen_keys and len(items) < max(1, min(limit, 100)):
                seen_keys.add(key)
                items.append({
                    "symbol": sym,
                    "segment": "NSE_EQ",
                    "instrument": "EQUITY",
                    "security_id": "",
                    "lot_size": 1,
                    "margin_pct": 1.0,
                    "tick_size": 0.05,
                    "expiry": None,
                    "strike": None,
                    "option_type": "",
                    "underlying": "",
                    "kind": "contract",
                })

    for it in items:
        s = str(it["symbol"])
        it["bars"] = {
            "daily": s in stored_daily,
            "5m": s in stored_5m,
            "1m": s in stored_1m,
        }

    return _json_safe({
        "items": items,
        "cached_segments": master.cached_segments(),
        "supported_instruments": list(supported_types) if supported_types else ["EQUITY", "FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"],
    })


@app.get("/api/strategies/specs")
def strategy_specs() -> dict[str, Any]:
    from .strategies import STRATEGY_SPECS

    return {k: v.as_dict() for k, v in STRATEGY_SPECS.items()}


@app.post("/api/strategies/capability")
def strategy_capability(body: dict = _BODY_REQ) -> dict[str, Any]:
    from .data.store import BarStore
    from .strategies import STRATEGY_SPECS, STRATEGY_TIMEFRAME, check_capability
    from .types import Instrument, Segment

    strat = str(body.get("strategy") or "")
    if strat not in STRATEGY_SPECS:
        raise HTTPException(404, f"Unknown strategy {strat!r}")
    tf = str(body.get("timeframe") or STRATEGY_TIMEFRAME.get(strat, "daily"))
    inst_map: dict[str, Instrument] = {}
    for item in body.get("instruments") or []:
        sym = str(item.get("symbol") or "").strip()
        if not sym:
            continue
        seg_raw = str(item.get("segment") or "NSE_EQ")
        inst_map[sym] = Instrument(
            security_id=str(item.get("security_id") or sym),
            symbol=sym,
            segment=Segment(seg_raw),
            instrument_type=str(item.get("instrument_type") or item.get("instrument") or "EQUITY"),
            lot_size=int(item.get("lot_size") or 1),
            margin_pct=float(item.get("margin_pct") or 1.0),
        )
    res = check_capability(
        STRATEGY_SPECS[strat],
        inst_map,
        tf,
        bar_store=BarStore(_data_dir()),
        date_from=body.get("date_from"),
        date_to=body.get("date_to"),
    )
    return _json_safe(res.as_dict())


@app.get("/api/backtests/runs")
def backtest_runs(strategy: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    return _json_safe(StateRepository(_db()).list_backtest_runs(strategy=strategy, limit=limit))


@app.post("/api/reports/reconcile")
def reconcile_reports(body: dict = _BODY_REQ) -> dict[str, Any]:
    from .backtest.costs import reconcile_contract_note

    source = str(body.get("source") or "journal")
    actual = body.get("actual_charges") or {}
    if source == "backtest" and body.get("run_id"):
        # Artifacts are written as `{name}-trades.csv` (jobs.py:_do_backtest) — keep the hyphen.
        fills_df = _read_csv_safe(_backtest_file(str(body["run_id"]), "-trades.csv"))
    else:
        fills_df = _read_csv_safe(_data_dir() / "journal" / "fills.csv")
    return _json_safe(reconcile_contract_note(fills_df, actual))


@app.get("/api/alerts")
def get_alerts(status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    from .execution.email_outbox import AlertOutbox

    return _json_safe(AlertOutbox(_db(), Settings.load()).list_alerts(status=status, limit=limit))


@app.post("/api/alerts/test-email")
def test_email_alert(body: dict | None = _BODY_NONE) -> dict[str, Any]:
    from .execution.email_outbox import AlertOutbox

    settings = Settings.load()
    recipient = str((body or {}).get("recipient") or "").strip() or None
    outbox = AlertOutbox(_db(), settings)
    res = outbox.send_test_email(recipient=recipient)
    if not res.get("ok"):
        raise HTTPException(400, res.get("message") or "SMTP delivery failed")
    return _json_safe(res)


@app.get("/api/settings")
def get_sanitized_settings() -> dict[str, Any]:
    from dataclasses import asdict

    from .execution.risk import RiskLimits

    settings = Settings.load()
    return _json_safe({
        **settings.masked_summary(),
        "default_risk_limits": {k: str(v) if not isinstance(v, (int, float, bool)) and v is not None else v for k, v in asdict(RiskLimits()).items()},
    })


@app.get("/api/audit")
def get_audit(limit: int = 100) -> list[dict[str, Any]]:
    return _json_safe(StateRepository(_db()).list_audit(limit=limit))


@app.get("/api/ops/preflight")
def ops_preflight(require_static_ip: bool = True) -> dict[str, Any]:
    from .ops import run_live_preflight

    return _json_safe(run_live_preflight(Settings.load(), require_static_ip=require_static_ip).as_dict())


@app.get("/api/ops/promotion/{strategy}")
def ops_promotion(strategy: str, bt_expectancy: float | None = None) -> dict[str, Any]:
    from .execution.journal import TradeJournal
    from .ops import evaluate_paper_promotion

    return _json_safe(
        evaluate_paper_promotion(
            TradeJournal(_data_dir() / "journal"),
            _safe_name(strategy),
            backtest_expectancy_inr=bt_expectancy,
        )
    )


@app.post("/api/ops/backup")
def ops_backup(body: dict | None = _BODY_NONE) -> dict[str, Any]:
    from .ops import create_backup, verify_backup_restore

    cfg_dir = _data_dir().parent / "config"
    if not cfg_dir.exists():
        cfg_dir = Path("config")
    snap = create_backup(_data_dir(), cfg_dir)
    verify = bool((body or {}).get("verify", True))
    res: dict[str, Any] = {"backup": snap}
    if verify:
        res["restore_check"] = verify_backup_restore(Path(snap["snapshot_dir"]))
    StateRepository(_db()).record_audit(actor="api", action="ops_backup", target=snap["snapshot_dir"], details=res)
    return _json_safe(res)


@app.get("/api/events")
def get_events_replay(after_id: int = 0, run_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    return _json_safe(StateRepository(_db()).list_events(after_id=after_id, run_id=run_id, limit=limit))


@app.get("/api/events/stream")
async def stream_events_sse(request: Request, after_id: int = 0, run_id: str | None = None):
    """Server-Sent Events endpoint replaying persisted SQLite events from `after_id` or `Last-Event-ID`."""
    hdr = request.headers.get("last-event-id")
    cursor = max(after_id, int(hdr)) if (hdr and hdr.isdigit()) else after_id

    async def _gen():
        nonlocal cursor
        repo = StateRepository(_db())
        while True:
            if await request.is_disconnected():
                break
            try:
                rows = repo.list_events(after_id=cursor, run_id=run_id, limit=100)
                for row in rows:
                    cursor = int(row["event_id"])
                    yield f"id: {cursor}\nevent: {row['event_type']}\ndata: {json.dumps(_json_safe(row))}\n\n"
                yield ": keepalive\n\n"
            except Exception as exc:  # noqa: BLE001
                logger.warning("SSE stream error: %s", exc)
                yield f"event: stream_error\ndata: {json.dumps({'message': sanitize_text(str(exc))})}\n\n"
            await asyncio.sleep(1.0)

    return StreamingResponse(_gen(), media_type="text/event-stream")


# ---- Strategy Internals & Charts ----------------------------------------


@app.get("/api/strategies/{strategy}/bars")
def strategy_bars(
    strategy: str,
    symbol: str | None = None,
    timeframe: str | None = None,
    mode: str | None = None,
    limit: int = 300,
) -> dict:
    from .backtest.indicators import bollinger, ema, keltner, vwap_session
    from .data.instruments import InstrumentMaster
    from .data.store import BarStore
    from .scenario import load_effective_scenario

    cfg_dir = _data_dir().parent / "config"
    if not cfg_dir.exists():
        cfg_dir = Path("config")
    sc = load_effective_scenario(
        cfg_dir,
        _safe_name(strategy),
        mode=mode,
        master=InstrumentMaster(_data_dir() / "instruments"),
    )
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


@app.post("/api/jobs/data/fetch-strategy")
def submit_strategy_fetch(body: dict = _BODY_REQ) -> dict:
    return _json_safe(_jobs().run_strategy_fetch(body))


@app.post("/api/jobs/data/demo")
def submit_demo_populate() -> dict:
    return _json_safe(_jobs().run_demo_populate())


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
                    idx_df = pd.read_parquet(path, columns=["close"])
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
    atomic_write_text(path, raw)
    return {"status": "saved", "bytes": len(raw)}


# ---- Logs & WebSockets --------------------------------------------------


@app.get("/api/logs")
def get_logs(worker: str | None = None, limit: int = 200) -> list[dict]:
    return _json_safe(TELEMETRY_BUS.recent_logs(worker=worker, limit=limit))


@app.websocket("/ws/telemetry")
async def ws_telemetry(ws: WebSocket) -> None:
    await TELEMETRY_BUS.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        TELEMETRY_BUS.disconnect(ws)
