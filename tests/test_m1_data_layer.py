"""M1 data layer: migrations v3/v4, ingest lifecycle, coverage/gaps/quality,
instruments sync, and the /api/v1 surface (docs/api/reference.md, ROADMAP M1 ACs)."""

from __future__ import annotations

import socket
import sqlite3
import threading
import time
from datetime import date, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
import requests
import uvicorn

from algo_dashboard.db.migrations import MIGRATIONS, apply_migrations

IST = timezone(timedelta(hours=5, minutes=30))


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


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


def _silent_log(msg, progress=None):
    pass


@pytest.fixture()
def v1_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("ALGO_DATA_DIR", str(data_dir))
    monkeypatch.setenv("DHAN_CLIENT_ID", "1000000001")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "fake-jwt-token")
    monkeypatch.delenv("ALGO_API_TOKEN", raising=False)
    import algo_dashboard.api as api_mod

    monkeypatch.setattr(api_mod, "_JOBS", None)  # fresh runner bound to this env
    yield data_dir
    monkeypatch.setattr(api_mod, "_JOBS", None)


@pytest.fixture()
def fake_dhan(monkeypatch):
    from algo_dashboard.data.dhan_client import DhanClient
    from algo_dashboard.services import ingest as ingest_mod
    from algo_dashboard.testing import FakeDhanServer

    srv = FakeDhanServer().start()
    # run_ingest builds its client from settings.api_base; point it at the fake.
    monkeypatch.setattr(
        ingest_mod, "DhanClient", lambda cid, tok, base: DhanClient(cid, tok, srv.v2_url)
    )
    yield srv
    srv.stop()


def _poll_job(base_url: str, job_id: str, *, until, timeout: float = 60.0) -> dict:
    deadline = time.monotonic() + timeout
    last: dict = {}
    while time.monotonic() < deadline:
        res = requests.get(f"{base_url}/api/v1/system/jobs/{job_id}", timeout=5)
        assert res.status_code == 200, res.text
        last = res.json()
        if until(last):
            return last
        time.sleep(0.1)
    raise AssertionError(f"job {job_id} never reached target state; last={last}")


# --------------------------------------------------------------------------
# migrations (M1 AC: fresh + upgrade)
# --------------------------------------------------------------------------


def test_migration_fresh_and_upgrade(tmp_path):
    # fresh
    fresh = tmp_path / "fresh.db"
    conn = sqlite3.connect(fresh)
    conn.row_factory = sqlite3.Row
    assert apply_migrations(conn) == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"instruments", "candle_coverage"} <= tables
    assert "configs" not in tables
    inst_cols = [r[1] for r in conn.execute("PRAGMA table_info(instruments)")]
    assert "kind" in inst_cols
    job_cols = [r[1] for r in conn.execute("PRAGMA table_info(jobs)")]
    assert {"dedupe_key", "ingest_fingerprint"} <= set(job_cols)
    idx = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "uq_jobs_active_ingest" in idx
    conn.close()

    # upgrade from a v2-state DB (initial schema + strip migration only)
    up = tmp_path / "up.db"
    conn = sqlite3.connect(up)
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    v, name, sql = MIGRATIONS[0]  # v1 only -> then the real upgrade path runs v2..v4
    for stmt in sql.split(";"):
        if stmt.strip():
            conn.execute(stmt)
    conn.execute(
        "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
        (v, name, "2026-01-01T00:00:00+00:00"),
    )
    conn.execute(
        "INSERT INTO backtest_runs (run_id, strategy, config_hash, code_git_hash, "
        "data_version_hash, date_from, date_to, timeframe, status, created_at) "
        "VALUES ('bt_x', 'legacy-strategy', 'h', 'g', 'd', '2026-01-01', '2026-02-01', '5m', 'completed', 'x')"
    )
    conn.commit()
    assert apply_migrations(conn) == [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]
    assert conn.execute("SELECT COUNT(*) FROM backtest_runs").fetchone()[0] == 0
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"instruments", "candle_coverage", "watchlists", "settings"} <= tables
    conn.close()


# --------------------------------------------------------------------------
# v1 API: ingest lifecycle (M1 AC: progress, cancel, resume, duplicate CONFLICT)
# --------------------------------------------------------------------------


def test_v1_ingest_lifecycle_conflict_cancel_resume(v1_env, fake_dhan, monkeypatch):
    import algo_dashboard.api as api_mod
    from algo_dashboard.api_v1 import market_data as md_mod
    from algo_dashboard.jobs import check_cancelled

    def slow_ingest(log, params):
        for i in range(400):
            check_cancelled()
            log(f"slow step {i}", 5 + (i % 90))
            time.sleep(0.02)
        return {"ok": True}

    # only the route's reference is slow; resume re-imports the real one
    monkeypatch.setattr(md_mod, "run_ingest", slow_ingest)

    body = {
        "symbols": [{"symbol": "NIFTY", "segment": "IDX_I", "instrument": "FUTIDX", "security_id": "13"}],
        "timeframe": "5m",
        "from": "2026-01-01",
        "to": "2026-03-31",
    }

    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url

        res = requests.post(f"{base}/api/v1/market-data/ingest", json=body, timeout=10)
        assert res.status_code == 202, res.text
        job1 = res.json()["job_id"]
        assert res.json()["status"] == "queued"

        # duplicate active ingest -> 409 CONFLICT with the existing job id (AC)
        dup = requests.post(f"{base}/api/v1/market-data/ingest", json=body, timeout=10)
        assert dup.status_code == 409, dup.text
        err = dup.json()["error"]
        assert err["code"] == "CONFLICT"
        assert err["details"]["existing_job_id"] == job1
        assert err["request_id"]

        # progress is observable while running
        running = _poll_job(base, job1, until=lambda j: j["status"] == "running" and j["progress"] >= 5)
        assert running["progress"] >= 5

        # cancel (cooperative) -> cancelled
        requests.post(f"{base}/api/v1/system/jobs/{job1}/cancel", timeout=10)
        cancelled = _poll_job(base, job1, until=lambda j: j["status"] == "cancelled")
        assert cancelled["cancel_requested"] is True

        # resume re-queues the same range with the REAL ingest (completes on fake Dhan)
        res2 = requests.post(f"{base}/api/v1/system/jobs/{job1}/resume", timeout=10)
        assert res2.status_code == 202, res2.text
        job2 = res2.json()["job_id"]
        assert job2 != job1 and res2.json()["resumed_from"] == job1
        done = _poll_job(base, job2, until=lambda j: j["status"] in ("completed", "failed"), timeout=90)
        assert done["status"] == "completed", done
        assert done["result"]["symbols"]["NIFTY"]["bars_fetched"] > 0

        # retry of a cancelled job is a conflict (only failed jobs retry)
        bad = requests.post(f"{base}/api/v1/system/jobs/{job1}/retry", timeout=10)
        assert bad.status_code == 409
        assert bad.json()["error"]["code"] == "CONFLICT"


def test_v1_ingest_coverage_table_matches_scan_and_clean_endpoints(v1_env, fake_dhan):
    import algo_dashboard.api as api_mod

    body = {
        "symbols": [{"symbol": "NIFTY", "segment": "IDX_I", "instrument": "FUTIDX", "security_id": "13"}],
        "timeframe": "5m",
        "from": "2026-01-01",
        "to": "2026-01-31",
    }

    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url
        res = requests.post(f"{base}/api/v1/market-data/ingest", json=body, timeout=10)
        assert res.status_code == 202, res.text
        done = _poll_job(base, res.json()["job_id"], until=lambda j: j["status"] in ("completed", "failed"), timeout=90)
        assert done["status"] == "completed", done

        # AC: coverage table == DuckDB scan of parquet reality
        table = requests.get(f"{base}/api/v1/market-data/coverage?source=table", timeout=10).json()
        scan = requests.get(f"{base}/api/v1/market-data/coverage?source=scan", timeout=10).json()
        t_cells = {(c["symbol"], c["timeframe"]): c for c in table["cells"]}
        s_cells = {(c["symbol"], c["timeframe"]): c for c in scan["cells"]}
        assert t_cells, "expected bookkeeping rows after ingest"
        for key, t_cell in t_cells.items():
            assert key in s_cells, f"scan missing {key}"
            assert t_cell["bar_count"] == s_cells[key]["bar_count"]
            assert t_cell["first_ts"] == s_cells[key]["first_ts"]
            assert t_cell["last_ts"] == s_cells[key]["last_ts"]
        assert t_cells[("NIFTY", "5m")]["bar_count"] > 0

        # candles: newest page ascending, decimal-string prices, cursor semantics
        c = requests.get(f"{base}/api/v1/market-data/candles?symbol=NIFTY&timeframe=5m&limit=5", timeout=10).json()
        assert len(c["items"]) == 5
        ts = [i["ts"] for i in c["items"]]
        assert ts == sorted(ts)
        assert isinstance(c["items"][0]["close"], str)
        assert c["has_more"] is True
        older = requests.get(
            f"{base}/api/v1/market-data/candles?symbol=NIFTY&timeframe=5m&limit=5&to={c['next_cursor']}",
            timeout=10,
        ).json()
        assert older["items"][-1]["ts"] < ts[0]

        # fake data is grid-aligned and complete -> no gaps, no quality findings
        g = requests.get(f"{base}/api/v1/market-data/gaps?timeframe=5m&symbol=NIFTY", timeout=10).json()
        assert g["items"] == []
        q = requests.get(f"{base}/api/v1/market-data/quality?symbol=NIFTY&timeframe=5m", timeout=30).json()
        assert q["items"] == [], q["items"][:3]


# --------------------------------------------------------------------------
# v1 API: system + envelopes
# --------------------------------------------------------------------------


def test_v1_system_endpoints_and_error_envelopes(v1_env):
    import algo_dashboard.api as api_mod

    with _LocalUvicorn(api_mod.app) as srv:
        base = srv.base_url

        h = requests.get(f"{base}/api/v1/health", timeout=5).json()
        assert h["status"] == "ok" and h["db_ok"] is True and h["version"]

        st = requests.get(f"{base}/api/v1/system/status", timeout=5).json()
        assert st["db"]["schema_version"] >= 4
        assert set(st["jobs"]) == {"queued", "running", "completed", "failed", "cancelled"}
        assert st["dhan"]["credentials_configured"] is True

        jobs = requests.get(f"{base}/api/v1/system/jobs", timeout=5).json()
        assert set(jobs) == {"items", "next_cursor", "has_more"}

        # 404 envelope (API_SPEC shape) …
        nf = requests.get(f"{base}/api/v1/system/jobs/nope", timeout=5)
        assert nf.status_code == 404
        body = nf.json()
        assert set(body) == {"error"}
        assert body["error"]["code"] == "NOT_FOUND"
        assert body["error"]["request_id"]

        # … 400 invalid timeframe …
        bad = requests.get(f"{base}/api/v1/market-data/candles?symbol=A&timeframe=2m", timeout=5)
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "INVALID_PARAMS"

        # … 422 body validation mapped to INVALID_PARAMS
        val = requests.post(f"{base}/api/v1/market-data/ingest", json={}, timeout=5)
        assert val.status_code == 422
        vbody = val.json()["error"]
        assert vbody["code"] == "INVALID_PARAMS"
        assert "errors" in vbody["details"]

        # legacy bridge keeps its own envelope (regression guard)
        legacy = requests.get(f"{base}/api/health", timeout=5).json()
        assert "status" in legacy and "error" not in legacy


# --------------------------------------------------------------------------
# gap detector golden (M1 AC)
# --------------------------------------------------------------------------


def _write_bars(root: Path, symbol: str, timeframe: str, index, values: dict) -> None:
    df = pd.DataFrame(values, index=index)
    df.index.name = "timestamp"
    out = root / timeframe
    out.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out / f"{symbol}.parquet")


def _grid_ist(day: date, tf_min: int = 5) -> pd.DatetimeIndex:
    return pd.date_range(
        f"{day.isoformat()} 09:15", f"{day.isoformat()} 15:25", freq=f"{tf_min}min", tz=IST
    ).tz_convert("UTC")


def test_gap_detector_golden(tmp_path):
    """Mon present, Tue absent (missing_day), Wed present with a 10:00 hole.

    Note: detection is interior-only — days after the last present bar mean
    "not ingested yet", not a gap (see detect_gaps docstring).
    """
    from algo_dashboard.services.coverage import detect_gaps

    d1, d3 = date(2025, 1, 6), date(2025, 1, 8)  # Mon present, Tue absent, Wed present
    full1 = _grid_ist(d1)
    full3 = _grid_ist(d3)
    hole = pd.DatetimeIndex(
        [
            t for t in full3
            if t.tz_convert(IST).strftime("%H:%M") not in ("10:00", "10:05", "10:10")
        ]
    )
    idx = full1.append(hole)  # d2 deliberately absent (interior)
    n = len(idx)
    _write_bars(
        tmp_path, "GOLDEN", "5m", idx,
        {"open": pd.Series(100.0, index=idx), "high": pd.Series(101.0, index=idx),
         "low": pd.Series(99.0, index=idx), "close": pd.Series(100.5, index=idx),
         "volume": pd.Series(1000, index=idx)},
    )
    assert n == len(full1) + len(hole)

    gaps = detect_gaps(tmp_path, "GOLDEN", "5m")
    assert len(gaps) == 2, gaps

    missing_day = [g for g in gaps if g["kind"] == "missing_day"]
    assert len(missing_day) == 1
    assert missing_day[0]["gap_start"] == "2025-01-07T03:45:00Z"  # 09:15 IST
    assert missing_day[0]["gap_end"] == "2025-01-07T10:00:00Z"  # 15:30 IST

    intraday = [g for g in gaps if g["kind"] == "intraday"]
    assert len(intraday) == 1
    assert intraday[0]["missing_bars"] == 3
    assert intraday[0]["gap_start"] == "2025-01-08T04:30:00Z"  # 10:00 IST
    assert intraday[0]["gap_end"] == "2025-01-08T04:40:00Z"  # 10:10 IST


# --------------------------------------------------------------------------
# quality findings golden (M1 AC)
# --------------------------------------------------------------------------


def test_quality_findings_golden(tmp_path):
    from algo_dashboard.services.coverage import quality_findings

    base = _grid_ist(date(2025, 1, 6))
    rows = []
    # index 0..2: clean bars; craft one of each violation on aligned marks
    for i, ts in enumerate(base[:5]):
        rows.append((ts, 100.0, 101.0, 99.0, 100.5, 1000))
    # ohlc violation (high < low) at an aligned mark
    rows[1] = (rows[1][0], 100.0, 98.0, 102.0, 100.5, 1000)
    # zero volume
    rows[2] = (rows[2][0], 100.0, 101.0, 99.0, 100.5, 0)
    # misaligned bucket (10:03)
    bad_ts = pd.Timestamp("2025-01-06 10:03", tz=IST).tz_convert("UTC")
    rows.append((bad_ts, 100.0, 101.0, 99.0, 100.5, 1000))
    # duplicate timestamp: repeat rows[0]
    rows.append(rows[0])

    idx = pd.DatetimeIndex([r[0] for r in rows])
    _write_bars(
        tmp_path, "QGOLD", "5m", idx,
        {
            "open": pd.Series([r[1] for r in rows], index=idx),
            "high": pd.Series([r[2] for r in rows], index=idx),
            "low": pd.Series([r[3] for r in rows], index=idx),
            "close": pd.Series([r[4] for r in rows], index=idx),
            "volume": pd.Series([r[5] for r in rows], index=idx),
        },
    )

    findings = quality_findings(tmp_path, "QGOLD", "5m")
    by_check: dict[str, list] = {}
    for f in findings:
        by_check.setdefault(f["check"], []).append(f)

    assert len(by_check.get("ohlc_violation", [])) == 1
    assert by_check["ohlc_violation"][0]["severity"] == "error"
    assert len(by_check.get("zero_volume", [])) == 1
    assert len(by_check.get("duplicate_timestamp", [])) == 1
    assert len(by_check.get("misaligned_bucket", [])) == 1
    assert "non_positive_price" not in by_check  # planted rows are all > 0
    assert all(f["symbol"] == "QGOLD" for f in findings)

    # single-check filter
    only_dup = quality_findings(tmp_path, "QGOLD", "5m", check="duplicate_timestamp")
    assert len(only_dup) == 1 and only_dup[0]["check"] == "duplicate_timestamp"


# --------------------------------------------------------------------------
# instruments sync + keyset pagination
# --------------------------------------------------------------------------


def test_instruments_sync_and_pagination(v1_env):
    from algo_dashboard.services.instruments import (
        get_instrument,
        instrument_id,
        list_instruments,
        sync_instrument_master,
    )

    data_dir = v1_env
    inst_dir = data_dir / "instruments"
    inst_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for i in range(7):
        rows.append(
            {
                "trading_symbol": f"TESTCO{i}",
                "instrument": "EQUITY",
                "security_id": str(9000 + i),
                "lot_size": 1,
                "tick_size": 0.05,
                "expiry_date": "",
                "strike_price": 0,
                "option_type": "",
                "underlying_symbol": "",
            }
        )
    pd.DataFrame(rows).to_csv(inst_dir / "NSE_EQ.csv", index=False)

    res = sync_instrument_master(_silent_log, {"segments": ["NSE_EQ"], "refresh": False})
    assert res["total_rows"] == 7
    assert res["segments"][0]["segment"] == "NSE_EQ"

    # idempotent re-sync (upsert, no dupes)
    res2 = sync_instrument_master(_silent_log, {"segments": ["NSE_EQ"], "refresh": False})
    assert res2["total_rows"] == 7

    from algo_dashboard.db import Database

    db = Database(data_dir / "algo.db")
    page1 = list_instruments(db, limit=3)
    assert len(page1) == 3
    page2 = list_instruments(db, after=(page1[-1]["symbol"], page1[-1]["instrument_id"]), limit=3)
    page3 = list_instruments(db, after=(page2[-1]["symbol"], page2[-1]["instrument_id"]), limit=3)
    page4 = list_instruments(db, after=(page3[-1]["symbol"], page3[-1]["instrument_id"]), limit=3)
    all_syms = [r["symbol"] for r in page1 + page2 + page3 + page4]
    assert len(all_syms) == 7 and len(set(all_syms)) == 7
    assert all_syms == sorted(all_syms)

    # search filter
    hits = list_instruments(db, q="TESTCO1", limit=10)
    assert [h["symbol"] for h in hits] == ["TESTCO1"]

    # detail + unknown
    found = get_instrument(db, page1[0]["instrument_id"])
    assert found is not None and found["symbol"] == page1[0]["symbol"]
    assert get_instrument(db, "does|not|exist") is None
    # stable id shape
    assert instrument_id({"segment": "NSE_EQ", "symbol": "X", "instrument": "EQUITY"}) == "NSE_EQ|X|EQUITY||||"
