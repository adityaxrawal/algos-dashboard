"""M11b — UNI-01..05 over HTTP."""

from __future__ import annotations

import requests
from test_corporate_actions_api import _plant_stepped_volume
from test_research_api import srv  # noqa: F401

CSV = "symbol,valid_from,valid_to\nSTEP,2020-01-01,2030-01-01\nOTHER,2020-01-01,2021-01-01\n"


def test_universe_crud(srv):  # noqa: F811
    base = f"{srv.base}/api/v1/universes"
    put = requests.put(f"{base}/idx1", json={"csv": CSV}, timeout=10)
    assert put.status_code == 200 and put.json()["n_symbols"] == 2
    assert [u["name"] for u in requests.get(base, timeout=10).json()["items"]] == ["idx1"]
    assert len(requests.get(f"{base}/idx1", timeout=10).json()["rows"]) == 2
    assert requests.put(f"{base}/bad name", json={"csv": CSV}, timeout=10).status_code in (400, 404)
    assert requests.put(f"{base}/x", json={"csv": "a,b\n1,2\n"}, timeout=10).status_code == 400
    assert requests.get(f"{base}/nope", timeout=10).status_code == 404
    assert requests.delete(f"{base}/idx1", timeout=10).status_code == 204
    assert requests.delete(f"{base}/idx1", timeout=10).status_code == 404


def test_scanner_explains_each_symbol(srv):  # noqa: F811
    from algo_dashboard.config import Settings

    _plant_stepped_volume(Settings.load().data_dir, "STEP")
    url = f"{srv.base}/api/v1/universes/scan"
    # STEP: price 100, volume ~1e6 then ~1e7 -> turnover ~1e8 .. 1e9 per day; a huge floor excludes it, a small one keeps it
    keep = requests.get(url, params={"symbols": "step,ghost", "as_of": "2023-06-30", "min_adv_inr": 1e6}, timeout=10).json()
    rows = {r["symbol"]: r for r in keep["items"]}
    assert rows["STEP"]["eligible"] is True and rows["STEP"]["adv_inr"] > 1e6
    assert rows["GHOST"]["eligible"] is False and "no daily bars" in rows["GHOST"]["reason"]
    assert keep["n_eligible"] == 1
    drop = requests.get(url, params={"symbols": "STEP", "as_of": "2023-06-30", "min_adv_inr": 1e12}, timeout=10).json()
    assert drop["items"][0]["eligible"] is False and "turnover" in drop["items"][0]["reason"]
    assert requests.get(url, params={"symbols": "STEP", "as_of": "not-a-date"}, timeout=10).status_code == 400
    assert requests.get(url, params={"symbols": ""}, timeout=10).status_code in (400, 422)
