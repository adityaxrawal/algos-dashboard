"""Out-of-sample validation harness: regime breakdowns + stability report.

Usage (after real data is in the BarStore — `algod fetch-history`):

    algod validate --strategy s3-momentum --symbols ... --benchmark NIFTY

Produces per-regime metrics (bull/bear by benchmark 50-day MA, calm/volatile by
median 20-day realized vol) and the train/test walk-forward stability. Nothing
here acquires data — that remains the operator's step (see docs/04-validation.md).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace

import numpy as np
import pandas as pd

from ..strategies.base import Strategy
from ..types import Instrument, OrderIntent, OrderType, ProductType, Side
from .compare import rolling_walk_forward, run_one, selection_score, walk_forward
from .costs import CostModel
from .engine import BacktestResult
from .metrics import Metrics, bootstrap_ci, compute_metrics, extended_trade_analytics


@dataclass
class RegimeReport:
    regime: str
    n_trades: int
    net_pnl: float
    metrics: Metrics
    win_rate_pct: float | None = None
    profit_factor: float | None = None
    expectancy_inr: float | None = None
    avg_win_inr: float | None = None
    avg_loss_inr: float | None = None
    avg_holding_days: float | None = None

    def as_dict(self) -> dict:
        if self.regime == "all":
            d = self.metrics.as_dict()
            d.update({"regime": self.regime, "net_pnl": round(self.net_pnl, 2)})
            return d
        return {
            "regime": self.regime,
            "n_trades": int(self.n_trades),
            "net_pnl": round(self.net_pnl, 2),
            "win_rate_pct": round(self.win_rate_pct or 0.0, 4),
            "profit_factor": (
                round(self.profit_factor, 4)
                if self.profit_factor is not None and self.profit_factor != float("inf")
                else self.profit_factor
            ),
            "expectancy_inr": round(self.expectancy_inr or 0.0, 4),
            "avg_win_inr": round(self.avg_win_inr or 0.0, 4),
            "avg_loss_inr": round(self.avg_loss_inr or 0.0, 4),
            "avg_holding_days": round(self.avg_holding_days or 0.0, 4),
        }


def benchmark_regimes(benchmark: pd.DataFrame) -> pd.Series:
    """Label each bar 'bull'/'bear' (vs 50-day MA) and 'calm'/'volatile'
    (vs median 20-day realized vol). Returns a MultiIndex-free string label."""
    close = benchmark["close"]
    ma50 = close.rolling(50).mean()
    ret = close.pct_change()
    vol20 = ret.rolling(20).std()
    vol_med = vol20.expanding().median()  # causal: only past values

    trend = pd.Series("bull", index=close.index).where(close >= ma50, "bear")
    vol_regime = pd.Series("calm", index=close.index).where(vol20 <= vol_med, "volatile")
    labels = trend + "/" + vol_regime
    return labels.where(ma50.notna() & vol20.notna(), "warmup")


def _trades_in_window(trades: pd.DataFrame, start, end) -> pd.DataFrame:
    if trades.empty:
        return trades
    exits = pd.to_datetime(trades["exit_ts"])
    return trades[(exits >= start) & (exits <= end)]


def _to_ist_index(idx: pd.DatetimeIndex) -> pd.DatetimeIndex:
    if getattr(idx, "tz", None) is None:
        return idx.tz_localize("Asia/Kolkata")
    return idx.tz_convert("Asia/Kolkata")


def regime_breakdown(
    strategy_factory,
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    benchmark: pd.DataFrame,
    cost_model: CostModel | None = None,
    capital: float = 1_000_000.0,
    risk_factory=None,
    universe=None,
    benchmark_symbol: str = "NIFTY",
    result: BacktestResult | None = None,
) -> list[RegimeReport]:
    """Bucket trades by benchmark regime at exit (reuses `result` when supplied)."""
    if result is None:
        result = run_one(
            "validate", strategy_factory(), data, instruments, cost_model, capital,
            risk=risk_factory() if risk_factory else None,
            universe=universe,
            benchmark=benchmark,
            benchmark_symbol=benchmark_symbol,
        )
    labels = benchmark_regimes(benchmark)

    reports: list[RegimeReport] = []
    all_trades = result.trades
    if all_trades.empty:
        return [RegimeReport("all", 0, 0.0, result.metrics)]

    if labels.empty:
        regime_labels = ["warmup"] * len(all_trades)
    else:
        lbl_idx = _to_ist_index(pd.DatetimeIndex(labels.index))
        exits_idx = _to_ist_index(pd.DatetimeIndex(pd.to_datetime(all_trades["exit_ts"])))
        pos = lbl_idx.searchsorted(exits_idx, side="right") - 1
        lbl_vals = labels.to_numpy()
        regime_labels = [str(lbl_vals[i]) if i >= 0 else "warmup" for i in pos]

    all_trades = all_trades.copy()
    all_trades["regime"] = regime_labels
    for regime, grp in all_trades.groupby("regime"):
        wins = grp[grp["net_pnl"] > 0]
        losses = grp[grp["net_pnl"] <= 0]
        n = len(grp)
        gross_win = float(wins["net_pnl"].sum())
        gross_loss = float(-losses["net_pnl"].sum())
        pf = (gross_win / gross_loss) if gross_loss > 0 else (float("inf") if gross_win > 0 else 0.0)
        holding = float(
            ((pd.to_datetime(grp["exit_ts"]) - pd.to_datetime(grp["entry_ts"])).dt.total_seconds() / 86400).mean()
        )
        reports.append(RegimeReport(
            regime=str(regime),
            n_trades=n,
            net_pnl=float(grp["net_pnl"].sum()),
            metrics=result.metrics,
            win_rate_pct=len(wins) / n * 100.0 if n else 0.0,
            profit_factor=pf,
            expectancy_inr=float(grp["net_pnl"].mean()) if n else 0.0,
            avg_win_inr=float(wins["net_pnl"].mean()) if len(wins) else 0.0,
            avg_loss_inr=float(losses["net_pnl"].mean()) if len(losses) else 0.0,
            avg_holding_days=holding,
        ))
    reports.insert(0, RegimeReport("all", len(all_trades), float(all_trades["net_pnl"].sum()), result.metrics))
    return reports


def validation_report(
    strategy_factory,
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    benchmark: pd.DataFrame,
    train_slice: tuple[str, str],
    test_slice: tuple[str, str],
    cost_model: CostModel | None = None,
    capital: float = 1_000_000.0,
    risk_factory=None,
    universe=None,
    benchmark_symbol: str = "NIFTY",
) -> dict:
    """The full pre-deployment report: regimes + walk-forward stability."""
    result = run_one(
        "validate", strategy_factory(), data, instruments, cost_model, capital,
        risk=risk_factory() if risk_factory else None,
        universe=universe,
        benchmark=benchmark,
        benchmark_symbol=benchmark_symbol,
    )
    years = (
        max((result.equity.index[-1] - result.equity.index[0]).total_seconds() / (365.25 * 86400.0), 1e-9)
        if len(result.equity) >= 2
        else 0.0
    )
    regimes = regime_breakdown(
        strategy_factory, data, instruments, benchmark, cost_model, capital,
        risk_factory=risk_factory, universe=universe, benchmark_symbol=benchmark_symbol,
        result=result,
    )
    wf = walk_forward(
        strategy_factory, data, instruments, train_slice, test_slice, cost_model, capital,
        risk_factory=risk_factory, universe=universe, benchmark=benchmark, benchmark_symbol=benchmark_symbol,
    )
    return {
        "overall": result.metrics.as_dict(),
        "selection_score": round(selection_score(result.metrics, years, capital), 4),
        "regimes": [r.as_dict() for r in regimes],
        "walk_forward": wf,
        "n_trades": int(result.metrics.n_trades),
        "verdict": _verdict(result.metrics, wf),
    }


def cost_stress_report(
    strategy_factory,
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    cost_model: CostModel | None = None,
    slippage_multipliers: tuple[float, ...] = (1.0, 2.0, 3.0),
    capital: float = 1_000_000.0,
    risk_factory=None,
    universe=None,
    benchmark: pd.DataFrame | None = None,
    benchmark_symbol: str = "NIFTY",
) -> list[dict]:
    """Evaluate strategy sensitivity across slippage multipliers (1x, 2x, 3x)."""
    base = cost_model or CostModel()
    rows: list[dict] = []
    for mult in slippage_multipliers:
        stressed = replace(
            base,
            slippage_pct=base.slippage_pct * mult,
            slippage_ticks=base.slippage_ticks * mult,
        )
        res = run_one(
            f"stress-{mult}x", strategy_factory(), data, instruments, stressed, capital,
            risk=risk_factory() if risk_factory else None,
            universe=universe,
            benchmark=benchmark,
            benchmark_symbol=benchmark_symbol,
        )
        rows.append({
            "slippage_mult": mult,
            "total_return_pct": round(res.metrics.total_return_pct, 4),
            "sharpe": round(res.metrics.sharpe, 4),
            "expectancy_inr": round(res.metrics.expectancy_inr, 2),
            "n_trades": int(res.metrics.n_trades),
            "total_costs_inr": round(res.metrics.total_costs_inr, 2),
        })
    return rows


def parameter_sensitivity(
    strategy_builder,
    param_grid: list[dict],
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    cost_model: CostModel | None = None,
    capital: float = 1_000_000.0,
    risk_factory=None,
    universe=None,
) -> list[dict]:
    """Run a parameter perturbation grid and report score/return/Sharpe stability."""
    rows: list[dict] = []
    for params in param_grid:
        res = run_one(
            "param", strategy_builder(params), data, instruments, cost_model, capital,
            risk=risk_factory() if risk_factory else None, universe=universe,
        )
        years = (
            max((res.equity.index[-1] - res.equity.index[0]).total_seconds() / (365.25 * 86400.0), 1e-9)
            if len(res.equity) >= 2
            else 0.0
        )
        score = selection_score(res.metrics, years, capital)
        rows.append({
            "params": dict(params),
            "score": round(float(score) if np.isfinite(score) else 0.0, 4),
            "total_return_pct": round(res.metrics.total_return_pct, 4),
            "sharpe": round(res.metrics.sharpe, 4),
            "max_drawdown_pct": round(res.metrics.max_drawdown_pct, 4),
            "n_trades": int(res.metrics.n_trades),
        })
    return rows


def _verdict(metrics: Metrics, wf: dict) -> str:
    """Crude gate for the operator to interpret — not a substitute for judgment."""
    if metrics.n_trades < 60:
        return "INSUFFICIENT TRADES (<60): gather more history before judging"
    if wf.get("stability", 0) < 0.5:
        return "UNSTABLE: test-period score is <50% of train — do not deploy"
    if metrics.expectancy_inr <= 0:
        return "NEGATIVE EXPECTANCY: discard or redesign"
    if metrics.profit_factor < 1.1:
        return "MARGINAL: profit factor < 1.1 after costs — paper trade only"
    return "CANDIDATE: paper trade for >=20 sessions before live"


@dataclass(frozen=True)
class DeploymentGateConfig:
    """Phase 0 Q5 promotion thresholds from backtest to paper."""

    min_oos_trades: int = 60
    min_total_trades_alt: int = 100
    min_oos_expectancy_inr: float = 0.0
    min_profit_factor: float = 1.15
    max_drawdown_pct: float = 12.0
    min_wf_stability: float = 0.50
    min_grid_profitable_pct: float = 70.0
    max_single_trade_profit_pct: float = 25.0
    max_single_day_profit_pct: float = 25.0


def _mget(obj: Metrics | dict, key: str, default: float = 0.0) -> float:
    val = obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)
    return float(default if val is None else val)


def evaluate_deployment_gate(
    overall: Metrics | dict,
    wf: dict,
    *,
    grid_rows: list[dict] | None = None,
    stress_rows: list[dict] | None = None,
    gate: DeploymentGateConfig | None = None,
    is_modelled: bool = False,
    is_synthetic: bool = False,
) -> dict:
    """Evaluate all Phase 0 Q5 deployment-gate checks against backtest & OOS results."""
    g = gate or DeploymentGateConfig()
    test_m = wf.get("test") or {}

    total_trades = int(_mget(overall, "n_trades"))
    oos_trades = int(_mget(test_m, "n_trades"))
    oos_exp = _mget(test_m, "expectancy_inr")
    oos_pf = _mget(test_m, "profit_factor")
    overall_dd = abs(_mget(overall, "max_drawdown_pct"))
    oos_dd = abs(_mget(test_m, "max_drawdown_pct"))
    stability = float(wf.get("stability", 0.0) or 0.0)
    max_trade_pct = _mget(overall, "max_single_trade_profit_pct")
    max_day_pct = _mget(overall, "max_single_day_profit_pct")

    checks: dict[str, bool] = {
        "real_market_data_only": (not is_modelled) and (not is_synthetic),
        "trades_sufficient": (oos_trades >= g.min_oos_trades) or (total_trades >= g.min_total_trades_alt),
        "oos_expectancy_positive": oos_exp > g.min_oos_expectancy_inr,
        "oos_profit_factor_min": oos_pf >= g.min_profit_factor,
        "max_drawdown_within_limit": overall_dd <= g.max_drawdown_pct and oos_dd <= g.max_drawdown_pct,
        "wf_stability_min": stability >= g.min_wf_stability,
        "single_trade_concentration_ok": max_trade_pct <= g.max_single_trade_profit_pct,
        "single_day_concentration_ok": max_day_pct <= g.max_single_day_profit_pct,
    }
    reasons: list[str] = []
    if is_modelled:
        reasons.append("MODELLED Black-Scholes option series excluded from deployment gate")
    if is_synthetic:
        reasons.append("SYNTHETIC data excluded from deployment gate")
    if not checks["trades_sufficient"]:
        reasons.append(f"OOS trades={oos_trades} (<{g.min_oos_trades}) and total={total_trades} (<{g.min_total_trades_alt})")
    if not checks["oos_expectancy_positive"]:
        reasons.append(f"OOS expectancy INR {oos_exp:.2f} <= {g.min_oos_expectancy_inr:.2f}")
    if not checks["oos_profit_factor_min"]:
        reasons.append(f"OOS profit factor {oos_pf:.2f} < {g.min_profit_factor:.2f}")
    if not checks["max_drawdown_within_limit"]:
        reasons.append(f"max drawdown overall={overall_dd:.2f}% / OOS={oos_dd:.2f}% > {g.max_drawdown_pct:.1f}%")
    if not checks["wf_stability_min"]:
        reasons.append(f"walk-forward stability {stability:.2f} < {g.min_wf_stability:.2f}")
    if not checks["single_trade_concentration_ok"]:
        reasons.append(f"single-trade profit concentration {max_trade_pct:.1f}% > {g.max_single_trade_profit_pct:.1f}%")
    if not checks["single_day_concentration_ok"]:
        reasons.append(f"single-day profit concentration {max_day_pct:.1f}% > {g.max_single_day_profit_pct:.1f}%")

    if grid_rows:
        profitable = sum(1 for r in grid_rows if float(r.get("total_return_pct", 0.0)) > 0.0)
        pct_prof = profitable / len(grid_rows) * 100.0
        ok_grid = pct_prof >= g.min_grid_profitable_pct
        checks["grid_neighbors_profitable"] = ok_grid
        if not ok_grid:
            reasons.append(f"only {pct_prof:.1f}% of {len(grid_rows)} parameter neighbors profitable (<{g.min_grid_profitable_pct:.0f}%)")

    if stress_rows:
        row_2x = next((r for r in stress_rows if float(r.get("slippage_mult", 0.0)) >= 2.0), None)
        if row_2x is not None:
            ok_2x = float(row_2x.get("expectancy_inr", 0.0)) > 0.0
            checks["stress_2x_expectancy_positive"] = ok_2x
            if not ok_2x:
                reasons.append(f"2x slippage stress expectancy INR {row_2x.get('expectancy_inr', 0.0):.2f} <= 0")

    return {
        "passed": all(checks.values()),
        "checks": checks,
        "reasons": reasons,
        "thresholds": asdict(g),
    }


def parameter_grid_summary(rows: list[dict]) -> dict:
    """Summarize grid sensitivity and explicitly report multiple-testing trial count."""
    n = len(rows)
    if n == 0:
        return {"n_combos_tried": 0, "n_profitable": 0, "pct_profitable": 0.0, "multiple_testing_warning": ""}
    prof = sum(1 for r in rows if float(r.get("total_return_pct", 0.0)) > 0.0)
    pct = round(prof / n * 100.0, 1)
    warning = (
        f"Evaluated {n} parameter combinations; interpret top score with multiple-testing discount."
        if n > 1
        else "Single configuration evaluated."
    )
    return {
        "n_combos_tried": n,
        "n_profitable": prof,
        "pct_profitable": pct,
        "multiple_testing_warning": warning,
    }


def buy_and_hold_benchmark(
    benchmark: pd.DataFrame | None,
    starting_capital: float = 1_000_000.0,
) -> dict:
    """Compute passive buy-and-hold baseline metrics on the benchmark series."""
    if benchmark is None or benchmark.empty or len(benchmark) < 2:
        return {"available": False}
    close = benchmark["close"].astype(float).dropna()
    if len(close) < 2 or float(close.iloc[0]) <= 0:
        return {"available": False}
    equity = close / float(close.iloc[0]) * starting_capital
    m = compute_metrics(equity, pd.DataFrame(), starting_capital)
    return {
        "available": True,
        "total_return_pct": round(m.total_return_pct, 2),
        "cagr_pct": round(m.cagr_pct, 2),
        "sharpe": round(m.sharpe, 2),
        "max_drawdown_pct": round(m.max_drawdown_pct, 2),
    }


class _RandomEntryStrategy(Strategy):
    name = "random-baseline"

    def __init__(self, symbols: list[str], holding_days: int = 5, seed: int = 42, enter_prob: float = 0.08) -> None:
        self.symbols = symbols
        self.holding_days = max(1, min(holding_days, 5))
        self.rng = np.random.default_rng(seed)
        self.enter_prob = enter_prob
        self._bars_left: dict[str, int] = {}

    def on_bar(self, ctx) -> list[OrderIntent]:
        intents: list[OrderIntent] = []
        for sym in list(self._bars_left):
            pos = ctx.position(sym)
            if not pos.is_open:
                self._bars_left.pop(sym, None)
                continue
            self._bars_left[sym] -= 1
            if self._bars_left[sym] <= 0 and not ctx.has_pending(sym):
                intents.append(
                    OrderIntent(sym, Side.SELL, abs(pos.quantity), OrderType.MARKET, product=pos.product, reason="random exit")
                )
                self._bars_left.pop(sym, None)

        for sym in self.symbols:
            if sym in self._bars_left or ctx.position(sym).is_open or sym not in ctx.last_prices:
                continue
            if float(self.rng.random()) < self.enter_prob:
                px = ctx.last_price(sym)
                inst = ctx.instrument(sym)
                step = max(inst.lot_size, 1)
                raw = int((ctx.equity * 0.10) / max(px * max(inst.margin_pct, 1e-6), 1e-6))
                qty = (raw // step) * step if step > 1 else raw
                if qty > 0:
                    product = ProductType.MARGIN if inst.is_deriv else ProductType.CNC
                    self._bars_left[sym] = self.holding_days
                    intents.append(
                        OrderIntent(sym, Side.BUY, qty, OrderType.MARKET, product=product, reason="random entry")
                    )
        return intents


def randomized_entry_baseline(
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    *,
    holding_days: int = 5,
    n_trials: int = 10,
    seed: int = 42,
    cost_model: CostModel | None = None,
    capital: float = 1_000_000.0,
    risk_factory=None,
) -> dict:
    """Compare edge against fixed-seed randomized entries with matched holding period."""
    syms = list(data)
    if not syms:
        return {"n_trials": 0, "mean_return_pct": 0.0, "mean_sharpe": 0.0, "mean_expectancy_inr": 0.0}
    rets, sharpes, exps = [], [], []
    for i in range(max(1, n_trials)):
        res = run_one(
            f"rand-{i}",
            _RandomEntryStrategy(syms, holding_days=holding_days, seed=seed + i),
            data,
            instruments,
            cost_model=cost_model,
            capital=capital,
            risk=risk_factory() if risk_factory else None,
        )
        rets.append(res.metrics.total_return_pct)
        sharpes.append(res.metrics.sharpe)
        exps.append(res.metrics.expectancy_inr)
    return {
        "n_trials": len(rets),
        "seed": int(seed),
        "holding_days": int(holding_days),
        "mean_return_pct": round(float(np.mean(rets)), 2),
        "mean_sharpe": round(float(np.mean(sharpes)), 2),
        "mean_expectancy_inr": round(float(np.mean(exps)), 2),
    }


def full_validation_report(
    strategy_factory,
    data: dict[str, pd.DataFrame],
    instruments: dict[str, Instrument],
    benchmark: pd.DataFrame,
    train_slice: tuple[str, str],
    test_slice: tuple[str, str],
    cost_model: CostModel | None = None,
    capital: float = 1_000_000.0,
    risk_factory=None,
    universe=None,
    benchmark_symbol: str = "NIFTY",
    *,
    is_synthetic: bool = False,
    is_modelled: bool = False,
    grid_rows: list[dict] | None = None,
    gate_config: DeploymentGateConfig | None = None,
    expiry_dates: set | None = None,
    include_rolling_wf: bool = False,
) -> dict:
    """Extended Phase 2/3 validation report with CIs, stress, baselines, and deployment gate."""
    data_is_modelled = is_modelled or any(
        ("is_modelled" in df.columns and bool(df["is_modelled"].any())) for df in data.values()
    )
    label = "MODELLED" if data_is_modelled else ("SYNTHETIC" if is_synthetic else "REAL_OR_CUSTOM")
    result = run_one(
        "validate", strategy_factory(), data, instruments, cost_model, capital,
        risk=risk_factory() if risk_factory else None,
        universe=universe,
        benchmark=benchmark,
        benchmark_symbol=benchmark_symbol,
    )
    years = (
        max((result.equity.index[-1] - result.equity.index[0]).total_seconds() / (365.25 * 86400.0), 1e-9)
        if len(result.equity) >= 2
        else 0.0
    )
    regimes = regime_breakdown(
        strategy_factory, data, instruments, benchmark, cost_model, capital,
        risk_factory=risk_factory, universe=universe, benchmark_symbol=benchmark_symbol,
        result=result,
    )
    wf = walk_forward(
        strategy_factory, data, instruments, train_slice, test_slice, cost_model, capital,
        risk_factory=risk_factory, universe=universe, benchmark=benchmark, benchmark_symbol=benchmark_symbol,
    )
    stress = cost_stress_report(
        strategy_factory, data, instruments, cost_model,
        slippage_multipliers=(1.0, 2.0, 3.0), capital=capital,
        risk_factory=risk_factory, universe=universe, benchmark=benchmark, benchmark_symbol=benchmark_symbol,
    )
    pnls = result.trades["net_pnl"] if not result.trades.empty and "net_pnl" in result.trades.columns else []
    gate = evaluate_deployment_gate(
        result.metrics,
        wf,
        grid_rows=grid_rows,
        stress_rows=stress,
        gate=gate_config,
        is_modelled=data_is_modelled,
        is_synthetic=is_synthetic,
    )
    out = {
        "is_synthetic": bool(is_synthetic),
        "is_modelled": bool(data_is_modelled),
        "label": label,
        "overall": result.metrics.as_dict(),
        "selection_score": round(selection_score(result.metrics, years, capital), 4),
        "regimes": [r.as_dict() for r in regimes],
        "walk_forward": wf,
        "n_trades": int(result.metrics.n_trades),
        "skipped_trades": dict(result.skipped_trades),
        "rejected_count": int(result.rejected_count),
        "extended_analytics": extended_trade_analytics(result.trades, result.equity, expiry_dates=expiry_dates),
        "bootstrap_ci": bootstrap_ci(pnls),
        "cost_stress": stress,
        "benchmark_buy_and_hold": buy_and_hold_benchmark(benchmark, starting_capital=capital),
        "randomized_baseline": randomized_entry_baseline(
            data, instruments, cost_model=cost_model, capital=capital, risk_factory=risk_factory
        ),
        "grid_summary": parameter_grid_summary(grid_rows or []),
        "deployment_gate": gate,
        "verdict": _verdict(result.metrics, wf),
    }
    if include_rolling_wf:
        out["rolling_walk_forward"] = rolling_walk_forward(
            strategy_factory, data, instruments, cost_model=cost_model, capital=capital,
            risk_factory=risk_factory, universe=universe, benchmark=benchmark, benchmark_symbol=benchmark_symbol,
        )
    return out
