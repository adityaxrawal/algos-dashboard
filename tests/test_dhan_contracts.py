"""Contract tests against Phase 0 real Dhan samples + FakeDhanServer integration tests."""

from __future__ import annotations

import asyncio
import json
import struct
from pathlib import Path

import pytest
import requests
import websockets

from algo_dashboard.clock import SimulatedClock
from algo_dashboard.data.dhan_client import DhanAPIError, DhanClient, DhanSchemaError
from algo_dashboard.data.dhan_models import (
    CandlePayload,
    FundLimitResponse,
    IpGetItem,
    KillSwitchResponse,
    MarginCalculatorResponse,
    MarketFeedResponse,
    ProfileResponse,
    RollingOptionResponse,
)
from algo_dashboard.data.rate_limiter import DhanRateLimiter
from algo_dashboard.testing import FakeDhanServer

FIXTURES = Path(__file__).parent / "fixtures" / "dhan_samples"


def _load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def test_real_dhan_sample_fixtures_validate_against_pydantic_models():
    ProfileResponse.model_validate(_load_fixture("profile.json")["body"])
    FundLimitResponse.model_validate(_load_fixture("fundlimit.json")["body"])
    KillSwitchResponse.model_validate(_load_fixture("killswitch_get.json")["body"])
    MarginCalculatorResponse.model_validate(_load_fixture("margincalculator.json")["body"])
    MarketFeedResponse.model_validate(_load_fixture("marketfeed_ltp.json")["body"])
    CandlePayload.model_validate(_load_fixture("historical_daily.json")["body"])
    CandlePayload.model_validate(_load_fixture("intraday_5m_recent.json")["body"])
    CandlePayload.model_validate(_load_fixture("intraday_5m_old_6m.json")["body"])
    RollingOptionResponse.model_validate(_load_fixture("rollingoption.json")["body"])
    for item in _load_fixture("ip_getip.json")["body"]:
        IpGetItem.model_validate(item)


def test_fake_dhan_server_matches_real_fixture_contracts():
    hdrs = {"access-token": "fake-jwt-token", "client-id": "1000000001"}
    with FakeDhanServer() as srv:
        base = srv.v2_url
        prof = requests.get(f"{base}/profile", headers=hdrs, timeout=5)
        assert prof.status_code == 200
        assert set(prof.json().keys()) == set(_load_fixture("profile.json")["body"].keys())
        ProfileResponse.model_validate(prof.json())

        funds = requests.get(f"{base}/fundlimit", headers=hdrs, timeout=5)
        assert funds.status_code == 200
        assert set(funds.json().keys()) == set(_load_fixture("fundlimit.json")["body"].keys())
        FundLimitResponse.model_validate(funds.json())

        ks = requests.get(f"{base}/killswitch", headers=hdrs, timeout=5)
        assert ks.status_code == 200
        assert set(ks.json().keys()) == set(_load_fixture("killswitch_get.json")["body"].keys())

        hold = requests.get(f"{base}/holdings", headers=hdrs, timeout=5)
        assert hold.status_code == 500
        assert hold.json()["errorCode"] == _load_fixture("holdings.json")["body"]["errorCode"]

        mc = requests.post(
            f"{base}/margincalculator",
            headers=hdrs,
            json={"securityId": "1333", "quantity": 1, "price": 850.0},
            timeout=5,
        )
        assert mc.status_code == 200
        assert set(mc.json().keys()) == set(_load_fixture("margincalculator.json")["body"].keys())

        ltp = requests.post(
            f"{base}/marketfeed/ltp",
            headers=hdrs,
            json={"IDX_I": [13], "NSE_EQ": [1333]},
            timeout=5,
        )
        assert ltp.status_code == 200
        MarketFeedResponse.model_validate(ltp.json())

        ro = requests.post(
            f"{base}/charts/rollingoption",
            headers=hdrs,
            json={"fromDate": "2026-11-27", "toDate": "2026-11-27", "drvOptionType": "CALL"},
            timeout=5,
        )
        assert ro.status_code == 200
        RollingOptionResponse.model_validate(ro.json())

        # DELETE /positions returns 202 empty body
        ex = requests.delete(f"{base}/positions", headers=hdrs, timeout=5)
        assert ex.status_code == 202 and ex.text == ""


def test_dhan_client_against_live_fake_server_chunking_retries_and_faults():
    clock = SimulatedClock()
    limiter = DhanRateLimiter(clock=clock, enabled=False)

    with FakeDhanServer() as srv:
        client = DhanClient("1000000001", "fake-jwt-token", base_url=srv.v2_url, rate_limiter=limiter, clock=clock)

        assert client.profile().dataPlan == "Active"
        assert client.holdings() == []  # handles DH-1111 cleanly
        assert client.kill_switch_status().killSwitchStatus == "INACTIVE"
        assert client.get_ip()[0].primaryIP == "127.0.0.1"
        assert client.ltp_price("13", "IDX_I") == 25600.0

        # Daily with open_interest
        daily = client.historical_daily("49081", "NSE_FNO", "FUTIDX", "2026-11-01", "2026-11-10", oi=True)
        assert not daily.empty and "oi" in daily.columns

        # >90 day intraday automatically chunks into 90-day blocks
        intraday = client.intraday_minute("13", "IDX_I", "INDEX", "2026-01-01", "2026-07-15", interval=5)
        assert not intraday.empty
        assert len(intraday) > 100

        # Rolling option range chunks 1 day per call
        ro_df, missing = client.rolling_option_range(
            "13", "NSE_FNO", "OPTIDX", "2026-11-25", "2026-11-27", interval=5, strike="ATM+5"
        )
        assert not ro_df.empty and missing == []

        with pytest.raises(ValueError, match="ATM±3"):
            client.rolling_option("13", "NSE_FNO", "OPTIDX", "2026-11-27", "2026-11-27", expiry_code=2, strike="ATM+5")

        # 429 retry succeeds transparently
        srv.state.faults.force_429_remaining = 2
        assert client.profile().dhanClientId == "1000000001"
        assert srv.state.faults.force_429_remaining == 0

        # Schema mismatch fails loudly
        srv.state.faults.corrupt_schema_path = "/profile"
        with pytest.raises(DhanSchemaError):
            client.profile()
        srv.state.faults.corrupt_schema_path = ""

        # 401 fails fast
        srv.state.faults.force_401 = True
        with pytest.raises(DhanAPIError, match="401"):
            client.profile()
        srv.state.faults.force_401 = False


def test_fake_dhan_websockets_emit_binary_marketfeed_and_order_alerts():
    async def _run(port: int):
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws/marketfeed") as ws:
            await ws.send(json.dumps({"RequestCode": 15, "InstrumentList": [{"ExchangeSegment": "IDX_I", "SecurityId": "13"}]}))
            raw = await asyncio.wait_for(ws.recv(), timeout=3.0)
            code, length, seg, sec_id, px, _ltt = struct.unpack("<BhBifi", raw)
            assert code == 2 and length == 16 and seg == 0 and sec_id == 13 and px == pytest.approx(25600.0)

        async with websockets.connect(f"ws://127.0.0.1:{port}/ws/order-update") as ws:
            await ws.send(
                json.dumps(
                    {
                        "LoginReq": {"MsgCode": 42, "ClientId": "1000000001", "Token": "fake-jwt-token"},
                        "UserType": "SELF",
                    }
                )
            )
            await asyncio.sleep(0.05)
            res = await asyncio.to_thread(
                requests.post,
                f"http://127.0.0.1:{port}/v2/orders",
                headers={"access-token": "fake-jwt-token"},
                json={
                    "transactionType": "BUY",
                    "exchangeSegment": "NSE_EQ",
                    "productType": "INTRADAY",
                    "orderType": "MARKET",
                    "validity": "DAY",
                    "securityId": "1333",
                    "quantity": 2,
                    "correlationId": "ws-test-1",
                },
                timeout=5,
            )
            assert res.status_code == 200
            alert = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
            assert alert["Type"] == "order_alert"
            assert alert["Data"]["CorrelationId"] == "ws-test-1"
            assert alert["Data"]["Status"] == "TRADED"

    with FakeDhanServer() as srv:
        asyncio.run(_run(srv.port))


def test_cli_db_init_and_data_report(tmp_path, monkeypatch, capsys):
    import pandas as pd

    from algo_dashboard.cli import main
    from algo_dashboard.data.store import BarStore

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    main(["db-init"])
    out_db = json.loads(capsys.readouterr().out)
    assert out_db["schema_version"] >= 1 and out_db["journal_mode"] == "WAL"

    store = BarStore(tmp_path)
    idx = pd.date_range("2026-11-23", "2026-11-27", freq="B", tz="Asia/Kolkata")
    df = pd.DataFrame({"open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 1000.0}, index=idx)
    store.save("TESTSYM", df, "daily")
    main(["data-report", "--timeframe", "daily", "--symbols", "TESTSYM"])
    rep = json.loads(capsys.readouterr().out)
    assert len(rep) == 1 and rep[0]["symbol"] == "TESTSYM" and rep[0]["total_bars"] >= 4
