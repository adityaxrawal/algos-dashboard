"""FNO-08 over HTTP."""

from __future__ import annotations

import pandas as pd
import requests
from test_research_api import srv  # noqa: F401


def test_requires_a_synced_master_then_reports_and_records(srv, tmp_path):  # noqa: F811
    url = f"{srv.base}/api/v1/fno/reference/sync-from-dhan"
    assert requests.post(url, timeout=10).status_code == 412
    d = tmp_path / "data" / "instruments"
    d.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([("BANKNIFTY", "FUTIDX", 35.0, "2026-12-29", "M")], columns=["underlying_symbol", "instrument", "lot_size", "sm_expiry_date", "expiry_flag"]).to_csv(d / "NSE_FNO.csv", index=False)
    r = requests.post(url, timeout=10)
    assert r.status_code == 200 and r.json()["lot_sizes"]["changed"] == [{"symbol": "BANKNIFTY", "was": 30, "now": 35}]
    rows = requests.get(f"{srv.base}/api/v1/fno/lot-sizes", params={"symbol": "BANKNIFTY"}, timeout=10).json()["items"]
    assert any(x["verified"] and x["source"] == "dhan-master" and x["lot_size"] == 35 for x in rows)
