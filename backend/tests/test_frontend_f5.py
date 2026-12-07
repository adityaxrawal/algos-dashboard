"""F5 tests for PAR-1 (universe expansion), PAR-2 (segment resolution), and PAR-3 (run history filters)."""

from __future__ import annotations

from algo_dashboard.config import Settings
from algo_dashboard.db import Database
from algo_dashboard.services import backtest as bt_svc
from algo_dashboard.services.deployments import DeploymentService


def test_par1_and_par2_resolve_universe_and_segments(tmp_path):
    db = Database(tmp_path / "test.db")
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO instruments (instrument_id, symbol, name, segment, instrument_type, security_id, lot_size) "
            "VALUES ('IDX_I:13', 'NIFTY', 'NIFTY 50', 'IDX_I', 'INDEX', '13', 1),"
            "('NSE_EQ:1594', 'INFY', 'Infosys', 'NSE_EQ', 'EQUITY', '1594', 1),"
            "('NSE_EQ:11536', 'TCS', 'TCS', 'NSE_EQ', 'EQUITY', '11536', 1)"
        )
    u_dir = tmp_path / "universes"
    u_dir.mkdir(parents=True)
    (u_dir / "test-pit.csv").write_text("symbol,valid_from,valid_to\nINFY,2020-01-01,2026-12-31\nTCS,2020-01-01,2026-12-31\n")

    # PAR-2: segment resolution from instruments master
    req_idx = bt_svc.validate_request({
        "strategy_id": "reference-sma",
        "symbols": [{"symbol": "NIFTY"}],
        "timeframe": "daily",
        "from": "2024-01-01",
        "to": "2024-06-01",
    })
    bt_svc.resolve_symbols_from_db(req_idx, db, tmp_path)
    assert req_idx["symbols"][0]["segment"] == "IDX_I"
    assert req_idx["symbols"][0]["instrument"] == "INDEX"

    # PAR-1: universe expansion when symbols=[] and universe.name is set
    req_uni = bt_svc.validate_request({
        "strategy_id": "reference-sma",
        "symbols": [],
        "universe": {"name": "test-pit"},
        "timeframe": "daily",
        "from": "2024-01-01",
        "to": "2024-06-01",
    })
    bt_svc.resolve_symbols_from_db(req_uni, db, tmp_path)
    assert [s["symbol"] for s in req_uni["symbols"]] == ["INFY", "TCS"]


def test_par1_deployment_create_from_universe(tmp_path):
    from algo_dashboard.strategies import registry

    registry.discover()
    db = Database(tmp_path / "test.db")
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO instruments (instrument_id, symbol, name, segment, instrument_type, security_id, lot_size) "
            "VALUES ('NSE_EQ:1594', 'INFY', 'Infosys', 'NSE_EQ', 'EQUITY', '1594', 1)"
        )
    u_dir = tmp_path / "universes"
    u_dir.mkdir(parents=True)
    (u_dir / "test-pit.csv").write_text("symbol,valid_from,valid_to\nINFY,2020-01-01,2099-12-31\n")

    svc = DeploymentService(db, Settings(data_dir=tmp_path))
    dep = svc.create({
        "strategy_id": "reference-sma",
        "mode": "paper",
        "params": {},
        "universe": "test-pit",
        "capital": "100000",
    })
    assert dep["instrument_ids"] == ["NSE_EQ:1594"]


def test_par3_list_runs_filters_by_status_and_dates(tmp_path):
    db = Database(tmp_path / "test.db")
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO backtest_runs (run_id, strategy, config_hash, code_git_hash, data_version_hash, date_from, date_to, timeframe, status, created_at) "
            "VALUES ('r1', 'reference-sma', 'h1', 'g1', 'd1', '2024-01-01', '2024-06-01', 'daily', 'completed', '2026-12-01T09:00:00Z'),"
            "('r2', 'reference-sma', 'h2', 'g1', 'd1', '2024-01-01', '2024-06-01', 'daily', 'failed', '2026-12-02T09:00:00Z')"
        )
    rows, _ = bt_svc.list_runs(db, status="completed", date_from="2026-12-01", date_to="2026-12-01")
    assert [r["run_id"] for r in rows] == ["r1"]


def _dual_listed(db):
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO instruments (instrument_id, symbol, name, segment, instrument_type, security_id, lot_size) VALUES "
            "('BSE_EQ:500325', 'RELIANCE', 'Reliance', 'BSE_EQ', 'EQUITY', '500325', 1),"
            "('NSE_EQ:2885', 'RELIANCE', 'Reliance', 'NSE_EQ', 'EQUITY', '2885', 1)"
        )


def test_par2_requested_segment_is_kept_when_the_master_has_it(tmp_path):
    """BSE_EQ:… sorts before NSE_EQ:…; resolution must not silently move an NSE backtest to the BSE listing."""
    db = Database(tmp_path / "test.db")
    _dual_listed(db)
    base = {"strategy_id": "reference-sma", "timeframe": "daily", "from": "2024-01-01", "to": "2024-06-01"}
    nse = bt_svc.validate_request({**base, "symbols": [{"symbol": "RELIANCE"}]})
    bt_svc.resolve_symbols_from_db(nse, db, tmp_path)
    assert (nse["symbols"][0]["segment"], nse["symbols"][0]["security_id"]) == ("NSE_EQ", "2885")
    bse = bt_svc.validate_request({**base, "symbols": [{"symbol": "RELIANCE", "segment": "BSE_EQ"}]})
    bt_svc.resolve_symbols_from_db(bse, db, tmp_path)
    assert (bse["symbols"][0]["segment"], bse["symbols"][0]["security_id"]) == ("BSE_EQ", "500325")


def test_par1_deployment_universe_takes_one_nse_listing_per_member(tmp_path):
    from algo_dashboard.strategies import registry

    registry.discover()
    db = Database(tmp_path / "test.db")
    _dual_listed(db)
    (tmp_path / "universes").mkdir()
    (tmp_path / "universes" / "test-pit.csv").write_text("symbol,valid_from,valid_to\nRELIANCE,2020-01-01,2099-12-31\n")
    svc = DeploymentService(db, Settings(data_dir=tmp_path))
    dep = svc.create({"strategy_id": "reference-sma", "mode": "paper", "params": {}, "universe": "test-pit", "capital": "100000"})
    assert dep["instrument_ids"] == ["NSE_EQ:2885"]


def test_par1_universe_expansion_has_its_own_cap(tmp_path, monkeypatch):
    import pytest

    from algo_dashboard.errors import AppError

    db = Database(tmp_path / "test.db")
    (tmp_path / "universes").mkdir()
    rows = "".join(f"S{i:04d},2020-01-01,2026-12-31\n" for i in range(12))
    (tmp_path / "universes" / "big.csv").write_text("symbol,valid_from,valid_to\n" + rows)
    body = {"strategy_id": "reference-sma", "symbols": [], "universe": {"name": "big"}, "timeframe": "daily",
            "from": "2024-01-01", "to": "2024-06-01"}
    monkeypatch.setattr(bt_svc, "MAX_SYMBOLS", 5)  # more than a hand-picked list may hold ...
    req = bt_svc.validate_request(body)
    bt_svc.resolve_symbols_from_db(req, db, tmp_path)
    assert len(req["symbols"]) == 12  # ... is fine for a universe
    monkeypatch.setattr(bt_svc, "MAX_UNIVERSE_SYMBOLS", 10)
    req = bt_svc.validate_request(body)
    with pytest.raises(AppError) as ei:
        bt_svc.resolve_symbols_from_db(req, db, tmp_path)
    assert ei.value.http_status == 400 and ei.value.details["members"] == 12
