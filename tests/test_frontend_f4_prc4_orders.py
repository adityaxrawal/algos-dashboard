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
    (tmp_path / "docs" / "research" / "ledger.md").write_text(
        "| date | prereg | run | config_hash | what_changed | window | result | decision |\n"
        "|---|---|---|---|---|---|---|---|\n"
        "| 2026-12-01 | prereg-x | §6.2 gate | good-hash | - | 2020..2025 | pass | pass |\n"
    )
    now = "2026-12-01T00:00:00Z"
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, source_run_id, config_hash, created_at, updated_at) "
            "VALUES ('d-good', 'strat-x', 'paper', 'stopped', '{}', '{}', '100000', 'bt-1', 'good-hash', ?, ?)", (now, now)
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
    rows_dec2, _ = orders_svc.list_orders(db, date_from="2026-12-02", date_to="2026-12-02")
    assert len(rows_dec2) == 1
