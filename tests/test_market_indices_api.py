"""MKT-01: GET /api/v1/market/indices — NIFTY / BANKNIFTY / INDIA VIX strip for the UI (Dhan marketfeed/ohlc)."""

from __future__ import annotations

import pytest
import requests
from test_m3_account_watchlists import _LocalUvicorn, env, fake_dhan  # noqa: F401


@pytest.fixture()
def indices_svc(monkeypatch, fake_dhan):  # noqa: F811
    from algo_dashboard.data.dhan_client import DhanClient
    from algo_dashboard.services import market_indices as svc

    monkeypatch.setattr(svc, "DhanClient", lambda cid, tok, base: DhanClient(cid, tok, fake_dhan.v2_url))
    svc.invalidate_cache()
    yield svc
    svc.invalidate_cache()


def test_indices_shape_and_decimal_strings(env, fake_dhan, indices_svc):  # noqa: F811
    import algo_dashboard.api as api_mod

    fake_dhan.state.ltp_map[("IDX_I", "13")] = 25600.5
    with _LocalUvicorn(api_mod.app) as srv:
        res = requests.get(f"{srv.base_url}/api/v1/market/indices", timeout=10)
    assert res.status_code == 200, res.text
    body = res.json()
    assert [i["symbol"] for i in body["items"]] == ["NIFTY", "BANKNIFTY", "INDIAVIX"]
    nifty = body["items"][0]
    assert nifty["security_id"] == "13"
    # money/prices are decimal strings, never floats
    assert nifty["ltp"] == "25600.5"
    assert isinstance(nifty["prev_close"], str) and isinstance(nifty["change"], str)
    assert body["as_of"].endswith("Z") and body["source"] == "dhan"


def test_indices_change_is_ltp_minus_prev_close(indices_svc):
    items = indices_svc.build_items(
        {"IDX_I": {"13": {"last_price": 25100.0, "ohlc": {"open": 1, "high": 1, "low": 1, "close": 25000.0}}}}
    )
    n = next(i for i in items if i["symbol"] == "NIFTY")
    assert n["change"] == "100.0" and n["change_pct"] == "0.40"


def test_indices_missing_security_is_null_not_zero(indices_svc):
    items = indices_svc.build_items({"IDX_I": {}})
    assert all(i["ltp"] is None and i["change"] is None for i in items)


def test_indices_cached_within_ttl(env, fake_dhan, indices_svc, monkeypatch):  # noqa: F811
    calls = {"n": 0}
    real = indices_svc.DhanClient

    class Counting:
        def __init__(self, *a):
            self._c = real(*a)

        def ohlc(self, sec):
            calls["n"] += 1
            return self._c.ohlc(sec)

    monkeypatch.setattr(indices_svc, "DhanClient", lambda cid, tok, base: Counting(cid, tok, base))
    indices_svc.get_indices()
    indices_svc.get_indices()
    assert calls["n"] == 1, "Dhan marketfeed is 1 req/s — repeated UI polls must hit the cache"


def test_indices_requires_credentials(env, monkeypatch):  # noqa: F811
    monkeypatch.delenv("DHAN_CLIENT_ID", raising=False)
    monkeypatch.delenv("DHAN_ACCESS_TOKEN", raising=False)
    import algo_dashboard.api as api_mod

    with _LocalUvicorn(api_mod.app) as srv:
        res = requests.get(f"{srv.base_url}/api/v1/market/indices", timeout=10)
    assert res.status_code == 412, res.text


def test_indices_upstream_failure_is_cached_briefly(env, fake_dhan, indices_svc):  # noqa: F811
    """An outage must not re-run the 3-retry Dhan call on every UI poll."""
    from algo_dashboard.errors import AppError

    calls = {"n": 0}

    class Failing:
        def __init__(self, *a):
            pass

        def ohlc(self, sec):
            calls["n"] += 1
            raise AppError("down", error_code="DHAN_UNAVAILABLE", http_status=502)

    indices_svc.DhanClient = Failing
    for _ in range(3):
        with pytest.raises(AppError):
            indices_svc.get_indices()
    assert calls["n"] == 1
    indices_svc.invalidate_cache()
    with pytest.raises(AppError):
        indices_svc.get_indices()
    assert calls["n"] == 2


def test_marketfeed_sends_numeric_security_ids(monkeypatch):
    """Dhan rejects string ids with 814 "Invalid Request" (live-verified 2026-12-02)."""
    from algo_dashboard.data.dhan_client import DhanClient

    sent = {}
    c = DhanClient("cid", "tok", "https://example.invalid/v2")
    monkeypatch.setattr(c, "_request", lambda m, path, payload, **kw: sent.update(p=payload) or {"status": "success", "data": {}})
    c.ohlc({"IDX_I": ["13", "25"]})
    assert sent["p"] == {"IDX_I": [13, 25]}


def test_credential_change_clears_cached_auth_error(monkeypatch, indices_svc):
    """Updating DHAN_ACCESS_TOKEN immediately clears a cached 401 failure instead of waiting 30s."""
    from algo_dashboard.errors import AppError

    monkeypatch.setenv("DHAN_CLIENT_ID", "cid")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "expired-tok")

    def fake_ohlc(self, _secs):
        if self.access_token == "expired-tok":
            raise AppError("Auth error HTTP 401", error_code="DHAN_AUTH", http_status=401)
        return {"data": {"IDX_I": {"13": {"last_price": 24000, "ohlc": {"close": 23900}}}}}

    monkeypatch.setattr("algo_dashboard.data.dhan_client.DhanClient.ohlc", fake_ohlc)
    with pytest.raises(AppError) as ei:
        indices_svc.get_indices()
    assert ei.value.http_status == 401

    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "fresh-tok")
    res = indices_svc.get_indices()
    assert res["items"][0]["ltp"] == "24000"
