"""Requirements §6.2 strategy gate (research/strategy_gate.py) over a fake runner with known returns."""

from __future__ import annotations

import dataclasses
import zlib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.research import overfitting as of
from algo_dashboard.research import strategy_gate as sgate

DAYS = pd.bdate_range("2012-01-02", periods=1500, tz="Asia/Kolkata")


def _fake_run(edge_by_param: dict, dd_day: int | None = None, crash: float = 0.0, cost_drag: float = 0.0004):
    """A runner whose daily return = edge(params) + noise − cost_mult × cost_drag (deterministic per params)."""

    def run(params, start, end, trade_start, cost_mult=1.0):
        # Mostly common noise (neighbouring parameter sets share most of their returns, as real ones do) plus a
        # little of each set's own; seeds are stable across processes.
        common = np.random.default_rng(0).normal(0, 0.0075, len(DAYS))
        own = np.random.default_rng(zlib.crc32(repr(sorted(params.items())).encode())).normal(0, 0.003, len(DAYS))
        r = pd.Series(edge_by_param(params) + common + own - cost_mult * cost_drag, index=DAYS)
        if dd_day is not None:
            r.iloc[dd_day] = -crash
        lo = start or DAYS[0]
        hi = end or DAYS[-1] + pd.Timedelta(days=1)
        r = r[(r.index >= lo) & (r.index < hi)]
        if trade_start is not None:
            r[r.index < trade_start] = 0.0
        equity = 300_000 * (1 + r).cumprod()
        trades = pd.DataFrame({"entry_ts": DAYS[:300:5], "exit_ts": DAYS[40:340:5]})  # 60 trades of 40 days
        return sgate.RunOutcome(returns=r, equity=equity, trades=trades)

    return run


GRID = {"n": [8, 10, 12], "b": [1.0, 1.5, 2.0]}


def _split(opts: dict) -> dict:
    """Callers' flat options -> run_gate(config=GateConfig(...), run_many/stress/coverage=...)."""
    names = {f.name for f in dataclasses.fields(sgate.GateConfig)}
    cfg = sgate.GateConfig(**{k: v for k, v in opts.items() if k in names})
    return {"config": cfg, **{k: v for k, v in opts.items() if k not in names}}


def _gate(run, **kw):
    opts = {"capital": 300_000, "folds": 3, "train_ratio": 0.5, "purge_bars": 5, "prior_trials": 5,
            "dd_limit_pct": 10.0, "min_bets": 200, "bet_days": 21}
    opts.update(kw)
    return sgate.run_gate(run, GRID, DAYS, **_split(opts))


def test_deflated_sharpe_can_take_the_ledger_trial_count():
    rng = np.random.default_rng(0)
    r = rng.normal(0.001, 0.01, 1000)
    sharpes = rng.normal(0.02, 0.01, 9)
    small = of.deflated_sharpe(r, sharpes)
    big = of.deflated_sharpe(r, sharpes, n_trials=200)
    assert small["n_trials"] == 9 and big["n_trials"] == 200
    assert big["deflated_sharpe"] < small["deflated_sharpe"]  # more trials, higher bar


def _graded(p):
    """A real, smooth edge across the grid: the in-sample winner stays the winner out of sample (low PBO)."""
    return 0.0012 + 0.0002 * (p["n"] - 8) / 2 + 0.0004 * (p["b"] - 1.0)


def test_an_identical_edge_everywhere_has_a_high_pbo():
    rep = _gate(_fake_run(lambda p: 0.0015), min_bets=50, dd_limit_pct=50.0)
    assert rep.checks["pbo"].value > 0.3  # the in-sample winner is a coin toss out of sample


def test_a_strong_graded_edge_passes_every_computed_check_but_the_stress_replay():
    rep = _gate(_fake_run(_graded), min_bets=50, dd_limit_pct=50.0)  # noise alone dips ~12 %
    assert rep.checks["pbo"].passed
    assert rep.checks["oos_sharpe"].passed and rep.checks["deflated_sharpe"].passed
    assert rep.checks["cost_2x"].passed and rep.checks["sub_periods"].passed and rep.checks["bets"].passed
    assert rep.checks["plateau"].passed
    assert rep.checks["stress_replay"].passed is None  # no stress inputs given: not testable
    assert rep.verdict == "NOT TESTABLE YET"
    assert rep.n_trials == 9 + 5


def test_no_edge_fails_on_oos_sharpe():
    rep = _gate(_fake_run(lambda p: 0.0))
    assert not rep.checks["oos_sharpe"].passed and rep.verdict == "FAIL"


def test_drawdown_beyond_the_limit_fails():
    rep = _gate(_fake_run(lambda p: 0.0015, dd_day=1200, crash=0.2), min_bets=50, dd_limit_pct=15.0)
    assert not rep.checks["max_drawdown"].passed
    assert rep.verdict == "FAIL"


def test_unprofitable_at_twice_the_costs_fails():
    rep = _gate(_fake_run(lambda p: 0.0006, cost_drag=0.0005), min_bets=50)
    assert not rep.checks["cost_2x"].passed


def test_a_lone_spike_fails_the_plateau():
    spike = lambda p: 0.002 if (p["n"], p["b"]) == (10, 1.5) else -0.0005
    rep = _gate(_fake_run(spike), min_bets=50)
    assert not rep.checks["plateau"].passed


def test_bets_count_position_periods():
    rep = _gate(_fake_run(lambda p: 0.0015), min_bets=200)
    # 60 trades of 40 trading days each, 21-day periods -> 60 × ceil(40/21) = 120 < 200
    assert rep.checks["bets"].value == 120 and not rep.checks["bets"].passed


def test_walk_forward_trains_only_on_data_before_each_test_window():
    calls = []
    base = _fake_run(lambda p: 0.0015)

    def spy(params, start, end, trade_start, cost_mult=1.0):
        calls.append((start, end, trade_start))
        return base(params, start, end, trade_start, cost_mult)

    rep = _gate(spy, min_bets=50)
    for f in rep.folds:
        train = [c for c in calls if c[2] is None and c[1] == f["train_end"]]
        assert train and all(c[1] <= f["test_start"] for c in train)
    assert len(rep.folds) == 3


def test_report_renders_every_check_with_its_number():
    rep = _gate(_fake_run(lambda p: 0.0015), min_bets=50, dd_limit_pct=50.0)
    md = rep.to_markdown().lower()
    for name in ("oos net sharpe", "deflated sharpe", "pbo", "2× costs", "plateau", "sub-periods", "drawdown",
                 "position-periods", "stress replay"):
        assert name in md
    assert "not testable yet" in md


def test_cost_stress_scales_every_charge_but_the_gst_rate():
    from algo_dashboard.backtest.costs import CostModel
    from algo_dashboard.services.strategy_test import scaled_costs

    base = CostModel()
    two = scaled_costs(base, 2.0)
    assert two.stt_delivery_pct == 2 * base.stt_delivery_pct and two.slippage_pct == 2 * base.slippage_pct
    assert two.dp_charge_delivery_sell == 2 * base.dp_charge_delivery_sell and two.gst_pct == base.gst_pct
    buy = sum(base.fill_cost_decimal(1000.0, 100, "BUY", "CNC", "NSE_EQ", "EQUITY").values())
    buy2 = sum(two.fill_cost_decimal(1000.0, 100, "BUY", "CNC", "NSE_EQ", "EQUITY").values())
    assert buy2 == 2 * buy
    assert scaled_costs(base, 1.0) is base


# --- CLI: algod strategy-test ---------------------------------------------------------------------------------------

def _store(root, syms, n=460):
    from algo_dashboard.data.store import BarStore

    bars = BarStore(root)
    idx = pd.bdate_range("2022-01-03", periods=n) + pd.Timedelta(hours=15, minutes=30)
    for i, sym in enumerate(syms):
        rng = np.random.default_rng(i)
        close = 100 * np.exp(np.cumsum(rng.normal(0.0004 * (i + 1), 0.012, n)))
        frame = pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close,
                              "volume": 1e6}, index=idx.tz_localize("Asia/Kolkata"))
        bars.save(sym, frame, "daily")


def test_cli_strategy_test_needs_a_prereg_and_refuses_the_hold_out(tmp_path, monkeypatch):
    from algo_dashboard import cli

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    args = ["strategy-test", "equity-sleeve", "--prereg", "p-1", "--universe", "toy", "--from", "2022-01-03",
            "--to", "2023-06-30", "--holdout-start", "2023-07-01", "--grid", '{"n_names": [1, 2]}',
            "--research-dir", str(tmp_path / "research")]
    with pytest.raises(SystemExit, match="pre-registration"):
        cli.main(args)
    (tmp_path / "research" / "prereg").mkdir(parents=True)
    (tmp_path / "research" / "prereg" / "p-1.md").write_text("# p-1\n")
    with pytest.raises(SystemExit, match="hold-out"):
        cli.main([*args[:9], "2023-07-01", *args[10:]])


def test_cli_strategy_test_runs_the_gate_and_records_every_grid_point(tmp_path, monkeypatch, capsys):
    import json

    from algo_dashboard import cli
    from algo_dashboard.research.ledger import ResearchLedger

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    syms = ["AAA", "BBB", "CCC", "DDD"]
    _store(tmp_path, [*syms, "BENCH"])
    (tmp_path / "universes").mkdir()
    (tmp_path / "universes" / "toy.csv").write_text(
        "symbol,valid_from,valid_to\n" + "".join(f"{s},2022-01-03,2026-12-31\n" for s in syms))
    research = tmp_path / "research"
    (research / "prereg").mkdir(parents=True)
    (research / "prereg" / "p-2.md").write_text("# p-2\n")
    cli.main(["strategy-test", "equity-sleeve", "--prereg", "p-2", "--universe", "toy", "--from", "2022-01-03",
              "--to", "2023-09-29", "--holdout-start", "2023-10-02", "--grid", '{"n_names": [1, 2]}',
              "--params", '{"signals": "momentum-12-1", "regime_sma": 0, "min_position": 0, "industry_cap": 1.0}',
              "--benchmark", "BENCH", "--folds", "2", "--train-ratio", "0.8", "--purge-bars", "5",
              "--prior-trials", "5", "--workers", "1", "--research-dir", str(research)])
    out = json.loads(capsys.readouterr().out)
    assert out["verdict"] in ("FAIL", "NOT TESTABLE YET") and out["trials"] == 2 + 5
    assert set(out["checks"]) >= {"oos_sharpe", "deflated_sharpe", "max_drawdown", "stress_replay"}
    led = ResearchLedger(research / "ledger.md")
    assert led.trials("p-2") == 2  # the summary row repeats the selected grid point: no extra trial
    assert len(led.rows("p-2")) == 3
    report = Path(out["report"]).read_text()
    assert (research / "reports").exists() and "§6.2" in report
    # QS-RISK-06 ran: the ±5/±10 % shocks re-ran the selected parameters; no named day is in 2022-23, so at best n/t
    assert "## Stress replay (QS-RISK-06)" in report and report.count("| shock |") == 4
    assert out["checks"]["stress_replay"]["passed"] in (None, False)


def _spec_prereg(research, prereg_id, **over):
    import json

    spec = {"strategy": "equity-sleeve", "version": "1.0.0", "sleeve": "equity", "universe": "toy", "timeframe": "daily",
            "from": "2022-01-03", "to": "2023-09-29", "holdout_start": "2023-10-02",
            "fixed_params": {"signals": "momentum-12-1", "regime_sma": 0, "min_position": 0, "industry_cap": 1.0},
            "grid": {"n_names": [1, 2]}, "folds": 2, "train_ratio": 0.8, "purge_bars": 5, "min_bets": 200, "bet_days": 21,
            "capital_source": "sleeve", "benchmark": "BENCH", **over}
    (research / "prereg").mkdir(parents=True, exist_ok=True)
    (research / "prereg" / f"{prereg_id}.md").write_text(
        f"# {prereg_id}\n\n## Hypothesis\n\nToy.\n\n```gate-spec\n{json.dumps(spec, indent=2)}\n```\n")


def test_cli_strategy_test_runs_from_the_prereg_spec_alone(tmp_path, monkeypatch, capsys):
    import json

    from algo_dashboard import cli
    from algo_dashboard.research.gate_spec import load_prereg
    from algo_dashboard.research.ledger import ResearchLedger

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    syms = ["AAA", "BBB", "CCC", "DDD"]
    _store(tmp_path, [*syms, "BENCH"])
    (tmp_path / "universes").mkdir()
    (tmp_path / "universes" / "toy.csv").write_text(
        "symbol,valid_from,valid_to\n" + "".join(f"{s},2022-01-03,2026-12-31\n" for s in syms))
    research = tmp_path / "research"
    _spec_prereg(research, "p-3")
    cli.main(["strategy-test", "--prereg", "p-3", "--workers", "1", "--research-dir", str(research)])
    out = json.loads(capsys.readouterr().out)
    assert out["trials"] == 2 and out["verdict"] in ("FAIL", "NOT TESTABLE YET")
    _, digest = load_prereg(research, "p-3")
    rows = ResearchLedger(research / "ledger.md").rows("p-3")
    assert len(rows) == 3 and all(digest[:12] in r["config"] for r in rows)  # every row names the prereg it ran
    report = Path(out["report"]).read_text()
    assert digest[:12] in report and '{"n_names": [1, 2]}' in report


def test_cli_strategy_test_refuses_flags_the_spec_owns(tmp_path, monkeypatch):
    from algo_dashboard import cli

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    research = tmp_path / "research"
    _spec_prereg(research, "p-4")
    base = ["strategy-test", "--prereg", "p-4", "--research-dir", str(research)]
    with pytest.raises(SystemExit, match="--grid.*gate-spec"):
        cli.main([*base, "--grid", '{"n_names": [3]}'])
    with pytest.raises(SystemExit, match="strategy.*gate-spec"):
        cli.main(["strategy-test", "other-strategy", *base[1:]])
    _spec_prereg(research, "p-5", folds=1)
    with pytest.raises(SystemExit, match="folds"):
        cli.main(["strategy-test", "--prereg", "p-5", "--research-dir", str(research)])


def test_cli_strategy_test_without_a_spec_still_needs_the_flags(tmp_path, monkeypatch):
    from algo_dashboard import cli

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    research = tmp_path / "research"
    (research / "prereg").mkdir(parents=True)
    (research / "prereg" / "old.md").write_text("# prose only\n")
    with pytest.raises(SystemExit, match="no ```gate-spec block.*--universe"):
        cli.main(["strategy-test", "--prereg", "old", "--research-dir", str(research)])


# ---- intraday timelines: one return per IST session (found 2026-12-09) ---------------------------------------------

def test_session_returns_make_a_5_minute_and_a_daily_path_of_the_same_pnl_score_alike():
    """A 5-min equity curve gave one 'daily' return per bar, minus the daily risk-free rate on every bar: Sharpe,
    Deflated Sharpe and PBO of every intraday gate were wrong. Returns are now one per IST session."""
    from algo_dashboard.research.strategy_gate import _sharpe, session_returns

    days = pd.bdate_range("2025-01-01", periods=120)
    rng = np.random.default_rng(3)
    daily_pnl = rng.normal(0.001, 0.01, len(days))
    close = 1_000_000 * np.cumprod(1 + daily_pnl)
    daily = pd.Series(close, index=(days + pd.Timedelta(hours=15, minutes=25)).tz_localize("Asia/Kolkata"))
    bars = []
    for d, c_prev, c in zip(days, np.r_[1_000_000, close[:-1]], close, strict=True):
        for i in range(75):  # 75 five-minute bars a session, ending on the day's close
            ts = (d + pd.Timedelta(hours=9, minutes=15 + 5 * i)).tz_localize("Asia/Kolkata")
            bars.append((ts, c_prev + (c - c_prev) * (i + 1) / 75))
    intraday = pd.Series([v for _, v in bars], index=pd.DatetimeIndex([t for t, _ in bars]))
    r_day, r_bar = session_returns(daily, 1_000_000), session_returns(intraday, 1_000_000)
    assert len(r_bar) == len(days) and np.allclose(r_bar.to_numpy(), r_day.to_numpy())
    assert _sharpe(r_bar) == pytest.approx(_sharpe(r_day))
    assert r_bar.index[0] == intraday.index[74]  # stamped at the session's last bar
    assert r_day.iloc[0] == pytest.approx(daily_pnl[0])  # the first session against the capital
