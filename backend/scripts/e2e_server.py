"""Seeded API server for the Playwright e2e suite (not used in production).

Creates a throwaway data dir with one equity (GOLD), 60 daily bars with several SMA crossovers, and
runs the real app with SIMULATED_FEED on. usage: python backend/scripts/e2e_server.py [port]
"""

import json
import os
import shlex
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
data = Path(os.environ.get("E2E_DATA_DIR") or tempfile.mkdtemp(prefix="algod-e2e-"))
data.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ALGO_DATA_DIR=str(data), SIMULATED_FEED="true", DHAN_CLIENT_ID="1000000001", DHAN_ACCESS_TOKEN="fake-jwt-token",
    LIVE_TRADING_ENABLED="true",
    # M33: F6 COMMANDS runs a fake `algod` (prints, then exits 0; bars-backfill / fno-backfill sleep until cancelled)
    ALGOD_COMMAND=shlex.join([sys.executable, "-m", "algo_dashboard.testing.fake_algod"]),
)
os.environ.pop("ALGO_API_TOKEN", None)
# Research discipline (frontend plan F1): a throwaway research dir binds the reference strategy to a prereg whose
# hold-out starts 2025-12-01, so the UI's lock, trial counter and read-only universe can be driven for real.
research = data / "research"
(research / "prereg").mkdir(parents=True, exist_ok=True)
(research / "prereg" / "registry.json").write_text(json.dumps({
    "default_holdout_start": "2025-12-01",
    "strategies": {"reference-sma": {"prereg": "e2e-prereg", "holdout_start": "2025-12-01"}},
}))
# a signal prereg that passed and is in the register, a report with a verdict table, and the open strategy prereg bound above
(research / "reports").mkdir(exist_ok=True)
(research / "prereg" / "e2e-signal.md").write_text(
    "# e2e-signal: a seeded signal beats its universe\n\nDate: 2026-12-05 · Sleeve: equity · Author: e2e · Approved by the owner 2026-12-05\n\n## Hypothesis\nSeeded **for the e2e run** <script>alert(1)</script>.\n")
(research / "prereg" / "e2e-prereg.md").write_text(
    "# e2e-prereg: the reference strategy is profitable\n\nDate: 2026-12-05 · Sleeve: equity · Author: e2e · Approved by the owner 2026-12-05\n\n## Hypothesis\nx\n")
(research / "reports" / "e2e-signal-001-seed-v1-research.md").write_text(
    "# e2e-signal run 1\n\n| # | check | value | threshold | result | note |\n|---|---|---|---|---|---|\n| 1 | Rank IC | 0.05 | > 0 | pass | |\n\n## Verdict (requirements §6.1): PASS\n")
(research / "signals.md").write_text(
    "# Accepted signals\n\n| id | version | horizon | kind | accepted | evidence | rationale |\n|---|---|---|---|---|---|---|\n"
    "| seed-signal | 1 | 21 | score | 2026-12-05 | reports/e2e-signal-001-seed-v1-research.md | seeded for the e2e run |\n")
(research / "ledger.md").write_text(
    "# Research ledger\n\n| date | prereg | run | config | what changed | window | result | decision |\n|---|---|---|---|---|---|---|---|\n"
    "| 2026-12-05 | e2e-signal | research | abc1234567 {} | first run (prereg e2e-signal) | 2020..2025 | IC 0.05 t 3.4; report e2e-signal-001-seed-v1-research.md | pass |\n")
os.environ["ALGO_RESEARCH_DIR"] = str(research)
# F&O verification results the CLI would have saved (MIS-3): a failing reference check, a clean expiry check, spread samples
reports = data / "reports"
reports.mkdir(exist_ok=True)
_cmp = {"covered_from": "2021-12-01", "end": "2026-12-04", "nse": 12, "rules": 10, "matched": 10, "nse_only": ["2022-01-06", "2022-01-13"], "rules_only": []}
(reports / "fo-reference-check-2026-12-05.json").write_text(json.dumps(
    {"from": "2021-12-01", "to": "2026-12-04", "weekly_files": 3, "underlyings": {"BANKNIFTY": {"listed": _cmp, "lot_sizes": [], "settled": _cmp}}, "fetched": {}}))
(reports / "fno-expiry-check-NIFTY-2026-12-05.json").write_text(json.dumps(
    {"underlying": "NIFTY", "from": "2021-12-01", "to": "2026-12-04", "settled_expiries": 5, "settlement": {"checked": 5, "missing_official_close": [], "mismatches": []}}))
(reports / "option-spreads-20261204.jsonl").write_text("\n".join(json.dumps({"underlying": "NIFTY", "moneyness": m, "spread_ticks": t}) for m, t in ((0, 1), (0, 3), (2, 6))))
# Run from the throwaway dir so the repo's real `.env` (Dhan credentials) can never be loaded.
os.chdir(data)

rng = np.random.default_rng(3)
n = 60
idx = pd.bdate_range("2025-01-01", periods=n, tz="UTC")
close = 100 + np.cumsum(rng.normal(0, 2.0, n))
open_ = np.concatenate([[close[0]], close[:-1]])
df = pd.DataFrame(
    {"open": open_, "high": np.maximum(open_, close) + 1, "low": np.minimum(open_, close) - 1, "close": close, "volume": 1000.0},
    index=idx,
)
df.index.name = "timestamp"
(data / "daily").mkdir(exist_ok=True)
df.to_parquet(data / "daily" / "GOLD.parquet")

from algo_dashboard.db import Database  # noqa: E402
from algo_dashboard.services.universes import save_universe  # noqa: E402

# a generated (read-only) universe, as `algod constituents-build` leaves it
save_universe(data, "e2e-generated", "symbol,valid_from,valid_to\nGOLD,2020-01-01,2030-01-01\n", generated_by="algod constituents-build")

# a tiny cached Dhan NSE_FNO master so the F8 "verify against Dhan" flow has something to read
(data / "instruments").mkdir(exist_ok=True)
(data / "instruments" / "NSE_FNO.csv").write_text(
    "underlying_symbol,instrument,lot_size,sm_expiry_date,expiry_flag\n"
    "BANKNIFTY,FUTIDX,35.0,2026-12-29,M\n"
)

db = Database(data / "algo.db")
with db.transaction() as conn:
    cols = [r[1] for r in conn.execute("PRAGMA table_info(instruments)")]
    row = {"instrument_id": "NSE_EQ|GOLD|EQUITY|99|||", "symbol": "GOLD", "name": "Gold Corp", "segment": "NSE_EQ",
           "instrument_type": "EQUITY", "security_id": "99", "lot_size": 1, "tick_size": 0.05, "margin_pct": 1.0, "kind": "equity",
           "synced_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z"}
    row = {k: v for k, v in row.items() if k in cols}
    conn.execute(f"INSERT OR REPLACE INTO instruments ({','.join(row)}) VALUES ({','.join('?' for _ in row)})", list(row.values()))
    idx = {"instrument_id": "IDX_I|NIFTY|EQUITY|13|||", "symbol": "NIFTY", "name": "Nifty 50", "segment": "IDX_I",
           "instrument_type": "EQUITY", "security_id": "13", "lot_size": 1, "tick_size": 0.05, "margin_pct": 1.0, "kind": "index",
           "synced_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z"}
    idx = {k: v for k, v in idx.items() if k in cols}
    conn.execute(f"INSERT OR REPLACE INTO instruments ({','.join(idx)}) VALUES ({','.join('?' for _ in idx)})", list(idx.values()))

# ---- live path against the in-process FAKE Dhan (never a real broker) --------------------------------------
import pandas as pd  # noqa: E402

from algo_dashboard.data.dhan_client import DhanClient  # noqa: E402
from algo_dashboard.execution import live_worker as _lw  # noqa: E402
from algo_dashboard.services import live, promotion, reconciliation  # noqa: E402
from algo_dashboard.testing import FakeDhanServer  # noqa: E402

fake = FakeDhanServer().start()
fake.state.token_validity = "31/12/2030 23:59"
fake.state.available_balance = 5_000_000.0
# Hard guarantee: every DhanClient built anywhere in this process talks to the fake, never api.dhan.co.
_orig_client_init = DhanClient.__init__


def _fake_only(self, client_id, access_token, base_url="", *a, **k):
    _orig_client_init(self, client_id, access_token, fake.v2_url, *a, **k)


DhanClient.__init__ = _fake_only  # type: ignore[method-assign]
live._market_open = lambda: (True, "market open (e2e)")  # type: ignore[assignment]
import algo_dashboard.ops.preflight as _pf  # noqa: E402

_pf.default_public_ip_resolver = lambda *a, **k: "127.0.0.1"  # type: ignore[assignment]
_orig_init = _lw.LiveWorker.__init__


def _init(self, deployment, **kw):  # always-in-session clock so the live loop never closes during the run
    base = pd.Timestamp.now(tz="Asia/Kolkata").normalize() + pd.Timedelta(hours=11)
    t0 = __import__("time").monotonic()
    kw.setdefault("clock", lambda: base + pd.Timedelta(seconds=__import__("time").monotonic() - t0))
    kw.setdefault("poll_seconds", 0.2)
    _orig_init(self, deployment, **kw)


_lw.LiveWorker.__init__ = _init  # type: ignore[method-assign]

with db.transaction() as conn:  # a second instrument that exists in the fake Dhan master (security id 1333)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(instruments)")]
    row = {"instrument_id": "NSE_EQ|HDFCBANK|EQUITY|1333|||", "symbol": "HDFCBANK", "name": "HDFC Bank", "segment": "NSE_EQ",
           "instrument_type": "EQUITY", "security_id": "1333", "lot_size": 1, "tick_size": 0.05, "margin_pct": 1.0, "kind": "equity"}
    row = {k: v for k, v in row.items() if k in cols}
    conn.execute(f"INSERT OR REPLACE INTO instruments ({','.join(row)}) VALUES ({','.join('?' for _ in row)})", list(row.values()))
from datetime import datetime, timedelta, timezone  # noqa: E402

for i in range(20):  # promotion gate green for the reference plugin: 20 sessions + an approved review
    day = datetime(2026, 10, 1, 4, 0, tzinfo=timezone.utc) + timedelta(days=i)
    promotion.record_heartbeat(db, strategy_id="reference-sma", deployment_id=f"seed{i}", now=day)
    promotion.record_heartbeat(db, strategy_id="reference-sma", deployment_id=f"seed{i}", now=day + timedelta(hours=3))
from algo_dashboard.api_v1.deployments import get_service  # noqa: E402

promotion.submit_review(db, "reference-sma", "approve", "e2e-seed", "seeded: 20 synthetic clean sessions for e2e")
get_service().put_limits({"max_daily_loss": "10000", "max_open_positions": 2})
reconciliation.reconcile(db, [], [])
# a tripped F&O sleeve drawdown breaker (MIS-4): the live flows use an equity strategy, so they are not blocked; the last
# flows test releases it
with db.transaction() as conn:
    conn.execute(
        "INSERT INTO drawdown_breakers (scope, peak_equity, peak_date, current_equity, drawdown_pct, limit_pct, tripped, tripped_at, updated_at) "
        "VALUES ('fno', 500000.0, '2026-11-20', 390000.0, 22.0, 20.0, 1, '2026-12-01T05:00:00Z', '2026-12-01T05:00:00Z')"
    )

# M32.27: two failed sync tasks (one is retried by the flows test) and a rebase, for the F6 sync panel
with db.transaction() as conn:
    for _sym, _sid, _kind in (("SYNCFAIL", "90001", "increment"), ("SYNCKEEP", "90002", "increment"),
                              ("SYNCREBASE", "90003", "rebase")):
        conn.execute("INSERT INTO sync_tasks (security_id, symbol, segment, tf, window_start, window_end, kind, state, "
                     "attempts, last_error, created_at, updated_at) VALUES (?, ?, 'NSE_EQ', 'daily', '2026-12-01', "
                     "'2026-12-09', ?, ?, 3, ?, '2026-12-09T11:00:00Z', '2026-12-09T11:00:00Z')",
                     (_sid, _sym, _kind, "done" if _kind == "rebase" else "failed",
                      None if _kind == "rebase" else "DH-905: no data"))

# M30: one finished gate batch with a FAIL run of the reference strategy, so the library detail can be opened
_gates = research / "gates" / "e2e-gate"
_gates.mkdir(parents=True, exist_ok=True)
(_gates / "trades.csv").write_text("symbol,entry_ts,exit_ts,gross_pnl,costs,net_pnl\nGOLD,2024-01-02,2024-01-09,1200,180,1020\n")
_checks = {"oos_sharpe": {"value": 0.42, "passed": False, "label": "OOS net Sharpe (walk-forward, stitched)", "threshold": "≥ 0.8", "note": "2 folds"},
           "pbo": {"value": 0.2, "passed": True, "label": "PBO (CSCV over the grid)", "threshold": "≤ 0.5", "note": ""}}
_metrics = {"selected": {"fast": 5, "slow": 20}, "trials": 4, "missing_symbols": 0,
            "folds": [{"index": 1, "train_start": "2024-01-01", "train_end": "2024-06-30", "test_start": "2024-07-01", "test_end": "2024-09-30",
                       "params": {"fast": 5, "slow": 20}, "is_sharpe": 1.1, "oos_sharpe": 0.4}],
            "grid": [{"params": {"fast": f, "slow": s}, "sharpe": round(0.1 * f - 0.01 * s, 3)} for f in (5, 10) for s in (20, 40)],
            "oos_equity": [["2024-07-01", 1000000.0], ["2024-08-01", 1010000.0], ["2024-09-30", 1004000.0]],
            "warnings": ["survivor-only universe: delisted names are missing"],
            "costs": {"trades": 1, "gross_pnl": 1200.0, "costs": 180.0, "net_pnl": 1020.0}, "trades_path": str(_gates / "trades.csv")}
with db.transaction() as conn:
    _bid = conn.execute("INSERT INTO gate_batches (created_at, requested_by, strategy_ids, settings_json, settings_hash, status, finished_at) "
                        "VALUES ('2026-12-05T05:00:00Z', 'api', '[\"reference-sma\"]', '{}', 'e2e', 'done', '2026-12-05T05:10:00Z')").lastrowid
    conn.execute("INSERT INTO gate_runs (batch_id, strategy_id, prereg, underlying, status, verdict, checks, metrics, started_at, finished_at) "
                 "VALUES (?, 'reference-sma', 'e2e-prereg', '', 'done', 'FAIL', ?, ?, '2026-12-05T05:00:00Z', '2026-12-05T05:10:00Z')",
                 (_bid, json.dumps(_checks), json.dumps(_metrics)))

import uvicorn  # noqa: E402

uvicorn.run("algo_dashboard.api:app", host="127.0.0.1", port=port, log_level="warning")
