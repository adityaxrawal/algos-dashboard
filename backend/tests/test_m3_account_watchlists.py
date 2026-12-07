"""M3: account overview (ACC-01..06) and watchlists (INS-04..08)."""

from __future__ import annotations

import socket
import threading
import time

import pytest
import requests
import uvicorn

from algo_dashboard.services import broker as broker_svc


class _LocalUvicorn:
    def __init__(self, app) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            self.port = int(s.getsockname()[1])
        cfg = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning")
        self.server = uvicorn.Server(cfg)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self):
        self.thread.start()
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            try:
                if requests.get(f"{self.base_url}/api/v1/health", timeout=0.5).status_code == 200:
                    return self
            except requests.RequestException:
                pass
            time.sleep(0.05)
        raise RuntimeError("uvicorn did not start")

    def __exit__(self, *_exc) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DHAN_CLIENT_ID", "1000000001")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "fake-jwt-token")
    monkeypatch.delenv("ALGO_API_TOKEN", raising=False)
    import algo_dashboard.api as api_mod

    monkeypatch.setattr(api_mod, "_JOBS", None)
    broker_svc.invalidate_cache()
    yield tmp_path
    broker_svc.invalidate_cache()
    monkeypatch.setattr(api_mod, "_JOBS", None)


@pytest.fixture()
def fake_dhan(monkeypatch):
    from algo_dashboard.data.dhan_client import DhanClient
    from algo_dashboard.testing import FakeDhanServer

    srv = FakeDhanServer().start()
    monkeypatch.setattr(
        broker_svc, "DhanClient", lambda cid, tok, base: DhanClient(cid, tok, srv.v2_url)
    )
    # account service builds its own client from settings.api_base
    from algo_dashboard.services import account as account_svc

    monkeypatch.setattr(
        account_svc, "DhanClient", lambda cid, tok, base: DhanClient(cid, tok, srv.v2_url)
    )
    yield srv
    srv.stop()


def _poll(base: str, job_id: str, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        res = requests.get(f"{base}/api/v1/system/jobs/{job_id}", timeout=5)
        assert res.status_code == 200, res.text
        body = res.json()
        if body["status"] in ("completed", "failed", "cancelled"):
            return body
        time.sleep(0.1)
    raise AssertionError("job did not finish")


# --------------------------------------------------------------------------
# ACC-01..06
# --------------------------------------------------------------------------


def test_account_sync_and_blocks(env, fake_dhan):
    import algo_dashboard.api as api_mod

    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url

        # ACC-06: sync runs as a job against the fake broker
        res = requests.post(f"{base}/api/v1/account/sync", timeout=10)
        assert res.status_code == 202, res.text
        job = _poll(base, res.json()["job_id"])
        assert job["status"] == "completed", job
        assert set(job["result"]["blocks"]) == {"funds", "holdings", "positions", "orders", "trades"}

        # ACC-01 funds: broker-sourced + synced_at metadata
        funds = requests.get(f"{base}/api/v1/account/funds", timeout=10)
        assert funds.status_code == 200, funds.text
        fj = funds.json()
        assert fj["source"] == "broker-cache" and fj["synced_at"].endswith("Z")
        assert fj["funds"], "expected fake fundlimit payload"

        # ACC-02..05 list blocks with pagination envelope
        for block in ("holdings", "positions", "orders", "trades"):
            r = requests.get(f"{base}/api/v1/account/{block}", timeout=10)
            assert r.status_code == 200, f"{block}: {r.text}"
            body = r.json()
            assert set(body) >= {"items", "next_cursor", "has_more", "synced_at", "source"}
            assert isinstance(body["items"], list)

        # ACC-03 reconciliation: local deployment row that the broker does not
        # have -> mismatch with a diff (the banner trigger)
        from algo_dashboard.db import Database

        db = Database(env / "data" / "algo.db")
        with db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO positions (run_id, symbol, security_id, product, qty, avg_price,
                                       realized_pnl, opened_at, updated_at)
                VALUES ('dep_x', 'PHANTOM', '999999', 'INTRADAY', 5, 100.0, 0.0, 't', 't')
                """
            )
        pos = requests.get(f"{base}/api/v1/account/positions", timeout=10).json()
        rec = pos["reconciliation"]
        assert rec["status"] == "mismatch"
        assert rec["diffs"][0]["symbol"] == "PHANTOM"
        assert rec["diffs"][0]["local_qty"] == 5 and rec["diffs"][0]["broker_qty"] == 0

        # clear the local row -> both sides empty -> match
        with db.transaction() as conn:
            conn.execute("DELETE FROM positions")
        pos2 = requests.get(f"{base}/api/v1/account/positions", timeout=10).json()
        assert pos2["reconciliation"]["status"] == "match"


def test_account_requires_credentials(env):
    import os

    import algo_dashboard.api as api_mod

    saved = os.environ.pop("DHAN_ACCESS_TOKEN", None)
    try:
        with _LocalUvicorn(api_mod.app) as srv:
            r = requests.get(f"{srv.base_url}/api/v1/account/funds", timeout=10)
            assert r.status_code == 412
            assert r.json()["error"]["code"] == "PRECONDITION_FAILED"
            r2 = requests.post(f"{srv.base_url}/api/v1/account/sync", timeout=10)
            assert r2.status_code == 412
    finally:
        if saved is not None:
            os.environ["DHAN_ACCESS_TOKEN"] = saved


# --------------------------------------------------------------------------
# INS-04..08 watchlists (AC: CRUD round-trip, 409 on duplicate name)
# --------------------------------------------------------------------------


def test_watchlist_crud_roundtrip(env):
    import algo_dashboard.api as api_mod
    from algo_dashboard.db import Database
    from algo_dashboard.services.instruments import upsert_instruments

    # two real instrument rows to link
    db = Database(env / "data" / "algo.db")
    upsert_instruments(
        db,
        [
            {"symbol": "AAA", "segment": "NSE_EQ", "instrument": "EQUITY", "security_id": "1", "lot_size": 1, "kind": "contract"},
            {"symbol": "BBB", "segment": "NSE_EQ", "instrument": "EQUITY", "security_id": "2", "lot_size": 1, "kind": "contract"},
        ],
        "2026-11-30T00:00:00+00:00",
    )
    from algo_dashboard.services.instruments import list_instruments

    ids = [r["instrument_id"] for r in list_instruments(db, limit=10)]
    assert len(ids) >= 2

    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url

        # create
        r = requests.post(f"{base}/api/v1/watchlists", json={"name": "Tech"}, timeout=10)
        assert r.status_code == 201, r.text
        wl = r.json()
        assert wl["name"] == "Tech" and wl["item_count"] == 0
        wid = wl["watchlist_id"]

        # duplicate (case-insensitive) -> 409
        dup = requests.post(f"{base}/api/v1/watchlists", json={"name": "tech"}, timeout=10)
        assert dup.status_code == 409
        assert dup.json()["error"]["code"] == "CONFLICT"

        # invalid names -> 400
        for bad in ("", " " * 3, "x" * 41):
            r = requests.post(f"{base}/api/v1/watchlists", json={"name": bad}, timeout=10)
            assert r.status_code == 400, (bad, r.status_code, r.text)

        # membership: order preserved, unknown ids kept (in_master=false), dupes dropped
        put = requests.put(
            f"{base}/api/v1/watchlists/{wid}",
            json={"instrument_ids": [ids[0], "ghost|id", ids[1], ids[0]]},
            timeout=10,
        )
        assert put.status_code == 200, put.text
        detail = put.json()
        got = [i["instrument_id"] for i in detail["items"]]
        assert got == [ids[0], "ghost|id", ids[1]]
        assert detail["items"][0]["in_master"] is True
        assert detail["items"][1]["in_master"] is False

        # rename + list counts
        r = requests.put(f"{base}/api/v1/watchlists/{wid}", json={"name": "Tech2"}, timeout=10)
        assert r.status_code == 200 and r.json()["name"] == "Tech2"
        lst = requests.get(f"{base}/api/v1/watchlists", timeout=10).json()
        assert len(lst["items"]) == 1 and lst["items"][0]["item_count"] == 3

        # second watchlist colliding on rename -> 409
        r2 = requests.post(f"{base}/api/v1/watchlists", json={"name": "Energy"}, timeout=10)
        wid2 = r2.json()["watchlist_id"]
        clash = requests.put(f"{base}/api/v1/watchlists/{wid2}", json={"name": "tech2"}, timeout=10)
        assert clash.status_code == 409

        # delete round-trip
        d = requests.delete(f"{base}/api/v1/watchlists/{wid}", timeout=10)
        assert d.status_code == 204 and d.content == b""
        assert requests.get(f"{base}/api/v1/watchlists/{wid}", timeout=10).status_code == 404
        assert requests.delete(f"{base}/api/v1/watchlists/{wid}", timeout=10).status_code == 404
        lst2 = requests.get(f"{base}/api/v1/watchlists", timeout=10).json()
        assert [w["watchlist_id"] for w in lst2["items"]] == [wid2]

        # empty update -> 400
        assert requests.put(f"{base}/api/v1/watchlists/{wid2}", json={}, timeout=10).status_code == 400
