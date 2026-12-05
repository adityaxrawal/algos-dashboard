"""Seeded API server for the Playwright e2e suite (not used in production).

Creates a throwaway data dir with one equity (GOLD), 60 daily bars with several SMA crossovers, and
runs the real app with SIMULATED_FEED on. usage: python scripts/e2e_server.py [port]
"""

import json
import os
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
os.environ["ALGO_RESEARCH_DIR"] = str(research)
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

import uvicorn  # noqa: E402

uvicorn.run("algo_dashboard.api:app", host="127.0.0.1", port=port, log_level="warning")
