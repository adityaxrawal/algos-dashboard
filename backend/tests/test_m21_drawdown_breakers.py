"""M21 + MIS-4 tests: sleeve & account drawdown breakers and Expected Shortfall (ES 95%)."""

from __future__ import annotations

import pandas as pd
import pytest

from algo_dashboard.config import Settings
from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.services import drawdown_breaker as db_svc
from algo_dashboard.services.deployments import DeploymentService


def test_m21_drawdown_breaker_trips_and_blocks_start(tmp_path, monkeypatch):
    from algo_dashboard.strategies import registry

    monkeypatch.setenv("LIVE_TRADING_ENABLED", "true")

    registry.discover()
    db = Database(tmp_path / "test.db")
    now = "2026-12-01T09:00:00Z"
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, created_at, updated_at) "
            "VALUES ('d-eq', 'reference-sma', 'live', 'running', '{\"instrument_ids\": [\"NSE_EQ:1333\"]}', '{}', '100000', ?, ?)",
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

    # Starting a new live equity deployment is blocked while the equity/account breaker is tripped
    svc = DeploymentService(db, Settings(data_dir=tmp_path))
    dep2 = svc.create({
        "strategy_id": "reference-sma",
        "mode": "live",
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


class _PauseWorker:
    def __init__(self):
        self.paused = 0

    def preflight(self):
        return [{"id": "feed", "passed": True, "detail": "ok"}]

    def start(self):
        pass

    def pause(self):
        self.paused += 1

    def resume(self):
        pass

    def stop(self, square_off=True):
        pass

    def alive(self):
        return True


def test_m21_trip_pauses_running_deployments_in_scope_and_alerts_once(tmp_path, monkeypatch):
    """QS-RISK-03: a trip pauses new entries in running live deployments (not just future starts) and alerts once;
    paper deployments neither trip the breaker nor get paused by it."""
    from test_deployments import NullStrategy, _create

    from algo_dashboard.services import alerts as alerts_svc
    from algo_dashboard.strategies import registry

    registry.unregister("null-strat")
    registry.register("null-strat", NullStrategy)
    db = Database(tmp_path / "t.db")
    worker = _PauseWorker()
    svc = DeploymentService(db, lambda d: worker, heartbeat_s=60, snapshot_every_s=3600)
    try:
        paper = _create(svc)["deployment_id"]
        svc.start(paper)
        with db.transaction() as conn:  # a 40% paper loss trips nothing
            conn.execute(
                "INSERT INTO deployment_pnl (deployment_id, ts, realized, unrealized, equity) VALUES "
                "(?, '2026-12-01T09:00:00Z', '0.00', '0.00', '500000.00'), (?, '2026-12-01T10:00:00Z', '-200000.00', '0.00', '300000.00')",
                (paper, paper),
            )
        assert svc.enforce_breakers() == []
        assert not any(b["tripped"] for b in db_svc.evaluate(db))
        svc.stop(paper)
        monkeypatch.setenv("LIVE_TRADING_ENABLED", "true")
        did = _create(svc, mode="live")["deployment_id"]
        with db.transaction() as conn:  # running live (the live start gates are tested elsewhere)
            conn.execute("UPDATE deployments SET state = 'running' WHERE deployment_id = ?", (did,))
        svc._workers[did] = worker
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO deployment_pnl (deployment_id, ts, realized, unrealized, equity) VALUES "
                "(?, '2026-12-01T09:00:00Z', '0.00', '0.00', '500000.00'), (?, '2026-12-01T10:00:00Z', '-90000.00', '0.00', '410000.00')",
                (did, did),
            )
        assert svc.enforce_breakers() == [did]
        dep = svc.get(did)
        assert dep["state"] == "paused" and worker.paused == 1 and dep["sleeve"] == "equity"
        assert "drawdown breaker" in (dep["error"] or "")
        # resuming goes through start(), which the tripped breaker refuses
        with pytest.raises(AppError, match="breaker"):
            svc.start(did)
        # a paper deployment still starts while the live breakers are tripped
        paper2 = _create(svc, strategy_id="null-strat")["deployment_id"]
        assert svc.start(paper2)["state"] == "running"
        assert svc.enforce_breakers() == []  # already paused: idempotent
        items, _ = alerts_svc.list_alerts(db, status=None, severity="error", limit=10, after=None)
        subjects = [i["subject"] for i in items]
        assert subjects.count("EQUITY SLEEVE DRAWDOWN BREAKER TRIPPED") == 1
        assert subjects.count("ACCOUNT DRAWDOWN BREAKER TRIPPED") == 1
    finally:
        svc.shutdown()


def test_m21_release_of_a_breaker_that_is_not_tripped_is_refused(tmp_path):
    db = Database(tmp_path / "t.db")
    db_svc.evaluate(db)
    with pytest.raises(AppError) as ei:
        db_svc.release(db, "fno", typed="RELEASE-FNO", reason="nothing to release here at all")
    assert ei.value.http_status == 409
