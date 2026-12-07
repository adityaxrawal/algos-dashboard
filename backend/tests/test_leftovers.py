"""M5 leftovers: slippage on fills, stop(square_off=False), session settings, limit-breach events."""

from __future__ import annotations

import time
from datetime import time as dtime

import pandas as pd
import pytest
from test_deployments import (
    NullStrategy,
    _create,
    _Feed,
    _seed_instrument,
    _session_clock,
)

from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.execution.db_journal import DbJournal
from algo_dashboard.execution.paper_worker import PaperWorker
from algo_dashboard.services.deployments import DeploymentService
from algo_dashboard.strategies import registry
from algo_dashboard.types import Fill, Position, ProductType, Side


@pytest.fixture()
def db(tmp_path):
    registry.unregister("null-strat")
    registry.register("null-strat", NullStrategy)
    d = Database(tmp_path / "algo.db")
    _seed_instrument(d)
    yield d
    registry.unregister("null-strat")


def _dep(**over):
    d = {"deployment_id": "dep-1", "strategy_id": "null-strat", "mode": "paper", "params": {"qty": 1},
         "instrument_ids": ["NSE_EQ|GOLD|EQUITY|99|||"], "capital": "100000", "session": {}, "risk": {}}
    d.update(over)
    return d


def _worker(db, tmp_path, **over):
    return PaperWorker(_dep(**over), db=db, feed=_Feed(), journal_root=tmp_path / "j", poll_seconds=0.02, clock=_session_clock)


def test_fill_slippage_is_stored_and_reported(db, tmp_path):
    svc = DeploymentService(db, lambda d: None)
    did = _create(svc)["deployment_id"]
    j = DbJournal(tmp_path / "j", db=db, deployment_id=did, instruments={})
    j.log_order("x", "paper", {"symbol": "GOLD", "side": "BUY", "quantity": 10, "status": "filled", "order_id": "p-1"})
    j.log_fill("x", "paper", Fill(symbol="GOLD", side=Side.BUY, quantity=10, price=100.5, timestamp=pd.Timestamp("2026-12-01 10:00", tz="UTC"),
                                  costs={"brokerage": 1.0}, ref_price=100.0), reason="entry")
    j.log_order("x", "paper", {"symbol": "GOLD", "side": "SELL", "quantity": 10, "status": "filled", "order_id": "p-2"})
    j.log_fill("x", "paper", Fill(symbol="GOLD", side=Side.SELL, quantity=10, price=100.2, timestamp=pd.Timestamp("2026-12-01 11:00", tz="UTC"),
                                  costs={}, ref_price=100.0), reason="exit")
    orders, _ = svc.orders(did)
    by = {o["order_id"].split(":")[1]: o["fills"][0] for o in orders}
    assert by["p-1"]["ref_price"] == "100.0000" and by["p-1"]["slippage"] == "0.5000" and by["p-1"]["slippage_bps"] == "50.00"
    assert by["p-2"]["slippage"] == "-0.2000"  # a SELL above the reference is *better* than reference
    assert "_ref_price" not in by["p-1"]["costs"] and by["p-1"]["costs"] == {"brokerage": "1.0000"}
    svc.shutdown()


@pytest.mark.parametrize(("square_off", "expected_qty"), [(True, 0), (False, 5)])
def test_stop_square_off_flag_is_honoured(db, tmp_path, square_off, expected_qty):
    w = _worker(db, tmp_path)
    w.start()
    time.sleep(0.2)
    loop = w._loop
    with loop._state_lock:
        loop.portfolio.positions["GOLD"] = Position(symbol="GOLD", quantity=5, avg_price=100.0, product=ProductType.INTRADAY)
        loop.prices["GOLD"] = 100.0
    w.stop(square_off=square_off)
    assert loop.portfolio.positions["GOLD"].quantity == expected_qty


def test_session_settings_are_applied_and_validated(db, tmp_path):
    w = _worker(db, tmp_path, session={"entry_start": "10:00", "entry_end": "11:00", "square_off": "11:30"})
    w.start()
    try:
        assert w._loop.cfg.entry_start == dtime(10, 0) and w._loop.cfg.square_off == dtime(11, 30)
        assert w._loop.risk.limits.entry_end == dtime(11, 0)
    finally:
        w.stop()
    w2 = _worker(db, tmp_path)  # no session -> SET-02 defaults
    w2.start()
    try:
        assert w2._loop.cfg.entry_start == dtime(9, 20) and w2._loop.cfg.square_off == dtime(15, 0)
    finally:
        w2.stop()
    svc = DeploymentService(db, lambda d: None)
    with pytest.raises(AppError):
        _create(svc, session={"entry_start": "9am"})
    with pytest.raises(AppError):
        _create(svc, session={"bogus": "10:00"})
    assert _create(svc, session={"entry_start": "9:30"})["session"] == {"entry_start": "09:30"}
    svc.shutdown()


def test_limit_breaches_are_distinguished_from_other_risk_rejects(db, tmp_path):
    svc = DeploymentService(db, lambda d: None)
    did = _create(svc)["deployment_id"]
    j = DbJournal(tmp_path / "j", db=db, deployment_id=did, instruments={})
    base = {"symbol": "GOLD", "side": "BUY", "quantity": 1, "status": "rejected"}
    j.log_order("x", "paper", {**base, "reason": "max positions 3 reached"})
    j.log_order("x", "paper", {**base, "reason": "daily loss limit hit (-31000)"})
    j.log_order("x", "paper", {**base, "reason": "outside entry window"})
    breaches, _ = svc.risk_events(type_="limit_breach")
    rejects, _ = svc.risk_events(type_="risk_reject")
    assert sorted(e["reason"] for e in breaches) == ["daily loss limit hit (-31000)", "max positions 3 reached"]
    assert [e["reason"] for e in rejects] == ["outside entry window"]
    assert len(svc.risk_events()[0]) == 3
    svc.shutdown()
