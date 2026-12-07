"""Analytics for a finished backtest (BT-12): rolling risk, benchmark-relative stats, regimes, MAE/MFE, cost attribution."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

from ..backtest import analytics as A
from ..backtest.metrics import daily_returns
from ..data.store import BarStore
from ..errors import AppError
from . import backtest as bt

MAX_EXCURSION_ROWS = 500


def _read(data_dir: Path, run_id: str, suffix: str, **kw: Any) -> pd.DataFrame:
    try:
        return pd.read_csv(bt._artifact(data_dir, run_id, suffix), **kw)
    except (FileNotFoundError, pd.errors.EmptyDataError):
        return pd.DataFrame()


def _daily_close(frame: pd.DataFrame) -> pd.Series:
    close = frame["close"]
    if frame.index.normalize().nunique() < len(frame):  # intraday bars -> last close of each day
        close = close.resample("1D").last().dropna()
    return close


def run_analytics(data_dir: Path, run_id: str, window: int = 63) -> dict[str, Any]:
    if not (2 <= window <= 500):
        raise AppError("window must be between 2 and 500 days", error_code="INVALID_PARAMS", http_status=400)
    manifest = bt.load_manifest(data_dir, run_id)  # 404 for unknown runs
    config = manifest.get("config") or {}
    capital = float(Decimal(str(config.get("initial_capital") or "1000000")))

    eq_frame = _read(data_dir, run_id, "-equity.csv", index_col=0, parse_dates=True)
    daily = daily_returns(eq_frame["equity"], capital) if "equity" in eq_frame else pd.Series(dtype="float64")
    trades = _read(data_dir, run_id, "-trades.csv")
    fills = _read(data_dir, run_id, "-fills.csv")

    symbols = [s["symbol"] for s in config.get("symbols", [])]
    store = BarStore(data_dir)
    bars = store.load_many(symbols, config.get("timeframe", "daily"), config.get("from"), config.get("to")) if symbols else {}

    bench_close, regime_source, benchmark = None, None, None
    if config.get("benchmark"):
        b = store.load(config["benchmark"], config.get("timeframe", "daily"))
        if b is not None and not b.empty:
            bench_close = _daily_close(b)
            regime_source = f"benchmark {config['benchmark']}"
            benchmark = A.benchmark_relative(daily, bench_close.pct_change().dropna())
    if bench_close is None and bars:
        first = next(iter(bars))
        bench_close, regime_source = _daily_close(bars[first]), f"first symbol {first}"

    regimes = A.regime_breakdown(daily, bench_close) if bench_close is not None and len(daily) else []

    ex = A.trade_excursions(trades, bars) if len(trades) else pd.DataFrame()
    ex_rows: list[dict[str, Any]] = []
    if len(ex):
        keep = ["symbol", "side", "entry_ts", "exit_ts", "net_pnl", "mae_pct", "mfe_pct", "capture_pct"]
        view = ex[[c for c in keep if c in ex.columns]].where(ex.notna(), None).head(MAX_EXCURSION_ROWS)
        ex_rows = [{k: (v.isoformat() if isinstance(v, pd.Timestamp) else v) for k, v in row.items()} for row in view.to_dict("records")]

    return {
        "run_id": run_id, "window": window,
        "es_95_pct": A.expected_shortfall_95(daily) if len(daily) else None,
        "rolling": A.rolling_metrics(daily, window) if len(daily) else [],
        "benchmark": benchmark, "regime_source": regime_source, "regimes": regimes,
        "excursions": {"summary": A.excursion_summary(ex), "trades": ex_rows},
        "costs": A.cost_attribution(fills, trades),
    }
