"""Paper-to-Live promotion gate evaluator (Phase 0 Q5)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import pandas as pd

from ..execution.journal import TradeJournal


@dataclass(frozen=True)
class PaperPromotionConfig:
    min_sessions: int = 20
    min_trades: int = 20
    max_expectancy_divergence_pct: float = 30.0
    min_expectancy_inr: float = 0.0


def evaluate_paper_promotion(
    journal: TradeJournal,
    strategy: str,
    *,
    backtest_expectancy_inr: float | None = None,
    config: PaperPromotionConfig | None = None,
) -> dict[str, Any]:
    """Evaluate whether a paper-traded strategy meets Q5 promotion thresholds."""
    cfg = config or PaperPromotionConfig()
    df = journal.trades()
    if df.empty:
        return {
            "strategy": strategy,
            "passed": False,
            "sessions": 0,
            "n_trades": 0,
            "paper_expectancy_inr": 0.0,
            "backtest_expectancy_inr": backtest_expectancy_inr,
            "divergence_pct": None,
            "checks": {
                "min_sessions": False,
                "min_trades": False,
                "expectancy_positive": False,
                "divergence_within_limit": backtest_expectancy_inr is None,
            },
            "reasons": ["no paper trades recorded yet"],
            "thresholds": asdict(cfg),
        }

    sub = df[(df["strategy"] == strategy) & (df["mode"] == "paper")].copy()
    n_trades = len(sub)
    if n_trades == 0:
        return {
            "strategy": strategy,
            "passed": False,
            "sessions": 0,
            "n_trades": 0,
            "paper_expectancy_inr": 0.0,
            "backtest_expectancy_inr": backtest_expectancy_inr,
            "divergence_pct": None,
            "checks": {
                "min_sessions": False,
                "min_trades": False,
                "expectancy_positive": False,
                "divergence_within_limit": backtest_expectancy_inr is None,
            },
            "reasons": [f"no paper trades recorded for {strategy}"],
            "thresholds": asdict(cfg),
        }

    exit_dates = pd.to_datetime(sub["exit_ts"]).dt.date
    sessions = int(exit_dates.nunique())
    pnls = pd.to_numeric(sub["net_pnl"], errors="coerce").dropna()
    paper_exp = float(pnls.mean()) if not pnls.empty else 0.0
    net_total = float(pnls.sum()) if not pnls.empty else 0.0

    divergence_pct: float | None = None
    div_ok = True
    if backtest_expectancy_inr is not None and abs(backtest_expectancy_inr) > 1e-6:
        divergence_pct = round(abs(paper_exp - backtest_expectancy_inr) / abs(backtest_expectancy_inr) * 100.0, 2)
        div_ok = divergence_pct <= cfg.max_expectancy_divergence_pct

    checks = {
        "min_sessions": sessions >= cfg.min_sessions,
        "min_trades": n_trades >= cfg.min_trades,
        "expectancy_positive": paper_exp > cfg.min_expectancy_inr,
        "divergence_within_limit": div_ok,
    }
    reasons: list[str] = []
    if not checks["min_sessions"]:
        reasons.append(f"paper sessions={sessions} (< {cfg.min_sessions})")
    if not checks["min_trades"]:
        reasons.append(f"paper trades={n_trades} (< {cfg.min_trades})")
    if not checks["expectancy_positive"]:
        reasons.append(f"paper expectancy INR {paper_exp:.2f} <= {cfg.min_expectancy_inr:.2f}")
    if not checks["divergence_within_limit"]:
        reasons.append(
            f"paper vs backtest expectancy divergence {divergence_pct:.1f}% > {cfg.max_expectancy_divergence_pct:.0f}%"
        )

    return {
        "strategy": strategy,
        "passed": all(checks.values()),
        "sessions": sessions,
        "n_trades": int(n_trades),
        "net_pnl_inr": round(net_total, 2),
        "paper_expectancy_inr": round(paper_exp, 2),
        "backtest_expectancy_inr": backtest_expectancy_inr,
        "divergence_pct": divergence_pct,
        "checks": checks,
        "reasons": reasons,
        "thresholds": asdict(cfg),
    }
