"""M19 / QS-DATA-04 — expiry-day checks: NSE settlement vs official close, and Dhan's expiry-day bars."""

from __future__ import annotations

from datetime import date

import pandas as pd
from test_fno_data import FakeRolling

from algo_dashboard.data.expiry_check import (
    check_settlement,
    nse_settlement_prices,
    run,
)
from algo_dashboard.data.fno_data import FnoDataService
from algo_dashboard.data.fno_reference import FnoReference
from algo_dashboard.db import Database

ts = pd.Timestamp


def test_settlement_is_the_settle_of_expiring_options_and_must_equal_the_official_close():
    frame = pd.DataFrame({
        "trade_date": [ts("2024-06-27")] * 3 + [ts("2024-06-20")],
        "symbol": ["NIFTY"] * 4, "instrument": ["OPTIDX"] * 4,
        "expiry": [ts("2024-06-27"), ts("2024-06-27"), ts("2024-07-04"), ts("2024-06-20")],
        "settle": [24_044.5, 24_044.5, 120.0, 23_567.0],
    })
    nse = nse_settlement_prices(frame, "NIFTY")
    assert nse == {date(2024, 6, 27): 24_044.5, date(2024, 6, 20): 23_567.0}
    got = check_settlement(nse, {date(2024, 6, 27): 24_044.5, date(2024, 6, 20): 23_570.0})
    assert got["checked"] == 2 and got["mismatches"] == [{"expiry": "2024-06-20", "nse_settlement": 23_567.0, "official_close": 23_570.0}]
    assert check_settlement(nse, {})["missing_official_close"] == ["2024-06-20", "2024-06-27"]


def test_dhan_expiry_report_flags_gaps_after_close_bars_and_checks_closes_against_intrinsic(tmp_path):
    ref = FnoReference(Database(tmp_path / "algo.db"))
    ref.set_expiry_rule("TESTIDX", "weekly", "2000-01-01", 3, verified=True)
    svc = FnoDataService(FakeRolling(fail_offsets={2}), tmp_path / "c", ref)
    e = date(2025, 3, 20)  # Thursday; the fake serves 3 five-minute bars a day from 09:15
    rep = run(svc, ref, {e: 25_070.0}, "TESTIDX", "13", [e], offsets=[0, 2], interval=1)
    one = rep["per_expiry"][0]
    assert rep["with_missing_series"] == ["2025-03-20"] and one["missing"]["2025-03-20"] == ["ATM+2/CE", "ATM+2/PE"]
    assert {t["day"] for t in one["thin"]} == {"2025-03-19", "2025-03-20"}  # 3 session minutes, not ~375
    assert one["ends_early"] == "09:25" and rep["with_early_last_bar"] == ["2025-03-20"]
    assert one["after_close"] == {} and one["vs_intrinsic"] == []  # nothing reached the close, so no closing price to judge


def test_closes_and_after_close_bars_are_measured(tmp_path):
    from algo_dashboard.data.expiry_check import expiry_day_report
    from algo_dashboard.data.fno_data import FnoData

    idx = pd.date_range("2026-11-17 09:15", "2026-11-17 15:39", freq="1min", tz="Asia/Kolkata")
    f = pd.DataFrame({"close": 0.05, "volume": 100.0}, index=idx)
    f.loc[f.index.time > pd.Timestamp("15:29").time(), "volume"] = 25.0
    data = FnoData(frames={"NIFTY-17NOV2026-25400-CE": f, "NIFTY-17NOV2026-25400-PE": f.assign(close=12.55)})
    rep = expiry_day_report(data, date(2026, 11, 17), 25_387.4)
    assert rep["thin"] == [] and rep["ends_early"] is None
    assert rep["after_close"]["2026-11-17"]["bars"] == 10 and rep["after_close"]["2026-11-17"]["last"] == "15:39"
    assert rep["vs_intrinsic"] == [{"contract": "NIFTY-17NOV2026-25400-CE", "close": 0.05, "intrinsic": 0.0},
                                   {"contract": "NIFTY-17NOV2026-25400-PE", "close": 12.55, "intrinsic": 12.6}]
