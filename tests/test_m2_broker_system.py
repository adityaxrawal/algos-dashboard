"""M2: broker connection (BRK-01..04), RT-01 sequenced stream, token-expiry push."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
import requests
import uvicorn

from algo_dashboard.clock import SimulatedClock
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
def broker_env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    monkeypatch.chdir(tmp_path)  # .env writes land in tmp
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
    yield srv
    srv.stop()


# --------------------------------------------------------------------------
# BRK-01..04
# --------------------------------------------------------------------------


def test_broker_status_renew_credentials_and_ip(broker_env, fake_dhan, monkeypatch):
    import algo_dashboard.api as api_mod

    tmp = broker_env
    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url

        # BRK-01 status
        res = requests.get(f"{base}/api/v1/broker/status?refresh=true", timeout=10)
        assert res.status_code == 200, res.text
        st = res.json()
        assert st["credentials_configured"] is True
        assert st["client_id_masked"] == "10***01"
        assert st["token"]["validity"] == "28/11/2026 23:59"
        assert st["token"]["expires_at"].endswith("Z")
        assert isinstance(st["token"]["hours_until_expiry"], (int, float))
        assert st["data_plan"]["active"] is True
        assert st["api_health"]["reachable"] is True
        # write-only guarantee: the token never appears in any response body
        assert "fake-jwt-token" not in res.text

        # BRK-03 renew = revalidate (Dhan has no renew API)
        renew = requests.post(f"{base}/api/v1/broker/token/renew", timeout=10)
        assert renew.status_code == 200, renew.text
        assert renew.json()["token"]["validity"] == "28/11/2026 23:59"
        assert "fake-jwt-token" not in renew.text

        # BRK-04 ip status — fake getIP returns primary 127.0.0.1
        monkeypatch.setattr(broker_svc, "default_public_ip_resolver", lambda: "127.0.0.1")
        ip = requests.get(f"{base}/api/v1/broker/ip-status", timeout=10)
        assert ip.status_code == 200, ip.text
        ipj = ip.json()
        assert ipj["current_ip"] == "127.0.0.1"
        assert "127.0.0.1" in ipj["registered_ips"]
        assert ipj["whitelisted"] is True

        monkeypatch.setattr(broker_svc, "default_public_ip_resolver", lambda: "203.0.113.7")
        ip2 = requests.get(f"{base}/api/v1/broker/ip-status", timeout=10).json()
        assert ip2["whitelisted"] is False

        # BRK-02 write-only credentials
        put = requests.put(
            f"{base}/api/v1/broker/credentials",
            json={"client_id": "2222222222", "access_token": "brand-new-secret-token"},
            timeout=10,
        )
        assert put.status_code == 204, put.text
        assert put.content == b""
        env_text = (tmp / ".env").read_text()
        assert "DHAN_CLIENT_ID=2222222222" in env_text
        assert "DHAN_ACCESS_TOKEN=brand-new-secret-token" in env_text
        assert env_text.count("DHAN_ACCESS_TOKEN=") == 1  # replaced, not appended
        assert os.environ["DHAN_ACCESS_TOKEN"] == "brand-new-secret-token"

        # invalid inputs -> 400 INVALID_PARAMS, values never echoed
        bad = requests.put(
            f"{base}/api/v1/broker/credentials",
            json={"client_id": "x", "access_token": "has space"},
            timeout=10,
        )
        assert bad.status_code == 400
        err = bad.json()["error"]
        assert err["code"] == "INVALID_PARAMS"
        assert "has space" not in json.dumps(err)

        # status now reflects the new (masked) client id
        st2 = requests.get(f"{base}/api/v1/broker/status?refresh=true", timeout=10).json()
        assert st2["client_id_masked"] == "22***22"
        assert "brand-new-secret-token" not in json.dumps(st2)


# --------------------------------------------------------------------------
# TokenExpiryWatcher — fake clock (M2 AC)
# --------------------------------------------------------------------------


def test_token_watcher_fake_clock_thresholds_and_dedupe():
    clock = SimulatedClock(initial=datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc))
    expiry = clock.now_utc() + timedelta(minutes=30)
    expires_at = expiry.strftime("%Y-%m-%dT%H:%M:%SZ")
    status = {"token": {"configured": True, "expires_at": expires_at}}
    emitted: list[tuple[dict, dict]] = []

    watcher = broker_svc.TokenExpiryWatcher(
        lambda: status,
        lambda *a, **k: emitted.append((a, k)),
        clock=clock,
    )

    payload = watcher.check_once()
    assert payload is not None and payload["code"] == "TOKEN_EXPIRING"
    assert emitted[0][1]["level"] == "warning"
    assert emitted[0][0][0] == "alert"

    # dedupe: same expiry + same threshold never re-emits
    assert watcher.check_once() is None
    assert len(emitted) == 1

    # cross the 15-minute threshold -> critical fires (60-min already seen)
    clock.advance(timedelta(minutes=20))  # expiry now 10 min away
    payload2 = watcher.check_once()
    assert payload2 is not None and payload2["code"] == "TOKEN_EXPIRING_CRITICAL"
    assert emitted[-1][1]["level"] == "critical"
    assert len(emitted) == 2

    # past expiry -> silent (status/preflight surfaces that instead)
    clock.advance(timedelta(hours=2))
    assert watcher.check_once() is None
    assert len(emitted) == 2


# --------------------------------------------------------------------------
# RT-01: sequenced stream + fake-clock token push (M2 AC)
# --------------------------------------------------------------------------


def test_rt01_stream_snapshots_deltas_resume_heartbeat_and_token_push(broker_env, fake_dhan):
    from websockets.asyncio.client import connect

    import algo_dashboard.api as api_mod
    from algo_dashboard.data.ws_feed import TELEMETRY_BUS

    async def scenario(ws_url: str) -> None:
        async with connect(ws_url) as ws:
            # snapshots for both channels, same seq (state as-of seq)
            s_jobs = json.loads(await asyncio.wait_for(ws.recv(), 5))
            s_sys = json.loads(await asyncio.wait_for(ws.recv(), 5))
            assert s_jobs["type"] == "snapshot" and s_jobs["channel"] == "jobs"
            assert s_sys["type"] == "snapshot" and s_sys["channel"] == "system"
            assert s_jobs["seq"] == s_sys["seq"]
            base_seq = s_jobs["seq"]

            # delta push (what the token watcher uses)
            TELEMETRY_BUS.emit("alert", {"code": "TEST_ONE"}, worker="system", level="warning")
            d1 = json.loads(await asyncio.wait_for(ws.recv(), 5))
            assert d1["type"] == "delta" and d1["channel"] == "system"
            assert d1["seq"] == base_seq + 1
            assert d1["data"]["data"]["code"] == "TEST_ONE"

            # a second alert, then resume from the snapshot seq -> both codes
            # are (re)delivered; the live broadcast of TEST_TWO may precede the
            # replay, so dedupe by seq like a real client would.
            TELEMETRY_BUS.emit("alert", {"code": "TEST_TWO"}, worker="system", level="critical")
            await ws.send(json.dumps({"op": "resume", "from_seq": base_seq}))
            seen: dict[int, str] = {}
            deadline = asyncio.get_event_loop().time() + 5
            while len(seen) < 2 and asyncio.get_event_loop().time() < deadline:
                frame = json.loads(await asyncio.wait_for(ws.recv(), 5))
                seen.setdefault(frame["seq"], frame["data"]["data"]["code"])
            assert {seen[base_seq + 1], seen[base_seq + 2]} == {"TEST_ONE", "TEST_TWO"}

            # job channel delta
            from algo_dashboard.api_v1.common import runner

            runner().submit("probe", lambda log: {"ok": True}, params={"probe": True})
            got_jobs = None
            for _ in range(50):
                frame = json.loads(await asyncio.wait_for(ws.recv(), 5))
                if frame["channel"] == "jobs":
                    got_jobs = frame
                    break
            assert got_jobs is not None and got_jobs["type"] == "delta"

            # heartbeat (server-initiated; the probe job may emit one more
            # delta first, so read until the heartbeat frame appears)
            hb = None
            for _ in range(60):
                frame = json.loads(await asyncio.wait_for(ws.recv(), 3))
                if frame["type"] == "heartbeat":
                    hb = frame
                    break
            assert hb is not None and hb["channel"] == "all"

            # M2 AC: fake-clock token-expiry push appears on RT-01 before expiry
            clock = SimulatedClock(initial=datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc))
            exp = (clock.now_utc() + timedelta(minutes=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
            watcher = broker_svc.TokenExpiryWatcher(
                lambda: {"token": {"configured": True, "expires_at": exp}},
                TELEMETRY_BUS.emit,
                clock=clock,
            )
            assert watcher.check_once() is not None  # T-45min <= T-60min threshold
            pushed = json.loads(await asyncio.wait_for(ws.recv(), 5))
            assert pushed["type"] == "delta"
            assert pushed["channel"] == "system"
            assert pushed["data"]["data"]["code"] == "TOKEN_EXPIRING"

    with _LocalUvicorn(api_mod.app) as srv:
        url = f"ws://127.0.0.1:{srv.port}/api/v1/ws/stream?channels=jobs,system&heartbeat_s=0.2"
        asyncio.run(scenario(url))


def test_rt01_auth_and_unknown_channel(broker_env, fake_dhan, monkeypatch):
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed

    import algo_dashboard.api as api_mod

    monkeypatch.setenv("ALGO_API_TOKEN", "s3cret-token")

    async def scenario(url: str) -> None:
        # wrong/missing token -> closed with 4401
        try:
            async with connect(url) as ws:
                await asyncio.wait_for(ws.recv(), 5)
                raise AssertionError("expected close")
        except ConnectionClosed as exc:
            assert exc.rcvd is not None and exc.rcvd.code == 4401
        # valid token connects
        async with connect(f"{url}&token=s3cret-token") as ws:
            frame = json.loads(await asyncio.wait_for(ws.recv(), 5))
            assert frame["type"] == "snapshot"
        # unknown channel -> 4400
        try:
            async with connect(f"{url.replace('channels=jobs,system', 'channels=bogus')}&token=s3cret-token") as ws:
                await asyncio.wait_for(ws.recv(), 5)
                raise AssertionError("expected close")
        except ConnectionClosed as exc:
            assert exc.rcvd is not None and exc.rcvd.code == 4400

    with _LocalUvicorn(api_mod.app) as srv:
        url = f"ws://127.0.0.1:{srv.port}/api/v1/ws/stream?channels=jobs,system&heartbeat_s=0.2"
        asyncio.run(scenario(url))
