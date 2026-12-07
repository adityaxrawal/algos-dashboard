"""M5 AC: RT-01 deployment/positions/pnl/orders frames; kill the socket mid-run, reconnect,
resume -> no duplicated or lost position updates."""

from __future__ import annotations

import asyncio
import json
import time

import pytest
import test_backtest_api as _api
from test_backtest_api import _LocalUvicorn
from test_deployments import NullStrategy, _create
from test_deployments_slice2 import RichWorker
from websockets.asyncio.client import connect

from algo_dashboard.db import Database
from algo_dashboard.execution.db_journal import DbJournal
from algo_dashboard.services.deployments import DeploymentService
from algo_dashboard.strategies import registry

env = _api.env


class MovingWorker(RichWorker):
    """Positions come from a shared mutable list so the test drives every change."""

    def __init__(self, deployment, ctl):
        super().__init__(deployment, ctl)

    def snapshot(self):
        qty = self.ctl.get("qty", 0)
        pos = [{"symbol": "GOLD", "security_id": "99", "product": "INTRADAY", "qty": qty, "avg_price": 100.0}] if qty else []
        return {"equity": 100000.0 + qty, "unrealized": float(qty), "positions": pos}


class Client:
    """Applies frames the way the UI will: a snapshot replaces state and sets the watermark;
    a delta is applied only if its seq is beyond the watermark (state-based positions)."""

    def __init__(self):
        self.watermark = 0
        self.last_seq = 0
        self.positions: dict[str, list] = {}
        self.deployments: dict[str, str] = {}
        self.raw_position_seqs: list[int] = []  # every positions delta delivered (before dedupe)
        self.applied_position_seqs: list[int] = []
        self.applied_qtys: list[int] = []

    def apply(self, frame: dict) -> None:
        if frame["type"] == "heartbeat":
            return
        ch = frame["channel"]
        if frame["type"] == "snapshot":
            data = frame["data"]
            if ch == "positions":
                self.positions = dict(data.get("by_deployment", {}))
            elif ch == "deployment":
                self.deployments = {d["deployment_id"]: d["state"] for d in data.get("items", [])}
            self.watermark = max(self.watermark, frame["seq"])
            self.last_seq = max(self.last_seq, frame["seq"])
            return
        seq = frame["seq"]
        payload = frame["data"]["data"]
        if ch == "positions":
            self.raw_position_seqs.append(seq)
        self.last_seq = max(self.last_seq, seq)
        if seq <= self.watermark:
            return  # stale or duplicate: already covered by what we applied
        self.watermark = seq
        if ch == "positions":
            self.positions[payload["deployment_id"]] = payload["positions"]
            self.applied_position_seqs.append(seq)
            self.applied_qtys.append(payload["positions"][0]["qty"] if payload["positions"] else 0)
        elif ch == "deployment":
            d = payload["deployment"]
            self.deployments[d["deployment_id"]] = d["state"]


async def _pump(ws, client: Client, until, timeout: float = 5.0):
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        if until():
            return
        try:
            raw = await asyncio.wait_for(ws.recv(), 0.5)
        except asyncio.TimeoutError:
            continue
        client.apply(json.loads(raw))
    raise AssertionError("condition not reached before timeout")


@pytest.fixture()
def rt(env):
    import algo_dashboard.api as api_mod
    from algo_dashboard.api_v1 import deployments as dep_api

    registry.unregister("null-strat")
    registry.register("null-strat", NullStrategy)
    ctl: dict = {"qty": 0}
    s = DeploymentService(Database(env / "data" / "algo.db"), lambda d: MovingWorker(d, ctl), heartbeat_s=0.05, snapshot_every_s=0.0)
    dep_api.set_service(s)
    yield api_mod, s, ctl
    s.shutdown()
    dep_api.set_service(None)
    registry.unregister("null-strat")


def test_ws_reconnect_resume_no_lost_or_duplicated_position_updates(rt):
    from algo_dashboard.api_v1.realtime import hub

    api_mod, s, ctl = rt
    did = _create(s)["deployment_id"]

    def missed() -> list[int]:
        return [f["seq"] for f in hub._ring if f["channel"] == "positions" and f["seq"] > resume_from[0]]

    resume_from = [0]

    async def scenario(url: str) -> Client:
        c = Client()
        async with connect(url) as ws:
            await _pump(ws, c, lambda: True)  # no-op; snapshots are consumed below
            s.start(did)
            ctl["qty"] = 1
            await _pump(ws, c, lambda: c.positions.get(did) and c.positions[did][0]["qty"] == 1)
            ctl["qty"] = 2
            await _pump(ws, c, lambda: c.positions[did][0]["qty"] == 2)
            assert c.deployments.get(did) == "running"
            last = c.last_seq
            resume_from[0] = last
            await ws.close()  # socket dies mid-run

        # changes happen while we are away
        for q in (3, 4, 5, 6):
            ctl["qty"] = q
            await asyncio.sleep(0.15)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not any(
            f["channel"] == "positions" and f["data"]["data"]["positions"] and f["data"]["data"]["positions"][0]["qty"] == 6
            for f in list(hub._ring)
        ):
            await asyncio.sleep(0.05)

        async with connect(url) as ws2:
            await ws2.send(json.dumps({"op": "resume", "from_seq": last}))
            # the connect-time snapshot already carries qty 6; keep reading until the replay of the
            # frames we missed has fully arrived so we can check the server's resume guarantee too
            await _pump(ws2, c, lambda: set(missed()) <= set(c.raw_position_seqs))
        c.resume_from = last
        return c

    with _LocalUvicorn(api_mod.app) as srv:
        url = f"ws://127.0.0.1:{srv.port}/api/v1/ws/stream?channels=deployment,positions&heartbeat_s=0.2"
        c = asyncio.run(scenario(url))

    # no loss: the server replayed every positions delta recorded after the resume point
    expected = [f["seq"] for f in hub._ring if f["channel"] == "positions" and f["seq"] > c.resume_from]
    assert expected, "test produced no deltas while disconnected"
    assert set(expected) <= set(c.raw_position_seqs)
    # no duplicated/stale application: each seq applied once, strictly increasing, state never regresses
    assert len(c.applied_position_seqs) == len(set(c.applied_position_seqs))
    assert c.applied_position_seqs == sorted(c.applied_position_seqs)
    assert c.applied_qtys == sorted(c.applied_qtys)
    # and the client's final view equals the database truth
    truth = s.positions(did)
    assert [(p["symbol"], p["qty"]) for p in truth] == [("GOLD", 6)]
    assert c.positions[did][0]["qty"] == 6


def test_orders_and_pnl_and_snapshots_frames(rt, env):
    api_mod, s, ctl = rt
    did = _create(s)["deployment_id"]
    db = Database(env / "data" / "algo.db")

    async def scenario(url: str):
        frames = []
        async with connect(url) as ws:
            snaps = {}
            for _ in range(4):
                f = json.loads(await asyncio.wait_for(ws.recv(), 5))
                snaps[f["channel"]] = f
            assert {"deployment", "positions", "pnl", "orders"} <= set(snaps) and all(f["type"] == "snapshot" for f in snaps.values())
            assert any(d["deployment_id"] == did for d in snaps["deployment"]["data"]["items"])
            s.start(did)
            ctl["qty"] = 2
            DbJournal(env / "j", db=db, deployment_id=did, instruments={}).log_order(
                did, "paper", {"symbol": "GOLD", "side": "BUY", "quantity": 2, "status": "filled", "order_id": "paper-1"}
            )
            got = set()
            deadline = asyncio.get_event_loop().time() + 5
            while asyncio.get_event_loop().time() < deadline and not {"orders", "pnl", "positions", "deployment"} <= got:
                f = json.loads(await asyncio.wait_for(ws.recv(), 5))
                if f["type"] == "delta":
                    got.add(f["channel"])
                    frames.append(f)
            return got, frames

    with _LocalUvicorn(api_mod.app) as srv:
        url = f"ws://127.0.0.1:{srv.port}/api/v1/ws/stream?channels=deployment,positions,pnl,orders&heartbeat_s=0.2"
        got, frames = asyncio.run(scenario(url))
    assert {"orders", "pnl", "positions", "deployment"} <= got
    order = next(f for f in frames if f["channel"] == "orders")["data"]["data"]
    assert order["deployment_id"] == did and order["order"]["state"] == "filled"
