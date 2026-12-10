"""F4 tests for PRC-4 (deployment config_hash & promotion gate) and Section 11 (IST orders date filter)."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from algo_dashboard.config import Settings
from algo_dashboard.db import Database
from algo_dashboard.services import orders as orders_svc
from algo_dashboard.services import promotion
from algo_dashboard.services.deployments import DeploymentService


def test_prc4_deployment_stores_source_run_and_config_hash(tmp_path):
    from algo_dashboard.strategies import registry

    registry.discover()
    db = Database(tmp_path / "test.db")
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO backtest_runs (run_id, strategy, config_hash, code_git_hash, data_version_hash, date_from, date_to, timeframe, status, created_at) "
            "VALUES ('bt-1', 'reference-sma', 'hash-abc', 'git1', 'data1', '2024-01-01', '2024-06-01', '1D', 'completed', '2026-12-01T00:00:00Z')"
        )
    svc = DeploymentService(db, Settings(data_dir=tmp_path))
    dep = svc.create({
        "strategy_id": "reference-sma",
        "mode": "paper",
        "params": {},
        "instrument_ids": ["NSE_EQ:1333"],
        "capital": "100000",
        "source_run_id": "bt-1",
    })
    assert dep["source_run_id"] == "bt-1"
    assert dep["config_hash"] == "hash-abc"
    assert dep["tested"] is True
    # M31.3 (owner 2026-12-09): a client-sent hash is never trusted — only the run it names, or the gated path
    dep = svc.create({"strategy_id": "reference-sma", "mode": "paper", "params": {}, "instrument_ids": ["NSE_EQ:1333"],
                      "capital": "100000", "config_hash": "a-gate-hash"})
    assert dep["config_hash"] is None and dep["tested"] is False


def test_prc4_promotion_gate_ignores_untested_config_sessions(tmp_path, monkeypatch):
    monkeypatch.setenv("PROMOTION_MIN_SESSION_MINUTES", "60")
    db = Database(tmp_path / "test.db")
    # Set up a fake repo root with registry.json and ledger.md where strat-x passed §6.2 with config_hash 'good-hash'
    prereg_dir = tmp_path / "docs" / "research" / "prereg"
    prereg_dir.mkdir(parents=True)
    (prereg_dir / "registry.json").write_text(json.dumps({
        "holdout_start": "2025-12-01",
        "strategies": {"strat-x": {"prereg": "prereg-x", "holdout_start": "2025-12-01"}},
    }))
    from algo_dashboard.research.ledger import ResearchLedger, config_hash

    # the real ledger layout (M31.3): the §6.2 pass row, then its hold-out run passed
    gate_cfg = {"strategy": "strat-x", "params": {"n": 1}}
    led = ResearchLedger(tmp_path / "docs" / "research" / "ledger.md")
    led.record("prereg-x", gate_cfg, "§6.2 gate: 5-fold walk-forward", "2020..2025", "r", "pass")
    led.record("prereg-x", {**gate_cfg, "holdout_window": "w"}, "§6.3 hold-out run", "w", "r", "pass", final=True)
    good = config_hash(gate_cfg)
    now = "2026-12-01T00:00:00Z"
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, source_run_id, config_hash, created_at, updated_at) "
            "VALUES ('d-good', 'strat-x', 'paper', 'stopped', '{}', '{}', '100000', 'bt-1', ?, ?, ?)", (good, now, now)
        )
        conn.execute(
            "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, source_run_id, config_hash, created_at, updated_at) "
            "VALUES ('d-bad', 'strat-x', 'paper', 'stopped', '{}', '{}', '100000', NULL, 'wrong-hash', ?, ?)", (now, now)
        )
    # 1 good session + 1 untested session on different days
    promotion.record_heartbeat(db, strategy_id="strat-x", deployment_id="d-good", now=datetime(2026, 12, 1, 4, 0, tzinfo=timezone.utc))
    promotion.record_heartbeat(db, strategy_id="strat-x", deployment_id="d-good", now=datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc))
    promotion.record_heartbeat(db, strategy_id="strat-x", deployment_id="d-bad", now=datetime(2026, 12, 2, 4, 0, tzinfo=timezone.utc))
    promotion.record_heartbeat(db, strategy_id="strat-x", deployment_id="d-bad", now=datetime(2026, 12, 2, 6, 0, tzinfo=timezone.utc))

    status = promotion.gate_status(db, "strat-x", repo_root=tmp_path)
    assert status["sessions"] == 1
    assert status["untested_sessions"] == 1


def test_section11_orders_date_filter_uses_ist_day(tmp_path):
    db = Database(tmp_path / "test.db")
    with db.transaction() as conn:
        # 2026-12-01T19:00:00Z == 2026-12-02 00:30:00 IST
        conn.execute(
            "INSERT INTO orders (order_uid, run_id, correlation_id, symbol, security_id, segment, side, order_type, product, qty, filled_qty, remaining_qty, state, created_at, updated_at) "
            "VALUES ('o1', 'd1', 'c1', 'INFY', '1594', 'NSE_EQ', 'BUY', 'MARKET', 'CNC', 1, 1, 0, 'filled', '2026-12-01T19:00:00Z', '2026-12-01T19:00:00Z')"
        )
    assert orders_svc.count_orders(db, date_from="2026-12-01", date_to="2026-12-01")["count"] == 0
    assert orders_svc.count_orders(db, date_from="2026-12-02", date_to="2026-12-02")["count"] == 1
    rows_dec2, _ = orders_svc.list_orders(db, filters=orders_svc.OrderFilter(date_from="2026-12-02", date_to="2026-12-02"))
    assert len(rows_dec2) == 1


def test_passed_config_hash_is_memoised_and_sees_file_changes(tmp_path, monkeypatch):
    """`_row` asks once per deployment row: the files are parsed once, and re-read only when they change."""
    import json

    from algo_dashboard.services import promotion

    pre = tmp_path / "docs" / "research" / "prereg"
    pre.mkdir(parents=True)
    (pre / "registry.json").write_text(json.dumps({"strategies": {"s": {"prereg": "p1"}}}))
    ledger = tmp_path / "docs" / "research" / "ledger.md"
    from algo_dashboard.research.ledger import ResearchLedger, config_hash

    led = ResearchLedger(tmp_path / "docs" / "research" / "ledger.md")
    led.record("p1", {"a": 0}, "a research run", "w", "r", "note")
    calls = []
    real = promotion._passed_config_hash
    monkeypatch.setattr(promotion, "_passed_config_hash", lambda *a: calls.append(a) or real(*a))
    assert promotion.passed_config_hash("s", tmp_path) == (True, frozenset())
    assert promotion.passed_config_hash("s", tmp_path) == (True, frozenset())
    assert len(calls) == 1
    led.record("p1", {"a": 1}, "§6.2 gate: x", "w", "r", "pass")
    assert promotion.passed_config_hash("s", tmp_path) == (True, frozenset())  # §6.2 alone: the hold-out comes first
    led.record("p1", {"a": 1, "holdout_window": "w"}, "§6.3 hold-out run", "w", "r", "pass", final=True)
    assert promotion.passed_config_hash("s", tmp_path) == (True, frozenset({config_hash({"a": 1})}))
    assert len(calls) == 3
    assert ledger.exists()


def test_a_failed_hold_out_or_another_underlying_never_counts(tmp_path):
    """M31.3: only the §6.2 pass hash of an underlying whose own hold-out run passed links a paper deployment."""
    import json

    from algo_dashboard.research.ledger import ResearchLedger, config_hash
    from algo_dashboard.services import promotion

    pre = tmp_path / "docs" / "research" / "prereg"
    pre.mkdir(parents=True)
    (pre / "registry.json").write_text(json.dumps({"strategies": {"s": {"prereg": "p2"}}}))
    led = ResearchLedger(tmp_path / "docs" / "research" / "ledger.md")
    nifty, bank = {"underlying": "NIFTY", "params": {"z": 1}}, {"underlying": "BANKNIFTY", "params": {"z": 2}}
    led.record("p2", nifty, "§6.2 gate: x", "w", "r", "pass")
    led.record("p2", bank, "§6.2 gate: x", "w", "r", "pass")
    led.record("p2", {**nifty, "holdout_window": "w"}, "§6.3 hold-out run", "w", "r", "pass", final=True)
    led.record("p2", {**bank, "holdout_window": "w"}, "§6.3 hold-out run", "w", "r", "fail", final=True)
    assert promotion.passed_config_hash("s", tmp_path) == (True, frozenset({config_hash(nifty)}))


def test_orders_bad_date_filter_is_a_400_not_a_500(tmp_path):
    import pytest

    from algo_dashboard.errors import AppError
    from algo_dashboard.services import orders as order_svc

    db = Database(tmp_path / "t.db")
    for kw in ({"date_from": "garbage"}, {"date_to": "2026-13-01"}):
        with pytest.raises(AppError) as ei:
            order_svc.list_orders(db, limit=10, filters=order_svc.OrderFilter(**kw))
        assert ei.value.http_status == 400
        with pytest.raises(AppError) as ei:
            order_svc.count_orders(db, **kw)
        assert ei.value.http_status == 400


def test_ist_day_bounds_are_exact_at_midnight():
    from algo_dashboard.services.orders import _ist_bounds

    lo, hi = _ist_bounds("2026-12-01", "2026-12-01")
    first_ms_of_day = "2026-11-30T18:30:00.000Z"  # 00:00:00.000 IST on 2026-12-01
    last_ms_before = "2026-11-30T18:29:59.999Z"
    first_ms_next_day = "2026-12-01T18:30:00.000Z"
    late_first_second = "2026-12-01T18:30:00.500Z"
    assert lo <= first_ms_of_day < hi and not (lo <= last_ms_before)
    assert not (first_ms_next_day < hi) and not (late_first_second < hi)
