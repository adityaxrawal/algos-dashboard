"""M13b — process-per-deployment isolation: the RPC layer, then real spawned children.

The child runs the strategy loop; every broker and feed call goes to the PARENT (credentials, the rate limiter and the
real broker state stay in one process). A strategy that crashes or exhausts memory can only kill its own child.
"""

from __future__ import annotations

import multiprocessing as mp
import os
import threading
import time

import iso_strategies
import pandas as pd
import pytest
from test_deployments import _Feed, _seed_instrument, _session_clock

from algo_dashboard.db import Database
from algo_dashboard.errors import AppError, AuthError
from algo_dashboard.execution.isolated import (
    IsolatedWorker,
    RemoteCallError,
    RpcClient,
    RpcServer,
)
from algo_dashboard.execution.paper_worker import PaperWorker
from algo_dashboard.services.deployments import DeploymentService

# ---- RPC layer (threads + a Pipe, no processes) -----------------------------------------------------------------------


class _Target:
    def echo(self, x):
        return x

    def frame(self):
        return pd.DataFrame({"a": [1, 2]})

    def boom(self):
        raise AuthError("token expired")

    def plain(self):
        raise ValueError("bad value")

    def slow(self):
        time.sleep(0.6)
        return "late"

    def _private(self):
        return "no"

    value = 3


@pytest.fixture()
def rpc():
    a, b = mp.Pipe()
    server = RpcServer(a, {"t": _Target()})
    server.start()
    client = RpcClient(b)
    yield client, server
    server.stop()


def test_roundtrips_values_and_dataframes(rpc):
    client, _ = rpc
    assert client.call("t", "echo", {"k": [1, 2]}) == {"k": [1, 2]}
    assert client.call("t", "frame").equals(pd.DataFrame({"a": [1, 2]}))


def test_known_exception_types_survive_the_wire(rpc):
    client, _ = rpc
    with pytest.raises(AuthError, match="token expired"):
        client.call("t", "boom")
    with pytest.raises(ValueError, match="bad value"):
        client.call("t", "plain")


def test_unknown_private_and_non_callable_targets_are_refused(rpc):
    client, _ = rpc
    for target, method in (("nope", "echo"), ("t", "nope"), ("t", "_private"), ("t", "value")):
        with pytest.raises(RemoteCallError):
            client.call(target, method)


def test_a_slow_call_times_out_and_the_channel_recovers(rpc):
    client, _ = rpc
    with pytest.raises(TimeoutError):
        client.call("t", "slow", timeout=0.1)
    time.sleep(0.7)  # the late reply arrives; it must be discarded, not handed to the next caller
    assert client.call("t", "echo", "fresh") == "fresh"


def test_concurrent_callers_each_get_their_own_answer(rpc):
    client, _ = rpc
    out: dict[int, int] = {}

    def work(i):
        for _ in range(30):
            out[i] = client.call("t", "echo", i)
            assert out[i] == i

    threads = [threading.Thread(target=work, args=(i,)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert out == {i: i for i in range(6)}


def test_a_closed_peer_fails_calls_fast_instead_of_hanging():
    a, b = mp.Pipe()
    client = RpcClient(b)
    a.close()
    with pytest.raises((RemoteCallError, EOFError, BrokenPipeError, OSError)):
        client.call("t", "echo", 1, timeout=2)


# ---- real spawned children ----------------------------------------------------------------------------------------------


def _dep(strategy="iso-buyer", dep_id="dep-iso1", **over):
    d = {"deployment_id": dep_id, "strategy_id": strategy, "mode": "paper", "params": {"qty": 5}, "state": "created",
         "instrument_ids": ["NSE_EQ|GOLD|EQUITY|99|||"], "capital": "100000", "session": {}, "risk": {}, "sizing": {},
         "global_risk": {}, "portfolio_limits": {}}
    d.update(over)
    return d


def _wait(pred, timeout=25.0, step=0.1):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(step)
    return False


@pytest.fixture()
def env(tmp_path):
    db = Database(tmp_path / "algo.db")
    _seed_instrument(db)
    iso_strategies.register()  # this process (preflight); the child registers them itself via plugin_modules
    made: list[IsolatedWorker] = []

    def make(dep=None, **kw):
        inner = PaperWorker(dep or _dep(), db=db, feed=_Feed(), journal_root=tmp_path / "j", poll_seconds=0.05, clock=_session_clock)
        w = IsolatedWorker(inner, db_path=tmp_path / "algo.db", plugin_modules=["iso_strategies:register"], extra_sys_path=[os.path.dirname(__file__)], clock_spec={"kind": "ticking", "iso": "2026-12-01 11:00", "step_s": 5}, **kw)
        made.append(w)
        return w

    yield db, make
    for w in made:
        w.terminate()
    iso_strategies.unregister()


def test_the_strategy_runs_in_another_process_and_its_orders_hit_the_parents_broker(env):
    db, make = env
    w = make()
    assert all(c["passed"] for c in w.preflight())
    w.start()
    assert w.alive() and w.pid and w.pid != os.getpid()
    assert _wait(lambda: w.broker.positions().get("GOLD") == 5), "the child's order never reached the parent's broker"
    with db.connection() as conn:  # the child wrote its own journal rows to the shared database
        assert _wait(lambda: conn.execute("SELECT COUNT(*) FROM fills WHERE run_id = 'dep-iso1'").fetchone()[0] >= 1, timeout=10)
    snap = w.snapshot()
    assert any(p["symbol"] == "GOLD" and p["qty"] == 5 for p in snap.get("positions", []))
    w.stop(square_off=True)
    assert _wait(lambda: not w.alive(), timeout=15)
    assert w.broker.positions().get("GOLD", 0) == 0  # square-off went through the parent's broker


def test_pause_and_resume_are_forwarded(env):
    _, make = env
    w = make(_dep(strategy="iso-buyer", dep_id="dep-iso2"))
    w.start()
    w.pause()
    w.resume()
    assert w.alive()
    w.stop(square_off=False)
    assert _wait(lambda: not w.alive(), timeout=15)


def test_a_crashing_strategy_kills_only_its_own_process(env):
    _, make = env
    healthy = make(_dep(strategy="iso-buyer", dep_id="dep-ok"))
    crasher = make(_dep(strategy="iso-crasher", dep_id="dep-bad"))
    healthy.start()
    crasher.start()
    assert _wait(lambda: not crasher.alive(), timeout=20), "the crashing child should be gone"
    assert healthy.alive() and os.getpid()  # the parent (this test) and the healthy deployment are untouched
    assert crasher.exit_code == 3
    healthy.stop(square_off=False)


def test_start_failure_in_the_child_surfaces_as_an_error(env):
    _, make = env
    w = make(_dep(strategy="no-such-strategy", dep_id="dep-none"))
    with pytest.raises(AppError):
        w.start()
    assert not w.alive()


def test_works_under_the_deployment_service(env, tmp_path):
    db, make = env
    svc = DeploymentService(db, lambda dep: make({**_dep(), **{k: dep[k] for k in ("deployment_id", "strategy_id", "mode")}}), heartbeat_s=0.2, snapshot_every_s=0.5)
    try:
        d = svc.create({"strategy_id": "iso-buyer", "mode": "paper", "params": {"qty": 5}, "instrument_ids": ["NSE_EQ|GOLD|EQUITY|99|||"], "capital": "100000"})
        assert svc.start(d["deployment_id"])["state"] == "running"
        assert _wait(lambda: svc.get(d["deployment_id"])["last_heartbeat_at"] is not None, timeout=10)
        assert svc.stop(d["deployment_id"])["state"] == "stopped"
    finally:
        svc.shutdown()


def test_the_concentration_cap_works_across_processes_through_the_database(env):
    db, make = env
    # a 1 % cap on a ₹1,00,000 deployment = ₹1,000: the child's 5-share order at ~₹100+ is ₹500+ ... use a 0.1 % cap to be certain
    dep = _dep(dep_id="dep-cap", portfolio_limits={"max_symbol_concentration_pct": 0.1})
    with db.transaction() as conn:
        conn.execute("INSERT INTO deployments (deployment_id, strategy_id, mode, state, config_json, params_json, capital, created_at, updated_at) "
                     "VALUES ('dep-cap', 'iso-buyer', 'paper', 'running', '{}', '{}', '100000', 'x', 'x')")
    w = make(dep)
    w.start()
    time.sleep(3)  # long enough for the first bar and the refused entry
    assert w.alive()
    assert w.broker.positions().get("GOLD", 0) == 0  # refused by the guard running INSIDE the child
    w.stop(square_off=False)


def test_a_child_whose_parent_disappears_shuts_itself_down(env):
    _, make = env
    w = make(_dep(dep_id="dep-orphan"))
    w.start()
    proc = w._proc
    assert w.alive()
    # simulate the parent dying hard: its RPC/control endpoints vanish without any orderly stop
    w._rpc_server.stop()
    w._ctl.conn.close()
    assert _wait(lambda: proc.poll() is not None, timeout=20), "an orphaned child must not keep running"
