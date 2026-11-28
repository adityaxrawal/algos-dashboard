"""Reproducibility manifests, immutable backtest storage, and replay verification."""

from __future__ import annotations

import hashlib
import json
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from ..db import Database, StateRepository
from .costs import CostModel
from .engine import BacktestEngine, BacktestResult


def compute_config_hash(config: dict[str, Any]) -> str:
    payload = json.dumps(config, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def get_code_git_hash(repo_dir: Path | None = None) -> str:
    cwd = str(repo_dir) if repo_dir is not None else None
    try:
        head = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=cwd, stderr=subprocess.DEVNULL, text=True
        ).strip()
        status = subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=cwd, stderr=subprocess.DEVNULL, text=True
        ).strip()
        return f"{head[:12]}-dirty" if status else head[:12]
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def compute_data_version_hash(data: dict[str, pd.DataFrame]) -> str:
    h = hashlib.sha256()
    for sym in sorted(data):
        df = data[sym]
        h.update(sym.encode("utf-8"))
        if df.empty:
            h.update(b":empty;")
            continue
        first_ts = str(df.index[0])
        last_ts = str(df.index[-1])
        close_sum = f"{float(df['close'].sum()):.6f}"
        vol_sum = f"{float(df['volume'].sum()):.2f}" if "volume" in df.columns else "0"
        h.update(f":{len(df)}:{first_ts}:{last_ts}:{close_sum}:{vol_sum};".encode())
    return h.hexdigest()


def save_backtest_run(
    *,
    strategy: str,
    result: BacktestResult,
    config: dict[str, Any],
    data: dict[str, pd.DataFrame],
    timeframe: str,
    data_dir: Path,
    db: Database | None = None,
    config_id: str | None = None,
    is_synthetic: bool = False,
    is_modelled: bool = False,
    gate_passed: bool | None = None,
    gate_reasons: list[str] | None = None,
    run_id: str | None = None,
    repo_dir: Path | None = None,
) -> dict[str, Any]:
    """Persist immutable backtest artifacts (files + SQLite `backtest_runs` row)."""
    rid = run_id or f"bt-{strategy}-{uuid.uuid4().hex[:12]}"
    cfg_hash = compute_config_hash(config)
    git_hash = get_code_git_hash(repo_dir)
    data_hash = compute_data_version_hash(data)

    all_starts = [df.index[0] for df in data.values() if not df.empty]
    all_ends = [df.index[-1] for df in data.values() if not df.empty]
    date_from = str(min(all_starts).date()) if all_starts else ""
    date_to = str(max(all_ends).date()) if all_ends else ""
    created_at = datetime.now(timezone.utc).isoformat()
    label = "MODELLED" if is_modelled else ("SYNTHETIC" if is_synthetic else "REAL_OR_CUSTOM")

    out_dir = Path(data_dir) / "backtests"
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "run_id": rid,
        "strategy": strategy,
        "config_id": config_id,
        "config": config,
        "config_hash": cfg_hash,
        "code_git_hash": git_hash,
        "data_version_hash": data_hash,
        "is_synthetic": bool(is_synthetic),
        "is_modelled": bool(is_modelled),
        "label": label,
        "date_from": date_from,
        "date_to": date_to,
        "timeframe": timeframe,
        "metrics": result.summary(),
        "skipped_trades": dict(result.skipped_trades),
        "rejected_count": int(result.rejected_count),
        "gate_passed": gate_passed,
        "gate_reasons": list(gate_reasons or []),
        "created_at": created_at,
    }
    (out_dir / f"{rid}-summary.json").write_text(json.dumps(manifest, indent=2, default=str))
    result.trades.to_csv(out_dir / f"{rid}-trades.csv", index=False)
    result.equity.to_frame(name="equity").to_csv(out_dir / f"{rid}-equity.csv")

    if db is not None:
        StateRepository(db).record_backtest_run(
            run_id=rid,
            strategy=strategy,
            config_id=config_id,
            config_hash=cfg_hash,
            code_git_hash=git_hash,
            data_version_hash=data_hash,
            is_synthetic=is_synthetic,
            date_from=date_from,
            date_to=date_to,
            timeframe=timeframe,
            status="completed",
            metrics=result.summary(),
            gate_passed=gate_passed,
            gate_reasons=gate_reasons,
            created_at=created_at,
        )
    return manifest


def reproduce_backtest(
    strategy_factory,
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Any],
    *,
    cost_model: CostModel | None = None,
    capital: float = 300_000.0,
    risk_factory=None,
    enforce_max_hold: bool = True,
) -> tuple[BacktestResult, BacktestResult, bool]:
    """Run identical strategy/data/config twice and assert bit-identical equity and trades."""
    r1 = BacktestEngine(
        instruments,
        cost_model=cost_model,
        starting_capital=capital,
        risk=risk_factory() if risk_factory else None,
        enforce_max_hold=enforce_max_hold,
    ).run(strategy_factory(), data)
    r2 = BacktestEngine(
        instruments,
        cost_model=cost_model,
        starting_capital=capital,
        risk=risk_factory() if risk_factory else None,
        enforce_max_hold=enforce_max_hold,
    ).run(strategy_factory(), data)

    eq_equal = r1.equity.equals(r2.equity)
    tr_equal = r1.trades.equals(r2.trades)
    return r1, r2, bool(eq_equal and tr_equal)
