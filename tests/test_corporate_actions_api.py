"""M11a — MD-07..MD-10 over HTTP."""

from __future__ import annotations

import numpy as np
import pandas as pd
import requests
from test_research_api import srv  # noqa: F401  (running API with an isolated data dir)


def _plant_stepped_volume(data_dir, symbol="STEP"):
    rng = np.random.default_rng(1)
    vol = np.concatenate([1e6 * np.exp(rng.normal(0, 0.15, 60)), 1e7 * np.exp(rng.normal(0, 0.15, 60))])
    idx = pd.bdate_range("2023-01-02", periods=120, tz="UTC")
    df = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": vol}, index=idx)
    df.index.name = "timestamp"
    out = data_dir / "daily"
    out.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out / f"{symbol}.parquet")
    return idx


def test_corporate_action_crud(srv):  # noqa: F811
    base = f"{srv.base}/api/v1/market-data/corporate-actions"
    r = requests.post(base, json={"symbol": "tatasteel", "ex_date": "2022-07-28", "kind": "split", "factor": 10, "note": "10:1"}, timeout=10)
    assert r.status_code == 201 and r.json()["symbol"] == "TATASTEEL"
    assert requests.post(base, json={"symbol": "TATASTEEL", "ex_date": "2022-07-28", "kind": "split", "factor": 5}, timeout=10).status_code == 409
    assert requests.post(base, json={"symbol": "X", "ex_date": "bad", "kind": "split", "factor": 5}, timeout=10).status_code == 400
    assert requests.post(base, json={"symbol": "X", "ex_date": "2022-07-28", "kind": "split", "factor": 1}, timeout=10).status_code == 400
    rows = requests.get(base, timeout=10).json()["items"]
    assert [x["symbol"] for x in rows] == ["TATASTEEL"]
    assert requests.get(f"{base}?symbol=NOPE", timeout=10).json()["items"] == []
    assert requests.delete(f"{base}/{r.json()['id']}", timeout=10).status_code == 204
    assert requests.delete(f"{base}/{r.json()['id']}", timeout=10).status_code == 404


def test_volume_anomaly_suggestions_and_recorded_flag(srv):  # noqa: F811
    from algo_dashboard.config import Settings

    idx = _plant_stepped_volume(Settings.load().data_dir)
    url = f"{srv.base}/api/v1/market-data/volume-anomalies?symbol=step"
    out = requests.get(url, timeout=10).json()
    assert out["symbol"] == "STEP" and len(out["items"]) == 1
    item = out["items"][0]
    assert item["suggested_factor"] == 10 and item["already_recorded"] is False
    ex = idx[60].date().isoformat()
    requests.post(f"{srv.base}/api/v1/market-data/corporate-actions", json={"symbol": "STEP", "ex_date": ex, "kind": "split", "factor": 10}, timeout=10)
    assert requests.get(url, timeout=10).json()["items"][0]["already_recorded"] is True
    assert requests.get(f"{srv.base}/api/v1/market-data/volume-anomalies?symbol=NOSUCH", timeout=10).status_code == 404
    assert requests.get(f"{url}&window=1", timeout=10).status_code == 422
