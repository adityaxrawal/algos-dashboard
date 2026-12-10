"""Strategy backtest acceptance, requirements §6.2 (QS-VAL-01/03/04), over any runner.

Generic: takes a ``run(params, start, end, trade_start, cost_mult)`` callable and a parameter grid; never names a
strategy (D7). The CLI (``algod strategy-test``) wires it to the backtest engine and records the trials in the
research ledger.

Checks, in the order of the ``quant-validation-gate`` skill:

- **OOS net Sharpe** — rolling walk-forward (``research/walkforward.py``): each fold picks the best grid point on its
  training window only, then trades the next window; the out-of-sample returns are stitched.
- **Deflated Sharpe** of the best full-window grid point, with the trial count = grid size + earlier trials of the
  pre-registration (the ledger's count, incl. its signal stage).
- **PBO** (CSCV) over the grid's full-window returns.
- **2× costs** — the selected parameters (mode of the folds' choices) still end above their capital.
- **Parameter plateau** — every one-step grid neighbour of the selected point changes its Sharpe by < 30 %.
- **Sub-periods** — positive in at least 2 of 3 equal parts of the window.
- **Max drawdown** — full-window run and stitched OOS both within the limit.
- **Enough bets** — position-periods = Σ over trades of ⌈holding trading days / period⌉.
- **Stress replay** (QS-RISK-06, ``research/stress.py``) — named days, the data's largest gap opens and ±5/±10 % gap
  shocks must not breach the sleeve stop; not testable when no stress inputs are given or no named day is in the window.

F&O sleeve (``sleeve="fno"``, M27.7) — "enough bets" is replaced by three checks (11 in all):

- **Minimum trades** — the selected point's full-window trade count ≥ ``min_trades`` (80 in requirements §6.2).
- **Post-regime** — the selected point is net positive from ``regime_start`` (2024-10-01, SEBI's new F&O rules: weekly
  expiries cut to one index per exchange, bigger lots, upfront premium) to the end of the window; not testable when the
  window ends before it.
- **Data coverage** (pre-check, from the ``algod fno-coverage`` reports, M25.4) — a grid point whose legs the option
  cache covers on < 95 % of its entries is refused: not run, not a trial, listed in the report. Probes are matched to
  the strategy by its id and to grid points by value; not testable when the strategy has probes but an underlying has no
  report yet.

Sharpe = annualised, net of costs, in excess of the platform risk-free proxy (as everywhere else in research).
"""

from __future__ import annotations

import itertools
import math
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from ..backtest.metrics import (
    DEFAULT_RISK_FREE_ANNUAL,
    TRADING_DAYS_PER_YEAR,
    max_drawdown,
    sharpe_ratio,
)
from .overfitting import deflated_sharpe, pbo_cscv, sharpe_per_period
from .walkforward import walk_forward_windows

RF_DAILY = DEFAULT_RISK_FREE_ANNUAL / TRADING_DAYS_PER_YEAR
# Requirements §6.2 (pre-registered; changing one is a ledger event).
MIN_OOS_SHARPE = 0.8
MIN_DSR = 0.95
MAX_PBO = 0.2
COST_STRESS = 2.0
MAX_PLATEAU_CHANGE = 0.30
MIN_POSITIVE_SUBPERIODS = 2
MIN_COVERAGE_PCT = 95.0
REGIME_START = date(2024, 10, 1)  # SEBI's F&O measures (circular of 2024-10-01) take effect from late 2024


@dataclass
class RunOutcome:
    returns: pd.Series  # daily simple returns, net of costs
    equity: pd.Series
    trades: pd.DataFrame  # needs entry_ts, exit_ts


@dataclass
class Check:
    label: str
    value: Any
    threshold: str
    passed: bool | None  # None = not testable yet
    note: str = ""


@dataclass
class GateReport:
    checks: dict[str, Check]
    verdict: str
    n_trials: int
    selected: dict[str, Any]
    best_full: dict[str, Any]
    grid_results: list[dict[str, Any]]
    folds: list[dict[str, Any]]
    oos_returns: pd.Series = field(repr=False)
    stress: Any = None  # research.stress.StressReport when stress inputs were given
    refused: list[dict[str, Any]] = field(default_factory=list)  # grid points the coverage pre-check did not run

    def to_markdown(self) -> str:
        def fmt(v):
            if isinstance(v, float):
                return "n/a" if math.isnan(v) else f"{v:.4g}"
            return str(v)

        mark = {True: "pass", False: "**FAIL**", None: "not testable yet"}
        out = [f"## Verdict (requirements §6.2): {self.verdict}", "",
               (f"Selected parameters (mode of the walk-forward choices): `{self.selected}`; trials counted: "
                f"{self.n_trials}"), "", "| # | check | value | threshold | result | note |", "|---|---|---|---|---|---|"]
        for i, c in enumerate(self.checks.values(), 1):
            out.append(f"| {i} | {c.label} | {fmt(c.value)} | {c.threshold} | {mark[c.passed]} | {c.note} |")
        out += ["", "## Walk-forward folds", "", "| fold | train | test | chosen | IS Sharpe | OOS Sharpe |",
                "|---|---|---|---|---|---|"]
        for f in self.folds:
            out.append(f"| {f['index'] + 1} | {f['train_start'].date()} → {f['train_end'].date()} | "
                       f"{f['test_start'].date()} → {f['test_end'].date()} | `{f['params']}` | "
                       f"{fmt(f['is_sharpe'])} | {fmt(f['oos_sharpe'])} |")
        out += ["", "## Grid (full research window)", "", "| params | Sharpe | return % | max DD % | trades |",
                "|---|---|---|---|---|"]
        for g in self.grid_results:
            out.append(f"| `{g['params']}` | {fmt(g['sharpe'])} | {fmt(g['return_pct'])} | {fmt(g['max_dd_pct'])} | "
                       f"{g['trades']} |")
        if self.refused:
            out += ["", "## Refused grid points (data coverage, not run, not trials)", "", "| params | reason |", "|---|---|"]
            out += [f"| `{r['params']}` | {r['reason']} |" for r in self.refused]
        if self.stress is not None:
            out += ["", self.stress.to_markdown().rstrip("\n")]
        return "\n".join(out) + "\n"


Runner = Callable[..., RunOutcome]


@dataclass
class CoverageInputs:
    """The run's coverage reports (`algod fno-coverage`, one per underlying) and what the pre-check needs to read them."""

    strategy: str
    reports: list[dict[str, Any]]
    fixed: dict[str, Any] = field(default_factory=dict)  # fixed params also name a probe's grid point
    missing_reports: list[str] = field(default_factory=list)  # underlyings whose report does not exist yet
    threshold_pct: float = MIN_COVERAGE_PCT


def _same(a: Any, b: str) -> bool:
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return str(a).lower() == b.lower()


def _matches(point: dict[str, Any], spelled: str) -> bool:
    pairs = [x.split("=", 1) for x in spelled.split() if "=" in x]
    return bool(pairs) and all(k in point and _same(point[k], v) for k, v in pairs)


def coverage_precheck(combos: list[dict[str, Any]], cov: CoverageInputs | None) -> tuple[list[dict[str, Any]], Check | None]:
    """(refused points with reasons, the data_coverage check). None check = no coverage inputs at all (equity runs)."""
    if cov is None:
        return [], None
    probes = [(r.get("underlying", "?"), p) for r in cov.reports for p in r.get("probes", []) if p.get("strategy") == cov.strategy]
    refused: list[dict[str, Any]] = []
    worst: float | None = None
    for point in combos:
        worst, reason = _scan_probes({**cov.fixed, **point}, probes, cov.threshold_pct, worst)
        if reason is not None:
            refused.append({"params": point, "reason": reason})
    return refused, _coverage_check(cov, probes, refused, len(combos), worst)


def _scan_probes(full: dict[str, Any], probes: list[tuple[str, dict[str, Any]]], threshold: float,
                 worst: float | None) -> tuple[float | None, str | None]:
    """The probes naming this grid point, in order, up to the first below the threshold: (worst coverage seen so far,
    the refusal reason or None)."""
    for ul, p in probes:
        if not any(_matches(full, g) for g in p.get("grid_points", [])):
            continue
        pct = p.get("covered_pct")
        worst = pct if pct is not None and (worst is None or pct < worst) else worst
        if pct is None or pct < threshold:
            why = "no entries measured" if pct is None else f"coverage {pct:.1f} % < {threshold:g} %"
            return worst, f"{why} ({ul}, probe {p.get('id')})"
    return worst, None


def _coverage_check(cov: CoverageInputs, probes: list, refused: list[dict[str, Any]], n_combos: int,
                    worst: float | None) -> Check:
    thr = f"≥ {cov.threshold_pct:g} % per grid point"
    if cov.missing_reports:
        uls = ", ".join(cov.missing_reports)
        return Check("Data coverage of the grid's option legs (pre-check)", "—", thr, None,
                     f"no coverage report for {uls}: run `algod fno-coverage --underlying {cov.missing_reports[0]}`")
    if not probes:
        return Check("Data coverage of the grid's option legs (pre-check)", "—", thr, True,
                     f"no coverage probe for {cov.strategy}: legs are priced only while inside the fetched window; "
                     "a missing strike is a skipped trade (see the run's skip reasons)")
    note = f"refused {len(refused)} of {n_combos} grid points" if refused else f"all {n_combos} grid points covered"
    return Check("Data coverage of the grid's option legs (pre-check)", worst if worst is not None else "—", thr, True, note)


def _post_regime(o: RunOutcome, capital: float, start: date) -> tuple[float | None, str]:
    eq = o.equity
    if not len(eq):
        return None, "no equity"
    at = pd.Timestamp(start)
    if eq.index.tz is not None:
        at = at.tz_localize(eq.index.tz)
    post = eq[eq.index >= at]
    if post.empty:
        return None, f"window ends before {start}"
    pre = eq[eq.index < at]
    base = float(pre.iloc[-1]) if len(pre) else capital
    return float(post.iloc[-1]) / base - 1.0, f"{post.index[0].date()} → {post.index[-1].date()}"


def session_returns(equity: pd.Series, capital: float) -> pd.Series:
    """Simple returns, one per IST trading session (the equity at each session's last bar), the first against the
    capital. Daily bars give one return per bar as before; an intraday curve is bucketed so Sharpe, the risk-free rate
    and the Deflated Sharpe stay per day (a 5-min curve used to give 75 'daily' returns a session)."""
    if len(equity) == 0:
        return pd.Series(dtype=float)
    idx = pd.DatetimeIndex(equity.index)
    days = (idx.tz_convert("Asia/Kolkata") if idx.tz is not None else idx).normalize()
    eq = equity.astype(float)
    if days.has_duplicates:
        eq = eq[~days.duplicated(keep="last")]
    out = eq.pct_change()
    out.iloc[0] = eq.iloc[0] / capital - 1.0
    return out


def _sharpe(r: pd.Series) -> float:
    return float(sharpe_ratio(r, mar=RF_DAILY)) if len(r) > 1 else 0.0


def _total_return(o: RunOutcome, capital: float) -> float:
    return float(o.equity.iloc[-1] / capital - 1.0) if len(o.equity) else 0.0


def _position_periods(trades: pd.DataFrame, timeline: pd.DatetimeIndex, period: int) -> int:
    if trades is None or trades.empty:
        return 0
    ti = timeline.asi8
    entry = pd.DatetimeIndex(pd.to_datetime(trades["entry_ts"])).tz_convert(timeline.tz).asi8
    exit_ = pd.DatetimeIndex(pd.to_datetime(trades["exit_ts"])).tz_convert(timeline.tz).asi8
    days = np.searchsorted(ti, exit_) - np.searchsorted(ti, entry)
    return int(np.ceil(np.maximum(days, 1) / period).sum())


def _neighbours(grid: dict[str, list], point: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for k, values in grid.items():
        i = values.index(point[k])
        for j in (i - 1, i + 1):
            if 0 <= j < len(values):
                out.append({**point, k: values[j]})
    return out


@dataclass(frozen=True)
class GateConfig:
    """The gate's settings (from the prereg spec and the sleeve), apart from the runner, grid and timeline."""

    capital: float
    folds: int = 5
    train_ratio: float = 0.7
    purge_bars: int = 21
    prior_trials: int = 0
    dd_limit_pct: float = 10.0
    min_bets: int = 200
    bet_days: int = 21
    sleeve: str = "equity"
    min_trades: int | None = None
    regime_start: date | None = None


def _verdict(checks: dict[str, Check]) -> str:
    results = [c.passed for c in checks.values()]
    return "FAIL" if any(p is False for p in results) else ("NOT TESTABLE YET" if None in results else "PASS")


class _Gate:
    """One gate run, phase by phase (the order of runner calls is part of the contract: callers count them)."""

    def __init__(self, run: Runner, grid: dict[str, list], timeline: pd.DatetimeIndex, cfg: GateConfig,
                 run_many: Callable[[list[tuple]], list[RunOutcome]] | None) -> None:
        self.run, self.grid, self.timeline, self.cfg = run, grid, timeline, cfg
        self.batch = run_many or (lambda calls: [run(*c) for c in calls])
        self.names = list(grid)

    def key(self, p: dict[str, Any]) -> tuple:
        return tuple(p[k] for k in self.names)

    # 0. the grid, less the points the coverage pre-check refuses
    def grid_points(self, coverage: CoverageInputs | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], Check | None]:
        combos = [dict(zip(self.names, vals, strict=True)) for vals in itertools.product(*(self.grid[k] for k in self.names))]
        n_points = len(combos)
        refused, coverage_check = coverage_precheck(combos, coverage)
        if refused:
            gone = {self.key(r["params"]) for r in refused}
            combos = [p for p in combos if self.key(p) not in gone]
            if not combos:
                raise ValueError(f"every grid point ({n_points}) is below {MIN_COVERAGE_PCT:g} % data coverage; nothing to run")
        return combos, refused, coverage_check

    # 1. every grid point on the full research window (the trials)
    def full_window(self, combos: list[dict[str, Any]]) -> tuple[list[RunOutcome], list[float], list[dict[str, Any]]]:
        capital = self.cfg.capital
        full = self.batch([(p, None, None, None, 1.0) for p in combos])
        sharpes = [_sharpe(o.returns) for o in full]
        grid_results = [{"params": p, "sharpe": s, "return_pct": _total_return(o, capital) * 100,
                         "max_dd_pct": max_drawdown(o.equity, capital)[0], "trades": len(o.trades)}
                        for p, o, s in zip(combos, full, sharpes, strict=True)]
        return full, sharpes, grid_results

    # 2. walk-forward: choose on training data only, trade the next window
    def walk_forward(self, combos: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], pd.Series]:
        timeline, n = self.timeline, len(self.timeline)
        windows = walk_forward_windows(n, self.cfg.folds, self.cfg.train_ratio, "rolling", self.cfg.purge_bars)
        fold_rows, oos_parts = [], []
        for w in windows:
            tr_start, tr_end = timeline[min(w.train_start, n - 1)], timeline[w.train_end]
            te_start = timeline[min(w.test_start, n - 1)]
            te_end = timeline[w.test_end] if w.test_end < n else None
            train = self.batch([(p, tr_start, tr_end, None, 1.0) for p in combos])
            tr_sharpes = [_sharpe(o.returns) for o in train]
            j = int(np.argmax(tr_sharpes))
            test = self.run(combos[j], tr_start, te_end, te_start)
            oos = test.returns[test.returns.index >= te_start]
            oos_parts.append(oos)
            fold_rows.append({"index": w.index, "train_start": tr_start, "train_end": tr_end, "test_start": te_start,
                              "test_end": te_end if te_end is not None else timeline[-1], "params": combos[j],
                              "is_sharpe": tr_sharpes[j], "oos_sharpe": _sharpe(oos)})
        stitched = pd.concat(oos_parts) if oos_parts else pd.Series(dtype=float)
        return fold_rows, stitched

    # 3. the selected parameters: the folds' most common choice (ties -> the latest fold's)
    def select(self, fold_rows: list[dict[str, Any]]) -> tuple:
        counts = Counter(self.key(f["params"]) for f in fold_rows)
        top = max(counts.values())
        return next(self.key(f["params"]) for f in reversed(fold_rows) if counts[self.key(f["params"])] == top)

    # 4. overfitting statistics on the grid
    @staticmethod
    def overfitting(full: list[RunOutcome], best_i: int, n_trials: int, n_combos: int) -> tuple[float, float | None, int]:
        excess = pd.concat({i: o.returns for i, o in enumerate(full)}, axis=1).fillna(0.0) - RF_DAILY
        trial_sr = np.array([sharpe_per_period(excess[i].to_numpy()) for i in excess.columns])
        dsr = deflated_sharpe(excess[best_i].to_numpy(), trial_sr, n_trials=n_trials)["deflated_sharpe"]
        blocks = min(16, (len(excess) // 10) // 2 * 2)
        pbo = pbo_cscv(excess.to_numpy(), n_blocks=blocks)["pbo"] if blocks >= 4 and n_combos >= 4 else None
        return dsr, pbo, blocks

    # 5. robustness of the selected parameters
    def robustness(self, selected: dict[str, Any], sel_out: RunOutcome, sel_sharpe: float,
                   by_key: dict[tuple, tuple[RunOutcome, float]], oos_equity: pd.Series) -> dict[str, Any]:
        capital = self.cfg.capital
        stressed = self.run(selected, None, None, None, cost_mult=COST_STRESS)
        changes = [abs(by_key[self.key(nb)][1] - sel_sharpe) / abs(sel_sharpe) if sel_sharpe else math.inf
                   for nb in _neighbours(self.grid, selected) if self.key(nb) in by_key]  # refused neighbours were not run
        r = sel_out.returns
        parts = np.array_split(np.arange(len(r)), 3)
        return {
            "ret_2x": _total_return(stressed, capital),
            "changes": changes,
            "worst_change": max(changes) if changes else math.nan,
            "sub": [float((1.0 + r.iloc[idx]).prod() - 1.0) for idx in parts if len(idx)],
            "dd_full": abs(max_drawdown(sel_out.equity, capital)[0]),
            "dd_oos": abs(max_drawdown(oos_equity, capital)[0]) if len(oos_equity) else 0.0,
            "bets": _position_periods(sel_out.trades, self.timeline, self.cfg.bet_days),
        }


def _core_checks(cfg: GateConfig, *, oos_sharpe: float, n_folds: int, dsr: float, n_trials: int, pbo: float | None,
                 blocks: int, rob: dict[str, Any], sel_sharpe: float) -> dict[str, Check]:
    sub, dd = rob["sub"], max(rob["dd_full"], rob["dd_oos"])
    positive = sum(x > 0 for x in sub)
    return {
        "oos_sharpe": Check("OOS net Sharpe (walk-forward, stitched)", oos_sharpe, f"≥ {MIN_OOS_SHARPE:g}",
                            oos_sharpe >= MIN_OOS_SHARPE, f"{n_folds} folds"),
        "deflated_sharpe": Check("Deflated Sharpe probability (best grid point)", dsr, f"≥ {MIN_DSR:g}",
                                 dsr >= MIN_DSR, f"{n_trials} trials"),
        "pbo": Check("PBO (CSCV over the grid)", pbo if pbo is not None else math.nan, f"≤ {MAX_PBO:g}",
                     None if pbo is None else pbo <= MAX_PBO, f"{blocks} blocks" if pbo is not None else "too few"),
        "cost_2x": Check("Total return at 2× costs (selected)", rob["ret_2x"] * 100, "> 0 %", rob["ret_2x"] > 0),
        "plateau": Check("Parameter plateau: worst Sharpe change of a one-step neighbour", rob["worst_change"],
                         f"< {MAX_PLATEAU_CHANGE:.0%}", bool(rob["changes"]) and rob["worst_change"] < MAX_PLATEAU_CHANGE,
                         f"selected Sharpe {sel_sharpe:.3f}"),
        "sub_periods": Check("Positive sub-periods (3 equal parts)", positive, f"≥ {MIN_POSITIVE_SUBPERIODS}",
                             positive >= MIN_POSITIVE_SUBPERIODS, ", ".join(f"{x:+.1%}" for x in sub)),
        "max_drawdown": Check("Max drawdown % of capital (full window / OOS)", dd, f"≤ {cfg.dd_limit_pct:g} %",
                              dd <= cfg.dd_limit_pct, f"full {rob['dd_full']:.1f} %, OOS {rob['dd_oos']:.1f} %"),
        "bets": Check("Independent position-periods (selected)", rob["bets"], f"≥ {cfg.min_bets}",
                      rob["bets"] >= cfg.min_bets, f"{cfg.bet_days}-day periods"),
        "stress_replay": Check("Stress replay (QS-RISK-06)", "—", "no sleeve-stop breach", None, "no stress inputs given"),
    }


def _fno_checks(checks: dict[str, Check], cfg: GateConfig, sel_out: RunOutcome, coverage_check: Check | None) -> None:
    """F&O sleeve: "enough bets" makes way for minimum trades, post-regime return and data coverage (in place)."""
    del checks["bets"]
    n_tr = len(sel_out.trades)
    need = int(cfg.min_trades or 0)
    checks["min_trades"] = Check("Trades (selected, full window)", n_tr, f"≥ {need}", n_tr >= need)
    start = cfg.regime_start or REGIME_START
    post_ret, span = _post_regime(sel_out, cfg.capital, start)
    checks["post_regime"] = Check(f"Net return after the F&O regime change ({start})",
                                  post_ret * 100 if post_ret is not None else "—", "> 0 %",
                                  None if post_ret is None else post_ret > 0, span)
    checks["data_coverage"] = coverage_check or Check("Data coverage of the grid's option legs (pre-check)", "—",
                                                      f"≥ {MIN_COVERAGE_PCT:g} % per grid point", None,
                                                      "no coverage inputs given")


def _stress_check(stress: Any, selected: dict[str, Any], sel_out: RunOutcome, timeline: pd.DatetimeIndex,
                  capital: float) -> tuple[Any, Check]:
    from .stress import stress_replay

    report = stress_replay(stress.shock_run, selected, sel_out, timeline, capital=capital,
                           sleeve_stop_pct=stress.sleeve_stop_pct, gaps=stress.gaps)
    return report, Check("Stress replay (QS-RISK-06)", report.worst_dd_pct, f"no scenario DD > {stress.sleeve_stop_pct:g} %",
                         report.passed, f"{len(report.scenarios)} scenarios; {report.note}")


def run_gate(
    run: Runner,
    grid: dict[str, list],
    timeline: Iterable[pd.Timestamp],
    *,
    config: GateConfig,
    run_many: Callable[[list[tuple]], list[RunOutcome]] | None = None,
    stress: Any = None,
    coverage: CoverageInputs | None = None,
) -> GateReport:
    """``run_many`` evaluates a batch of ``(params, start, end, trade_start, cost_mult)`` calls (e.g. in a process
    pool, in order); by default the calls go to ``run`` one by one. ``stress`` (``research.stress.StressInputs``) turns
    on check 9; without it the check is not testable."""
    cfg = config
    g = _Gate(run, grid, pd.DatetimeIndex(sorted(timeline)), cfg, run_many)
    combos, refused, coverage_check = g.grid_points(coverage)
    full, sharpes, grid_results = g.full_window(combos)
    by_key = {g.key(p): (o, s) for p, o, s in zip(combos, full, sharpes, strict=True)}
    best_i = int(np.argmax(sharpes))

    fold_rows, stitched = g.walk_forward(combos)
    oos_sharpe = _sharpe(stitched)
    oos_equity = cfg.capital * (1.0 + stitched).cumprod()

    sel_key = g.select(fold_rows)
    selected = dict(zip(g.names, sel_key, strict=True))
    sel_out, sel_sharpe = by_key[sel_key]

    n_trials = len(combos) + int(cfg.prior_trials)
    dsr, pbo, blocks = g.overfitting(full, best_i, n_trials, len(combos))
    rob = g.robustness(selected, sel_out, sel_sharpe, by_key, oos_equity)

    checks = _core_checks(cfg, oos_sharpe=oos_sharpe, n_folds=len(fold_rows), dsr=dsr, n_trials=n_trials, pbo=pbo,
                          blocks=blocks, rob=rob, sel_sharpe=sel_sharpe)
    if cfg.sleeve == "fno":
        _fno_checks(checks, cfg, sel_out, coverage_check)
    stress_report = None
    if stress is not None:
        stress_report, checks["stress_replay"] = _stress_check(stress, selected, sel_out, g.timeline, cfg.capital)
    best_full = {"params": combos[best_i], "sharpe": sharpes[best_i]}
    return GateReport(checks, _verdict(checks), n_trials, selected, best_full, grid_results, fold_rows, stitched,
                      stress_report, refused)
