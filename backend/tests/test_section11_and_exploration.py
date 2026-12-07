"""Tests for Section 11 (11.4 unique index with errored, 11.5 per-dep gauges, 11.6 risk.py Decimal/clock) and PRC-2 exploration log."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal

import pytest

from algo_dashboard.config import Settings
from algo_dashboard.db import Database
from algo_dashboard.execution.risk import RiskLimits, RiskManager
from algo_dashboard.services.deployments import DeploymentService
from algo_dashboard.services.research_guard import ResearchGuard


def test_section11_4_uq_deployments_active_includes_errored(tmp_path):
    db = Database(tmp_path / "test.db")
    now = "2026-12-01T00:00:00Z"
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, created_at, updated_at) "
            "VALUES ('d1', 'reference-sma', 'paper', 'errored', '{}', '{}', '100000', ?, ?)",
            (now, now),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, created_at, updated_at) "
                "VALUES ('d2', 'reference-sma', 'paper', 'running', '{}', '{}', '100000', ?, ?)",
                (now, now),
            )


def test_section11_5_daily_risk_reports_per_deployment_max_positions_and_orders(tmp_path):
    db = Database(tmp_path / "test.db")
    now = "2026-12-01T09:00:00Z"
    with db.transaction() as conn:
        for did, sid in (("d1", "strat-a"), ("d2", "strat-b")):
            conn.execute(
                "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, created_at, updated_at) "
                "VALUES (?, ?, 'paper', 'running', '{}', '{}', '100000', ?, ?)",
                (did, sid, now, now),
            )
        conn.execute(
            "INSERT INTO positions (run_id, symbol, security_id, product, qty, avg_price, realized_pnl, updated_at) VALUES "
            "('d1', 'INFY', '1594', 'CNC', 10, 100.0, 0.0, ?),"
            "('d1', 'TCS', '11536', 'CNC', 5, 200.0, 0.0, ?),"
            "('d2', 'RELIANCE', '2885', 'CNC', 2, 300.0, 0.0, ?)",
            (now, now, now),
        )
    svc = DeploymentService(db, Settings(data_dir=tmp_path))
    dr = svc.daily_risk()
    assert dr["worst_positions"] == 2
    assert dr["worst_orders_today"] == 0


def test_section11_6_risk_manager_uses_clock_and_decimal():
    rm = RiskManager(limits=RiskLimits(max_loss_per_day_inr=1000.0))
    assert isinstance(rm.daily_pnl_date, date)
    rm.record_fill_pnl(Decimal("-100.10"), now=datetime(2026, 12, 1, 10, 0))
    rm.record_fill_pnl(Decimal("-200.20"), now=datetime(2026, 12, 1, 11, 0))
    assert str(rm.daily_pnl_dec) == "-300.30"


def test_prc2_exploration_log_records_unregistered_strategy(tmp_path):
    (tmp_path / "prereg").mkdir()
    (tmp_path / "prereg" / "registry.json").write_text('{"holdout_start": "2025-12-01", "strategies": {}}')
    (tmp_path / "ledger.md").write_text("| date | prereg | run | config_hash | what_changed | window | result | decision |\n|---|---|---|---|---|---|---|---|\n")
    guard = ResearchGuard(tmp_path)
    plan = guard.plan_backtest({
        "strategy_id": "unregistered-strat",
        "symbols": [{"symbol": "INFY"}],
        "timeframe": "daily",
        "from": "2024-01-01",
        "to": "2024-06-01",
        "params": {},
    })
    guard.commit(plan, "backtest", "bt-exp1")
    exp = tmp_path / "exploration.md"
    assert exp.exists()
    text = exp.read_text()
    assert "unregistered-strat" in text
    assert "bt-exp1" in text


def test_alert_worker_daily_summary_uses_ist_day_bounds(tmp_path):
    from algo_dashboard.services.alert_worker import compose_daily_summary

    db = Database(tmp_path / "test.db")
    # 2026-11-30T19:00:00Z == 2026-12-01 00:30 IST (belongs to 2026-12-01 IST)
    # 2026-12-01T19:00:00Z == 2026-12-02 00:30 IST (belongs to 2026-12-02 IST, NOT Dec 1)
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, created_at, updated_at) "
            "VALUES ('d1', 'strat-a', 'paper', 'running', '{}', '{}', '100000', '2026-11-30T00:00:00Z', '2026-11-30T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO orders (order_uid, run_id, correlation_id, symbol, security_id, segment, side, order_type, product, qty, remaining_qty, price, state, created_at, updated_at) "
            "VALUES ('o-in', 'd1', 'c-in', 'INFY', '1594', 'NSE_EQ', 'BUY', 'MARKET', 'CNC', 1, 0, 100.0, 'filled', '2026-11-30T19:00:00Z', '2026-11-30T19:00:00Z'),"
            "('o-out', 'd1', 'c-out', 'TCS', '11536', 'NSE_EQ', 'BUY', 'MARKET', 'CNC', 1, 1, 100.0, 'rejected', '2026-12-01T19:00:00Z', '2026-12-01T19:00:00Z')"
        )
    _subj, body = compose_daily_summary(db, date(2026, 12, 1))
    assert "filled=1" in body
    assert "rejected=1" not in body
