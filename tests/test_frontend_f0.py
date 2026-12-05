"""Frontend improvement plan, phase F0 — server side of BUG-1 (today's P&L), BUG-2 (stream-visible states),
BUG-4 (snapshot never drops active deployments) and BUG-5 (orders count)."""

from __future__ import annotations

from datetime import date, datetime, timezone

import test_backtest_api as _api
from test_deployments import FakeWorker, NullStrategy

from algo_dashboard.clock import IST
from algo_dashboard.db import Database
from algo_dashboard.services import orders as order_svc
from algo_dashboard.services.deployments import (
    ACTIVE_STATES,
    STREAM_STATES,
    DeploymentService,
)
from algo_dashboard.strategies import registry

env = _api.env


class _Clock:
    """Minimal injectable clock: 'now' is a fixed UTC instant."""

    def __init__(self, utc: datetime) -> None:
        self._utc = utc

    def now_utc(self) -> datetime:
        return self._utc

    def now_ist(self) -> datetime:
        return self._utc.astimezone(IST)

    def today_ist(self) -> date:
        return self.now_ist().date()

    def sleep(self, seconds: float) -> None:  # pragma: no cover
        pass


def _svc(tmp_path, now_utc: datetime) -> DeploymentService:
    registry.unregister("null-strat")
    registry.register("null-strat", NullStrategy)
    s = DeploymentService(Database(tmp_path / "algo.db"), lambda d: FakeWorker(d, {}), heartbeat_s=0.05,
                          clock=_Clock(now_utc))
    return s


def _dep(svc, dep_id: str, state: str, mode: str = "paper") -> None:
    now = "2026-12-01T00:00:00.000Z"
    with svc.db.transaction() as conn:
        conn.execute(
            "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, '{}', '{}', '100000', ?, ?)",
            (dep_id, f"strat-{dep_id}", mode, state, now, now),  # unique per row: one active deployment per strategy+mode
        )


def _trade(svc, tid: str, dep_id: str, exit_ts: str, net: float) -> None:
    with svc.db.transaction() as conn:
        conn.execute(
            "INSERT INTO trades (trade_id, run_id, symbol, side, qty, entry_price, exit_price, entry_ts, exit_ts, "
            "gross_pnl, costs, net_pnl, branch, tag, reason) VALUES (?, ?, 'X', 'BUY', 1, 100, 100, ?, ?, ?, 0, ?, NULL, 't', 'r')",
            (tid, dep_id, exit_ts, exit_ts, net, net),
        )


def _unrealized(svc, dep_id: str, value: str) -> None:
    with svc.db.transaction() as conn:
        conn.execute(
            "INSERT INTO deployment_pnl (deployment_id, ts, realized, unrealized, equity) VALUES (?, ?, '0', ?, '100000')",
            (dep_id, "2026-12-02T04:00:00.000Z", value),
        )


# ---- BUG-1 -------------------------------------------------------------------------------------------


def test_today_realized_counts_only_the_ist_trading_day(tmp_path):
    # 2026-12-02 00:30 IST == 2026-12-01 19:00 UTC
    svc = _svc(tmp_path, datetime(2026, 12, 1, 19, 0, tzinfo=timezone.utc))
    try:
        _dep(svc, "d1", "running")
        _trade(svc, "t-old", "d1", "2026-12-01T18:29:00+00:00", -8000.0)   # 23:59 IST on 1 Dec  -> yesterday
        _trade(svc, "t-new", "d1", "2026-12-01T18:31:00+00:00", -150.5)    # 00:01 IST on 2 Dec  -> today
        _trade(svc, "t-ist", "d1", "2026-12-02 00:45:00+05:30", 50.0)      # engine str(Timestamp) form, today
        p = svc.pnl("d1")
        assert p["realized"] == "-8100.50"              # lifetime unchanged
        assert p["today_realized"] == "-100.50"         # only 2 Dec IST
        assert p["trading_day"] == "2026-12-02"
    finally:
        svc.shutdown()


def test_daily_risk_is_worst_single_deployment_loss_like_the_engine(tmp_path):
    svc = _svc(tmp_path, datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc))
    try:
        for dep, state in (("a", "running"), ("b", "running"), ("c", "paused"), ("old", "stopped")):
            _dep(svc, dep, state)
        _trade(svc, "ta", "a", "2026-12-02T04:00:00+00:00", -400.0)
        _unrealized(svc, "a", "-100.00")                              # a: -500 today
        _trade(svc, "tb", "b", "2026-12-02T04:00:00+00:00", 900.0)    # winner never offsets another's loss
        _trade(svc, "tc", "c", "2026-12-02T04:00:00+00:00", -300.0)   # c: -300
        _trade(svc, "told", "old", "2026-12-02T04:00:00+00:00", -9999.0)  # stopped: not part of the gauge
        r = svc.daily_risk()
        assert r["trading_day"] == "2026-12-02"
        assert r["worst_loss"] == "500.00" and r["worst_deployment_id"] == "a"
        by = {d["deployment_id"]: d for d in r["deployments"]}
        assert set(by) == {"a", "b", "c"}
        assert by["a"]["today_total"] == "-500.00" and by["b"]["today_total"] == "900.00"
    finally:
        svc.shutdown()


def test_daily_risk_with_no_losses_is_zero(tmp_path):
    svc = _svc(tmp_path, datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc))
    try:
        _dep(svc, "a", "running")
        _trade(svc, "ta", "a", "2026-12-02T04:00:00+00:00", 10.0)
        r = svc.daily_risk()
        assert r["worst_loss"] == "0.00" and r["worst_deployment_id"] is None
    finally:
        svc.shutdown()


# ---- BUG-2 / BUG-4 -----------------------------------------------------------------------------------


def test_stream_states_include_errored_but_lifecycle_constant_is_untouched():
    assert "errored" in STREAM_STATES and "preflight" in STREAM_STATES
    assert set(ACTIVE_STATES) <= set(STREAM_STATES)
    assert "errored" not in ACTIVE_STATES   # restart/shutdown/capital semantics must not change


def test_snapshots_include_errored_deployments_positions(tmp_path):
    svc = _svc(tmp_path, datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc))
    try:
        _dep(svc, "err", "errored")
        _dep(svc, "gone", "stopped")
        snap = svc.stream_snapshot("positions")["by_deployment"]
        assert "err" in snap and "gone" not in snap
        assert "err" in svc.stream_snapshot("pnl")["by_deployment"]
    finally:
        svc.shutdown()


def test_deployment_snapshot_keeps_every_active_one_beyond_the_page_cap(tmp_path):
    svc = _svc(tmp_path, datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc))
    try:
        for i in range(120):
            _dep(svc, f"s{i:03d}", "stopped")
        _dep(svc, "zz-active", "running")   # sorts anywhere; must be present regardless of the cap
        snap = svc.stream_snapshot("deployment")
        ids = {d["deployment_id"] for d in snap["items"]}
        assert "zz-active" in ids
        assert snap["complete"] is False and len(snap["items"]) <= 101
    finally:
        svc.shutdown()


def test_small_deployment_snapshot_is_complete(tmp_path):
    svc = _svc(tmp_path, datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc))
    try:
        _dep(svc, "a", "running")
        assert svc.stream_snapshot("deployment")["complete"] is True
    finally:
        svc.shutdown()


# ---- BUG-5 -------------------------------------------------------------------------------------------


def test_orders_count_is_exact_beyond_the_page_cap_and_reports_rejected(tmp_path):
    svc = _svc(tmp_path, datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc))
    try:
        _dep(svc, "a", "running")
        ts = "2026-12-02T04:00:00.000Z"
        with svc.db.transaction() as conn:
            for i in range(250):
                conn.execute(
                    "INSERT INTO orders (order_uid, run_id, correlation_id, symbol, security_id, segment, side, order_type, "
                    "product, qty, remaining_qty, state, created_at, updated_at) "
                    "VALUES (?, 'a', ?, 'X','1','NSE_EQ','BUY','MARKET','INTRADAY',1,0,?,?,?)",
                    (f"o{i}", f"c{i}", "rejected" if i < 10 else "filled", ts, ts),
                )
        assert order_svc.count_orders(svc.db, date_from="2026-12-02", date_to="2026-12-02") == {"count": 250, "rejected": 10}
        assert order_svc.count_orders(svc.db, date_from="2026-12-03", date_to="2026-12-03") == {"count": 0, "rejected": 0}
    finally:
        svc.shutdown()


# ---- HTTP surface ------------------------------------------------------------------------------------


def test_http_endpoints_expose_daily_risk_orders_count_and_stream_states(env):
    import requests
    from test_backtest_api import _LocalUvicorn

    import algo_dashboard.api as api_mod
    from algo_dashboard.api_v1 import deployments as dep_api

    registry.unregister("null-strat")
    registry.register("null-strat", NullStrategy)
    svc = DeploymentService(Database(env / "data" / "algo.db"), lambda d: FakeWorker(d, {}), heartbeat_s=0.05)
    dep_api.set_service(svc)
    try:
        with _LocalUvicorn(api_mod.app) as srv:
            base = f"{srv.base_url}/api/v1"
            d = requests.get(f"{base}/risk/daily", timeout=10).json()
            assert d["worst_loss"] == "0.00" and d["deployments"] == [] and "trading_day" in d
            assert requests.get(f"{base}/orders/count", timeout=10).json() == {"count": 0, "rejected": 0}
            st = requests.get(f"{base}/system/status", timeout=10).json()
            assert st["deployments"]["stream_states"] == list(STREAM_STATES)
    finally:
        svc.shutdown()


def test_pnl_delta_carries_today_realized(tmp_path, monkeypatch):
    from test_deployments_slice2 import RichWorker

    seen: list[tuple[str, dict]] = []
    monkeypatch.setattr(DeploymentService, "_emit", staticmethod(lambda kind, dep, payload: seen.append((kind, payload))))
    svc = _svc(tmp_path, datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc))
    try:
        _dep(svc, "a", "running")
        _trade(svc, "t1", "a", "2026-12-02T04:00:00+00:00", -25.0)
        _trade(svc, "t0", "a", "2026-12-01T04:00:00+00:00", -75.0)
        svc._persist_snapshot("a", RichWorker({}, {}))
        pnl = [p for k, p in seen if k == "pnl"]
        assert pnl and pnl[0]["realized"] == "-100.00" and pnl[0]["today_realized"] == "-25.00"
        # a new trade today changes only today_realized/realized -> a fresh delta is published
        _trade(svc, "t2", "a", "2026-12-02T04:10:00+00:00", -5.0)
        svc._persist_snapshot("a", RichWorker({}, {}))
        assert [p["today_realized"] for k, p in seen if k == "pnl"] == ["-25.00", "-30.00"]
    finally:
        svc.shutdown()


def test_ui_fallback_state_list_equals_backend_stream_states():
    """BUG-2 contract: the UI's ACTIVE_STATES (utils/portfolio.ts) must equal STREAM_STATES; editing one side fails here."""
    import re
    from pathlib import Path

    ts = (Path(__file__).resolve().parents[1] / "dashboard" / "src" / "utils" / "portfolio.ts").read_text()
    m = re.search(r"export const ACTIVE_STATES = \[([^\]]*)\] as const;", ts)
    assert m, "ACTIVE_STATES not found in portfolio.ts"
    ui = [s.strip().strip('"') for s in m.group(1).split(",") if s.strip()]
    assert sorted(ui) == sorted(STREAM_STATES)
