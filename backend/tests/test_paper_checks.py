"""M31.4 — the promotion review's paper checks (owner 2026-12-09): measured (quote-touch) paper slippage, averaged over
≥ 5 trades, within 1.5× the slippage the baseline models; the baseline = the gated config re-run over the paper window;
a 'bad' drift flag blocks approval unless the reviewer explains it, and the explanation is stored with the review."""

from __future__ import annotations

import json

import pytest
from test_fno_backtest import fno_env  # noqa: F401
from test_gate_runner import toy  # noqa: F401
from test_holdout_run import _lab
from test_research_service import env  # noqa: F401

from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.research.ledger import ResearchLedger, config_hash
from algo_dashboard.services import paper_checks, promotion

GATE = {"strategy": "reference-sma", "params": {"fast": 5}}
H = config_hash(GATE)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("PROMOTION_MIN_SESSIONS", "0")
    pre = tmp_path / "docs" / "research" / "prereg"
    pre.mkdir(parents=True)
    (pre / "registry.json").write_text(json.dumps({"strategies": {"reference-sma": {"prereg": "p-ref"}}}))
    led = ResearchLedger(tmp_path / "docs" / "research" / "ledger.md")
    led.record("p-ref", GATE, "§6.2 gate: x", "w", "r", "pass")
    led.record("p-ref", {**GATE, "holdout_window": "w"}, "§6.3 hold-out run", "w", "r", "pass", final=True)
    return tmp_path, Database(tmp_path / "t.db")


def _deployment(db, dep="d1", created="2026-12-01T00:00:00Z", trades=6, slip=(100.0, 100.05), touch=True, state="running"):
    with db.transaction() as conn:
        conn.execute("INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, "
                     "config_hash, created_at, updated_at) VALUES (?, 'reference-sma', 'paper', ?, ?, '{\"fast\": 5}', "
                     "'100000', ?, ?, ?)", (dep, state, json.dumps({"gate": {"prereg": "p-ref", "underlying": ""}}), H, created, created))
        ref, px = slip
        for i in range(trades):
            day = f"2026-12-{i + 2:02d}"
            conn.execute("INSERT INTO trades (run_id, symbol, side, qty, entry_price, exit_price, entry_ts, exit_ts, gross_pnl, "
                         "costs, net_pnl) VALUES (?, 'INFY', 'BUY', 1, ?, ?, ?, ?, 1, 0.1, 0.9)",
                         (dep, px, px + 1, f"{day}T04:00:00Z", f"{day}T09:00:00Z"))
            conn.execute("INSERT INTO orders (order_uid, run_id, correlation_id, symbol, security_id, segment, side, order_type, "
                         "product, qty, filled_qty, remaining_qty, state, created_at, updated_at) VALUES (?, ?, ?, 'INFY', '1594', "
                         "'NSE_EQ', 'BUY', 'MARKET', 'INTRADAY', 1, 1, 0, 'filled', ?, ?)",
                         (f"{dep}-o{i}", dep, f"{dep}-c{i}", f"{day}T04:00:00Z", f"{day}T04:00:00Z"))
            costs = {"brokerage": 0.1, "_ref_price": ref, **({"_touch": 1} if touch else {})}
            conn.execute("INSERT INTO fills (order_uid, run_id, symbol, side, qty, price, costs_json, ts_utc) "
                         "VALUES (?, ?, 'INFY', 'BUY', 1, ?, ?, ?)", (f"{dep}-o{i}", dep, px, json.dumps(costs), f"{day}T04:00:00Z"))


def _baseline(db, dep="d1", window="2026-12-02..2026-12-07"):
    with db.transaction() as conn:
        conn.execute("INSERT INTO backtest_runs (run_id, strategy, config_hash, code_git_hash, data_version_hash, date_from, "
                     "date_to, timeframe, status, created_at) VALUES ('bt-base', 'reference-sma', 'h', 'g', 'd', '2026-01-01', "
                     "'2026-12-07', '1D', 'completed', 'x')")
        conn.execute("INSERT INTO audit_log (actor, action, target, details_json, ts_utc) VALUES ('api', 'promotion.baseline', ?, ?, 'x')",
                     (dep, json.dumps({"run_id": "bt-base", "job_id": "j1", "window": window})))


@pytest.fixture
def report(monkeypatch):
    out = {"backtest": {"avg_slippage_bps": 4.0}, "flags": []}
    monkeypatch.setattr(paper_checks.drift, "drift_report", lambda *a, **k: out)
    return out


def test_no_baseline_and_too_few_trades_block(repo, report):
    root, db = repo
    _deployment(db, trades=3)
    c = paper_checks.paper_checks(db, root, "reference-sma", repo_root=root)
    assert c["applies"] is True and any("need 5" in b for b in c["blocked"]) and any("baseline" in b for b in c["blocked"])


def test_measured_slippage_within_the_limit_passes_and_beyond_it_blocks(repo, report):
    root, db = repo
    _deployment(db)  # 5 bps measured at the touch
    _baseline(db)
    c = paper_checks.paper_checks(db, root, "reference-sma", repo_root=root)
    row = c["deployments"][0]
    assert c["blocked"] == [] and abs(row["paper_slippage_bps"] - 5.0) < 1e-6 and row["model_slippage_bps"] == 4.0
    report["backtest"]["avg_slippage_bps"] = 3.0  # 5 > 1.5 × 3
    assert any("1.5× the modelled 3.0" in b for b in paper_checks.paper_checks(db, root, "reference-sma", repo_root=root)["blocked"])


def test_fills_priced_by_the_model_are_not_measured(repo, report):
    root, db = repo
    _deployment(db, touch=False)
    _baseline(db)
    assert any("0 measured fills" in b for b in paper_checks.paper_checks(db, root, "reference-sma", repo_root=root)["blocked"])


def test_a_stale_baseline_blocks(repo, report):
    root, db = repo
    _deployment(db)
    _baseline(db, window="2026-12-02..2026-12-04")
    assert any("re-run it" in b for b in paper_checks.paper_checks(db, root, "reference-sma", repo_root=root)["blocked"])


def test_only_the_newest_deployment_of_a_line_is_judged(repo, report):
    root, db = repo
    _deployment(db, "d-old", created="2026-11-01T00:00:00Z", trades=2, state="stopped")
    _deployment(db, "d1", created="2026-12-01T00:00:00Z")
    _baseline(db)
    c = paper_checks.paper_checks(db, root, "reference-sma", repo_root=root)
    assert [d["deployment_id"] for d in c["deployments"]] == ["d1"] and c["blocked"] == []


def test_a_bad_drift_flag_needs_a_written_explanation_stored_with_the_review(repo, report):
    root, db = repo
    _deployment(db)
    _baseline(db)
    report["flags"] = [{"id": "expectancy", "level": "bad", "text": "Average trade is a loss"}]
    with pytest.raises(AppError) as e:
        promotion.submit_review(db, "reference-sma", "approve", "owner", "twenty sessions ok", data_dir=root, repo_root=root)
    assert e.value.http_status == 412 and "drift" in e.value.message
    why = "December expiry week; the loss is two gap opens the model cannot see"
    promotion.submit_review(db, "reference-sma", "approve", "owner", "twenty sessions ok", drift_explanation=why,
                            data_dir=root, repo_root=root)
    rev = promotion.latest_review(db, "reference-sma")
    assert rev["decision"] == "approve" and rev["drift_explanation"] == why
    assert rev["paper_checks"]["bad_flags"][0]["id"] == "expectancy"


def test_a_strategy_without_a_prereg_is_judged_on_sessions_only(tmp_path, monkeypatch):
    monkeypatch.setenv("PROMOTION_MIN_SESSIONS", "0")
    db = Database(tmp_path / "t.db")
    assert promotion.submit_review(db, "nope", "approve", "owner", "plain approval", data_dir=tmp_path, repo_root=tmp_path)


def test_the_baseline_reruns_the_gated_config_over_the_paper_window_warmed_up(toy, tmp_path):  # noqa: F811
    from datetime import date

    research = _lab(tmp_path)
    dep = {"deployment_id": "d", "capital": "250000", "params_json": json.dumps({"threshold": 5.0}),
           "config_json": json.dumps({"gate": {"prereg": "toy-hold", "underlying": ""}})}
    body = paper_checks.baseline_request(toy["db"], research, dep, (date(2025, 3, 17), date(2025, 3, 28)), toy["settings"])
    assert body["trade_start"] == "2025-03-17" and body["to"] == "2025-03-28" and body["from"] < "2025-03-17"
    assert body["params"]["threshold"] == 5.0 and body["initial_capital"] == "250000"
    assert body["fno"]["underlyings"][0]["symbol"] == "TESTIDX"
