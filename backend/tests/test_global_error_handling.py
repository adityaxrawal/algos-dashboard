"""Comprehensive tests for global error handling, Option C loop policy, and race conditions."""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
import requests
import uvicorn

from algo_dashboard import api
from algo_dashboard.config import Settings
from algo_dashboard.data.dhan_client import (
    DhanAPIError,
    DhanAuthError,
    DhanClient,
    DhanSchemaError,
)
from algo_dashboard.data.dhan_market import DhanMarketService
from algo_dashboard.db import Database, StateRepository
from algo_dashboard.errors import (
    ExternalAPIError,
    atomic_write_json,
    is_retryable_error,
    sanitize_text,
)
from algo_dashboard.execution.email_outbox import AlertOutbox
from algo_dashboard.execution.feed import DhanQuoteFeed
from algo_dashboard.execution.journal import TradeJournal
from algo_dashboard.execution.order_fsm import InvalidOrderTransition
from algo_dashboard.execution.paper import PaperBroker
from algo_dashboard.execution.runner import LoopConfig, TradingLoop
from algo_dashboard.jobs import JobRunner
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import Instrument, Segment


def test_sanitize_text_and_option_c_classification():
    raw = "Auth failed Bearer superSecretToken123 and eyJhbGciOiJIUzUxMiJ9.eyJ1c2VyIjoiMSJ9.sig"
    cleaned = sanitize_text(raw)
    assert "superSecretToken123" not in cleaned
    assert "eyJhbGci" not in cleaned
    assert "[REDACTED]" in cleaned
    assert "[REDACTED_JWT]" in cleaned

    auth_err = DhanAuthError("HTTP 401")
    assert isinstance(auth_err, DhanAPIError)
    assert not is_retryable_error(auth_err)
    assert not is_retryable_error(DhanSchemaError("bad schema"))
    assert not is_retryable_error(InvalidOrderTransition("bad transition"))
    assert not is_retryable_error(KeyError("missing"))
    assert not is_retryable_error(ValueError("bad value"))

    assert is_retryable_error(requests.Timeout("timed out"))
    assert is_retryable_error(ExternalAPIError("502", retryable=True))
    assert is_retryable_error(sqlite3.OperationalError("database is locked"))


def test_env_hot_reload_and_market_service_client_refresh(tmp_path, monkeypatch):
    monkeypatch.delenv("DHAN_CLIENT_ID", raising=False)
    monkeypatch.delenv("DHAN_ACCESS_TOKEN", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("DHAN_CLIENT_ID=1111111111\nDHAN_ACCESS_TOKEN=token-v1\n")

    s1 = Settings.load(env_file)
    assert s1.dhan_access_token == "token-v1"

    # Update .env and ensure mtime advances
    env_file.write_text("DHAN_CLIENT_ID=1111111111\nDHAN_ACCESS_TOKEN=token-v2\n")
    st = env_file.stat()
    os.utime(env_file, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

    s2 = Settings.load(env_file)
    assert s2.dhan_access_token == "token-v2"

    # DhanMarketService rebuilds cached DhanClient when token changes
    monkeypatch.setattr("algo_dashboard.data.dhan_market.Settings.load", lambda: Settings(dhan_client_id="111", dhan_access_token="tokA"))
    svc = DhanMarketService()
    c1 = svc._get_client()
    assert c1 is not None and c1.access_token == "tokA"

    monkeypatch.setattr("algo_dashboard.data.dhan_market.Settings.load", lambda: Settings(dhan_client_id="111", dhan_access_token="tokB"))
    c2 = svc._get_client()
    assert c2 is not None and c2 is not c1 and c2.access_token == "tokB"


def test_dhan_quote_feed_propagates_auth_error_and_loop_fails_fast(tmp_path):
    client = DhanClient("cid", "tok", max_retries=1)
    resp = MagicMock()
    resp.status_code = 401
    resp.text = '{"errorCode":"DH-901","errorMessage":"expired"}'
    client.session.request = MagicMock(return_value=resp)

    inst = Instrument("13", "NIFTY", Segment.IDX_I, "INDEX")
    feed = DhanQuoteFeed(client, {"NIFTY": inst})

    with pytest.raises(DhanAuthError, match="401"):
        feed.fetch(["NIFTY"])
    client.session.request.reset_mock()

    class _NoopStrategy(Strategy):
        name = "noop"

        def on_bar(self, ctx):
            return []

    ist = ZoneInfo("Asia/Kolkata")
    now_ist = datetime(2026, 1, 5, 11, 30, tzinfo=ist)
    loop = TradingLoop(
        strategy=_NoopStrategy(),
        broker=PaperBroker(),
        feed=feed,
        instruments={"NIFTY": inst},
        config=LoopConfig(strategy_name="test-strat", mode="paper", max_iterations=5, poll_seconds=0.01),
        journal=TradeJournal(tmp_path / "journal"),
        clock=lambda: now_ist,
    )
    loop.run()

    # Token expiry mid-session (API_SPEC race table): ONE attempt, then the loop PAUSES and stops calling the
    # broker until the operator renews + resumes; no retry storm, no orders, incident persisted + alerted.
    assert client.session.request.call_count == 1
    assert loop.auth_failed is True and loop._paused is True
    assert loop.risk.kill_switch is False
    hb = json.loads((tmp_path / "journal" / "heartbeat-test-strat-paper.json").read_text())
    assert hb["status"] in ("paused", "stopped")  # bounded test loop ends with a clean stop
    assert "DHAN_AUTH_ERROR" in (hb.get("last_error") or "")

    db = Database(tmp_path / "algo.db")
    events = StateRepository(db).list_events()
    assert any(e["event_type"] == "runtime_error" and e["severity"] == "critical" for e in events)
    alerts = AlertOutbox(db).list_alerts()
    assert len(alerts) == 1 and "DHAN_AUTH_ERROR" in alerts[0]["subject"]


def test_trading_loop_option_c_retries_transient_then_recovers_or_trips(tmp_path):
    class _NoopStrategy(Strategy):
        name = "noop"

        def on_bar(self, ctx):
            return []

    class _FlakyFeed:
        def __init__(self, fail_count: int) -> None:
            self.fail_count = fail_count
            self.calls = 0

        def fetch(self, symbols):
            self.calls += 1
            if self.calls <= self.fail_count:
                raise requests.Timeout("transient network timeout")
            return {}

        def history(self, *a, **kw):
            return pd.DataFrame()

        def daily_history(self, *a, **kw):
            return pd.DataFrame()

    ist = ZoneInfo("Asia/Kolkata")
    now_ist = datetime(2026, 1, 5, 11, 30, tzinfo=ist)
    inst = {"NIFTY": Instrument("13", "NIFTY", Segment.IDX_I, "INDEX")}

    # 1 transient failure (< 3) recovers cleanly
    loop_ok = TradingLoop(
        strategy=_NoopStrategy(),
        broker=PaperBroker(),
        feed=_FlakyFeed(fail_count=1),
        instruments=inst,
        config=LoopConfig(strategy_name="test-strat", mode="paper", max_iterations=2, poll_seconds=0.0, max_consecutive_errors=3),
        journal=TradeJournal(tmp_path / "j1"),
        clock=lambda: now_ist,
    )
    loop_ok.run()
    assert loop_ok.risk.kill_switch is False
    assert loop_ok._consecutive_errors == 0

    # 3 consecutive transient failures trip the circuit breaker
    loop_halt = TradingLoop(
        strategy=_NoopStrategy(),
        broker=PaperBroker(),
        feed=_FlakyFeed(fail_count=10),
        instruments=inst,
        config=LoopConfig(strategy_name="test-strat", mode="paper", max_iterations=10, poll_seconds=0.0, max_consecutive_errors=3),
        journal=TradeJournal(tmp_path / "j2"),
        clock=lambda: now_ist,
    )
    loop_halt.run()
    assert loop_halt.risk.kill_switch is True
    assert loop_halt._consecutive_errors == 3


def test_alert_outbox_concurrent_flush_sends_once(tmp_path):
    db = Database(tmp_path / "algo.db")
    settings = Settings(
        data_dir=tmp_path,
        smtp_user="sender@example.com",
        smtp_password="pw",
        smtp_recipients=["owner@example.com"],
    )
    outbox = AlertOutbox(db, settings)
    outbox.enqueue(severity="critical", subject="Race Test", body="Once only")

    sent_count = 0
    sent_lock = threading.Lock()
    barrier = threading.Barrier(4)

    def _transport(_s, _msg):
        nonlocal sent_count
        time.sleep(0.03)
        with sent_lock:
            sent_count += 1

    def _worker():
        barrier.wait()
        return outbox.flush(transport=_transport)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: _worker(), range(4)))

    assert sent_count == 1


def test_atomic_write_json_concurrent_readers_writers(tmp_path):
    target = tmp_path / "state.json"

    def _writer(i: int) -> None:
        for j in range(15):
            atomic_write_json(target, {"writer": i, "seq": j})

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_writer, range(4)))

    parsed = json.loads(target.read_text())
    assert "writer" in parsed and "seq" in parsed


def test_job_runner_records_structured_error_code(tmp_path, monkeypatch):
    monkeypatch.setattr("algo_dashboard.jobs.Settings.load", lambda: Settings(data_dir=tmp_path))
    runner = JobRunner(max_workers=2)

    def _boom(_log):
        raise DhanAuthError("Auth error HTTP 401 Bearer secret_tok")

    job = runner.submit("strategy_fetch", _boom)
    deadline = time.monotonic() + 3.0
    cur = job
    while time.monotonic() < deadline:
        cur = runner.get(job["job_id"])
        if cur and cur["status"] == "failed":
            break
        time.sleep(0.02)

    assert cur is not None and cur["status"] == "failed"
    assert cur["error_code"] == "DHAN_AUTH_ERROR"
    assert "secret_tok" not in (cur["error"] or "")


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


def test_fastapi_global_error_handlers_and_request_id(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(api, "_data_dir", lambda: data_dir)
    monkeypatch.delenv("ALGO_API_TOKEN", raising=False)

    @api.app.get("/api/_test_boom")
    def _test_boom():
        raise RuntimeError("boom Bearer secret_abc")

    try:
        with _UvicornThread(api.app) as srv:
            r500 = requests.get(f"{srv.base_url}/api/_test_boom", timeout=5)
            assert r500.status_code == 500
            body = r500.json()
            assert body["error_code"] == "INTERNAL_ERROR"
            assert body["request_id"]
            assert r500.headers.get("X-Request-ID") == body["request_id"]
            assert "Internal server error:" in body["message"]
            assert "secret_abc" not in body["message"]

            # Verify persisted to SQLite events & AlertOutbox
            db = Database(data_dir / "algo.db")
            events = StateRepository(db).list_events()
            assert any(e["event_type"] == "runtime_error" for e in events)
            assert AlertOutbox(db).pending_count() >= 1

            # RequestValidationError normalized to 422 VALIDATION_ERROR
            r422 = requests.get(f"{srv.base_url}/api/events?after_id=not_an_int", timeout=5)
            assert r422.status_code == 422
            assert r422.json()["error_code"] == "VALIDATION_ERROR"
            assert r422.json()["request_id"]
    finally:
        api.app.router.routes = [rt for rt in api.app.router.routes if getattr(rt, "path", None) != "/api/_test_boom"]
