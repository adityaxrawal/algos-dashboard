"""M5 slice 1: deployments schema, lifecycle state machine, recovery (DEP-01..06)."""

from __future__ import annotations

import threading
import time

import pytest
from pydantic import BaseModel, Field

from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.services.deployments import DeploymentService
from algo_dashboard.strategies import Strategy, registry
from algo_dashboard.types import OrderIntent


class _P(BaseModel):
    qty: int = Field(1, gt=0)


class NullStrategy(Strategy):
    name = "null-strat"
    version = "1.0.0"
    summary = "does nothing"
    params_model = _P

    def __init__(self, qty: int = 1) -> None:
        self.qty = qty

    def on_bar(self, ctx) -> list[OrderIntent]:
        return []


class FakeWorker:
    def __init__(self, deployment, ctl):
        self.d = deployment
        self.ctl = ctl
        self.calls: list[str] = []
        self._alive = False

    def preflight(self) -> list[dict]:
        ok = not self.ctl.get("fail_preflight")
        return [{"id": "feed", "passed": ok, "detail": "ok" if ok else "no feed"}]

    def start(self):
        self.calls.append("start")
        self._alive = True

    def pause(self):
        self.calls.append("pause")

    def resume(self):
        self.calls.append("resume")

    def stop(self, square_off: bool = True):
        self.calls.append(f"stop:{square_off}")
        self._alive = False

    def alive(self) -> bool:
        return self._alive and not self.ctl.get("die")


@pytest.fixture()
def svc(tmp_path):
    registry.unregister("null-strat")
    registry.register("null-strat", NullStrategy)
    ctl: dict = {}
    workers: list[FakeWorker] = []

    def factory(dep):
        w = FakeWorker(dep, ctl)
        workers.append(w)
        return w

    db = Database(tmp_path / "algo.db")
    s = DeploymentService(db, factory, heartbeat_s=0.05)
    s.ctl, s.workers, s.db = ctl, workers, db
    yield s
    s.shutdown()
    registry.unregister("null-strat")


def _create(svc, **over):
    body = {
        "strategy_id": "null-strat",
        "mode": "paper",
        "params": {"qty": 3},
        "instrument_ids": ["NSE_EQ|GOLD|EQUITY|99|||"],
        "capital": "500000",
        "session": {},
        "risk": {"max_positions": 2},
    }
    body.update(over)
    return svc.create(body)


def test_migration_7_tables(svc):
    with svc.db.connection() as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        v = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
    assert {"deployments", "kill_switch_events", "risk_limits", "idempotency_keys", "deployment_pnl", "deployment_logs"} <= names
    assert v >= 8


def test_create_validates(svc):
    d = _create(svc)
    assert d["state"] == "created" and d["mode"] == "paper"
    assert d["capital"] == "500000" and d["params"] == {"qty": 3}
    with pytest.raises(AppError) as e:
        _create(svc, strategy_id="nope")
    assert e.value.http_status in (404, 412)
    with pytest.raises(AppError) as e:
        _create(svc, params={"qty": 0})
    assert e.value.error_code == "INVALID_PARAMS"
    with pytest.raises(AppError) as e:
        _create(svc, mode="live")
    assert e.value.error_code == "PRECONDITION_FAILED"
    with pytest.raises(AppError) as e:
        _create(svc, capital="-5")
    assert e.value.error_code == "INVALID_PARAMS"
    with pytest.raises(AppError) as e:
        _create(svc, instrument_ids=[])
    assert e.value.error_code == "INVALID_PARAMS"


def test_lifecycle_and_invalid_transitions(svc):
    d = _create(svc)
    did = d["deployment_id"]
    with pytest.raises(AppError) as e:
        svc.pause(did)  # created -> pause is illegal
    assert e.value.error_code == "CONFLICT"
    assert svc.start(did)["state"] == "running"
    with pytest.raises(AppError) as e:
        svc.start(did)  # already running
    assert e.value.error_code == "CONFLICT"
    assert svc.pause(did)["state"] == "paused"
    assert svc.start(did)["state"] == "running"  # resume
    out = svc.stop(did, square_off=True)
    assert out["state"] == "stopped" and out["stopped_at"]
    assert svc.workers[0].calls == ["start", "pause", "resume", "stop:True"]
    # stopped -> preflight -> running (restart) allowed
    assert svc.start(did)["state"] == "running"
    svc.stop(did)
    with pytest.raises(AppError) as e:
        svc.stop(did)
    assert e.value.error_code == "CONFLICT"
    with pytest.raises(AppError) as e:
        svc.get("missing")
    assert e.value.error_code == "NOT_FOUND"


def test_one_active_per_strategy_mode_and_never_started_stop(svc):
    a = _create(svc)["deployment_id"]
    b = _create(svc)["deployment_id"]
    svc.start(a)
    with pytest.raises(AppError) as e:
        svc.start(b)
    assert e.value.error_code == "CONFLICT"
    assert svc.stop(b)["state"] == "stopped"  # created -> stopped (never started)
    assert len(svc.workers) == 1  # b never got a worker


def test_preflight_failure_marks_failed(svc):
    svc.ctl["fail_preflight"] = True
    did = _create(svc)["deployment_id"]
    with pytest.raises(AppError) as e:
        svc.start(did)
    assert e.value.error_code == "PRECONDITION_FAILED"
    d = svc.get(did)
    assert d["state"] == "failed" and "no feed" in d["error"]


def test_heartbeat_and_worker_death(svc):
    did = _create(svc)["deployment_id"]
    svc.start(did)
    first = svc.get(did)["last_heartbeat_at"]
    time.sleep(0.3)
    assert svc.get(did)["last_heartbeat_at"] > first
    svc.ctl["die"] = True
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and svc.get(did)["state"] != "errored":
        time.sleep(0.05)
    d = svc.get(did)
    assert d["state"] == "errored" and "worker" in d["error"]
    assert svc.stop(did)["state"] == "stopped"  # errored -> stopped cleanup


def test_boot_recovery_marks_interrupted_stopped(svc, tmp_path):
    did = _create(svc)["deployment_id"]
    svc.start(did)
    # simulate a crash: a fresh process (new service) sees a 'running' row with no worker
    svc2 = DeploymentService(Database(tmp_path / "algo.db"), lambda d: FakeWorker(d, {}), heartbeat_s=0.05)
    try:
        assert svc2.recover_on_boot() == 1
        d = svc2.get(did)
        assert d["state"] == "stopped" and d["error"] == "interrupted by restart"
        assert svc2.start(did)["state"] == "running"  # manual restart works
    finally:
        svc2.shutdown()


def test_concurrent_starts_only_one_wins(svc):
    ids = [_create(svc)["deployment_id"] for _ in range(4)]
    results: list[str] = []

    def go(i):
        try:
            svc.start(i)
            results.append("ok")
        except AppError as exc:
            results.append(exc.error_code)

    ts = [threading.Thread(target=go, args=(i,)) for i in ids]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert results.count("ok") == 1 and results.count("CONFLICT") == 3


# ---- real PaperWorker (TradingLoop + PaperBroker) with a fake feed -----------


class _Feed:
    def __init__(self):
        self.n = 0

    def fetch(self, symbols):
        from algo_dashboard.execution.feed import Quote

        self.n += 1
        return {s: Quote(symbol=s, ltp=100.0 + self.n, volume=10.0) for s in symbols}

    def history(self, *a, **k):
        import pandas as pd

        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    daily_history = history


def _session_clock():
    import pandas as pd

    return pd.Timestamp("2026-12-01 11:00", tz="Asia/Kolkata")  # mid-session, deterministic


def _seed_instrument(db, iid="NSE_EQ|GOLD|EQUITY|99|||"):
    with db.transaction() as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(instruments)")]
        row = {
            "instrument_id": iid, "symbol": "GOLD", "name": "Gold", "segment": "NSE_EQ",
            "instrument_type": "EQUITY", "security_id": "99", "lot_size": 1, "tick_size": 0.05,
            "margin_pct": 1.0, "kind": "equity",
        }
        row = {k: v for k, v in row.items() if k in cols}
        for c in cols:
            if c not in row and c in ("synced_at", "updated_at", "created_at"):
                row[c] = "2026-01-01T00:00:00Z"
        conn.execute(
            f"INSERT INTO instruments ({','.join(row)}) VALUES ({','.join('?' for _ in row)})", list(row.values())  # nosec B608 - placeholders / constant identifiers only
        )


def test_paper_worker_runs_isolated_loop(tmp_path):
    from algo_dashboard.execution.paper_worker import PaperWorker

    registry.unregister("null-strat")
    registry.register("null-strat", NullStrategy)
    db = Database(tmp_path / "algo.db")
    _seed_instrument(db)

    def factory(dep):
        return PaperWorker(dep, db=db, feed=_Feed(), journal_root=tmp_path / "dep" / dep["deployment_id"], poll_seconds=0.05, clock=_session_clock)

    s = DeploymentService(db, factory, heartbeat_s=0.05)
    try:
        a = _create(s)["deployment_id"]
        b = _create(s, strategy_id="null-strat", mode="paper")["deployment_id"]
        assert s.start(a)["state"] == "running"
        time.sleep(0.3)
        assert s.get(a)["state"] == "running"  # loop is alive and polling
        s.pause(a)
        assert s.start(a)["state"] == "running"
        # one active per (strategy, mode): b conflicts while a runs
        with pytest.raises(AppError):
            s.start(b)
        assert s.stop(a)["state"] == "stopped"
        assert (tmp_path / "dep" / a).exists()  # own journal dir
    finally:
        s.shutdown()
        registry.unregister("null-strat")


def test_paper_worker_preflight_unknown_instrument(tmp_path):
    from algo_dashboard.execution.paper_worker import PaperWorker

    registry.unregister("null-strat")
    registry.register("null-strat", NullStrategy)
    db = Database(tmp_path / "algo.db")
    try:
        dep = {
            "deployment_id": "dep-x", "strategy_id": "null-strat", "mode": "paper", "params": {"qty": 1},
            "instrument_ids": ["NSE_EQ|NOPE|EQUITY|1|||"], "capital": "1000", "session": {}, "risk": {},
        }
        checks = PaperWorker(dep, db=db, feed=_Feed(), journal_root=tmp_path / "j").preflight()
        assert any(c["id"] == "instruments" and not c["passed"] for c in checks)
    finally:
        registry.unregister("null-strat")


def test_paper_worker_kill_snapshot_and_logs(tmp_path):
    from algo_dashboard.execution.paper_worker import PaperWorker

    registry.unregister("null-strat")
    registry.register("null-strat", NullStrategy)
    db = Database(tmp_path / "algo.db")
    _seed_instrument(db)
    dep = {
        "deployment_id": "dep-k", "strategy_id": "null-strat", "mode": "paper", "params": {"qty": 1},
        "instrument_ids": ["NSE_EQ|GOLD|EQUITY|99|||"], "capital": "100000", "session": {}, "risk": {},
        "global_risk": {"max_positions": 1},
    }
    w = PaperWorker(dep, db=db, feed=_Feed(), journal_root=tmp_path / "j", poll_seconds=0.05, clock=_session_clock)
    try:
        w.start()
        time.sleep(0.3)
        snap = w.snapshot()
        assert snap["equity"] == pytest.approx(100000.0) and snap["positions"] == []
        w.kill()
        assert w._loop.risk.kill_switch is True and w._loop._paused is True
        assert w._loop._square_off_done is False  # EOD square-off stays armed
        w.release_kill()
        assert w._loop.risk.kill_switch is False and w._loop._paused is True  # stays paused until resumed
        assert w._loop.risk.limits.max_positions == 1  # global cap applied
        w.drain_logs()  # callable and non-raising
    finally:
        w.stop()
        registry.unregister("null-strat")
