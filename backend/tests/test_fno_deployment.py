"""M16 — F&O deployments: create validation, limits, preflight, and a real run in-thread and in a child process."""

from __future__ import annotations

import os
import time

import iso_strategies
import pandas as pd
import pytest
from test_deployments import _session_clock
from test_fno_live import EXPIRIES, _master, _sym

from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.execution.feed import Quote
from algo_dashboard.execution.isolated import IsolatedWorker
from algo_dashboard.execution.paper_worker import PaperWorker, effective_limits
from algo_dashboard.services.deployments import DeploymentService

NIFTY_ID = "IDX_I|NIFTY|EQUITY|13|||"
FNO = {"underlyings": [{"symbol": "NIFTY", "security_id": "13", "kind": "index"}], "offsets": 2, "expiry_code": 1}


def _seed_nifty(db):
    with db.transaction() as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(instruments)")]
        row = {"instrument_id": NIFTY_ID, "symbol": "NIFTY", "name": "Nifty 50", "segment": "IDX_I", "instrument_type": "EQUITY",
               "security_id": "13", "lot_size": 1, "tick_size": 0.05, "margin_pct": 1.0, "kind": "index"}
        row = {k: v for k, v in row.items() if k in cols}
        for c in cols:
            if c not in row and c in ("synced_at", "updated_at", "created_at"):
                row[c] = "2026-01-01T00:00:00Z"
        conn.execute(f"INSERT INTO instruments ({','.join(row)}) VALUES ({','.join('?' for _ in row)})", list(row.values()))  # nosec B608 - placeholders / constant identifiers only


def _write_master(tmp_path):
    d = tmp_path / "instruments"
    d.mkdir(exist_ok=True)
    _master().to_csv(d / "NSE_FNO.csv", index=False)


class ChainFeed:
    """Quotes for whatever it has been told about; records what the loop registers/watches (all calls cross the RPC boundary in child mode)."""

    def __init__(self):
        self.known: dict = {}
        self.watched: list = []

    def register_instruments(self, items):
        self.known.update(items)

    def watch_option_chains(self, specs, interval_s=20.0):
        self.watched = list(specs)

    def option_chain_snapshot(self):
        return {}

    def fetch(self, symbols):
        return {s: Quote(symbol=s, ltp=25700.0 if s == "NIFTY" else 100.0, volume=10.0, ts=pd.Timestamp("2026-12-01 11:00", tz="Asia/Kolkata")) for s in symbols}

    def history(self, *a, **k):
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    daily_history = history


def _ticking(step_s: float = 60.0):
    """A clock that moves forward on every read (bars close as the loop polls); mid-session on 2026-12-01 (a Tuesday)."""
    state = {"t": pd.Timestamp("2026-12-01 09:30", tz="Asia/Kolkata")}

    def clock():
        state["t"] += pd.Timedelta(seconds=step_s)
        return state["t"]

    return clock


def _dep(**over):
    d = {"deployment_id": "dep-fno1", "strategy_id": "iso-fno-call", "mode": "paper", "params": {"qty": 65}, "state": "created",
         "instrument_ids": [NIFTY_ID], "capital": "2000000", "session": {}, "risk": {}, "sizing": {}, "global_risk": {}, "portfolio_limits": {},
         "fno": FNO, "allow_overnight": True}
    d.update(over)
    return d


def _wait(pred, timeout=25.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.1)
    return False


@pytest.fixture()
def env(tmp_path):
    db = Database(tmp_path / "algo.db")
    _seed_nifty(db)
    _write_master(tmp_path)
    iso_strategies.register()
    yield db, tmp_path
    iso_strategies.unregister()


# ---- limits + create ----------------------------------------------------------------------------------------------------------


def test_overnight_and_short_options_are_opt_in_per_deployment():
    base = effective_limits({"mode": "paper"})
    assert base.allow_overnight is False and base.allow_short_options is False
    on = effective_limits({"mode": "paper", "allow_overnight": True, "fno": {"allow_shorts": True}})
    assert on.allow_overnight is True and on.allow_short_options is True
    assert effective_limits({"mode": "paper", "fno": {"allow_shorts": False}}).allow_short_options is False


def test_create_stores_and_validates_the_fno_block(env):
    db, _ = env
    svc = DeploymentService(db, lambda d: None)
    dep = svc.create({"strategy_id": "iso-fno-call", "mode": "paper", "params": {"qty": 65}, "instrument_ids": [NIFTY_ID], "capital": "2000000",
                      "fno": {**FNO, "expiry_kind": "monthly"}, "allow_overnight": True})
    got = svc.get(dep["deployment_id"])
    assert got["fno"]["expiry_kind"] == "monthly" and got["fno"]["underlyings"][0]["symbol"] == "NIFTY" and got["allow_overnight"] is True
    base = {"strategy_id": "iso-fno-call", "mode": "paper", "params": {"qty": 65}, "instrument_ids": [NIFTY_ID], "capital": "2000000"}
    with pytest.raises(AppError) as e:
        svc.create({**base, "fno": {"underlyings": []}})
    assert e.value.error_code == "INVALID_PARAMS"
    with pytest.raises(AppError):
        svc.create({**base, "allow_overnight": "yes"})
    plain = svc.get(svc.create(base)["deployment_id"])
    assert plain["fno"] == {} and plain["allow_overnight"] is False


# ---- preflight ----------------------------------------------------------------------------------------------------------------


def test_preflight_demands_the_master_and_the_underlying_among_the_instruments(env, tmp_path):
    db, _ = env
    ok = PaperWorker(_dep(), db=db, feed=ChainFeed(), journal_root=tmp_path / "j").preflight()
    assert all(c["passed"] for c in ok) and {"fno_master", "fno_underlyings"} <= {c["id"] for c in ok}
    (tmp_path / "instruments" / "NSE_FNO.csv").unlink()
    bad = {c["id"]: c for c in PaperWorker(_dep(), db=db, feed=ChainFeed(), journal_root=tmp_path / "j").preflight()}
    assert not bad["fno_master"]["passed"] and "sync instruments" in bad["fno_master"]["detail"]
    _write_master(tmp_path)
    other = _dep(fno={**FNO, "underlyings": [{"symbol": "BANKNIFTY", "security_id": "25", "kind": "index"}]})
    bad2 = {c["id"]: c for c in PaperWorker(other, db=db, feed=ChainFeed(), journal_root=tmp_path / "j").preflight()}
    assert not bad2["fno_master"]["passed"] and not bad2["fno_underlyings"]["passed"]


# ---- real runs ----------------------------------------------------------------------------------------------------------------

CALL = _sym(EXPIRIES[0], 25700.0, "CE")


def test_a_paper_deployment_trades_an_option_through_the_chain_in_a_thread(env, tmp_path):
    db, _ = env
    feed = ChainFeed()
    w = PaperWorker(_dep(), db=db, feed=feed, journal_root=tmp_path / "j", poll_seconds=0.02, clock=_ticking())
    w.start()
    try:
        assert _wait(lambda: w._loop is not None and w._loop._pending_orders is not None and w._loop.portfolio.positions.get(CALL) is not None
                     and w._loop.portfolio.positions[CALL].quantity == 65)
        assert CALL in feed.known and feed.watched[0][2] == EXPIRIES[0]  # the feed was told about the contract and which chains to poll
        assert w._loop.instruments[CALL].lot_size == 65
    finally:
        w.stop(square_off=False)


def test_the_same_deployment_runs_in_a_child_process(env, tmp_path):
    db, _ = env
    feed = ChainFeed()
    inner = PaperWorker(_dep(deployment_id="dep-fno2"), db=db, feed=feed, journal_root=tmp_path / "j", poll_seconds=0.05, clock=_session_clock)
    w = IsolatedWorker(inner, db_path=tmp_path / "algo.db", plugin_modules=["iso_strategies:register"], extra_sys_path=[os.path.dirname(__file__)],
                       clock_spec={"kind": "ticking", "iso": "2026-12-01 09:30", "step_s": 60})
    try:
        assert all(c["passed"] for c in w.preflight())
        w.start()
        assert w.pid and w.pid != os.getpid()
        assert _wait(lambda: w.broker.positions().get(CALL) == 65), "the child's option order never reached the parent's broker"
        assert CALL in feed.known and feed.watched  # discovery crossed the process boundary
    finally:
        w.terminate()
