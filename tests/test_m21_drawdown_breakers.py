"""M21 + MIS-4 tests: sleeve & account drawdown breakers and Expected Shortfall (ES 95%)."""

from __future__ import annotations

import pandas as pd
import pytest

from algo_dashboard.config import Settings
from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.services import drawdown_breaker as db_svc
from algo_dashboard.services.deployments import DeploymentService


def test_m21_drawdown_breaker_trips_and_blocks_start(tmp_path):
    from algo_dashboard.strategies import registry

    registry.discover()
    db = Database(tmp_path / "test.db")
    now = "2026-12-01T09:00:00Z"
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, created_at, updated_at) "
            "VALUES ('d-eq', 'reference-sma', 'paper', 'running', '{\"instrument_ids\": [\"NSE_EQ:1333\"]}', '{}', '100000', ?, ?)",
            (now, now),
        )
        # Peak 100000, then dropped to 84000 (-16% drawdown -> trips 15% equity & account breakers)
        conn.execute(
            "INSERT INTO deployment_pnl (deployment_id, ts, realized, unrealized, equity) VALUES "
            "('d-eq', '2026-12-01T09:00:00Z', '0.00', '0.00', '100000.00'),"
            "('d-eq', '2026-12-01T10:00:00Z', '-16000.00', '0.00', '84000.00')"
        )
    breakers = {b["scope"]: b for b in db_svc.evaluate(db)}
    assert breakers["equity"]["tripped"] is True
    assert breakers["equity"]["drawdown_pct"] == pytest.approx(16.0, abs=0.1)
    assert breakers["account"]["tripped"] is True
    assert breakers["fno"]["tripped"] is False

    # Starting a new equity deployment is blocked while equity/account breaker is tripped
    svc = DeploymentService(db, Settings(data_dir=tmp_path))
    dep2 = svc.create({
        "strategy_id": "reference-sma",
        "mode": "paper",
        "params": {},
        "instrument_ids": ["NSE_EQ:1333"],
        "capital": "100000",
    })
    with pytest.raises(AppError, match="breaker"):
        svc.start(dep2["deployment_id"])


def test_m21_drawdown_breaker_release_requires_typed_phrase_and_reason(tmp_path):
    db = Database(tmp_path / "test.db")
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO drawdown_breakers (scope, peak_equity, peak_date, current_equity, drawdown_pct, limit_pct, tripped, tripped_at, updated_at) "
            "VALUES ('equity', 100000.0, '2026-12-01', 84000.0, 16.0, 15.0, 1, '2026-12-01T10:00:00Z', '2026-12-01T10:00:00Z')"
        )
    with pytest.raises(AppError):
        db_svc.release(db, "equity", typed="WRONG", reason="reviewed risk and reduced size")
    with pytest.raises(AppError):
        db_svc.release(db, "equity", typed="RELEASE-EQUITY", reason="short")

    out = db_svc.release(db, "equity", typed="RELEASE-EQUITY", reason="reviewed risk and halved position size")
    assert out["tripped"] is False
    assert out["scope"] == "equity"


def test_m21_expected_shortfall_95():
    from algo_dashboard.backtest.analytics import expected_shortfall_95

    # 20 daily returns: worst 5% (1 day) is -10.0%, rest are +1.0%
    rets = pd.Series([-0.10] + [0.01] * 19)
    es = expected_shortfall_95(rets)
    assert es == pytest.approx(10.0, abs=0.01)
