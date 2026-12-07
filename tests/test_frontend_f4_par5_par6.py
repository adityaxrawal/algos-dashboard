"""F4 tests for PAR-5 (live MTM exposure) and PAR-6 (F&O structures, Greeks, payoff, leg-group flatten)."""

from __future__ import annotations

from algo_dashboard.config import Settings
from algo_dashboard.db import Database
from algo_dashboard.services.deployments import DeploymentService


def _seed_deployment(db: Database, dep_id: str = "d1") -> None:
    now = "2026-12-01T09:00:00Z"
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, created_at, updated_at) "
            "VALUES (?, 'reference-sma', 'paper', 'running', '{}', '{}', '500000', ?, ?)",
            (dep_id, now, now),
        )


def test_par5_positions_return_ltp_unrealized_and_notional(tmp_path):
    db = Database(tmp_path / "test.db")
    _seed_deployment(db)
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO positions (run_id, symbol, security_id, product, qty, avg_price, realized_pnl, opened_at, updated_at, ltp, ltp_ts, spot, leg_group_id) "
            "VALUES ('d1', 'NIFTY-29DEC2026-24000-PE', '1001', 'NRML', -75, 120.0, 0.0, '2026-12-01T09:00:00Z', '2026-12-01T09:05:00Z', 100.0, '2026-12-01T09:05:00Z', 24200.0, 'g1')"
        )
    svc = DeploymentService(db, Settings(data_dir=tmp_path))
    pos = svc.positions("d1")[0]
    assert pos["ltp"] == "100.0000"
    assert pos["ltp_ts"] == "2026-12-01T09:05:00Z"
    assert pos["unrealized"] == "1500.00"  # (-75) * (100 - 120)
    assert pos["notional"] == "1815000.00"  # 75 * 24200
    assert pos["leg_group_id"] == "g1"


def test_par6_iron_condor_structures_math(tmp_path):
    db = Database(tmp_path / "test.db")
    _seed_deployment(db)
    # Iron condor on NIFTY 2026-12-31 expiry, spot 24500, qty=75:
    # Sell 24200 PE @ 100, Buy 24000 PE @ 60  (put wing width = 200, net put credit = 40)
    # Sell 24800 CE @ 90,  Buy 25000 CE @ 50  (call wing width = 200, net call credit = 40)
    # Total net credit per unit = 80 -> net_credit = 80 * 75 = 6000.00
    # Max profit = 6000.00; Max loss = (200 - 80) * 75 = 9000.00
    # Breakevens: 24200 - 80 = 24120.0, 24800 + 80 = 24880.0
    legs = [
        ("NIFTY-31DEC2026-24200-PE", -75, 100.0, 95.0),
        ("NIFTY-31DEC2026-24000-PE", 75, 60.0, 58.0),
        ("NIFTY-31DEC2026-24800-CE", -75, 90.0, 85.0),
        ("NIFTY-31DEC2026-25000-CE", 75, 50.0, 48.0),
    ]
    with db.transaction() as conn:
        for i, (sym, qty, avg, ltp) in enumerate(legs):
            conn.execute(
                "INSERT INTO positions (run_id, symbol, security_id, product, qty, avg_price, realized_pnl, opened_at, updated_at, ltp, ltp_ts, spot, leg_group_id) "
                "VALUES ('d1', ?, ?, 'NRML', ?, ?, 0.0, '2026-12-01T09:00:00Z', '2026-12-01T09:05:00Z', ?, '2026-12-01T09:05:00Z', 24500.0, 'ic-1')",
                (sym, str(1000 + i), qty, avg, ltp),
            )
    svc = DeploymentService(db, Settings(data_dir=tmp_path))
    structs = svc.structures("d1")
    assert len(structs) == 1
    s = structs[0]
    assert s["group_id"] == "ic-1"
    assert len(s["legs"]) == 4
    assert s["net_credit"] == "6000.00"
    assert s["max_profit"] == "6000.00"
    assert s["max_loss"] == "9000.00"
    assert s["breakevens"] == [24120.0, 24880.0]
    assert s["spot"] == "24500.00"
    assert s["underlying"] == "NIFTY"
    assert s["expiry"] == "2026-12-31"
    assert [leg["strike"] for leg in s["legs"]] == [24000.0, 24200.0, 24800.0, 25000.0]
    assert s["dte"] >= 0
    assert set(s["greeks"].keys()) >= {"delta", "gamma", "theta", "vega"}
    # Unrealized: (-75*(95-100)) + (75*(58-60)) + (-75*(85-90)) + (75*(48-50)) = 375 - 150 + 375 - 150 = 450.00
    assert s["unrealized"] == "450.00"


def test_par6_structures_parse_the_platform_symbol_format():
    """Structures must read the contract symbols the platform itself writes (fno_reference.format_*_symbol)."""
    from datetime import date

    from algo_dashboard.data.fno_reference import (
        format_future_symbol,
        format_option_symbol,
    )
    from algo_dashboard.services.structures import build_structures

    put = format_option_symbol("BANKNIFTY", date(2026, 12, 29), 52000, "PE")
    fut = format_future_symbol("BANKNIFTY", date(2026, 12, 29))
    rows = [
        {"symbol": put, "qty": 30, "avg_price": 200.0, "ltp": 210.0, "spot": 52500.0, "leg_group_id": "g"},
        {"symbol": fut, "qty": 30, "avg_price": 52400.0, "ltp": 52500.0, "spot": 52500.0, "leg_group_id": "g"},
    ]
    s = build_structures(rows, date(2026, 12, 8))[0]
    legs = {leg["symbol"]: leg for leg in s["legs"]}
    assert legs[put]["strike"] == 52000.0 and legs[put]["option_type"] == "PE" and legs[put]["expiry"] == "2026-12-29"
    assert legs[fut]["strike"] is None and legs[fut]["expiry"] == "2026-12-29"
    assert s["underlying"] == "BANKNIFTY" and s["dte"] == 21
    # protective put on a long future: loss is bounded below the strike, profit is not
    assert s["max_profit"] is None and s["max_loss"] is not None
    assert 0 < s["greeks"]["delta"] < 30  # long future (+30) hedged by a long put (negative delta)


class _LegWorker:
    def __init__(self, calls, fail=()):
        self.calls, self.fail = calls, set(fail)

    def preflight(self):
        return [{"id": "feed", "passed": True, "detail": "ok"}]

    def start(self):
        pass

    def pause(self):
        pass

    def resume(self):
        pass

    def stop(self, square_off=True):
        pass

    def alive(self):
        return True

    def flatten(self, symbol):
        self.calls.append(symbol)
        return {"symbol": symbol, "ok": symbol not in self.fail}


def _condor(db, did):
    legs = [("NIFTY-31DEC2026-24000-PE", 75), ("NIFTY-31DEC2026-24200-PE", -75),
            ("NIFTY-31DEC2026-24800-CE", -75), ("NIFTY-31DEC2026-25000-CE", 75)]
    with db.transaction() as conn:
        for sym, qty in legs:
            conn.execute(
                "INSERT INTO positions (run_id, symbol, security_id, product, qty, avg_price, realized_pnl, opened_at, updated_at, leg_group_id) "
                "VALUES (?, ?, '1', 'NRML', ?, 50.0, 0.0, NULL, '2026-12-01T09:00:00Z', 'ic-1')", (did, sym, qty))


def _running(tmp_path, worker):
    from test_deployments import NullStrategy, _create

    from algo_dashboard.strategies import registry

    registry.unregister("null-strat")
    registry.register("null-strat", NullStrategy)
    db = Database(tmp_path / "t.db")
    svc = DeploymentService(db, lambda d: worker, heartbeat_s=60, snapshot_every_s=3600)
    did = _create(svc)["deployment_id"]
    svc.start(did)
    return db, svc, did


def test_par6_flatten_structure_closes_short_legs_first_and_audits(tmp_path):
    calls: list[str] = []
    db, svc, did = _running(tmp_path, _LegWorker(calls))
    try:
        _condor(db, did)
        out = svc.flatten_structure(did, "ic-1")
        assert [r["ok"] for r in out["results"]] == [True] * 4
        # short legs are bought back before the long hedges are sold: never a naked short in between
        assert calls[:2] == ["NIFTY-31DEC2026-24200-PE", "NIFTY-31DEC2026-24800-CE"]
        assert set(calls[2:]) == {"NIFTY-31DEC2026-24000-PE", "NIFTY-31DEC2026-25000-CE"}
        with db.connection() as conn:
            n = conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'structure.flatten'").fetchone()[0]
        assert n == 1
    finally:
        svc.shutdown()


def test_par6_flatten_structure_keeps_hedges_when_a_short_leg_fails(tmp_path):
    import pytest

    from algo_dashboard.errors import AppError

    calls: list[str] = []
    db, svc, did = _running(tmp_path, _LegWorker(calls, fail={"NIFTY-31DEC2026-24200-PE"}))
    try:
        _condor(db, did)
        with pytest.raises(AppError) as ei:
            svc.flatten_structure(did, "ic-1")
        assert ei.value.http_status == 502
        # the long wings stay on while a short leg is still open
        assert "NIFTY-31DEC2026-24000-PE" not in calls and "NIFTY-31DEC2026-25000-CE" not in calls
    finally:
        svc.shutdown()


def test_par6_flatten_structure_unknown_group_is_404(tmp_path):
    import pytest

    from algo_dashboard.errors import AppError

    _db, svc, did = _running(tmp_path, _LegWorker([]))
    try:
        with pytest.raises(AppError) as ei:
            svc.flatten_structure(did, "nope")
        assert ei.value.http_status == 404
    finally:
        svc.shutdown()
