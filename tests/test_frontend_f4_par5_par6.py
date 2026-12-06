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
            "VALUES ('d1', 'NIFTY26DEC24000PE', '1001', 'NRML', -75, 120.0, 0.0, '2026-12-01T09:00:00Z', '2026-12-01T09:05:00Z', 100.0, '2026-12-01T09:05:00Z', 24200.0, 'g1')"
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
        ("NIFTY-2026-12-31-24200-PE", -75, 100.0, 95.0),
        ("NIFTY-2026-12-31-24000-PE", 75, 60.0, 58.0),
        ("NIFTY-2026-12-31-24800-CE", -75, 90.0, 85.0),
        ("NIFTY-2026-12-31-25000-CE", 75, 50.0, 48.0),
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
    assert s["dte"] >= 0
    assert set(s["greeks"].keys()) >= {"delta", "gamma", "theta", "vega"}
    # Unrealized: (-75*(95-100)) + (75*(58-60)) + (-75*(85-90)) + (75*(48-50)) = 375 - 150 + 375 - 150 = 450.00
    assert s["unrealized"] == "450.00"
