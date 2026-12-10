"""M27.6 — the gate runs an F&O spec end to end: a toy index-signal -> option-leg plugin, the fake rolling-option cache,
the signal index's 5-min bars as the timeline, capital from the Settings F&O sleeve."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from pydantic import BaseModel
from test_fno_backtest import fno_env  # noqa: F401
from test_research_service import env  # noqa: F401

from algo_dashboard.data.store import BarStore
from algo_dashboard.research.gate_spec import parse_prereg
from algo_dashboard.research.ledger import ResearchLedger
from algo_dashboard.services import app_settings
from algo_dashboard.services.gate_runner import GateJob, build_config, run_strategy_gate
from algo_dashboard.strategies import Strategy, registry
from algo_dashboard.strategies._shared.index_option import pick_leg
from algo_dashboard.types import OrderIntent, ProductType, Side


class _P(BaseModel):
    threshold: float = 0.0


class ToyIndexCall(Strategy):
    """Buys the ATM call when the index bar closes up by more than `threshold`; sells it on the next bar."""

    name = "toy-index-call"
    version = "1.0.0"
    summary = "fixture: index signal -> long call"
    params_model = _P

    def __init__(self, threshold: float = 0.0):
        self.threshold, self.held = threshold, None

    def on_bar(self, ctx):
        if self.held is not None:
            sym, self.held = self.held, None
            pos = ctx.position(sym)
            return [OrderIntent(sym, Side.SELL, pos.quantity, product=ProductType.MARGIN, tag="t", reason="exit")] if pos.is_open else []
        idx = ctx.history.get("TESTIDX")
        if idx is None or idx.empty or ctx.contracts is None:
            return []
        bar = idx.iloc[-1]
        if bar["close"] - bar["open"] <= self.threshold:
            return []
        leg = pick_leg(ctx, "TESTIDX", "up", moneyness=0)
        if leg.symbol is None:
            return []
        self.held = leg.symbol
        return [OrderIntent(leg.symbol, Side.BUY, ctx.instrument(leg.symbol).lot_size, product=ProductType.MARGIN, tag="t",
                            reason="index up")]


SPEC = {"strategy": "toy-index-call", "version": "1.0.0", "sleeve": "fno", "signal_symbol": "TESTIDX", "timeframe": "5m",
        "fno": {"underlyings": [{"symbol": "TESTIDX", "security_id": "13", "kind": "index"}], "expiry_kind": "weekly",
                "offsets": 1, "interval": 5},
        "from": "2025-03-03", "to": "2025-03-28", "holdout_start": "2025-04-01", "fixed_params": {},
        "grid": {"threshold": [0.0, 5.0]}, "folds": 2, "train_ratio": 0.6, "purge_bars": 1, "min_trades": 80,
        "capital_source": "sleeve"}


@pytest.fixture()
def toy(fno_env):  # noqa: F811
    registry.unregister("toy-index-call")
    registry.register("toy-index-call", ToyIndexCall)
    days = pd.bdate_range("2025-03-03", "2025-03-28")
    stamps = [d + pd.Timedelta(hours=9, minutes=15 + 5 * i) for d in days for i in range(3)]
    rng = np.random.default_rng(7)
    close = 25_000 + np.cumsum(rng.normal(0, 20, len(stamps)))
    opens = np.r_[close[0], close[:-1]]
    frame = pd.DataFrame({"open": opens, "high": np.maximum(opens, close) + 5, "low": np.minimum(opens, close) - 5,
                          "close": close, "volume": 0.0}, index=pd.DatetimeIndex(stamps).tz_localize("Asia/Kolkata"))
    BarStore(fno_env["settings"].data_dir).save("TESTIDX", frame, "5m")
    yield fno_env
    registry.unregister("toy-index-call")


def _spec(**over):
    return parse_prereg(f"# toy\n\n```gate-spec\n{json.dumps({**SPEC, **over})}\n```\n")


def test_fno_config_comes_from_the_spec(toy):
    cfg, symbols = build_config(_spec(), toy["settings"], app_settings.sleeve_capital(toy["db"], "fno"))
    assert symbols == ["TESTIDX"] and cfg["fno"]["underlyings"][0]["symbol"] == "TESTIDX"
    assert cfg["symbols"][0]["segment"] == "IDX_I" and cfg["symbols"][0]["security_id"] == "13"
    assert cfg["initial_capital"] == "250000" and cfg["timeframe"] == "5m"


def test_fno_margins_and_exit_rules_come_from_settings_when_the_spec_leaves_them_out(toy):
    # L08 crashed: a gate config kept futures_margin_pct None (no Settings fill), and options gates lost the spread ticks
    defaults = app_settings.get_defaults(toy["db"])["fno"]
    cfg, _ = build_config(_spec(), toy["settings"], Decimal(250000), fno_defaults=defaults)
    for k in ("short_option_margin_pct", "futures_margin_pct", "expiry_exit_days", "index_expiry_exit_days", "option_spread_ticks"):
        assert cfg["fno"][k] == defaults[k], k
    per_ul = {**defaults, "option_spread_ticks_by_underlying": {"TESTIDX": 9}}
    cfg, _ = build_config(_spec(), toy["settings"], Decimal(250000), fno_defaults=per_ul)
    assert cfg["fno"]["option_spread_ticks"] == 9
    fno = {**SPEC["fno"], "option_spread_ticks": 4}
    cfg, _ = build_config(_spec(fno=fno), toy["settings"], Decimal(250000), fno_defaults=defaults)
    assert cfg["fno"]["option_spread_ticks"] == 4 and cfg["fno"]["futures_margin_pct"] == defaults["futures_margin_pct"]


def test_fno_gate_runs_end_to_end_on_the_fake_cache(toy, tmp_path):
    research = tmp_path / "research"
    out = run_strategy_gate(GateJob(prereg="toy-fno", spec=_spec(), research_dir=research, spec_hash="ab" * 32, workers=1),
                            toy["settings"])
    assert out["trials"] == 2 and out["verdict"] in ("FAIL", "NOT TESTABLE YET", "PASS")
    assert out["missing_symbols"] == 0
    assert len(out["checks"]) == 11 and out["checks"]["data_coverage"]["passed"] is True  # no probe for the toy
    assert out["checks"]["min_trades"]["passed"] is False  # a 4-week toy cannot make 80 trades
    rows = ResearchLedger(research / "ledger.md").rows("toy-fno")
    assert len(rows) == 3 and all('"signal_symbol": "TESTIDX"' in r["config"] for r in rows)
    report = Path(out["report"]).read_text(encoding="utf-8")
    assert "F&O sleeve: TESTIDX weekly options" in report and "₹250000" in report and "Settings fno sleeve" in report
    assert "13.3333 %" in report or "13.333" in report  # dd limit = 2/3 of the 20 % F&O stop
    # M30.3: checks carry their label, threshold and note; the run's data warnings and the selected parameters' trades and
    # costs (one extra full-window run) are kept for the library detail page
    c = out["checks"]["min_trades"]
    assert c["label"].startswith("Trades") and c["threshold"] == "≥ 80" and "note" in c
    assert isinstance(out["warnings"], list) and any("F&O margins" in w for w in out["warnings"])
    trades = Path(out["trades_path"])
    assert trades.name == "trades.csv" and trades.parent.name == Path(out["report"]).stem
    assert trades.parent.parent == toy["settings"].data_dir / "research" / "gates"
    t = pd.read_csv(trades)
    assert len(t) == out["costs"]["trades"] and {"symbol", "entry_ts", "exit_ts", "gross_pnl", "costs", "net_pnl"} <= set(t.columns)
    assert out["costs"]["net_pnl"] == pytest.approx(out["costs"]["gross_pnl"] - out["costs"]["costs"], abs=0.01)
    # M23.1: the stitched OOS returns are kept, one per session, under the §6.2 row's config hash (the edge-decay band)
    gate_row = rows[-1]
    assert out["config_hash"] == gate_row["config"].split(" ", 1)[0]
    oos = pd.read_csv(out["oos_returns_path"])
    assert Path(out["oos_returns_path"]).name == f"{out['config_hash']}.csv" and len(oos) > 0
    assert oos["date"].is_unique


def test_the_gate_trades_on_the_index_timeline(toy):
    from algo_dashboard.services.strategy_test import StrategyRunner

    cfg, _ = build_config(_spec(), toy["settings"], app_settings.sleeve_capital(toy["db"], "fno"))
    runner = StrategyRunner(cfg, toy["settings"], timeline_symbol="TESTIDX")
    assert len(runner.timeline) == len(runner.data["TESTIDX"]) == 20 * 3
    assert len(runner.data) > 1  # contracts were loaded beside the index
    trades = runner.run({"threshold": 0.0}).trades
    assert len(trades) > 0
    # one return per IST session on a 5-min timeline (20 sessions x 3 bars), not one per bar
    out = runner.run({"threshold": 0.0})
    assert len(out.returns) == 20 and len(out.equity) == 60


def test_a_missing_signal_index_is_a_clear_error(toy, tmp_path):
    spec = _spec(signal_symbol="OTHERIDX")
    with pytest.raises(ValueError, match="signal index OTHERIDX"):
        run_strategy_gate(GateJob(prereg="x", spec=spec, research_dir=tmp_path, workers=1), toy["settings"])


def test_coverage_inputs_read_the_latest_report_per_underlying(tmp_path):
    from algo_dashboard.services.gate_runner import coverage_inputs

    probes = tmp_path / "probes.json"
    probe = {"id": "toy w=4", "strategy": "toy-index-call", "grid_points": ["threshold=5.0"], "entry": {"time": "09:20"},
             "exit": {"time": "15:15"}, "legs": [{"type": "CE", "offset": 0}]}
    probes.write_text(json.dumps({"probes": [probe]}))
    spec = _spec()
    cov = coverage_inputs(spec, tmp_path, probes)
    assert cov.reports == [] and cov.missing_reports == ["TESTIDX"]  # probes exist, report does not: not testable
    (tmp_path / "reports").mkdir()
    for day, pct in (("2026-12-01", 99.0), ("2026-12-08", 50.0)):
        (tmp_path / "reports" / f"fno-coverage-TESTIDX-{day}.json").write_text(json.dumps(
            {"underlying": "TESTIDX", "probes": [{**probe, "covered_pct": pct}]}))
    cov = coverage_inputs(spec, tmp_path, probes)
    assert cov.missing_reports == [] and cov.reports[0]["probes"][0]["covered_pct"] == 50.0  # the latest one
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"probes": [{**probe, "strategy": "someone-else"}]}))
    (tmp_path / "reports" / "fno-coverage-TESTIDX-2026-12-08.json").unlink()
    (tmp_path / "reports" / "fno-coverage-TESTIDX-2026-12-01.json").unlink()
    assert coverage_inputs(spec, tmp_path, other).missing_reports == []  # no probe of this strategy: nothing missing


def test_a_per_underlying_run_names_its_underlying_in_ledger_and_report(toy, tmp_path):
    research = tmp_path / "research"
    spec = _spec().for_underlying("TESTIDX")
    out = run_strategy_gate(GateJob(prereg="toy-fno", spec=spec, research_dir=research, spec_hash="ab" * 32, workers=1),
                            toy["settings"])
    assert "-strategy-toy-index-call-TESTIDX-" in Path(out["report"]).name
    assert all('"underlying": "TESTIDX"' in r["config"] for r in ResearchLedger(research / "ledger.md").rows("toy-fno"))


def test_strategy_test_cli_chooses_the_underlying(toy, tmp_path, monkeypatch):
    from algo_dashboard import cli

    research = tmp_path / "research"
    (research / "prereg").mkdir(parents=True)
    two = {**{k: v for k, v in SPEC.items() if k != "signal_symbol"},
           "fno": {**SPEC["fno"], "underlyings": [*SPEC["fno"]["underlyings"], {"symbol": "OTHERIDX", "security_id": "99"}]}}
    (research / "prereg" / "toy-two.md").write_text(f"# toy\n\n```gate-spec\n{json.dumps(two)}\n```\n", encoding="utf-8")
    seen = {}
    monkeypatch.setattr("algo_dashboard.services.gate_runner.run_strategy_gate",
                        lambda job, settings=None: seen.update(spec=job.spec) or {"verdict": "FAIL"})
    base = ["strategy-test", "--prereg", "toy-two", "--research-dir", str(research), "--workers", "1"]
    with pytest.raises(SystemExit, match="--underlying"):
        cli.main(base)
    cli.main([*base, "--underlying", "TESTIDX"])
    assert seen["spec"].underlying == "TESTIDX" and seen["spec"].signal_symbol == "TESTIDX"
