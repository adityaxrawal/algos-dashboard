"""Phase 6 operational readiness tests: live preflight + static IP check,
SQLite online backup/restore drill, launchd plists,
and daily scheduler maintenance."""

from __future__ import annotations

import os
import plistlib
import socket
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
import uvicorn

from algo_dashboard import api
from algo_dashboard.config import Settings
from algo_dashboard.data.dhan_client import DhanClient
from algo_dashboard.db import Database, StateRepository
from algo_dashboard.execution.email_outbox import AlertOutbox
from algo_dashboard.execution.journal import TradeJournal
from algo_dashboard.ops import (
    check_token_expiry,
    create_backup,
    generate_eod_report,
    install_launchd_plists,
    launcher_commands,
    rotate_old_logs,
    run_daily_maintenance,
    run_live_preflight,
    verify_backup_restore,
)
from algo_dashboard.testing.fake_dhan import FakeDhanServer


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
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            try:
                if requests.get(f"{self.base_url}/api/health", timeout=0.5).status_code == 200:
                    return self
            except requests.RequestException:
                pass
            time.sleep(0.05)
        raise RuntimeError("Uvicorn failed to start")

    def __exit__(self, *_):
        self.server.should_exit = True
        self.thread.join(timeout=5.0)


def test_live_preflight_against_fake_dhan_and_static_ip(tmp_path):
    with FakeDhanServer() as srv:
        client = DhanClient("1000000001", "fake-jwt-token", base_url=srv.v2_url)

        # 1) Fails when LIVE_TRADING_ENABLED=false or IP mismatch
        s_locked = Settings(
            dhan_client_id="1000000001",
            dhan_access_token="fake-jwt-token",
            data_dir=tmp_path,
            api_base=srv.v2_url,
            live_trading_enabled=False,
        )
        rep_bad = run_live_preflight(
            s_locked,
            dhan_client=client,
            public_ip_resolver=lambda: "203.0.113.99",
            now=datetime(2026, 11, 28, 9, 0),
        )
        assert rep_bad.passed is False
        assert rep_bad.checks["live_flag_enabled"] is False
        assert rep_bad.checks["static_ip_whitelisted"] is False

        # 2) Passes when live enabled + static IP matches FakeDhanServer registered 127.0.0.1
        s_ok = Settings(
            dhan_client_id="1000000001",
            dhan_access_token="fake-jwt-token",
            data_dir=tmp_path,
            api_base=srv.v2_url,
            live_trading_enabled=True,
        )
        rep_ok = run_live_preflight(
            s_ok,
            dhan_client=client,
            public_ip_resolver=lambda: "127.0.0.1",
            now=datetime(2026, 11, 28, 9, 0),
        )
        assert rep_ok.passed is True
        assert rep_ok.checks["static_ip_whitelisted"] is True
        assert rep_ok.checks["dhan_kill_switch_inactive"] is True

        # 3) Fails immediately if Dhan account kill switch is active
        client.set_kill_switch("ACTIVATE")
        rep_ks = run_live_preflight(
            s_ok,
            dhan_client=client,
            public_ip_resolver=lambda: "127.0.0.1",
            now=datetime(2026, 11, 28, 9, 0),
        )
        assert rep_ks.passed is False
        assert rep_ks.checks["dhan_kill_switch_inactive"] is False


def test_sqlite_online_backup_restore_drill_and_log_rotation(tmp_path):
    data_dir = tmp_path / "data"
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "sample-config.json").write_text('{"sample": true}')
    (cfg_dir / "events.csv").write_text("date,label\n2026-02-01,Budget\n")

    db = Database(data_dir / "algo.db")
    StateRepository(db).record_audit(actor="test", action="seed", target="db")
    j = TradeJournal(data_dir / "journal")
    j.log_order("test-strat", "paper", {"symbol": "NIFTY", "side": "BUY", "quantity": 65, "status": "filled"})

    snap_root = tmp_path / "backups"
    snap1 = create_backup(
        data_dir,
        cfg_dir,
        backup_root=snap_root,
        retention=2,
        now=datetime(2026, 11, 26, 16, 0, tzinfo=timezone.utc),
    )
    snap2 = create_backup(
        data_dir,
        cfg_dir,
        backup_root=snap_root,
        retention=2,
        now=datetime(2026, 11, 27, 16, 0, tzinfo=timezone.utc),
    )
    snap3 = create_backup(
        data_dir,
        cfg_dir,
        backup_root=snap_root,
        retention=2,
        now=datetime(2026, 11, 28, 16, 0, tzinfo=timezone.utc),
    )
    assert snap1["pruned"] == [] and len(snap3["pruned"]) == 1  # retention=2 pruned oldest
    assert Path(snap2["snapshot_dir"]).exists()

    restore = verify_backup_restore(Path(snap3["snapshot_dir"]), restore_target=tmp_path / "restored")
    assert restore["passed"] is True
    assert restore["sqlite_integrity"] == "ok"
    assert restore["verified_files"] >= 3

    # Corrupting backed-up config must be caught by checksum verification
    (Path(snap3["snapshot_dir"]) / "config" / "sample-config.json").write_text('{"tampered": true}')
    bad_restore = verify_backup_restore(Path(snap3["snapshot_dir"]))
    assert bad_restore["passed"] is False and any("checksum_mismatch" in m for m in bad_restore["mismatches"])

    # Log rotation: compresses >1d .log, keeps fresh .log, deletes >90d .gz
    logs_dir = data_dir / "logs"
    logs_dir.mkdir(parents=True)
    old_log = logs_dir / "old.log"
    old_log.write_text("old line\n")
    old_ts = (datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc) - timedelta(days=5)).timestamp()
    os.utime(old_log, (old_ts, old_ts))
    ancient_gz = logs_dir / "ancient.log.gz"
    ancient_gz.write_bytes(b"gz")
    anc_ts = (datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc) - timedelta(days=120)).timestamp()
    os.utime(ancient_gz, (anc_ts, anc_ts))

    rot = rotate_old_logs(logs_dir, max_age_days=90, now=datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc))
    assert rot == {"compressed": 1, "deleted": 1}
    assert (logs_dir / "old.log.gz").exists() and not ancient_gz.exists()


def test_launchd_plists_and_scheduler_maintenance(tmp_path):
    written = install_launchd_plists(repo_dir=Path.cwd(), target_dir=tmp_path / "agents", logs_dir=tmp_path / "logs",
                                    bin_dir=tmp_path / "bin")
    assert len(written) == 5  # + com.algod.morning-check (fix plan P2-6)
    api_plist = plistlib.loads((tmp_path / "agents" / "com.algod.api.plist").read_bytes())
    cmds = launcher_commands(repo_dir=Path.cwd())
    assert api_plist["KeepAlive"] is True and "127.0.0.1" in cmds["algod-server"]
    caff_plist = plistlib.loads((tmp_path / "agents" / "com.algod.caffeinate.plist").read_bytes())
    assert caff_plist["ProgramArguments"][0].endswith("/algod-keep-awake")
    assert cmds["algod-keep-awake"] == ["/usr/bin/caffeinate", "-dimsu", "-t", "25200"]

    with FakeDhanServer() as srv:
        client = DhanClient("1000000001", "fake-jwt-token", base_url=srv.v2_url)
        db = Database(tmp_path / "data" / "algo.db")
        outbox = AlertOutbox(db, Settings(data_dir=tmp_path / "data"))
        # FakeDhanServer fixture profile tokenValidity checked vs close expiry timestamp
        chk = check_token_expiry(client, outbox, warn_hours=100_000.0, now=datetime(2025, 1, 1, 10, 0))
        assert "token_validity" in chk

    eod = generate_eod_report(tmp_path / "data", report_date=date(2026, 11, 28))
    assert Path(eod["json_path"]).exists() and Path(eod["md_path"]).exists()

    maint = run_daily_maintenance(
        Settings(data_dir=tmp_path / "data"),
        config_dir=Path("config"),
        backup_root=tmp_path / "bk",
        flush_alerts=False,
    )
    assert Path(maint["backup"]["snapshot_dir"]).exists()
    assert maint["ui_logs"] == {"deleted_runs": 0}  # M33: dashboard run files are pruned with the logs


def test_phase6_ops_http_endpoints(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    Database(data_dir / "algo.db")
    monkeypatch.setattr(api, "_data_dir", lambda: data_dir)
    monkeypatch.setenv("ALGO_DATA_DIR", str(data_dir))
    monkeypatch.delenv("ALGO_API_TOKEN", raising=False)
    monkeypatch.delenv("LIVE_TRADING_ENABLED", raising=False)

    with _LocalUvicorn(api.app) as srv:
        pf = requests.get(f"{srv.base_url}/api/ops/preflight?require_static_ip=false", timeout=5)
        assert pf.status_code == 200 and pf.json()["passed"] is False


        bk = requests.post(f"{srv.base_url}/api/ops/backup", json={"verify": True}, timeout=5)
        assert bk.status_code == 200 and bk.json()["restore_check"]["passed"] is True
