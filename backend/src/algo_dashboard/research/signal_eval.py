"""Signal evaluation (QS-SIG-02..04) and the enforced research path (QS-SIG-05..07).

Accepts any forecast frame (dates × symbols); never names a signal or strategy (D7).

- **Rank IC**: per date, the Spearman correlation across symbols between the forecast at *t* and the return from
  the close of *t* to the close of *t + horizon* (basis ``close_to_close``), or from the open of *t + 1* to the close
  of *t + horizon* (basis ``next_open_to_close``: a position opened at the next open, e.g. intraday). The t-stat uses every ``horizon``-th date only, because returns over
  overlapping windows are not independent.
- **Decay**: mean IC of the forecast at *t* against the one-day return *k* days later, k = 0..n−1. Half-life = the
  first k at which it is at most half of k = 0 (censored at n when it never is).
- **Quantile spread**: on every ``horizon``-th date, mean forward return of the top quantile minus the bottom one.
- **Turnover**: share of each extreme quantile's names replaced at each rebalance (mean of the two legs).
- **Net spread**: spread − 2 × traded share × round-trip cost; the traded share is the turnover for positions held
  from the close, and 1 for the ``next_open_to_close`` basis (opened and closed every period). The cost comes from
  ``backtest/costs.py``.
- **Overlap**: mean per-date rank correlation with another forecast.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, fields
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

from ..backtest.costs import CostModel
from ..types import ProductType, Segment
from . import signals as sg
from .holdout import Holdout
from .ledger import ResearchLedger
from .register import SignalRegister

CNC = ProductType.CNC
NSE_EQ = Segment.NSE_EQ

# Requirements §6.1 (pre-registered; changing one is a ledger event).
MIN_T_STAT = 3.0
MIN_FOLDS_SAME_SIGN = 0.6
MAX_OVERLAP = 0.7


RETURN_BASES = sg.RETURN_BASES


def forward_returns(close: pd.DataFrame, horizon: int, basis: str = "close_to_close",
                    open_: pd.DataFrame | None = None) -> pd.DataFrame:
    """Return earned by a forecast made at the close of *t* and held ``horizon`` sessions on the given basis."""
    if basis == "close_to_close":
        return close.shift(-horizon) / close - 1.0
    if basis == "next_open_to_close":
        if open_ is None:
            raise ValueError("the next_open_to_close basis needs the open prices")
        return close.shift(-horizon) / open_.reindex_like(close).shift(-1) - 1.0
    raise ValueError(f"returns basis must be one of {RETURN_BASES}")


def _row_spearman(a: pd.DataFrame, b: pd.DataFrame, min_names: int) -> pd.Series:
    a, b = a.align(b, join="inner")
    both = a.notna() & b.notna()
    ra = a.where(both).rank(axis=1)
    rb = b.where(both).rank(axis=1)
    ra = ra.sub(ra.mean(axis=1), axis=0)
    rb = rb.sub(rb.mean(axis=1), axis=0)
    num = (ra * rb).sum(axis=1)
    den = np.sqrt((ra**2).sum(axis=1) * (rb**2).sum(axis=1))
    out = num / den.replace(0.0, np.nan)
    out[both.sum(axis=1) < min_names] = np.nan
    return out.dropna()


def rank_ic(signal: pd.DataFrame, fwd: pd.DataFrame, min_names: int = 5) -> pd.Series:
    """Per-date rank IC on dates with at least ``min_names`` symbols carrying both values."""
    return _row_spearman(signal, fwd, min_names)


def ic_stats(ic: pd.Series, horizon: int) -> dict:
    sample = ic.dropna().iloc[::horizon]
    n = len(sample)
    mean = float(sample.mean()) if n else math.nan
    sd = float(sample.std(ddof=1)) if n > 1 else math.nan
    if n < 2 or math.isnan(sd):
        t = math.nan
    elif sd > 0:
        t = mean / (sd / math.sqrt(n))
    else:  # identical IC every period: infinitely significant unless it is 0
        t = math.copysign(math.inf, mean) if mean else math.nan
    return {"n": n, "mean": mean, "std": sd, "t_stat": t, "sample": sample}


def _buckets(signal: pd.DataFrame, quantiles: int) -> pd.DataFrame:
    return np.ceil(signal.rank(axis=1, method="first", pct=True) * quantiles)


def _rebalance_dates(signal: pd.DataFrame, quantiles: int, horizon: int, min_names: int) -> pd.DatetimeIndex:
    ok = signal.notna().sum(axis=1) >= max(min_names, quantiles)
    return signal.index[ok.to_numpy()][::horizon]


def quantile_turnover(signal: pd.DataFrame, quantiles: int = 5, horizon: int = 1, min_names: int = 5) -> pd.Series:
    dates = _rebalance_dates(signal, quantiles, horizon, min_names)
    b = _buckets(signal.loc[dates], quantiles)
    out, prev = {}, None
    for d in dates:
        row = b.loc[d]
        legs = (set(row.index[row == quantiles]), set(row.index[row == 1]))
        if prev is not None:
            out[d] = float(np.mean([1 - len(now & before) / len(now) for now, before in zip(legs, prev, strict=True)
                                    if now]))
        prev = legs
    return pd.Series(out, dtype=float)


def quantile_spread(signal: pd.DataFrame, fwd: pd.DataFrame, quantiles: int = 5, horizon: int = 1,
                    min_names: int = 5) -> pd.Series:
    dates = _rebalance_dates(signal, quantiles, horizon, min_names)
    b = _buckets(signal.loc[dates], quantiles)
    f = fwd.reindex(index=dates, columns=signal.columns)
    top = f.where(b == quantiles).mean(axis=1)
    bottom = f.where(b == 1).mean(axis=1)
    return (top - bottom).dropna()


def round_trip_cost(cost_model: CostModel, price: float = 1000.0, quantity: int = 100,
                    product: str = "CNC") -> Decimal:
    """Cost of buying and then selling a position (delivery ``CNC`` or ``INTRADAY``), as a fraction of its value,
    slippage included."""
    prod = ProductType(product)
    buy = sum(cost_model.fill_cost_decimal(price, quantity, "BUY", prod, NSE_EQ, "EQUITY").values())
    sell = sum(cost_model.fill_cost_decimal(price, quantity, "SELL", prod, NSE_EQ, "EQUITY").values())
    notional = Decimal(str(price)) * quantity
    return (buy + sell) / notional + 2 * Decimal(str(cost_model.slippage_pct))


def overlap(new: pd.DataFrame, others: dict[str, pd.DataFrame], min_names: int = 5) -> dict[str, float]:
    return {name: float(_row_spearman(new, frame, min_names).mean()) for name, frame in others.items()}


@dataclass
class SignalReport:
    horizon: int
    window_start: pd.Timestamp
    window_end: pd.Timestamp
    ic: pd.Series
    ic_mean: float
    ic_std: float
    t_stat: float
    n_ic: int
    decay: list[float]
    half_life: float
    half_life_censored: bool
    fold_means: list[float]
    folds_same_sign: float
    quantile_spread: float
    turnover: float
    cost: float | None
    net_spread: float | None
    coverage: float
    size_exposure: float | None = None
    group_exposure: dict[str, float] = field(default_factory=dict)
    returns: str = "close_to_close"
    product: str = "CNC"

    def to_markdown(self) -> str:
        def f(x, nd=4):
            return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{nd}f}"

        hl = f"≥ {self.half_life:g}" if self.half_life_censored else f(self.half_life, 0)
        basis = "close → close" if self.returns == "close_to_close" else "next open → close"
        lines = [
            f"- Window: {self.window_start.date()} → {self.window_end.date()}, horizon {self.horizon} trading days",
            f"- Returns measured {basis}; costs: {self.product} round trip",
            (f"- Rank IC: mean {f(self.ic_mean)}, sd {f(self.ic_std)}, t-stat {f(self.t_stat, 2)} "
             f"over {self.n_ic} non-overlapping periods"),
            (f"- Walk-forward folds with the overall IC sign: {f(self.folds_same_sign, 2)} "
             f"(fold means {', '.join(f(m) for m in self.fold_means)})"),
            f"- IC decay (k = 0..{len(self.decay) - 1}): {', '.join(f(d, 3) for d in self.decay)}; half-life {hl} days",
            (f"- Quantile spread per period: gross {f(self.quantile_spread)}, turnover {f(self.turnover, 3)}, "
             f"round-trip cost {f(self.cost)}, net {f(self.net_spread)}"),
            f"- Coverage: {f(self.coverage, 3)}",
        ]
        if self.size_exposure is not None:
            lines.append(f"- Size exposure (rank correlation with size): {f(self.size_exposure, 3)}")
        if self.group_exposure:
            lines.append("- Mean forecast by group: " + ", ".join(f"{g} {f(v, 3)}" for g, v in
                                                                 sorted(self.group_exposure.items())))
        return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class EvalOptions:
    """How `evaluate` measures a forecast (the data it measures against are `evaluate`'s own arguments)."""

    quantiles: int = 5
    decay_horizons: int = 20
    folds: int = 5
    min_names: int = 5
    returns: str = "close_to_close"
    cost: Decimal | None = None


def _align(signal: pd.DataFrame, close: pd.DataFrame, universe: pd.DataFrame | None
           ) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(signal, close, membership) on the close's dates and the symbols both have; outside the universe -> NaN."""
    signal = signal.reindex(index=close.index, columns=signal.columns.intersection(close.columns))
    close = close[signal.columns]
    if universe is None:
        return signal, close, close.notna()
    member = universe.reindex(index=signal.index, columns=signal.columns).fillna(False).astype(bool)
    return signal.where(member), close, member


def _decay(signal: pd.DataFrame, one_day: pd.DataFrame, n_decay: int, min_names: int
           ) -> tuple[list[float], float, bool]:
    """(IC decay over k = 0..n-1, half-life, censored)."""
    decay = [float(rank_ic(signal, one_day.shift(-k), min_names).mean()) for k in range(n_decay)]
    if not (decay and decay[0] > 0):
        return decay, math.nan, False
    below = [k for k in range(1, len(decay)) if decay[k] <= decay[0] / 2]
    return (decay, float(below[0]), False) if below else (decay, float(len(decay)), True)


def _fold_consistency(st: dict, folds: int) -> tuple[list[float], float]:
    """(per-fold mean IC, share of folds with the overall IC sign)."""
    chunks = [c for c in np.array_split(st["sample"].to_numpy(), folds) if len(c)] if st["n"] else []
    fold_means = [float(c.mean()) for c in chunks]
    sign = np.sign(st["mean"]) if st["n"] else 0.0
    same = float(np.mean([np.sign(m) == sign and sign != 0 for m in fold_means])) if fold_means else math.nan
    return fold_means, same


def _spread_and_turnover(signal: pd.DataFrame, fwd: pd.DataFrame, horizon: int, opts: EvalOptions
                         ) -> tuple[float, float, float | None]:
    """(gross quantile spread, turnover, net spread after costs or None without a cost)."""
    spread = quantile_spread(signal, fwd, opts.quantiles, horizon, opts.min_names)
    turn = quantile_turnover(signal, opts.quantiles, horizon, opts.min_names)
    gross = float(spread.mean()) if len(spread) else math.nan
    turnover = float(turn.mean()) if len(turn) else 0.0
    # Held from the close (close_to_close): only replaced names trade. Opened at the next open and closed by the
    # horizon's close (next_open_to_close): every name is bought and sold every period, so the traded share is 1.
    traded = 1.0 if opts.returns == "next_open_to_close" else turnover
    net = None if opts.cost is None else gross - 2 * traded * float(opts.cost)
    return gross, turnover, net


def _exposures(signal: pd.DataFrame, size: pd.DataFrame | None, groups: pd.Series | None, min_names: int
               ) -> tuple[float | None, dict[str, float]]:
    size_exp = float(rank_ic(signal, size, min_names).mean()) if size is not None else None
    if groups is None:
        return size_exp, {}
    stacked = signal.stack()
    by = stacked.index.get_level_values(1).map(groups)
    return size_exp, {str(g): float(v) for g, v in stacked.groupby(by).mean().items()}


def evaluate(
    signal: pd.DataFrame,
    close: pd.DataFrame,
    *,
    horizon: int,
    universe: pd.DataFrame | None = None,
    size: pd.DataFrame | None = None,
    groups: pd.Series | None = None,
    open_: pd.DataFrame | None = None,
    options: EvalOptions | None = None,
) -> SignalReport:
    opts = options or EvalOptions()
    signal, close, member = _align(signal, close, universe)
    if open_ is not None:
        open_ = open_.reindex(index=close.index, columns=close.columns)
    fwd = forward_returns(close, horizon, opts.returns, open_)
    ic = rank_ic(signal, fwd, opts.min_names)
    st = ic_stats(ic, horizon)

    one_day = forward_returns(close, 1, opts.returns, open_)
    # At least one lag past the holding period, so "half-life ≥ horizon" is decided, not cut off by the window.
    decay, half_life, censored = _decay(signal, one_day, max(opts.decay_horizons, horizon + 1), opts.min_names)
    fold_means, same = _fold_consistency(st, opts.folds)
    gross, turnover, net = _spread_and_turnover(signal, fwd, horizon, opts)

    denom = member.sum(axis=1)
    cov = (signal.notna().sum(axis=1) / denom.replace(0, np.nan)).dropna()
    size_exp, group_exp = _exposures(signal, size, groups, opts.min_names)

    valid = signal.dropna(how="all").index
    return SignalReport(
        horizon=horizon,
        window_start=valid.min() if len(valid) else close.index.min(),
        window_end=valid.max() if len(valid) else close.index.max(),
        ic=ic, ic_mean=st["mean"], ic_std=st["std"], t_stat=st["t_stat"], n_ic=st["n"],
        decay=decay, half_life=half_life, half_life_censored=censored,
        fold_means=fold_means, folds_same_sign=same,
        quantile_spread=gross, turnover=turnover, cost=None if opts.cost is None else float(opts.cost), net_spread=net,
        coverage=float(cov.mean()) if len(cov) else math.nan,
        size_exposure=size_exp, group_exposure=group_exp, returns=opts.returns,
    )


@dataclass
class Verdict:
    passed: bool
    failures: list[str]


def verdict(report: SignalReport, overlaps: dict[str, float]) -> Verdict:
    """Requirements §6.1 (the written rationale is enforced by ``SignalSpec``)."""
    fails = []

    def need(ok: bool, msg: str) -> None:
        if not ok:
            fails.append(msg)

    need(report.ic_mean > 0, f"mean rank IC {report.ic_mean:.4f} is not > 0")
    need(report.t_stat >= MIN_T_STAT, f"IC t-stat {report.t_stat:.2f} < {MIN_T_STAT:g}")
    need(report.folds_same_sign >= MIN_FOLDS_SAME_SIGN,
         f"IC has the same sign in {report.folds_same_sign:.0%} of folds (< {MIN_FOLDS_SAME_SIGN:.0%})")
    need(report.half_life >= report.horizon,
         f"IC half-life {report.half_life:g} days < holding period {report.horizon}")
    need(report.net_spread is not None and report.net_spread > 0,
         "net quantile spread not positive after costs" if report.net_spread is not None else "no cost given")
    for name, corr in sorted(overlaps.items()):
        need(not corr >= MAX_OVERLAP, f"correlation {corr:.2f} with accepted signal {name} ≥ {MAX_OVERLAP:g}")
    return Verdict(passed=not fails, failures=fails)


@dataclass
class SignalTestResult:
    report: SignalReport
    verdict: Verdict
    overlaps: dict[str, float]
    report_path: Path


@dataclass(frozen=True)
class SignalTestContext:
    """Where a signal test reads and records: the ledger, the accepted-signal register, the hold-out, the reports."""

    ledger: ResearchLedger
    register: SignalRegister
    holdout: Holdout
    reports_dir: str | Path


_OPTION_KEYS = frozenset(f.name for f in fields(EvalOptions)) - {"returns", "cost"}  # returns/cost come from the spec


def _overlaps(spec: sg.SignalSpec, forecast: pd.DataFrame, register: SignalRegister, forecast_of
              ) -> tuple[dict[str, float], list[str]]:
    """(rank correlation with every accepted signal, failures for accepted signals that are not registered)."""
    overlaps: dict[str, float] = {}
    unchecked: list[str] = []
    for entry in register.accepted():
        if entry["id"] == spec.id:
            continue
        cls = sg.get(entry["id"])
        if cls is None or cls.spec.version != entry["version"]:
            unchecked.append(f"accepted signal {entry['id']} v{entry['version']} is not registered: overlap unchecked")
            continue
        overlaps[entry["id"]] = overlap(forecast, {entry["id"]: forecast_of(cls())})[entry["id"]]
    return overlaps, unchecked


def _write_report(path: Path, title: str, spec: sg.SignalSpec, report: SignalReport, overlaps: dict[str, float],
                  v: Verdict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = [title, "", f"Rationale: {spec.rationale}", "", report.to_markdown(), "## Overlap with accepted signals", ""]
    body += [f"- {k}: {c:.3f}" for k, c in sorted(overlaps.items())] or ["- none accepted yet"]
    body += ["", f"## Verdict (requirements §6.1): {'PASS' if v.passed else 'FAIL'}", ""]
    body += [f"- {msg}" for msg in v.failures]
    path.write_text("\n".join(body) + "\n", encoding="utf-8")


def _ledger_config(spec: sg.SignalSpec, params: dict | None, evaluate_kwargs: dict) -> dict:
    """The run's configuration as the ledger hashes it: built from the caller's own keyword arguments, so the hash of
    every earlier kind of run stays the same."""
    return {"signal": spec.id, "version": spec.version, "horizon": spec.horizon, "params": params or {},
            # only when not the default, so the configuration hash of every earlier run stays the same
            **({"returns": spec.returns} if spec.returns != "close_to_close" else {}),
            **({"product": spec.product} if spec.product != "CNC" else {}),
            "evaluate": {k: (val if isinstance(val, int | float | str | bool) else type(val).__name__)
                         for k, val in sorted(evaluate_kwargs.items())}}


def run_signal_test(
    signal: sg.Signal,
    panel: sg.Panel,
    *,
    prereg: str,
    ctx: SignalTestContext,
    final: bool = False,
    params: dict | None = None,
    what_changed: str = "",
    cost: Decimal | None = None,
    **evaluate_kwargs,
) -> SignalTestResult:
    """The one way a signal is tested: research runs never see the hold-out, the final run happens once per
    prereg, overlap is checked against every accepted signal, and every run lands in the ledger.

    ``evaluate_kwargs``: `EvalOptions` fields (quantiles, decay_horizons, folds, min_names) and `evaluate`'s data
    arguments (universe, size, groups)."""
    spec, ledger = signal.spec, ctx.ledger
    data = ctx.holdout.final_view(panel, ledger, prereg) if final else ctx.holdout.research_view(panel)
    cut = pd.Timestamp(ctx.holdout.start)

    def forecast_of(sig: sg.Signal) -> pd.DataFrame:
        out = sig.compute(data)
        sg.validate_forecast(sig.spec, out, data)
        return out[out.index >= cut] if final else out

    def window(frame: pd.DataFrame | None) -> pd.DataFrame | None:
        return frame[frame.index >= cut] if final and frame is not None else frame

    forecast = forecast_of(signal)
    cost = round_trip_cost(CostModel(), product=spec.product) if cost is None else cost
    opts = {k: v for k, v in evaluate_kwargs.items() if k in _OPTION_KEYS}
    frames = {k: v for k, v in evaluate_kwargs.items() if k not in _OPTION_KEYS}
    report = evaluate(forecast, window(data["close"]), horizon=spec.horizon, open_=window(data.get("open")),
                      options=EvalOptions(cost=cost, returns=spec.returns, **opts), **frames)
    report.product = spec.product

    overlaps, unchecked = _overlaps(spec, forecast, ctx.register, forecast_of)
    v = verdict(report, overlaps)
    if unchecked:
        v = Verdict(passed=False, failures=v.failures + unchecked)

    run = "final" if final else "research"
    n = len(ledger.rows(prereg)) + 1
    path = Path(ctx.reports_dir) / f"{prereg}-{n:03d}-{spec.id}-v{spec.version}-{run}.md"
    _write_report(path, f"# {prereg} run {n}: {spec.id} v{spec.version} ({run})", spec, report, overlaps, v)

    span = f"{report.window_start.date()}..{report.window_end.date()}"
    result = f"IC {report.ic_mean:.4f} t {report.t_stat:.2f}, net spread {report.net_spread:.4f}; report {path.name}"
    ledger.record(prereg, _ledger_config(spec, params, evaluate_kwargs), what_changed or f"{run} run", span, result,
                  "pass" if v.passed else "fail", final=final)
    return SignalTestResult(report, v, overlaps, path)
