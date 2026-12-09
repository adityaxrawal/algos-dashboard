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
from ..errors import atomic_write_text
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


def compute_data_version_hash(data: dict[str, pd.DataFrame], settlement_closes: dict[str, dict] | None = None) -> str:
    """Hash v1 (before M32.7): count / first / last / Σclose / Σvolume per symbol. Kept so a v1 run still verifies; it
    cannot see an O/H/L change, so new runs record v2. Index F&O settlement closes (QS-DATA-07) are included when
    present."""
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
    _hash_settlement(h, settlement_closes)
    return h.hexdigest()




compute_data_version_hash_v1 = compute_data_version_hash
HASH_VERSION = 2


def _hash_settlement(h, settlement_closes: dict[str, dict] | None) -> None:
    for underlying in sorted(settlement_closes or {}):
        closes = settlement_closes[underlying]  # type: ignore[index]
        h.update(f"settle:{underlying}:" .encode() + ";".join(f"{d}={closes[d]:.4f}" for d in sorted(closes)).encode())


def data_hashes_v2(data: dict[str, pd.DataFrame]) -> dict[str, str]:
    """M32.7: per symbol, sha256 over every column and the index of the bars the run used."""
    from ..data.catalog import frame_hash_v2

    return {sym: frame_hash_v2(data[sym]) for sym in sorted(data)}


def compute_data_version_hash_v2(data: dict[str, pd.DataFrame], settlement_closes: dict[str, dict] | None = None,
                                 per_symbol: dict[str, str] | None = None) -> str:
    h = hashlib.sha256(b"v2;")
    for sym, digest in sorted((per_symbol or data_hashes_v2(data)).items()):
        h.update(f"{sym}:{digest};".encode())
    _hash_settlement(h, settlement_closes)
    return h.hexdigest()


def verify_data_version(manifest: dict[str, Any], data: dict[str, pd.DataFrame],
                        settlement_closes: dict[str, dict] | None = None) -> bool:
    """True when `data` is what the run recorded, judged by the hash version the run was written with (absent = v1)."""
    if int(manifest.get("hash_version") or 1) >= 2:
        return compute_data_version_hash_v2(data, settlement_closes) == manifest.get("data_version_hash")
    return compute_data_version_hash(data, settlement_closes) == manifest.get("data_version_hash")


def write_backtest_diagnostic_artifacts(
    out_dir: Path,
    run_id: str,
    result: BacktestResult,
    *,
    params: dict[str, Any] | None = None,
    symbols: list[str] | None = None,
    risk_limits: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist orders, fills, and skipped/rejected diagnostics beside trades/equity."""
    out_dir.mkdir(parents=True, exist_ok=True)
    orders_df = result.orders if result.orders is not None else pd.DataFrame()
    fills_df = result.fills if result.fills is not None else pd.DataFrame()
    orders_df.to_csv(out_dir / f"{run_id}-orders.csv", index=False)
    fills_df.to_csv(out_dir / f"{run_id}-fills.csv", index=False)

    rej_reasons: dict[str, int] = {}
    orders_filled = len(fills_df)
    orders_rejected = orders_expired = 0
    if not orders_df.empty and "status" in orders_df.columns:
        status_s = orders_df["status"].astype(str)
        orders_rejected = int((status_s == "rejected").sum())
        orders_expired = int((status_s == "expired").sum())
        reason_col = "reason" if "reason" in orders_df.columns else ("reject_reason" if "reject_reason" in orders_df.columns else None)
        if reason_col is not None:
            rej_rows = orders_df[status_s == "rejected"]
            for reason, cnt in rej_rows[reason_col].fillna("unknown").astype(str).value_counts().items():
                rej_reasons[str(reason)] = int(cnt)

    diagnostics = {
        "available": True,
        "run_id": run_id,
        "skipped_trades": {str(k): int(v) for k, v in (result.skipped_trades or {}).items()},
        "skip_log": {
            str(day): {str(reason): int(cnt) for reason, cnt in reasons.items()}
            for day, reasons in sorted((result.skip_log or {}).items())
        },
        "rejected_count": int(result.rejected_count or 0),
        "rejection_reasons": rej_reasons,
        "orders_total": len(orders_df),
        "orders_filled": orders_filled,
        "orders_rejected": orders_rejected,
        "orders_expired": orders_expired,
        "fills_total": len(fills_df),
        "final_cash": round(float(result.final_cash), 2),
        "symbols": list(symbols or []),
        "params": dict(params or {}),
        "risk_limits": dict(risk_limits or {}),
    }
    atomic_write_text(out_dir / f"{run_id}-diagnostics.json", json.dumps(diagnostics, indent=2, default=str))
    return diagnostics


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
    metrics: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
    settlement_closes: dict[str, dict] | None = None,
    data_pins: dict[str, int | None] | None = None,
) -> dict[str, Any]:
    """Persist immutable backtest artifacts (files + SQLite `backtest_runs` row).

    `metrics` overrides `result.summary()` when a caller's report is richer
    than the generic Metrics dict. `data_pins` = symbol -> the catalog generation the loader read (M32.7).
    """
    rid = run_id or f"bt-{strategy}-{uuid.uuid4().hex[:12]}"
    cfg_hash = compute_config_hash(config)
    git_hash = get_code_git_hash(repo_dir)
    per_symbol = data_hashes_v2(data)
    data_hash = compute_data_version_hash_v2(data, settlement_closes, per_symbol)
    pins = data_pins or {}

    all_starts = [df.index[0] for df in data.values() if not df.empty]
    all_ends = [df.index[-1] for df in data.values() if not df.empty]
    date_from = str(min(all_starts).date()) if all_starts else ""
    date_to = str(max(all_ends).date()) if all_ends else ""
    created_at = datetime.now(timezone.utc).isoformat()
    label = "MODELLED" if is_modelled else ("SYNTHETIC" if is_synthetic else "REAL_OR_CUSTOM")
    metrics_payload = metrics if metrics is not None else result.summary()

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
        "hash_version": HASH_VERSION,
        "data_hashes": {sym: {"hash": digest, "generation": pins.get(sym)} for sym, digest in per_symbol.items()},
        "is_synthetic": bool(is_synthetic),
        "is_modelled": bool(is_modelled),
        "label": label,
        "date_from": date_from,
        "date_to": date_to,
        "timeframe": timeframe,
        "metrics": metrics_payload,
        "skipped_trades": dict(result.skipped_trades),
        "rejected_count": int(result.rejected_count),
        "gate_passed": gate_passed,
        "gate_reasons": list(gate_reasons or []),
        "warnings": list(warnings or []),
        "created_at": created_at,
    }
    (out_dir / f"{rid}-summary.json").write_text(json.dumps(manifest, indent=2, default=str))
    result.trades.to_csv(out_dir / f"{rid}-trades.csv", index=False)
    result.equity.to_frame(name="equity").to_csv(out_dir / f"{rid}-equity.csv")
    write_backtest_diagnostic_artifacts(
        out_dir,
        rid,
        result,
        params=config.get("params") if isinstance(config, dict) else None,
        symbols=config.get("symbols") if isinstance(config, dict) else None,
    )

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
            metrics=metrics_payload,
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
    capital: float = 1_000_000.0,
    risk_factory=None,
    enforce_max_hold: bool | None = None,
) -> tuple[BacktestResult, BacktestResult, bool]:
    """Run identical strategy/data/config twice and assert bit-identical equity and trades.

    `enforce_max_hold=None` derives the flag from the strategy's declared
    timeframe (daily only), matching `compare.run_one`.
    """
    def _engine() -> BacktestEngine:
        hold = enforce_max_hold
        if hold is None:
            probe = strategy_factory()
            spec = getattr(probe, "spec", None)
            hold = bool(spec is not None and spec.timeframe == "daily")
        return BacktestEngine(
            instruments,
            cost_model=cost_model,
            starting_capital=capital,
            risk=risk_factory() if risk_factory else None,
            enforce_max_hold=hold,
        )

    r1 = _engine().run(strategy_factory(), data)
    r2 = _engine().run(strategy_factory(), data)
    eq_equal = r1.equity.equals(r2.equity)
    tr_equal = r1.trades.equals(r2.trades)
    return r1, r2, bool(eq_equal and tr_equal)
