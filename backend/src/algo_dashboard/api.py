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
from pathlib import Path
from typing import Any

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

from .clock import ist_now, utc_iso
from .config import Settings
from .data.ws_feed import TELEMETRY_BUS
from .db import Database, StateRepository
from .errors import (
    AppError,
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
    # M32.11: one backend per data directory (raises AlreadyRunning, so a second backend refuses to start)
    from .data.layout import DataLayout as _Layout
    from .services import instance as _instance

    server_lock = None
    if _instance.enabled_by_env():
        server_lock = _instance.ServerLock(_Layout(_data_dir()).server_lock())
        server_lock.acquire()
    TELEMETRY_BUS.bind_loop(asyncio.get_running_loop())
    # Strategy plugins register themselves on import (STRATEGY_PLUGIN_CONTRACT: discovered on app start).
    try:
        from .strategies import registry as _strategy_registry

        _strategy_registry.discover()
    except Exception:
        logger.warning("strategy plugin discovery failed", exc_info=True)

    try:  # M32.2: the dashboard's Dhan data calls share one budget with CLI fetches (interactive lane)
        from .config import Settings as _Settings
        from .data import dhan_budget as _budget

        _budget.configure_for(_Settings.load(), "interactive")
    except Exception:
        logger.warning("shared Dhan budget not configured", exc_info=True)

    # Crash recovery: jobs left queued/running by a previous process are dead.
    try:
        from .jobs import JobRunner

        stale = JobRunner.recover_stale_jobs(Database(_data_dir() / "algo.db"))
        if stale:
            logger.warning("marked %d stale job(s) as failed after restart", stale)
    except Exception:
        logger.warning("stale-job recovery skipped", exc_info=True)
    try:  # M33.3: dashboard-started `algod` runs outlive the server; follow the ones still running again
        from .api_v1.data_commands import command_runner as _command_runner

        if n := _command_runner().reattach():
            logger.warning("re-attached %d data command run(s) after restart", n)
    except Exception:
        logger.warning("data command re-attach skipped", exc_info=True)
    try:
        from .services.gate_batch import recover_interrupted

        if n := recover_interrupted(Database(_data_dir() / "algo.db")):
            logger.warning("marked %d interrupted gate batch(es) cancelled after restart (resumable)", n)
    except Exception:
        logger.warning("gate-batch recovery skipped", exc_info=True)

    # Deployments: no worker survives a restart -> active rows become `stopped` (interrupted).
    try:
        from .api_v1.deployments import get_service as _dep_service

        interrupted = _dep_service().recover_on_boot()
        if interrupted:
            logger.warning("marked %d deployment(s) interrupted after restart", interrupted)
    except Exception:
        logger.warning("deployment recovery skipped", exc_info=True)

    # Live: reconcile broker vs local state at boot so a restart with open positions is checked before
    # anything may start (live start also re-runs it; this just surfaces a mismatch early on the Broker page).
    def _boot_reconcile() -> None:
        try:
            from .config import Settings as _S

            cfg = _S.load()
            if cfg.live_trading_enabled and cfg.has_dhan_credentials:
                from .services import broker as _b
                from .services import reconciliation as _r

                c = _b.live_client()
                _r.reconcile(Database(_data_dir() / "algo.db"), c.positions(), c.order_list())
        except Exception:
            logger.warning("boot reconciliation failed", exc_info=True)

    threading.Thread(target=_boot_reconcile, daemon=True, name="boot-reconcile").start()

    # RT-01: telemetry bus -> sequenced stream hub.
    from .api_v1.realtime import hub as stream_hub

    stream_hub.bind_loop(asyncio.get_running_loop())
    TELEMETRY_BUS.remove_listener(stream_hub.on_telemetry)  # idempotent on reload
    TELEMETRY_BUS.add_listener(stream_hub.on_telemetry)

    # Token-expiry watcher: pushes system alerts at T-60/T-15 min via RT-01.
    stop_watcher = threading.Event()
    try:
        from .services.broker import TokenExpiryWatcher
        from .services.broker import get_status as _broker_status

        def _emit_and_mail(event_type, payload, worker="system", level="info"):
            TELEMETRY_BUS.emit(event_type, payload, worker=worker, level=level)
            if event_type == "alert" and str(payload.get("code", "")).startswith("TOKEN_EXPIRING"):
                from .config import Settings as _S
                from .execution.email_outbox import AlertOutbox

                AlertOutbox(Database(_data_dir() / "algo.db"), _S.load()).enqueue(
                    severity="error", subject="Dhan token expiring", body=str(payload.get("message") or payload),
                    dedupe_key=f"token-{payload.get('expires_at') or payload.get('code')}", event="token_expiry",
                )

        watcher = TokenExpiryWatcher(_broker_status, _emit_and_mail)
        threading.Thread(
            target=watcher.run_forever, args=(stop_watcher,), daemon=True, name="token-watcher"
        ).start()
    except Exception:
        logger.warning("token watcher not started", exc_info=True)

    alerts_worker = None
    try:
        from .services.alert_worker import AlertsWorker

        alerts_worker = AlertsWorker(Database(_data_dir() / "algo.db"))
        alerts_worker.start()
    except Exception:
        logger.warning("alerts worker not started", exc_info=True)

    # M32.11: the sync leader lease, held while auto-sync is on (off by default, owner 2026-12-09)
    leader = None
    try:
        from .services import data_sync_config as _ds_cfg

        _ldb = Database(_data_dir() / "algo.db")
        # both threads always run and follow `data_sync.enabled` at their next tick (M32.17); off = no lease, no work
        leader = _instance.LeaderHeartbeat(_instance.SyncLeader(_ldb, _instance.server_owner()),
                                           wanted=lambda: bool(_ds_cfg.get(_ldb)["enabled"]))
        if not leader.start() and _ds_cfg.get(_ldb)["enabled"]:
            logger.warning("data sync: another process holds the sync leader lease; retrying every %ss", _instance.HEARTBEAT_S)
        from .services import data_sync as _ds
        from .services import live_capture as _lc

        # M32.24: live capture follows `data_sync.live_capture` (off by default); its flush gates the EOD run
        _supervisor = _lc.server_supervisor(_ldb, _data_dir())
        threading.Thread(target=_supervisor.run_forever, args=(stop_watcher,), daemon=True, name="live-capture").start()
        _worker = _ds.SyncWorker(_ldb, _data_dir(), client_factory=_ds.dhan_client_factory, owner=_instance.server_owner(),
                                 after_task=_ds.live_handover(_data_dir()))
        threading.Thread(target=_worker.run_forever, args=(stop_watcher, lambda: leader.is_leader),
                         kwargs={"scheduler": _ds.EodScheduler(_ldb, _data_dir(), after_run=_ds.fno_step(_ldb, _data_dir()),
                                                               live_flushed=_supervisor.live_flushed)},
                         daemon=True, name="sync-worker").start()
    except Exception:
        logger.warning("data sync not started", exc_info=True)

    yield
    if leader is not None:
        leader.stop()
    if alerts_worker is not None:
        alerts_worker.stop()
    stop_watcher.set()
    try:
        from .api_v1.deployments import get_service as _dep_service

        _dep_service().shutdown()
    except Exception:
        logger.warning("deployment shutdown skipped", exc_info=True)
    TELEMETRY_BUS.remove_listener(stream_hub.on_telemetry)
    from .data import dhan_budget as _budget_end

    _budget_end.reset()
    if server_lock is not None:
        server_lock.release()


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


def _is_v1(request: Request) -> bool:
    return request.url.path.startswith("/api/v1")


def _v1_error(request: Request, status: int, code: str, message: str, details: dict | None = None) -> JSONResponse:
    """API_SPEC error envelope: { error: { code, message, details, request_id } }."""
    rid = _request_id(request)
    resp = JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "details": details or {}, "request_id": rid}},
    )
    resp.headers["X-Request-ID"] = rid
    return resp


def _v1_status_code(status: int) -> str:
    return {
        401: "UNAUTHORIZED",
        403: "FORBIDDEN",
        404: "NOT_FOUND",
        409: "CONFLICT",
        422: "INVALID_PARAMS",
    }.get(status, f"HTTP_{status}")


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
    if _is_v1(request):
        code = app_err.error_code if app_err.http_status < 500 else "INTERNAL_ERROR"
        details = {} if app_err.http_status >= 500 else app_err.details
        return _v1_error(request, app_err.http_status, code, public_msg, details)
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
            if _is_v1(request):
                return _v1_error(request, 403, "FORBIDDEN_ORIGIN", "Origin not allowed", {"origin": origin})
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
                    if _is_v1(request):
                        return _v1_error(request, 401, "UNAUTHORIZED", "Invalid or missing API token")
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
    if _is_v1(request):
        return _v1_error(request, exc.http_status, exc.error_code, exc.message, exc.details)
    resp = JSONResponse(status_code=exc.http_status, content=exc.to_payload(request_id=rid))
    resp.headers["X-Request-ID"] = rid
    return resp


@app.exception_handler(HTTPException)
async def _http_exception_handler(request: Request, exc: HTTPException):
    rid = _request_id(request)
    msg = sanitize_text(str(exc.detail))
    if _is_v1(request):
        return _v1_error(request, exc.status_code, _v1_status_code(exc.status_code), msg)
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
    if _is_v1(request):
        return _v1_error(request, 422, "INVALID_PARAMS", "Request validation failed", {"errors": errors})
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

                # Persist transitions so SYS-03/04 read a crash-safe view and
                # the ingest fingerprint index works across restarts.
                _JOBS = JobRunner(db_factory=lambda: Database(_data_dir() / "algo.db"))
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
        "server_time_ist": ist_now().isoformat(),
        "utc_time": utc_iso(),
        "db_ok": db_ok,
        "manager_ok": manager_ok,
        "live_trading_enabled": settings.live_trading_enabled,
        "dhan_credentials_configured": settings.has_dhan_credentials,
        "workers_running": workers_running,
        "outbox_pending": outbox_pending,
    }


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


# ---- Reconcile, Outbox & Events ----


@app.get("/api/instruments/search")
def search_instruments(
    q: str = "",
    segment: str | None = None,
    mode: str = "all",
    limit: int = 50,
) -> dict[str, Any]:
    from .data.instruments import InstrumentMaster
    from .data.store import BarStore

    segs: tuple[str, ...]
    if segment:
        segs = (segment.strip().upper(),)
    else:
        segs = ("NSE_EQ", "NSE_FNO")

    master = InstrumentMaster(_data_dir() / "instruments")
    items = master.search(
        q,
        segments=segs,
        instrument_types=None,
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
        "supported_instruments": ["EQUITY", "FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"],
    })


@app.post("/api/reports/reconcile")
def reconcile_reports(body: dict = _BODY_REQ) -> dict[str, Any]:
    from .backtest.costs import reconcile_contract_note

    source = str(body.get("source") or "journal")
    actual = body.get("actual_charges") or {}
    if source == "backtest" and body.get("run_id"):
        # Backtest artifacts use a `{name}-trades.csv` suffix — keep the hyphen.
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


@app.get("/api/jobs")
def list_jobs(limit: int = 30) -> list[dict]:
    return _json_safe(_jobs().list_jobs(limit=limit))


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
    """Legacy raw-CSV writer, kept for old clients; goes through the same validation and audit as /api/v1/data/events."""
    from .services import events as events_svc

    cfg_dir = _data_dir().parent / "config"
    if not cfg_dir.exists():
        cfg_dir = Path("config")
    raw = str(body.get("raw", ""))
    try:
        rows = events_svc.save(cfg_dir / "events.csv", events_svc.parse_csv(raw), _db())
    except AppError as exc:
        raise HTTPException(400, exc.message) from exc
    return {"status": "saved", "bytes": len(raw), "rows": len(rows)}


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


# ---- versioned API surface (docs/api/reference.md) ----------------------------
from .api_v1 import router as v1_router

app.include_router(v1_router)
