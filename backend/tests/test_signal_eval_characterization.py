"""Characterization of research/signal_eval (python-doctor refactor safety net): pins every SignalReport field for
several option combinations, and the exact report file and ledger row (its configuration hash must never change for
an existing kind of run) written by run_signal_test. Regenerate only for an intended change:

    UPDATE_SNAPSHOTS=1 .venv/bin/pytest backend/tests/test_signal_eval_characterization.py
"""

from __future__ import annotations

import dataclasses
import json
import os
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from test_backtest_snapshots import _norm
from test_signal_research import _clock, _Mom, _panel, _Perfect

from algo_dashboard.research import signal_eval as ev
from algo_dashboard.research import signals as sg
from algo_dashboard.research.holdout import Holdout
from algo_dashboard.research.ledger import ResearchLedger
from algo_dashboard.research.register import SignalRegister

SNAP = Path(__file__).parent / "fixtures" / "snapshots" / "signal_eval.json"
UPDATE = os.environ.get("UPDATE_SNAPSHOTS") == "1"


def _inputs():
    panel = _panel(seed=3, n_days=260, n_sym=24)
    close = panel["close"]
    rng = np.random.default_rng(11)
    sig = close.pct_change(5) + pd.DataFrame(rng.normal(0, 0.01, close.shape), index=close.index, columns=close.columns)
    universe = pd.DataFrame(rng.uniform(size=close.shape) > 0.15, index=close.index, columns=close.columns)
    size = pd.DataFrame(rng.lognormal(10, 1, close.shape), index=close.index, columns=close.columns)
    groups = pd.Series({c: f"G{i % 3}" for i, c in enumerate(close.columns)})
    return panel, sig, universe, size, groups


def _report_dict(rep: ev.SignalReport) -> dict:
    d = {f.name: getattr(rep, f.name) for f in dataclasses.fields(rep) if f.name != "ic"}
    d["ic"] = rep.ic
    d["markdown"] = rep.to_markdown()
    return _norm(d)


def _evaluate_cases() -> dict[str, dict]:
    panel, sig, universe, size, groups = _inputs()
    close = panel["close"]
    return {
        "defaults": _report_dict(ev.evaluate(sig, close, horizon=5)),
        "all_options": _report_dict(ev.evaluate(sig, close, horizon=3, universe=universe, size=size, groups=groups, options=ev.EvalOptions(quantiles=4, decay_horizons=6, folds=3, min_names=6, cost=Decimal("0.002")))),
        "next_open": _report_dict(ev.evaluate(sig, close, horizon=1, open_=panel["open"], options=ev.EvalOptions(decay_horizons=2, folds=2, returns="next_open_to_close", cost=Decimal("0.001")))),
        "empty_signal": _report_dict(ev.evaluate(sig * np.nan, close, horizon=2, options=ev.EvalOptions(decay_horizons=2, folds=2))),
    }


def _run_cases(tmp: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    panel, _, universe, _, _ = _inputs()
    big = _panel(seed=1, n_days=300)
    led = ResearchLedger(tmp / "ledger.md", clock=_clock())
    reg = SignalRegister(tmp / "signals.md", clock=_clock())
    h = Holdout(start=date(2023, 12, 1))
    r1 = ev.run_signal_test(_Perfect(), big, prereg="sig-001", ctx=ev.SignalTestContext(ledger=led, register=reg, holdout=h, reports_dir=tmp / "reports"), decay_horizons=3, folds=4)
    r2 = ev.run_signal_test(_Perfect(), big, prereg="sig-001", ctx=ev.SignalTestContext(ledger=led, register=reg, holdout=h, reports_dir=tmp / "reports"), decay_horizons=3, folds=4, final=True, what_changed="the final run")
    # the CLI's call shape: a universe frame and run params
    r3 = ev.run_signal_test(_Mom(), panel, prereg="sig-002", ctx=ev.SignalTestContext(ledger=led, register=reg, holdout=Holdout(start=date(2023, 10, 2)), reports_dir=tmp / "reports"), universe=universe, params={"universe": "u", "from": "2023-01-02", "to": "2024-01-01"}, cost=Decimal("0.004"))
    for name, r in (("research", r1), ("final", r2), ("cli_shape", r3)):
        out[name] = {"report_file": r.report_path.name, "report_text": r.report_path.read_text(),
                     "passed": r.verdict.passed, "failures": r.verdict.failures, "overlaps": _norm(r.overlaps)}
    out["ledger"] = {"text": (tmp / "ledger.md").read_text()}
    return out


def _overlap_case(tmp: Path) -> dict:
    led = ResearchLedger(tmp / "ledger.md", clock=_clock())
    reg = SignalRegister(tmp / "signals.md", clock=_clock())
    sg.register(_Mom)
    try:
        reg.accept(_Mom.spec, evidence="r.md", verdict=ev.Verdict(passed=True, failures=[]))
        reg.accept(sg.SignalSpec(id="ghost", version=2, horizon=5, kind="score", rationale="not registered"),
                   evidence="g.md", verdict=ev.Verdict(passed=True, failures=[]))

        class MomCopy(_Mom):
            spec = sg.SignalSpec(id="test-mom-copy", version=1, horizon=5, kind="score", rationale="copy")

        r = ev.run_signal_test(MomCopy(), _panel(seed=2), prereg="sig-009", ctx=ev.SignalTestContext(ledger=led, register=reg, holdout=Holdout(start=date(2024, 6, 1)), reports_dir=tmp), decay_horizons=3, folds=2)
    finally:
        sg.unregister(_Mom.spec.id)
    return {"report_text": r.report_path.read_text(), "passed": r.verdict.passed, "failures": r.verdict.failures,
            "overlaps": _norm(r.overlaps), "ledger": (tmp / "ledger.md").read_text()}


def _all(tmp: Path) -> dict:
    (tmp / "a").mkdir()
    (tmp / "b").mkdir()
    return {"evaluate": _evaluate_cases(), "run": _run_cases(tmp / "a"), "overlap": _overlap_case(tmp / "b")}


def test_signal_eval_output_matches_snapshot(tmp_path):
    got = json.loads(json.dumps(_all(tmp_path)))
    if UPDATE:
        SNAP.parent.mkdir(parents=True, exist_ok=True)
        SNAP.write_text(json.dumps(got, indent=1, sort_keys=True) + "\n")
        return
    want = json.loads(SNAP.read_text())
    for group in want:
        for case in want[group]:
            assert got[group][case] == want[group][case], f"{group}/{case} changed"
    assert got.keys() == want.keys()


def test_snapshot_cases_are_meaningful():
    want = json.loads(SNAP.read_text())
    assert want["evaluate"]["all_options"]["group_exposure"] and want["evaluate"]["all_options"]["size_exposure"] is not None
    assert want["evaluate"]["next_open"]["net_spread"] is not None
    assert "ghost" in " ".join(want["overlap"]["failures"]) and "test-mom" in want["overlap"]["overlaps"]
    assert want["run"]["ledger"]["text"].count("sig-00") >= 3
    pytest.importorskip("pandas")
