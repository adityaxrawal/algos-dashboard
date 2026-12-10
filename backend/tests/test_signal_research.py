"""M18 / QS-SIG-01..07 — signal research workflow: contract, evaluation, overlap, costs, ledger, register, hold-out."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.clock import UTC, ReplayClock
from algo_dashboard.research import signal_eval as ev
from algo_dashboard.research import signals as sg
from algo_dashboard.research.holdout import Holdout, HoldoutError
from algo_dashboard.research.ledger import ResearchLedger
from algo_dashboard.research.register import SignalRegister

sg.discover()
REGISTERED = sg.ids()


# --- toy data -----------------------------------------------------------------------------------------------------

def _toy():
    """4 symbols, 4 dates. Signals are ranks 1..4; next-day returns are chosen so each date's Spearman IC is known."""
    days = pd.bdate_range("2025-01-01", periods=4)
    rets = {  # return from day i to day i+1, per symbol A, B, C, D
        0: [0.01, 0.03, 0.02, 0.04],  # ranks 1 3 2 4 vs signal 1 2 3 4 -> sum d^2 = 2  -> IC 0.8
        1: [0.01, 0.02, 0.03, 0.04],  # ranks 1 2 3 4 vs signal 4 3 2 1 -> sum d^2 = 20 -> IC -1.0
        2: [0.02, 0.01, 0.04, 0.03],  # ranks 2 1 4 3 vs signal 1 2 3 4 -> sum d^2 = 4  -> IC 0.6
    }
    close = [[100.0] * 4]
    for i in range(3):
        close.append([c * (1 + r) for c, r in zip(close[-1], rets[i], strict=True)])
    close = pd.DataFrame(close, index=days, columns=list("ABCD"))
    signal = pd.DataFrame([[1, 2, 3, 4], [4, 3, 2, 1], [1, 2, 3, 4], [1, 2, 3, 4]], index=days, columns=list("ABCD"),
                          dtype=float)
    return close, signal


def _panel(seed: int = 0, n_days: int = 400, n_sym: int = 40) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2023-01-02", periods=n_days)
    syms = [f"S{i:02d}" for i in range(n_sym)]
    close = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.02, (n_days, n_sym)), axis=0)), index=days, columns=syms)
    vol = pd.DataFrame(rng.integers(1_000, 100_000, (n_days, n_sym)).astype(float), index=days, columns=syms)
    # Open somewhere between yesterday's close and today's close; high/low bracket both (every signal field present).
    prev = close.shift(1).fillna(close)
    open_ = prev + (close - prev) * rng.uniform(0, 1, (n_days, n_sym))
    high = np.maximum(open_, close) * (1 + rng.uniform(0, 0.01, (n_days, n_sym)))
    low = np.minimum(open_, close) * (1 - rng.uniform(0, 0.01, (n_days, n_sym)))
    return {"open": open_, "high": high, "low": low, "close": close, "volume": vol}


class _Perfect(sg.Signal):
    """Knows tomorrow's return: a deliberately cheating signal (for the lookahead check and for a strong IC)."""

    spec = sg.SignalSpec(id="test-perfect", version=1, horizon=1, kind="score", rationale="test only: peeks ahead")

    def compute(self, panel):
        fwd = panel["close"].shift(-1) / panel["close"] - 1
        return fwd.rank(axis=1, pct=True) * 2 - 1


class _Mom(sg.Signal):
    spec = sg.SignalSpec(id="test-mom", version=1, horizon=5, kind="score", rationale="test only: 20-day momentum")

    def compute(self, panel):
        mom = panel["close"] / panel["close"].shift(20) - 1
        return mom.rank(axis=1, pct=True) * 2 - 1


# --- QS-SIG-01: contract + lookahead ------------------------------------------------------------------------------

def test_spec_is_validated():
    with pytest.raises(ValueError):
        sg.SignalSpec(id="Bad Id", version=1, horizon=5, kind="score", rationale="x")
    with pytest.raises(ValueError):
        sg.SignalSpec(id="ok", version=1, horizon=0, kind="score", rationale="x")
    with pytest.raises(ValueError):
        sg.SignalSpec(id="ok", version=1, horizon=5, kind="zscore", rationale="x")
    with pytest.raises(ValueError):
        sg.SignalSpec(id="ok", version=1, horizon=5, kind="score", rationale=" ")


def test_spec_declares_return_basis_and_product():
    spec = sg.SignalSpec(id="ok", version=1, horizon=1, kind="score", rationale="x")
    assert (spec.returns, spec.product) == ("close_to_close", "CNC")  # defaults: the delivery case
    spec = sg.SignalSpec(id="ok", version=1, horizon=1, kind="score", rationale="x",
                         returns="next_open_to_close", product="INTRADAY")
    assert (spec.returns, spec.product) == ("next_open_to_close", "INTRADAY")
    with pytest.raises(ValueError, match="returns"):
        sg.SignalSpec(id="ok", version=1, horizon=1, kind="score", rationale="x", returns="open_to_open")
    with pytest.raises(ValueError, match="product"):
        sg.SignalSpec(id="ok", version=1, horizon=1, kind="score", rationale="x", product="MARGIN")


def test_forecast_outside_its_scale_is_rejected():
    panel = _panel(n_days=30, n_sym=5)
    bad = panel["close"] / 100  # around 1.0, some above 1
    with pytest.raises(ValueError, match="outside"):
        sg.validate_forecast(_Mom.spec, bad, panel)
    with pytest.raises(ValueError, match="symbols"):
        sg.validate_forecast(_Mom.spec, bad.assign(EXTRA=0.0).clip(-1, 1), panel)


def test_lookahead_check_catches_a_signal_that_peeks():
    panel = _panel(n_days=80, n_sym=10)
    assert sg.lookahead_violations(_Mom(), panel, cut=60) == 0
    assert sg.lookahead_violations(_Perfect(), panel, cut=60) > 0


@pytest.mark.parametrize("sid", REGISTERED)
def test_every_registered_signal_meets_the_contract(sid):
    cls = sg.get(sid)
    panel = _panel(seed=3, n_days=320, n_sym=12)
    out = cls().compute(panel)
    sg.validate_forecast(cls.spec, out, panel)
    assert out.notna().to_numpy().sum() > 0, "a signal must produce values on the contract data"
    assert sg.lookahead_violations(cls(), panel, cut=290) == 0
    pd.testing.assert_frame_equal(out, cls().compute(panel))  # deterministic


def test_at_least_one_signal_is_registered():
    assert REGISTERED, "strategies/_shared/signals must register at least the reference signal"


# --- QS-SIG-02: evaluation report ---------------------------------------------------------------------------------

def test_rank_ic_reproduces_the_hand_computed_values():
    close, signal = _toy()
    ic = ev.rank_ic(signal, ev.forward_returns(close, 1), min_names=4)
    assert ic.round(10).tolist() == [0.8, -1.0, 0.6]
    stats = ev.ic_stats(ic, horizon=1)
    mean = (0.8 - 1.0 + 0.6) / 3
    sd = np.sqrt(((0.8 - mean) ** 2 + (-1.0 - mean) ** 2 + (0.6 - mean) ** 2) / 2)
    assert stats["n"] == 3 and stats["mean"] == pytest.approx(mean)
    assert stats["t_stat"] == pytest.approx(mean / (sd / np.sqrt(3)))  # 0.2341


def test_ic_t_stat_uses_non_overlapping_periods():
    ic = pd.Series(np.linspace(-0.1, 0.3, 20), index=pd.bdate_range("2025-01-01", periods=20))
    assert ev.ic_stats(ic, horizon=5)["n"] == 4  # every 5th date: overlapping 5-day returns are not independent


def test_report_on_a_perfect_signal_and_on_noise():
    panel = _panel(seed=1)
    perfect = ev.evaluate(_Perfect().compute(panel), panel["close"], horizon=1, options=ev.EvalOptions(decay_horizons=5, folds=4))
    assert perfect.ic_mean > 0.95 and perfect.t_stat > 50 and perfect.folds_same_sign == 1.0
    assert perfect.quantile_spread > 0 and perfect.coverage == pytest.approx(1.0, abs=0.01)
    assert perfect.decay[0] > 0.95 and abs(perfect.decay[1]) < 0.2 and perfect.half_life == 1

    rng = np.random.default_rng(9)
    noise = pd.DataFrame(rng.uniform(-1, 1, panel["close"].shape), index=panel["close"].index,
                         columns=panel["close"].columns)
    rep = ev.evaluate(noise, panel["close"], horizon=1, options=ev.EvalOptions(decay_horizons=5, folds=4))
    assert abs(rep.t_stat) < 3 and abs(rep.ic_mean) < 0.05


def test_decay_is_measured_past_the_holding_period():
    # A persistent edge: each symbol has a fixed drift and the signal ranks the drifts, so IC never halves.
    rng = np.random.default_rng(11)
    days = pd.bdate_range("2023-01-02", periods=300)
    drift = np.linspace(-0.004, 0.004, 30)
    close = pd.DataFrame(100 * np.exp(np.cumsum(drift + rng.normal(0, 0.01, (300, 30)), axis=0)), index=days)
    sig = pd.DataFrame(np.tile(np.linspace(-1, 1, 30), (300, 1)), index=days, columns=close.columns)
    rep = ev.evaluate(sig, close, horizon=21, options=ev.EvalOptions(decay_horizons=20, folds=2, cost=Decimal("0.003")))
    assert len(rep.decay) >= 22 and rep.half_life_censored and rep.half_life >= 21
    assert not any("half-life" in f for f in ev.verdict(rep, {}).failures)


def test_turnover_is_the_share_of_quantile_names_replaced():
    days = pd.bdate_range("2025-01-01", periods=3)
    cols = [f"S{i}" for i in range(10)]
    a = list(range(10))
    b = [1, 0, 2, 3, 4, 5, 6, 7, 9, 8]  # swaps inside the bottom and inside the top: same quantile sets
    c = list(reversed(a))  # everything flips
    sig = pd.DataFrame([a, b, c], index=days, columns=cols, dtype=float)
    assert ev.quantile_turnover(sig, quantiles=5, horizon=1).tolist() == [0.0, 1.0]


def test_universe_mask_limits_names_and_coverage():
    panel = _panel(seed=2, n_days=60, n_sym=20)
    sig = _Mom().compute(panel)
    mask = pd.DataFrame(True, index=sig.index, columns=sig.columns)
    mask.iloc[:, 10:] = False
    rep = ev.evaluate(sig, panel["close"], horizon=5, universe=mask, options=ev.EvalOptions(decay_horizons=3, folds=2))
    full = ev.evaluate(sig.iloc[:, :10], panel["close"].iloc[:, :10], horizon=5, options=ev.EvalOptions(decay_horizons=3, folds=2))
    assert rep.ic_mean == pytest.approx(full.ic_mean)


def test_exposures_by_group_and_size():
    panel = _panel(seed=4, n_days=60, n_sym=20)
    size = panel["close"] * panel["volume"]
    sig = size.rank(axis=1, pct=True) * 2 - 1  # a pure size bet
    groups = pd.Series({s: ("bank" if i < 10 else "it") for i, s in enumerate(sig.columns)})
    rep = ev.evaluate(sig, panel["close"], horizon=1, size=size, groups=groups, options=ev.EvalOptions(decay_horizons=2, folds=2))
    assert rep.size_exposure == pytest.approx(1.0)
    assert set(rep.group_exposure) == {"bank", "it"}


# --- QS-SIG-04: cost-aware ----------------------------------------------------------------------------------------

def test_round_trip_cost_comes_from_the_cost_model():
    cm = CostModel()
    rt = ev.round_trip_cost(cm)
    buy = sum(cm.fill_cost_decimal(1000.0, 100, "BUY", ev.CNC, ev.NSE_EQ, "EQUITY").values())
    sell = sum(cm.fill_cost_decimal(1000.0, 100, "SELL", ev.CNC, ev.NSE_EQ, "EQUITY").values())
    expected = (buy + sell) / Decimal(100_000) + 2 * Decimal(str(cm.slippage_pct))
    assert isinstance(rt, Decimal) and rt == expected
    assert Decimal("0.002") < rt < Decimal("0.005")  # ~0.1 % STT each side + 5 bps slippage each side + small fees


def test_intraday_round_trip_uses_intraday_charges():
    cm = CostModel()
    rt = ev.round_trip_cost(cm, product="INTRADAY")
    buy = sum(cm.fill_cost_decimal(1000.0, 100, "BUY", ev.ProductType.INTRADAY, ev.NSE_EQ, "EQUITY").values())
    sell = sum(cm.fill_cost_decimal(1000.0, 100, "SELL", ev.ProductType.INTRADAY, ev.NSE_EQ, "EQUITY").values())
    assert rt == (buy + sell) / Decimal(100_000) + 2 * Decimal(str(cm.slippage_pct))
    assert rt < ev.round_trip_cost(cm)  # no delivery STT/stamp/DP


def _intraday_peek(panel, k: int = 1):
    """Forecast = rank of the open-to-close return k sessions ahead (cheats on purpose, for the evaluator)."""
    oc = panel["close"] / panel["open"] - 1
    return oc.shift(-k).rank(axis=1, pct=True) * 2 - 1


def test_next_open_to_close_basis_measures_the_next_session_intraday_return():
    panel = _panel(seed=4, n_days=120, n_sym=20)
    sig = _intraday_peek(panel)
    intraday = ev.evaluate(sig, panel["close"], horizon=1, open_=panel["open"], options=ev.EvalOptions(decay_horizons=3, folds=2, returns="next_open_to_close"))
    assert intraday.ic_mean == pytest.approx(1.0)
    assert intraday.decay[0] == pytest.approx(1.0)  # decay uses the same basis, k sessions ahead
    assert abs(intraday.decay[1]) < 0.3
    c2c = ev.evaluate(sig, panel["close"], horizon=1, options=ev.EvalOptions(decay_horizons=3, folds=2))
    assert c2c.ic_mean < 0.95  # close-to-close includes the overnight gap: not the same measurement
    with pytest.raises(ValueError, match="open"):
        ev.evaluate(sig, panel["close"], horizon=1, options=ev.EvalOptions(returns="next_open_to_close"))


def test_next_open_to_close_basis_pays_a_full_round_trip_every_period():
    """A position opened at the next open and closed by the close is traded in and out every period, whatever the
    quantile turnover: both legs pay a whole round trip each time."""
    panel = _panel(seed=8, n_days=120, n_sym=20)
    sig = _Mom().compute(panel)  # slow-moving: quantile turnover far below 1
    rep = ev.evaluate(sig, panel["close"], horizon=1, open_=panel["open"], options=ev.EvalOptions(decay_horizons=2, folds=2, returns="next_open_to_close", cost=Decimal("0.002")))
    assert rep.turnover < 0.5
    assert rep.net_spread == pytest.approx(rep.quantile_spread - 2 * 0.002)


def test_next_open_to_close_basis_spans_the_horizon():
    panel = _panel(seed=6, n_days=60, n_sym=10)
    fwd = ev.forward_returns(panel["close"], 3, basis="next_open_to_close", open_=panel["open"])
    t = panel["close"].index[10]
    i = panel["close"].index.get_loc(t)
    expected = panel["close"].iloc[i + 3] / panel["open"].iloc[i + 1] - 1
    pd.testing.assert_series_equal(fwd.loc[t], expected, check_names=False)


def test_net_spread_subtracts_cost_for_the_implied_turnover():
    panel = _panel(seed=1)
    sig = _Perfect().compute(panel)
    rep = ev.evaluate(sig, panel["close"], horizon=1, options=ev.EvalOptions(decay_horizons=2, folds=2, cost=Decimal("0.01")))
    expected = rep.quantile_spread - 2 * rep.turnover * 0.01  # two legs, each replaces `turnover` of its names
    assert rep.net_spread == pytest.approx(expected)


# --- QS-SIG-03: overlap -------------------------------------------------------------------------------------------

def test_overlap_flags_a_near_copy_of_an_accepted_signal():
    panel = _panel(seed=5, n_days=60)
    mom = _Mom().compute(panel)
    rng = np.random.default_rng(1)
    near = mom + rng.normal(0, 0.05, mom.shape)
    other = pd.DataFrame(rng.uniform(-1, 1, mom.shape), index=mom.index, columns=mom.columns)
    ov = ev.overlap(near, {"mom": mom, "other": other})
    assert ov["mom"] > 0.9 and abs(ov["other"]) < 0.2


# --- §6.1 verdict -------------------------------------------------------------------------------------------------

def test_verdict_applies_the_pre_registered_thresholds():
    panel = _panel(seed=1)
    rep = ev.evaluate(_Perfect().compute(panel), panel["close"], horizon=1, options=ev.EvalOptions(decay_horizons=3, folds=4, cost=Decimal("0.003")))
    v = ev.verdict(rep, overlaps={"x": 0.2})
    assert v.passed, v.failures
    v2 = ev.verdict(rep, overlaps={"x": 0.75})
    assert not v2.passed and any("0.7" in f for f in v2.failures)
    weak = ev.evaluate(_Perfect().compute(panel) * 0, panel["close"], horizon=1, options=ev.EvalOptions(decay_horizons=2, folds=2))
    assert not ev.verdict(weak, overlaps={}).passed


# --- QS-SIG-05: research ledger -----------------------------------------------------------------------------------

def _clock():
    return ReplayClock(datetime(2026, 12, 4, 10, 0, tzinfo=UTC))


def test_ledger_records_runs_and_counts_distinct_configurations(tmp_path):
    led = ResearchLedger(tmp_path / "ledger.md", clock=_clock())
    led.record("sig-001", {"lookback": 20}, "first run", "2023-01-02..2024-06-28", "IC 0.02 t 1.1", "dropped")
    led.record("sig-001", {"lookback": 60}, "longer lookback", "2023-01-02..2024-06-28", "IC 0.03 t 1.9", "kept")
    led.record("sig-001", {"lookback": 20}, "re-run", "2023-01-02..2024-06-28", "IC 0.02 t 1.1", "dropped")
    led.record("sig-002", {"x": 1}, "other idea", "2023-01-02..2024-06-28", "IC 0.00", "dropped")
    assert led.trials("sig-001") == 2 and led.trials("sig-002") == 1 and led.trials("nope") == 0
    text = (tmp_path / "ledger.md").read_text()
    assert text.count("| 2026-12-04 |") == 4 and "| sig-001 |" in text
    # Appending never rewrites earlier rows.
    first = text.splitlines()[:5]
    led.record("sig-003", {}, "x", "w", "r", "dropped")
    assert (tmp_path / "ledger.md").read_text().splitlines()[:5] == first


def test_ledger_cells_cannot_break_the_table(tmp_path):
    led = ResearchLedger(tmp_path / "ledger.md", clock=_clock())
    led.record("sig-001", {"a": 1}, "has | pipe\nand newline", "w", "r", "kept")
    assert led.trials("sig-001") == 1
    rows = [r for r in (tmp_path / "ledger.md").read_text().splitlines() if r.startswith("| 2026")]
    assert len(rows) == 1 and rows[0].count(" | ") == 7


# --- QS-SIG-07: hold-out ------------------------------------------------------------------------------------------

def test_holdout_hides_its_window_from_research():
    panel = _panel(n_days=300)
    h = Holdout.last_months(panel["close"].index, 12)
    assert pd.Timestamp(h.start) > panel["close"].index[0]
    view = h.research_view(panel)
    assert view["close"].index.max() < pd.Timestamp(h.start)
    assert set(view) == set(panel)


def test_final_hold_out_run_is_allowed_once_per_prereg(tmp_path):
    led = ResearchLedger(tmp_path / "ledger.md", clock=_clock())
    panel = _panel(n_days=300)
    h = Holdout(start=date(2023, 12, 1))
    h.final_view(panel, led, "sig-001")  # allowed
    led.record("sig-001", {}, "final hold-out", "2023-12-01..", "IC 0.01", "dropped", final=True)
    with pytest.raises(HoldoutError):
        h.final_view(panel, led, "sig-001")
    h.final_view(panel, led, "sig-002")  # another prereg has its own single run


# --- QS-SIG-06: register ------------------------------------------------------------------------------------------

def test_register_accepts_only_a_passing_verdict_and_lists_accepted(tmp_path):
    reg = SignalRegister(tmp_path / "signals.md", clock=_clock())
    assert reg.accepted() == []
    passing = ev.Verdict(passed=True, failures=[])
    reg.accept(_Mom.spec, evidence="docs/research/reports/sig-001.md", verdict=passing)
    got = reg.accepted()
    assert [(e["id"], e["version"], e["horizon"]) for e in got] == [("test-mom", 1, 5)]
    assert got[0]["accepted"] == "2026-12-04" and got[0]["rationale"] == _Mom.spec.rationale
    with pytest.raises(ValueError, match="already"):
        reg.accept(_Mom.spec, evidence="x", verdict=passing)
    with pytest.raises(ValueError, match="did not pass"):
        reg.accept(_Perfect.spec, evidence="x", verdict=ev.Verdict(passed=False, failures=["t-stat 1.2 < 3"]))
    with pytest.raises(ValueError, match="evidence"):
        reg.accept(_Perfect.spec, evidence=" ", verdict=passing)


# --- the enforced path: run_signal_test ---------------------------------------------------------------------------

def test_run_signal_test_records_every_run_and_never_reads_the_hold_out(tmp_path):
    led = ResearchLedger(tmp_path / "ledger.md", clock=_clock())
    reg = SignalRegister(tmp_path / "signals.md", clock=_clock())
    panel = _panel(seed=1, n_days=300)
    h = Holdout(start=date(2023, 12, 1))
    seen: list[pd.Timestamp] = []

    class Spy(_Perfect):
        def compute(self, p):
            seen.append(p["close"].index.max())
            return super().compute(p)

    res = ev.run_signal_test(Spy(), panel, prereg="sig-001", ctx=ev.SignalTestContext(ledger=led, register=reg, holdout=h, reports_dir=tmp_path / "reports"), decay_horizons=3, folds=4)
    assert max(seen) < pd.Timestamp("2023-12-01")
    assert led.trials("sig-001") == 1 and res.verdict.passed
    assert res.report_path.exists() and "Rank IC" in res.report_path.read_text()
    assert res.report.window_end < pd.Timestamp("2023-12-01")

    final = ev.run_signal_test(Spy(), panel, prereg="sig-001", ctx=ev.SignalTestContext(ledger=led, register=reg, holdout=h, reports_dir=tmp_path / "reports"), decay_horizons=3, folds=4, final=True)
    assert final.report.window_start >= pd.Timestamp("2023-12-01")
    with pytest.raises(HoldoutError):
        ev.run_signal_test(Spy(), panel, prereg="sig-001", ctx=ev.SignalTestContext(ledger=led, register=reg, holdout=h, reports_dir=tmp_path / "reports"), final=True)


def test_run_signal_test_uses_the_spec_return_basis_and_product_cost(tmp_path):
    led = ResearchLedger(tmp_path / "ledger.md", clock=_clock())
    reg = SignalRegister(tmp_path / "signals.md", clock=_clock())

    class IntradayPeek(sg.Signal):
        spec = sg.SignalSpec(id="test-intraday-peek", version=1, horizon=1, kind="score", rationale="test only",
                             returns="next_open_to_close", product="INTRADAY")

        def compute(self, p):
            return _intraday_peek(p)

    res = ev.run_signal_test(IntradayPeek(), _panel(seed=7, n_days=200), prereg="sig-003", ctx=ev.SignalTestContext(ledger=led, register=reg, holdout=Holdout(start=date(2023, 9, 1)), reports_dir=tmp_path), decay_horizons=3, folds=2)
    assert res.report.ic_mean == pytest.approx(1.0)
    assert res.report.cost == pytest.approx(float(ev.round_trip_cost(CostModel(), product="INTRADAY")))
    text = res.report_path.read_text()
    assert "next open → close" in text and "INTRADAY" in text


def test_run_signal_test_checks_overlap_against_accepted_signals(tmp_path):
    led = ResearchLedger(tmp_path / "ledger.md", clock=_clock())
    reg = SignalRegister(tmp_path / "signals.md", clock=_clock())
    sg.register(_Mom)
    try:
        reg.accept(_Mom.spec, evidence="r.md", verdict=ev.Verdict(passed=True, failures=[]))

        class MomCopy(_Mom):
            spec = sg.SignalSpec(id="test-mom-copy", version=1, horizon=5, kind="score", rationale="copy")

        res = ev.run_signal_test(MomCopy(), _panel(seed=2), prereg="sig-002", ctx=ev.SignalTestContext(ledger=led, register=reg, holdout=Holdout(start=date(2024, 6, 1)), reports_dir=tmp_path), decay_horizons=3, folds=2)
        assert res.overlaps["test-mom"] == pytest.approx(1.0)
        assert not res.verdict.passed and any("test-mom" in f for f in res.verdict.failures)
    finally:
        sg.unregister(_Mom.spec.id)


# --- real-data path: panel loader + CLI ---------------------------------------------------------------------------

def _store_bars(root, n_days: int = 420, n_sym: int = 12):
    from algo_dashboard.data.store import BarStore

    panel = _panel(seed=7, n_days=n_days, n_sym=n_sym)
    bars = BarStore(root)
    for sym in panel["close"].columns:
        c = panel["close"][sym]
        frame = pd.DataFrame({"open": c, "high": c * 1.01, "low": c * 0.99, "close": c, "volume": panel["volume"][sym]})
        frame.index = (frame.index + pd.Timedelta(hours=15, minutes=30)).tz_localize("Asia/Kolkata")
        bars.save(sym, frame, "daily")
    return panel


def test_daily_panel_follows_the_point_in_time_universe(tmp_path):
    from algo_dashboard.data.store import BarStore
    from algo_dashboard.data.universe import PointInTimeUniverse
    from algo_dashboard.research.panel import load_daily_panel

    src = _store_bars(tmp_path, n_days=40, n_sym=3)
    uni = tmp_path / "u.csv"
    uni.write_text("symbol,valid_from,valid_to\nS00,2023-01-02,2023-02-28\nS01,2023-01-16,2023-02-28\n"
                   "GONE,2023-01-02,2023-02-28\n")
    loaded = load_daily_panel(BarStore(tmp_path), PointInTimeUniverse(uni), date(2023, 1, 2), date(2023, 2, 28))
    assert list(loaded.panel["close"].columns) == ["S00", "S01"]  # S02 never a member; GONE has no bars
    assert loaded.missing == ["GONE"]
    assert loaded.panel["close"]["S00"].iloc[0] == pytest.approx(src["close"]["S00"].iloc[0])
    m = loaded.universe
    assert not m.loc["2023-01-13", "S01"] and m.loc["2023-01-16", "S01"] and m.loc["2023-01-13", "S00"]


def test_cli_signal_test_runs_a_registered_signal_and_writes_the_ledger(tmp_path, monkeypatch, capsys):
    import json

    from algo_dashboard import cli

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    src = _store_bars(tmp_path)
    (tmp_path / "universes").mkdir()
    rows = "".join(f"{s},2023-01-02,2026-12-31\n" for s in src["close"].columns)
    (tmp_path / "universes" / "toy.csv").write_text("symbol,valid_from,valid_to\n" + rows)
    research = tmp_path / "research"
    cli.main(["signal-test", "momentum-12-1", "--prereg", "sig-001", "--universe", "toy", "--from", "2023-01-02",
              "--research-dir", str(research)])
    out = json.loads(capsys.readouterr().out)
    assert out["signal"] == "momentum-12-1" and out["trials"] == 1 and out["missing_history"] == []
    assert out["window"]["end"] < out["holdout_start"]
    assert (research / "ledger.md").exists() and (research / out["report"]).exists()
    assert isinstance(out["passed"], bool) and isinstance(out["failures"], list)


def test_cli_signal_accept_takes_only_a_passing_research_report(tmp_path, capsys):
    from algo_dashboard import cli

    research = tmp_path / "research"
    (research / "reports").mkdir(parents=True)
    ok = research / "reports" / "sig-001-003-momentum-12-1-v1-research.md"
    ok.write_text("# sig-001 run 3: momentum-12-1 v1 (research)\n\n## Verdict (requirements §6.1): PASS\n")
    bad = research / "reports" / "sig-001-002-momentum-12-1-v1-research.md"
    bad.write_text("# sig-001 run 2: momentum-12-1 v1 (research)\n\n## Verdict (requirements §6.1): FAIL\n\n- t\n")
    final = research / "reports" / "sig-001-004-momentum-12-1-v1-final.md"
    final.write_text("# sig-001 run 4: momentum-12-1 v1 (final)\n\n## Verdict (requirements §6.1): PASS\n")
    for path in (bad, final):
        with pytest.raises(SystemExit):
            cli.main(["signal-accept", str(path), "--research-dir", str(research)])
    cli.main(["signal-accept", str(ok), "--research-dir", str(research)])
    got = SignalRegister(research / "signals.md").accepted()
    assert [(e["id"], e["version"], e["evidence"]) for e in got] == [("momentum-12-1", 1, "reports/" + ok.name)]
