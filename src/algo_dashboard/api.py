"""FastAPI bridge serving backtest results and paper-trading state to the TS dashboard.

Run:  uvicorn algo_dashboard.api:app --reload --port 8000
Then: cd dashboard && npm install && npm run dev   (proxies /api to :8000)
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from .config import Settings

app = FastAPI(title="algo-dashboard bridge", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["GET"],
    allow_headers=["*"],
)


def _data_dir() -> Path:
    return Settings.load().data_dir


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/backtests")
def list_backtests() -> list[str]:
    folder = _data_dir() / "backtests"
    if not folder.exists():
        return []
    names = {p.name.split("-trades")[0] for p in folder.glob("*-trades.csv")}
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
    frame = pd.read_csv(path)
    return json.loads(frame.to_json(orient="records", date_format="iso"))


@app.get("/api/backtests/{name}/equity")
def backtest_equity(name: str) -> list[dict]:
    name = _safe_name(name)
    path = _data_dir() / "backtests" / f"{name}-equity.csv"
    if not path.exists():
        raise HTTPException(404, f"no equity curve for {name}")
    frame = pd.read_csv(path, parse_dates=True)
    frame.columns = ["timestamp", "equity"][: len(frame.columns)]
    return json.loads(frame.to_json(orient="records", date_format="iso"))


@app.get("/api/journal/trades")
def journal_trades() -> list[dict]:
    from .execution.journal import TradeJournal

    frame = TradeJournal(_data_dir() / "journal").trades()
    return json.loads(frame.to_json(orient="records", date_format="iso"))


@app.get("/api/journal/daily-pnl")
def journal_daily_pnl() -> list[dict]:
    from .execution.journal import TradeJournal

    frame = TradeJournal(_data_dir() / "journal").daily_pnl()
    return json.loads(frame.to_json(orient="records", date_format="iso"))


@app.get("/api/backtests/{name}/summary")
def backtest_summary(name: str) -> dict:
    name = _safe_name(name)
    path = _data_dir() / "backtests" / f"{name}-summary.json"
    if not path.exists():
        raise HTTPException(404, f"no summary for {name}")
    return json.loads(path.read_text())


@app.get("/api/comparison")
def comparison() -> list[dict]:
    folder = _data_dir() / "backtests"
    files = sorted(folder.glob("comparison-*.csv")) if folder.exists() else []
    if not files:
        return []
    frame = pd.read_csv(files[-1])
    return json.loads(frame.to_json(orient="records"))


@app.get("/api/journal/state")
def journal_state() -> dict:
    from .execution.journal import TradeJournal

    journal = TradeJournal(_data_dir() / "journal")
    trades, fills, orders = journal.trades(), journal.fills(), journal.orders()
    return {
        "trades": json.loads(trades.tail(200).to_json(orient="records", date_format="iso")),
        "fills": json.loads(fills.tail(200).to_json(orient="records", date_format="iso")),
        "orders": json.loads(orders.tail(200).to_json(orient="records", date_format="iso")),
        "daily_pnl": json.loads(journal.daily_pnl().to_json(orient="records", date_format="iso")),
        "counts": {"trades": len(trades), "fills": len(fills), "orders": len(orders)},
    }


@app.get("/api/status")
def status() -> dict:
    """Operational status: journal activity + data freshness from the BarStore."""
    from .data.store import BarStore
    from .execution.journal import TradeJournal

    data_dir = _data_dir()
    journal = TradeJournal(data_dir / "journal")
    trades = journal.trades()
    store = BarStore(data_dir)
    latest: dict[str, str] = {}
    for tf in ("daily", "5m", "1m"):
        for sym in store.symbols(tf):
            frame = store.load(sym, tf)
            if frame is not None and not frame.empty:
                latest[f"{sym}@{tf}"] = str(frame.index[-1])
    return {
        "last_trade_ts": str(trades["exit_ts"].iloc[-1]) if len(trades) else None,
        "n_trades": len(trades),
        "data_latest": latest,
        "rejections": int((journal.orders()["status"] == "rejected").sum()) if len(journal.orders()) else 0,
    }
