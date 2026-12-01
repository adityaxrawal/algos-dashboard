"""Phase 5 tests: Gmail SMTP AlertOutbox, FastAPI security/CORS/OpenAPI,
event replay cursor, capability/reconcile/settings/audit/kill-switch HTTP routes."""

from __future__ import annotations

import socket
import threading
import time
from datetime import datetime, timezone

import pandas as pd
import requests
import uvicorn

from algo_dashboard import api
from algo_dashboard.config import Settings
from algo_dashboard.data.store import BarStore
from algo_dashboard.db import Database, StateRepository
from algo_dashboard.execution.email_outbox import AlertOutbox
from algo_dashboard.execution.manager import DeploymentManager
from algo_dashboard.execution.notify import Notifier


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _UvicornThread:
    def __init__(self, app) -> None:
        self.port = _free_port()
        cfg = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning")
        self.server = uvicorn.Server(cfg)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self):
        self.thread.start()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            try:
                r = requests.get(f"{self.base_url}/api/health", timeout=0.5)
                if r.status_code == 200:
                    return self
            except requests.RequestException:
                pass
            time.sleep(0.05)
        raise RuntimeError("Uvicorn test server failed to start")

    def __exit__(self, *_):
        self.server.should_exit = True
        self.thread.join(timeout=5.0)


def test_alert_outbox_dedupe_backoff_and_notifier(tmp_path):
    db = Database(tmp_path / "algo.db")
    settings = Settings(
        data_dir=tmp_path,
        smtp_user="sender@example.com",
        smtp_password="app-password",
        smtp_recipients=["owner@example.com"],
    )
    outbox = AlertOutbox(db, settings, max_attempts=3, base_backoff_s=10)
    t0 = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)

    # Dedupe suppresses duplicate active pending alert with same dedupe_key
    id1 = outbox.enqueue(severity="error", subject="Feed Down", body="No ticks", dedupe_key="feed-down", now=t0)
    id2 = outbox.enqueue(severity="error", subject="Feed Down", body="No ticks", dedupe_key="feed-down", now=t0)
    assert id1 is not None and id2 is None
    assert outbox.pending_count() == 1

    # Simulated transient SMTP failure triggers backoff & attempt increment
    def fail_smtp(_s, _msg):
        raise OSError("network offline")

    r_fail = outbox.flush(transport=fail_smtp, now=t0)
    assert r_fail == {"sent": 0, "retried": 1, "failed": 0}
    assert outbox.list_alerts()[0]["attempts"] == 1

    # Before backoff expires (t0 + 5s), retry stays skipped; after backoff (t0 + 15s), succeeds
    assert outbox.flush(transport=lambda _s, _m: None, now=t0)["sent"] == 0
    sent_msgs = []
    r_ok = outbox.flush(
        transport=lambda _s, msg: sent_msgs.append(msg),
        now=datetime(2026, 11, 28, 10, 0, 15, tzinfo=timezone.utc),
    )
    assert r_ok == {"sent": 1, "retried": 0, "failed": 0}
    assert outbox.pending_count() == 0
    assert "[ALGOD:ERROR] Feed Down" in sent_msgs[0]["Subject"]

    # Notifier forwards critical alerts into outbox cleanly
    notifier = Notifier(outbox=outbox)
    notifier.kill_switch("test-strat", "daily cap hit")
    assert outbox.pending_count() == 1


def test_fastapi_http_security_openapi_events_reconcile_and_settings(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    for p in api.Path("config").glob("s*.json"):
        (cfg_dir / p.name).write_text(p.read_text())

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    store = BarStore(data_dir)
    idx = pd.bdate_range("2025-01-01", periods=40)
    store.save(
        "RELIANCE",
        pd.DataFrame(
            {"open": 2500.0, "high": 2510.0, "low": 2490.0, "close": 2505.0, "volume": 100_000.0},
            index=idx,
        ),
        "daily",
    )

    # Seed journal fills and durable events
    jdir = data_dir / "journal"
    jdir.mkdir(parents=True)
    pd.DataFrame([{"brokerage": 0.0, "stt": 10.0, "transaction": 0.5, "sebi": 0.01, "ipft": 0.01, "dp_charge": 0.0, "gst": 0.1, "stamp": 1.0}]).to_csv(
        jdir / "fills.csv", index=False
    )
    db = Database(data_dir / "algo.db")
    repo = StateRepository(db)
    e1 = repo.append_event("heartbeat", {"equity": 300000})
    e2 = repo.append_event("alert", {"msg": "reconciled"}, severity="warning")

    monkeypatch.setattr(api, "_data_dir", lambda: data_dir)
    monkeypatch.setattr(api, "_MANAGER", DeploymentManager(config_dir=cfg_dir, data_dir=data_dir))
    monkeypatch.setenv("ALGO_DATA_DIR", str(data_dir))
    monkeypatch.setenv("ALGO_API_TOKEN", "test-secret-tok")
    monkeypatch.setenv("DHAN_CLIENT_ID", "1000001234")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "super-secret-jwt")
    monkeypatch.setenv("SMTP_PASSWORD", "gmail-app-secret")

    with _UvicornThread(api.app) as srv:
        # 1) Health & masked Settings (must NEVER leak secrets)
        h = requests.get(f"{srv.base_url}/api/health", timeout=5)
        assert h.status_code == 200 and h.json()["db_ok"] is True

        st = requests.get(f"{srv.base_url}/api/settings", timeout=5)
        assert st.status_code == 200
        body_text = st.text
        assert "super-secret-jwt" not in body_text
        assert "gmail-app-secret" not in body_text
        assert st.json()["dhan_client_id_masked"] == "10***34"
        assert st.json()["api_token_required"] is True

        # 2) Security: Origin block (403) + bearer token gate on mutations (401 -> 200)
        bad_origin = requests.get(f"{srv.base_url}/api/health", headers={"Origin": "https://evil.example"}, timeout=5)
        assert bad_origin.status_code == 403 and bad_origin.json()["error_code"] == "FORBIDDEN_ORIGIN"

        no_auth = requests.post(
            f"{srv.base_url}/api/reports/reconcile",
            json={"source": "journal", "actual_charges": {"total": 12.0}},
            timeout=5,
        )
        assert no_auth.status_code == 401 and no_auth.json()["error_code"] == "UNAUTHORIZED"

        hdrs = {"Authorization": "Bearer test-secret-tok"}
        rec = requests.post(
            f"{srv.base_url}/api/reports/reconcile",
            headers=hdrs,
            json={"source": "journal", "actual_charges": {"stt": 10.0, "total": 12.0}},
            timeout=5,
        )
        assert rec.status_code == 200
        assert rec.json()["modelled_total_inr"] == 11.62

        # 4) Durable event replay cursor
        ev_all = requests.get(f"{srv.base_url}/api/events?after_id=0", timeout=5).json()
        assert len(ev_all) == 2
        ev_delta = requests.get(f"{srv.base_url}/api/events?after_id={e1}", timeout=5).json()
        assert len(ev_delta) == 1 and ev_delta[0]["event_id"] == e2

        # 5) Typed LIVE confirmation & Layer 3 KILL guards
        bad_live = requests.post(
            f"{srv.base_url}/api/deployments/test-strat/live/start",
            headers=hdrs,
            json={"confirm_live": True, "confirm_text": "NO"},
            timeout=5,
        )
        assert bad_live.status_code == 403

        bad_l3 = requests.post(
            f"{srv.base_url}/api/kill-switch/layer3",
            headers=hdrs,
            json={"confirm_text": "NOPE"},
            timeout=5,
        )
        assert bad_l3.status_code == 403

        # 6) OpenAPI schema includes the platform paths cleanly
        spec = requests.get(f"{srv.base_url}/openapi.json", timeout=5).json()
        for path in (
            "/api/events",
            "/api/events/stream",
            "/api/alerts",
            "/api/alerts/test-email",
            "/api/settings",
            "/api/audit",
            "/api/reports/reconcile",
            "/api/kill-switch/layer2",
            "/api/kill-switch/layer3",
        ):
            assert path in spec["paths"]
