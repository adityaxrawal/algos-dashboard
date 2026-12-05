"""M12f — FNO-01..07 over HTTP, and an F&O backtest through the API."""

from __future__ import annotations

import requests
from test_research_api import srv  # noqa: F401


def test_lot_size_crud_and_seeds(srv):  # noqa: F811
    base = f"{srv.base}/api/v1/fno/lot-sizes"
    seeds = requests.get(base, params={"symbol": "nifty"}, timeout=10).json()["items"]
    assert all(r["verified"] is False for r in seeds if r["effective_from"] == "2000-01-01")  # the seed stays flagged
    assert any(r["verified"] and r["source"].startswith("NSE/FAOP") for r in seeds)       # M19 history from NSE circulars
    put = requests.put(base, json={"symbol": "nifty", "effective_from": "2024-11-20", "lot_size": 75, "verified": True, "note": "NSE circular"}, timeout=10)
    assert put.status_code == 200 and put.json()["lot_size"] == 75
    assert requests.put(base, json={"symbol": "x", "effective_from": "bad", "lot_size": 10}, timeout=10).status_code == 400
    assert requests.put(base, json={"symbol": "x", "effective_from": "2024-01-01", "lot_size": 0}, timeout=10).status_code == 400
    assert requests.delete(base, params={"symbol": "NIFTY", "effective_from": "2024-11-20"}, timeout=10).status_code == 204
    assert requests.delete(base, params={"symbol": "NIFTY", "effective_from": "2024-11-20"}, timeout=10).status_code == 404


def test_expiry_rules_and_generated_dates(srv):  # noqa: F811
    base = f"{srv.base}/api/v1/fno"
    assert requests.get(f"{base}/expiry-rules", params={"underlying": "NIFTY"}, timeout=10).json()["items"]
    r = requests.put(f"{base}/expiry-rules", json={"underlying": "BANKNIFTY", "kind": "weekly", "effective_from": "2023-09-04", "weekday": 2}, timeout=10)
    assert r.status_code == 200
    got = requests.get(f"{base}/expiries", params={"underlying": "BANKNIFTY", "kind": "weekly", "start": "2024-08-05", "end": "2024-08-21"}, timeout=10).json()["items"]
    assert got == ["2024-08-07", "2024-08-14", "2024-08-21"]  # Wednesdays; 15 Aug (Thu) is not involved
    nifty = requests.get(f"{base}/expiries", params={"underlying": "NIFTY", "kind": "weekly", "start": "2024-08-08", "end": "2024-08-16"}, timeout=10).json()["items"]
    assert nifty == ["2024-08-08", "2024-08-14"]  # Independence Day (a Thursday) moves the expiry back one day
    assert requests.put(f"{base}/expiry-rules", json={"underlying": "X", "kind": "daily", "effective_from": "2024-01-01", "weekday": 1}, timeout=10).status_code == 400
    assert requests.get(f"{base}/expiries", params={"underlying": "NIFTY", "kind": "weekly", "start": "2024-01-01", "end": "2030-01-01"}, timeout=10).status_code == 400
    assert requests.delete(f"{base}/expiry-rules", params={"underlying": "BANKNIFTY", "kind": "weekly", "effective_from": "2023-09-04"}, timeout=10).status_code == 204
