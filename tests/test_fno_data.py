"""M12c — on-demand F&O data: fixed-strike option contracts rebuilt from Dhan's relative-strike series, and futures."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from algo_dashboard.data.dhan_client import DhanAPIError
from algo_dashboard.data.fno_data import FnoDataService
from algo_dashboard.data.fno_reference import (
    FnoReference,
    format_future_symbol,
    format_option_symbol,
)
from algo_dashboard.db import Database

IST = timezone(timedelta(hours=5, minutes=30))
STEP = 50


class FakeRolling:
    """Rolling-option API stand-in: the ATM strike MOVES during the day, as in real data."""

    def __init__(self, fail_offsets=(), fail_days=()):
        self.calls = 0
        self.fail_offsets, self.fail_days = set(fail_offsets), set(fail_days)

    def rolling_option(self, security_id, exchange_segment, instrument, from_date, to_date, interval=5, expiry_flag="WEEK",
                       expiry_code=1, strike="ATM", drv_option_type="CALL", required_data=None):
        self.calls += 1
        k = 0 if strike == "ATM" else int(strike.replace("ATM", ""))
        if k in self.fail_offsets or from_date in self.fail_days:
            raise DhanAPIError(f"unavailable {strike} on {from_date}")
        d = date.fromisoformat(from_date)
        base = datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST)
        spots = [25_010.0, 25_030.0, 25_070.0]  # ATM 25000, 25050 (>=25025), 25050
        stamps, strikes, close = [], [], []
        for i, spot in enumerate(spots):
            atm = round(spot / STEP) * STEP
            s = atm + k * STEP
            stamps.append(float(int((base + timedelta(minutes=5 * i)).timestamp())))
            strikes.append(float(s))
            close.append(max(1.0, (spot - s) + 50.0) if drv_option_type == "CALL" else max(1.0, (s - spot) + 50.0))
        leg = {"open": close, "high": [c + 1 for c in close], "low": [c - 0.5 for c in close], "close": close,
               "volume": [1000.0] * 3, "oi": [5000.0] * 3, "iv": [14.0] * 3, "spot": spots, "strike": strikes, "timestamp": stamps}
        key = "ce" if drv_option_type == "CALL" else "pe"
        return {"data": {"ce": leg if key == "ce" else None, "pe": leg if key == "pe" else None}}

    def historical_daily(self, security_id, exchange_segment, instrument, from_date, to_date, expiry_code=0, oi=False):
        self.calls += 1
        days = pd.bdate_range(from_date, to_date, tz="Asia/Kolkata")
        df = pd.DataFrame({"open": [100.0 + i for i in range(len(days))], "high": 200.0, "low": 50.0,
                           "close": [101.0 + i for i in range(len(days))], "volume": 1000.0, "oi": 10.0}, index=days)
        df.index.name = "timestamp"
        return df


@pytest.fixture()
def env(tmp_path):
    ref = FnoReference(Database(tmp_path / "algo.db"))
    ref.set_expiry_rule("TESTIDX", "weekly", "2000-01-01", 3, verified=True)   # Thursday
    ref.set_expiry_rule("TESTIDX", "monthly", "2000-01-01", 3, verified=True)
    ref.set_lot_size("TESTIDX", "2000-01-01", 50, verified=True)
    client = FakeRolling()
    return FnoDataService(client, tmp_path / "cache", ref), client, ref


def _opts(svc, **kw):
    args = {
        "underlying": "TESTIDX", "security_id": "13", "segment": "NSE_FNO", "instrument": "OPTIDX", "start": date(2025, 3, 18),
        "end": date(2025, 3, 18), "expiry_flag": "WEEK", "expiry_code": 1, "offsets": [-1, 0, 1], "types": ["CE", "PE"], "interval": 5,
    }
    args.update(kw)
    return svc.option_contracts(**args)


def test_contracts_are_rebuilt_across_atm_shifts(env):
    svc, _, _ = env
    res = _opts(svc)
    sym = format_option_symbol("TESTIDX", date(2025, 3, 20), 25_000, "CE")  # Tue 18 Mar -> Thursday 20 Mar
    assert sym in res.frames
    ce_25000 = res.frames[sym]
    # candle 0: ATM was 25000 (offset 0); candle 1-2: ATM moved to 25050, so 25000 is now offset -1 -> same contract, 3 candles
    assert len(ce_25000) == 3 and set(ce_25000["strike"]) == {25_000.0}
    assert list(ce_25000["spot"]) == [25_010.0, 25_030.0, 25_070.0]
    # and every symbol carries exactly one strike
    assert all(f["strike"].nunique() == 1 for f in res.frames.values())
    assert {format_option_symbol("TESTIDX", date(2025, 3, 20), k, t) for k in (24_950, 25_000, 25_050, 25_100) for t in ("CE", "PE")} <= set(res.frames)


def test_results_are_cached_per_day_offset_and_type(env):
    svc, client, _ = env
    _opts(svc)
    first = client.calls
    assert first == 3 * 2  # 3 offsets x 2 types x 1 day
    _opts(svc)
    assert client.calls == first  # served from the cache


def test_unavailable_offsets_and_days_are_reported_not_fatal(tmp_path):
    ref = FnoReference(Database(tmp_path / "algo.db"))
    ref.set_expiry_rule("TESTIDX", "weekly", "2000-01-01", 3)
    ref.set_lot_size("TESTIDX", "2000-01-01", 50)
    client = FakeRolling(fail_offsets={1}, fail_days={"2025-03-19"})
    res = FnoDataService(client, tmp_path / "c", ref).option_contracts(
        underlying="TESTIDX", security_id="13", segment="NSE_FNO", instrument="OPTIDX", start=date(2025, 3, 18), end=date(2025, 3, 19),
        expiry_flag="WEEK", expiry_code=1, offsets=[-1, 0, 1], types=["CE"], interval=5)
    assert res.missing["2025-03-18"] == ["ATM+1/CE"]            # one offset unavailable that day
    assert len(res.missing["2025-03-19"]) == 3                  # the whole day failed
    assert res.frames  # the rest still assembled


def test_instruments_carry_expiry_lot_size_and_unverified_warnings(env):
    svc, _, ref = env
    res = _opts(svc)
    insts = svc.instruments(res, lot_ref=ref)
    sym = format_option_symbol("TESTIDX", date(2025, 3, 20), 25_000, "CE")
    i = insts[sym]
    assert i.instrument_type == "OPTIDX" and i.lot_size == 50 and i.expiry == date(2025, 3, 20) and i.underlying == "TESTIDX"
    assert i.margin_pct == 1.0  # long options pay the full premium; shorts are margined on the underlying by the engine
    assert res.warnings == []
    ref.set_lot_size("TESTIDX", "2000-01-01", 50, verified=False)
    res2 = _opts(svc)
    assert any("lot size" in w.lower() and "TESTIDX" in w for w in svc.instruments_warnings(res2, lot_ref=ref))


def test_a_contracts_lot_follows_its_expiry_not_its_first_bar(env):
    """NSE revises lots by contract: on 18 Mar 2025 the 20 Mar weekly still had the old lot while later expiries had the new one
    (e.g. NIFTY Nov 2024: Dec weeklies at 25, Jan 2025 contracts at 75). `effective_from` is the FIRST EXPIRY on the new lot."""
    svc, _, ref = env
    ref.set_lot_size("TESTIDX", "2025-03-19", 75, verified=True)  # contracts expiring from 19 Mar 2025 on: 75
    insts = svc.instruments(_opts(svc), lot_ref=ref)
    assert insts[format_option_symbol("TESTIDX", date(2025, 3, 20), 25_000, "CE")].lot_size == 75  # first bar 18 Mar, expiry 20 Mar


def test_stock_options_use_the_stock_instrument_type(env):
    svc, _, ref = env
    ref.set_lot_size("RELIANCE", "2000-01-01", 500)
    ref.set_expiry_rule("RELIANCE", "weekly", "2000-01-01", 3)
    res = _opts(svc, underlying="RELIANCE", instrument="OPTSTK", offsets=[0], types=["CE"])
    inst = next(iter(svc.instruments(res, lot_ref=ref).values()))
    assert inst.instrument_type == "OPTSTK" and inst.lot_size == 500


# ---- futures --------------------------------------------------------------------------------------------------


def test_near_month_series_is_split_into_contracts_at_each_expiry(env):
    svc, _, ref = env
    res = svc.future_contracts(underlying="TESTIDX", security_id="13", segment="NSE_FNO", instrument="FUTIDX",
                               start=date(2025, 3, 10), end=date(2025, 4, 10))
    mar, apr = format_future_symbol("TESTIDX", date(2025, 3, 27)), format_future_symbol("TESTIDX", date(2025, 4, 24))
    assert mar in res.frames and apr in res.frames
    assert res.frames[mar].index.max().date() == date(2025, 3, 27)          # the contract ends on its expiry day
    assert res.frames[apr].index.min().date() == date(2025, 3, 28)          # the next contract starts the day after
    insts = svc.instruments(res, lot_ref=ref)
    assert insts[mar].instrument_type == "FUTIDX" and insts[mar].expiry == date(2025, 3, 27) and insts[mar].lot_size == 50
    assert insts[mar].margin_pct == pytest.approx(0.12)  # default futures margin; the engine/service overrides from Settings


class _AfterClose(FakeRolling):
    """Dhan's expired-option series carry bars stamped 15:30-15:39 IST; NSE index F&O stops at 15:30."""

    def rolling_option(self, security_id, exchange_segment, instrument, from_date, to_date, **kw):
        d = date.fromisoformat(from_date)
        stamps = [datetime(d.year, d.month, d.day, 15, m, tzinfo=IST) for m in (27, 28, 29, 30, 35, 39)]
        n = len(stamps)
        leg = {"open": [10.0] * n, "high": [11.0] * n, "low": [9.0] * n, "close": [10.0] * n, "volume": [100.0] * n, "oi": [1.0] * n,
               "iv": [14.0] * n, "spot": [25_000.0] * n, "strike": [25_000.0] * n, "timestamp": [float(int(s.timestamp())) for s in stamps]}
        call = kw.get("drv_option_type", "CALL") == "CALL"
        return {"data": {"ce": leg if call else None, "pe": None if call else leg}}


def test_option_bars_after_the_session_close_are_dropped_but_kept_in_the_cache(tmp_path):
    ref = FnoReference(Database(tmp_path / "algo.db"))
    ref.set_expiry_rule("TESTIDX", "weekly", "2000-01-01", 3, verified=True)
    svc = FnoDataService(_AfterClose(), tmp_path / "cache", ref)
    res = _opts(svc, offsets=[0], types=["CE"], interval=1)
    frame = next(iter(res.frames.values()))
    assert [t.strftime("%H:%M") for t in frame.index] == ["15:27", "15:28", "15:29"]  # owner decision 2026-12-05
    cached = pd.read_parquet(next((tmp_path / "cache" / "fno").glob("*.parquet")))
    assert len(cached) == 6  # the raw cache keeps what Dhan sent: the cut is reversible
