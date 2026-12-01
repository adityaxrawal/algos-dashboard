"""Seeded API server for the Playwright e2e suite (not used in production).

Creates a throwaway data dir with one equity (GOLD), 60 daily bars with several SMA crossovers, and
runs the real app with SIMULATED_FEED on. usage: python scripts/e2e_server.py [port]
"""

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
    ALGO_DATA_DIR=str(data), SIMULATED_FEED="true", DHAN_CLIENT_ID="", DHAN_ACCESS_TOKEN="", LIVE_TRADING_ENABLED="false"
)
os.environ.pop("ALGO_API_TOKEN", None)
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

db = Database(data / "algo.db")
with db.transaction() as conn:
    cols = [r[1] for r in conn.execute("PRAGMA table_info(instruments)")]
    row = {"instrument_id": "NSE_EQ|GOLD|EQUITY|99|||", "symbol": "GOLD", "name": "Gold Corp", "segment": "NSE_EQ",
           "instrument_type": "EQUITY", "security_id": "99", "lot_size": 1, "tick_size": 0.05, "margin_pct": 1.0, "kind": "equity",
           "synced_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z"}
    row = {k: v for k, v in row.items() if k in cols}
    conn.execute(f"INSERT OR REPLACE INTO instruments ({','.join(row)}) VALUES ({','.join('?' for _ in row)})", list(row.values()))

import uvicorn  # noqa: E402

uvicorn.run("algo_dashboard.api:app", host="127.0.0.1", port=port, log_level="warning")
