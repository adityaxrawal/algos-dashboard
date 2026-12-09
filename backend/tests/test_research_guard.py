"""Frontend plan F1 — PRC-1 (hold-out guard) and PRC-2 (UI runs counted as trials).

Owner decisions (2026-12-05): binding = docs/research/prereg/registry.json; UI trials are appended to
docs/research/ledger.md; after a recorded §6.2 pass the UI may read the hold-out (each read logged); a failed or
spent prereg stays locked for good.
"""

from __future__ import annotations

import json
from datetime import date

import pytest
import requests
import test_backtest_api as _api
from test_backtest_api import ApiFlipStrategy, _body, _LocalUvicorn, _plant_bars

from algo_dashboard.errors import AppError
from algo_dashboard.research.binding import Registry, gate_status
from algo_dashboard.research.ledger import ResearchLedger
from algo_dashboard.services.research_guard import ResearchGuard
from algo_dashboard.strategies import registry as strategy_registry

env = _api.env

LOCK = "2025-12-01"


def _research_dir(tmp_path, strategies: dict | None = None):
    rd = tmp_path / "research"
    (rd / "prereg").mkdir(parents=True)
    reg = {"default_holdout_start": LOCK,
           "strategies": strategies if strategies is not None else {"api-flip": {"prereg": "pr-flip", "holdout_start": LOCK}}}
    (rd / "prereg" / "registry.json").write_text(json.dumps(reg))
    return rd


def _gate_row(ledger: ResearchLedger, prereg: str, verdict: str) -> None:
    ledger.record(prereg, {"strategy": "x", "params": {}}, "§6.2 gate: 5-fold walk-forward", "2011..2025", "checks", verdict)


def _cfg(**over) -> dict:
    from algo_dashboard.services import backtest as bt

    strategy_registry.unregister("api-flip")
    strategy_registry.register("api-flip", ApiFlipStrategy)
    return bt.validate_request(_body(**over))


# ---- registry + gate status -------------------------------------------------------------------------


def test_registry_reads_bindings_and_defaults(tmp_path):
    reg = Registry.load(_research_dir(tmp_path) / "prereg" / "registry.json")
    b = reg.binding("api-flip")
    assert b and b.prereg == "pr-flip" and b.holdout_start == date(2025, 12, 1)
    assert reg.binding("nope") is None and reg.default_holdout_start == date(2025, 12, 1)


def test_missing_registry_means_nothing_is_registered(tmp_path):
    reg = Registry.load(tmp_path / "absent.json")
    assert reg.binding("api-flip") is None and reg.default_holdout_start is None


def test_gate_status_follows_the_ledger(tmp_path):
    led = ResearchLedger(tmp_path / "ledger.md")
    assert gate_status(led, "p") == "open"
    led.record("p", {"a": 1}, "grid point", "w", "Sharpe 1", "trial")
    assert gate_status(led, "p") == "open"
    _gate_row(led, "p", "not testable yet")
    assert gate_status(led, "p") == "open"          # inconclusive does not unlock
    _gate_row(led, "p", "pass")
    assert gate_status(led, "p") == "passed"
    led.record("p", {"a": 2}, "final", "w", "r", "d", final=True)
    assert gate_status(led, "p") == "spent"          # the one hold-out run was taken
    led2 = ResearchLedger(tmp_path / "l2.md")
    _gate_row(led2, "q", "pass")
    _gate_row(led2, "q", "fail")
    assert gate_status(led2, "q") == "failed"        # latest verdict wins; a failed prereg is closed
    led2.record("q", {"a": 3}, "a signal row, not the gate", "w", "r", "pass")
    assert gate_status(led2, "q") == "failed"        # only §6.2 gate rows count


def test_gate_status_is_kept_per_underlying(tmp_path):
    """M31.2: each underlying has its own gate and its own hold-out run; the prereg is spent once every passed one ran."""
    from algo_dashboard.research.binding import underlying_states

    led = ResearchLedger(tmp_path / "ledger.md")
    gate = "§6.2 gate: 5-fold walk-forward"
    led.record("p", {"strategy": "x", "underlying": "NIFTY"}, gate, "w", "r", "pass")
    led.record("p", {"strategy": "x", "underlying": "BANKNIFTY"}, gate, "w", "r", "fail")
    assert gate_status(led, "p") == "passed"  # a later fail of another underlying does not hide NIFTY's pass
    assert underlying_states(led, "p") == {"NIFTY": {"gate": "pass", "final": None}, "BANKNIFTY": {"gate": "fail", "final": None}}
    led.record("p", {"strategy": "x", "underlying": "NIFTY"}, "§6.3 hold-out run", "w", "r", "fail", final=True)
    assert gate_status(led, "p") == "spent"
    assert underlying_states(led, "p")["NIFTY"] == {"gate": "pass", "final": "fail"}


# ---- PRC-1 guard ------------------------------------------------------------------------------------


def test_registered_strategy_cannot_reach_the_holdout_until_it_passes(env):
    g = ResearchGuard(_research_dir(env))
    ok = g.plan_backtest(_cfg(to="2025-11-28", **{"from": "2025-02-03"}))
    assert g.check(ok)["holdout_read"] is False
    locked = g.plan_backtest(_cfg(to="2025-12-01"))
    with pytest.raises(AppError) as e:
        g.check(locked)
    assert e.value.error_code == "HOLDOUT_LOCKED" and e.value.http_status == 409
    assert LOCK in e.value.message and "pr-flip" in e.value.message


def test_a_passed_prereg_stays_locked_until_its_hold_out_run_then_every_read_is_logged(env):
    """M31 (owner 2026-12-09): a §6.2 pass no longer unlocks the hold-out; only the one final run reads it first."""
    rd = _research_dir(env)
    led = ResearchLedger(rd / "ledger.md")
    _gate_row(led, "pr-flip", "pass")
    g = ResearchGuard(rd)
    plan = g.plan_backtest(_cfg(to="2025-12-05"))
    with pytest.raises(AppError) as e:
        g.check(plan)
    assert "hold-out run" in e.value.message
    led.record("pr-flip", {"strategy": "x", "params": {}}, "§6.3 hold-out run", "w", "Sharpe 0.4", "pass", final=True)
    assert g.check(plan)["holdout_read"] is True
    g.commit(plan, "backtest", "bt-1")
    runs = [r["run"] for r in ResearchLedger(rd / "ledger.md").rows("pr-flip")]
    assert "ui-holdout-read" in runs


def test_a_failed_gate_stays_locked_and_a_spent_prereg_is_readable(env):
    rd = _research_dir(env)
    led = ResearchLedger(rd / "ledger.md")
    _gate_row(led, "pr-flip", "fail")
    g = ResearchGuard(rd)
    with pytest.raises(AppError) as e:
        g.check(g.plan_backtest(_cfg(to="2025-12-05")))
    assert e.value.error_code == "HOLDOUT_LOCKED" and "closed" in e.value.message
    led2 = ResearchLedger(env / "r2" / "ledger.md")
    _gate_row(led2, "pr-flip", "pass")
    led2.record("pr-flip", {"f": 1}, "final", "w", "r", "d", final=True)
    g2 = ResearchGuard(_research_dir(env / "r2x"), ledger=led2)
    assert g2.check(g2.plan_backtest(_cfg(to="2025-12-05")))["holdout_read"] is True  # after the exam (owner 2026-12-09)


def test_unregistered_strategy_is_allowed_but_flagged(env):
    g = ResearchGuard(_research_dir(env, strategies={}))
    assert g.check(g.plan_backtest(_cfg(to="2025-12-05")))["holdout_read"] is True
    assert g.check(g.plan_backtest(_cfg(to="2025-02-14")))["holdout_read"] is False
    assert not (env / "research" / "ledger.md").exists()  # nothing counted for an unregistered strategy


# ---- PRC-2 counting ---------------------------------------------------------------------------------


def test_backtest_runs_are_counted_once_per_distinct_configuration(env):
    rd = _research_dir(env)
    g = ResearchGuard(rd)
    p1 = g.plan_backtest(_cfg(params={"entry_close": 102, "exit_close": 105, "qty": 10}))
    assert g.preview(p1)["new_trials"] == 1
    g.commit(p1, "backtest", "bt-1")
    again = g.plan_backtest(_cfg(params={"entry_close": 102, "exit_close": 105, "qty": 10}))
    assert g.preview(again)["new_trials"] == 0
    g.commit(again, "backtest", "bt-2")
    other = g.plan_backtest(_cfg(params={"entry_close": 103, "exit_close": 105, "qty": 10}))
    g.commit(other, "backtest", "bt-3")
    led = ResearchLedger(rd / "ledger.md")
    assert led.trials("pr-flip") == 2
    assert [r["run"] for r in led.rows("pr-flip")] == ["ui", "ui"]


def _research_body(**over):
    from algo_dashboard.services import research as rs

    strategy_registry.unregister("api-flip")
    strategy_registry.register("api-flip", ApiFlipStrategy)
    body = {"kind": "optimize", "base": _body(),
            "param_ranges": {"entry_close": {"min": 101, "max": 103, "step": 1}, "exit_close": {"values": [104, 105, 106]}},
            "method": "grid", "max_iterations": 50}
    body.update(over)
    return rs.validate_research_request(body)


def test_a_research_grid_of_nine_is_nine_trials_and_a_repeat_adds_none(env):
    rd = _research_dir(env)
    g = ResearchGuard(rd)
    plan = g.plan_research(_research_body())
    assert g.preview(plan)["new_trials"] == 9
    g.commit(plan, "research", "rs-1")
    led = ResearchLedger(rd / "ledger.md")
    assert led.trials("pr-flip") == 9
    g.commit(g.plan_research(_research_body()), "research", "rs-2")
    assert led.trials("pr-flip") == 9
    # the same configuration run from the backtest form is the same trial
    same = g.plan_backtest(_cfg(params={"entry_close": 101, "exit_close": 104, "qty": 10}))
    assert g.preview(same)["new_trials"] == 0


def test_research_over_the_lock_is_refused_like_a_backtest(env):
    g = ResearchGuard(_research_dir(env))
    body = _research_body()
    body["base"]["to"] = "2025-12-10"
    with pytest.raises(AppError) as e:
        g.check(g.plan_research(body))
    assert e.value.error_code == "HOLDOUT_LOCKED"


def test_preview_reports_state_for_the_form(env):
    g = ResearchGuard(_research_dir(env))
    pv = g.preview(g.plan_backtest(_cfg(to="2025-12-05")))
    assert pv["prereg"] == "pr-flip" and pv["status"] == "open" and pv["locked"] is True
    assert pv["holdout_start"] == LOCK and pv["reason"] and pv["reads_holdout"] is True
    free = g.preview(g.plan_backtest(_cfg()))
    assert free["locked"] is False and free["reason"] is None


# ---- HTTP -------------------------------------------------------------------------------------------


def test_http_backtest_over_the_lock_is_409_and_nothing_is_queued_or_counted(env, monkeypatch):
    import algo_dashboard.api as api_mod

    rd = _research_dir(env)
    monkeypatch.setenv("ALGO_RESEARCH_DIR", str(rd))
    _plant_bars(env / "data")
    strategy_registry.unregister("api-flip")
    strategy_registry.register("api-flip", ApiFlipStrategy)
    with _LocalUvicorn(api_mod.app) as srv:
        base = f"{srv.base_url}/api/v1"
        r = requests.post(f"{base}/backtests", json=_body(to="2025-12-10"), timeout=10)
        assert r.status_code == 409, r.text
        assert "HOLDOUT_LOCKED" in r.text
        assert LOCK in r.text
        rs = requests.post(f"{base}/research", json={"kind": "optimize", "base": _body(to="2025-12-10"),
                           "param_ranges": {"qty": {"values": [5, 10]}}}, timeout=10)
        assert rs.status_code == 409, rs.text
        assert not (rd / "ledger.md").exists()
        # a request below the lock is accepted and counted
        ok = requests.post(f"{base}/backtests", json=_body(), timeout=10)
        assert ok.status_code == 202, ok.text
        assert ResearchLedger(rd / "ledger.md").trials("pr-flip") == 1
        # the form's preview
        pv = requests.post(f"{base}/research/trial-preview", json={"kind": "backtest", "request": _body()}, timeout=10).json()
        assert pv["prereg"] == "pr-flip" and pv["new_trials"] == 0 and pv["trials_recorded"] == 1
        bd = requests.get(f"{base}/research/binding", params={"strategy_id": "api-flip"}, timeout=10).json()
        assert bd["holdout_start"] == LOCK and bd["status"] == "open"
        assert requests.get(f"{base}/research/binding", params={"strategy_id": "other"}, timeout=10).json()["prereg"] is None
