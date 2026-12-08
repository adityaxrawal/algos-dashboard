"""M19 — NSE F&O bhavcopy (legacy to 2024-07-05, UDiFF from 2024-07-08): index derivatives with real expiry dates,
NSE settlement prices and (UDiFF) lot sizes. Fixtures are trimmed copies of the real files fetched 2026-12-05."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from algo_dashboard.data.nse_archives import (
    NoSession,
    ParseError,
    fo_bhavcopy_dataset,
    parse_fo_bhavcopy,
    parse_fo_bhavcopy_legacy,
    url_for,
)

FIX = Path(__file__).parent / "fixtures" / "nse_samples"


def test_urls_follow_nses_two_layouts_and_the_switch_date():
    assert url_for("fo_bhavcopy_legacy", date(2022, 1, 3)).endswith("/content/historical/DERIVATIVES/2022/JAN/fo03JAN2022bhav.csv.zip")
    assert url_for("fo_bhavcopy", date(2026, 12, 4)).endswith("/content/fo/BhavCopy_NSE_FO_0_0_0_20261204_F_0000.csv.zip")
    assert fo_bhavcopy_dataset(date(2024, 7, 5)) == "fo_bhavcopy_legacy"
    assert fo_bhavcopy_dataset(date(2024, 7, 8)) == "fo_bhavcopy"


def test_legacy_file_keeps_index_derivatives_with_expiry_strike_and_settle():
    df = parse_fo_bhavcopy_legacy((FIX / "fo03JAN2022bhav.csv.zip").read_bytes(), date(2022, 1, 3))
    assert set(df["instrument"]) == {"FUTIDX", "OPTIDX"} and "RELIANCE" not in set(df["symbol"])  # stock F&O dropped
    ce = df[(df["instrument"] == "OPTIDX") & (df["strike"] == 17_500) & (df["option_type"] == "CE")].iloc[0]
    assert ce["expiry"] == pd.Timestamp("2022-01-06") and ce["settle"] == pytest.approx(188.9) and ce["contracts"] == 1_327_060
    fut = df[(df["instrument"] == "FUTIDX") & (df["symbol"] == "NIFTY") & (df["expiry"] == pd.Timestamp("2022-01-27"))].iloc[0]
    assert fut["option_type"] == "" and pd.isna(fut["strike"]) and pd.isna(fut["lot_size"])
    # traded value / (contracts x close) recovers the lot: 50 units in Jan 2022
    assert fut["value_lakh"] * 1e5 / (fut["contracts"] * fut["close"]) == pytest.approx(50, abs=0.5)


def test_udiff_file_has_actual_expiry_lot_size_and_underlying():
    df = parse_fo_bhavcopy((FIX / "BhavCopy_NSE_FO_0_0_0_20261204_F_0000.csv.zip").read_bytes(), date(2026, 12, 4))
    assert set(df["symbol"]) == {"NIFTY"}  # ABCAPITAL stock futures dropped
    pe = df[(df["strike"] == 26_000) & (df["option_type"] == "PE")].iloc[0]
    assert pe["instrument"] == "OPTIDX" and pe["expiry"] == pd.Timestamp("2026-12-08") and pe["settle"] == pytest.approx(280.6)
    assert set(df["lot_size"]) == {65.0} and df["underlying_price"].notna().all()
    assert len(df[df["instrument"] == "FUTIDX"]) == 3


def test_a_file_for_another_date_is_no_session_and_html_is_a_parse_error():
    with pytest.raises(NoSession):
        parse_fo_bhavcopy_legacy((FIX / "fo03JAN2022bhav.csv.zip").read_bytes(), date(2022, 1, 4))
    with pytest.raises(NoSession):
        parse_fo_bhavcopy((FIX / "BhavCopy_NSE_FO_0_0_0_20261204_F_0000.csv.zip").read_bytes(), date(2026, 12, 3))
    with pytest.raises(ParseError):
        parse_fo_bhavcopy(b"<html>not found</html>", date(2026, 12, 4))


def test_settled_expiries_are_only_dates_whose_own_file_has_contracts_expiring_that_day():
    import pandas as pd

    from algo_dashboard.data.fo_reference_check import settled_expiries

    ts = pd.Timestamp
    frame = pd.DataFrame({
        "trade_date": [ts("2023-06-26"), ts("2023-06-26"), ts("2023-06-28"), ts("2023-06-28")],
        "symbol": ["NIFTY"] * 4, "instrument": ["OPTIDX"] * 4,
        "expiry": [ts("2023-06-29"), ts("2023-07-06"), ts("2023-06-28"), ts("2023-07-06")],
    })
    # 29 Jun was listed (before the holiday moved) but never settled; 28 Jun did; 6 Jul has no expiry-day file here
    assert settled_expiries(frame, "NIFTY") == [date(2023, 6, 28)]


def test_settled_lots_are_checked_exactly_when_published_and_within_tolerance_when_derived():
    from algo_dashboard.data.fo_reference_check import check_settled_lots

    ts = pd.Timestamp
    frame = pd.DataFrame({
        "trade_date": [ts("2023-07-27"), ts("2025-01-30"), ts("2025-02-27")],
        "symbol": ["NIFTY"] * 3, "instrument": ["FUTIDX", "OPTIDX", "OPTIDX"],
        "expiry": [ts("2023-07-27"), ts("2025-01-30"), ts("2025-02-27")],
        "contracts": [1000, 0, 0], "close": [19_700.0, 0.0, 0.0], "value_lakh": [1000 * 50 * 19_750.0 / 1e5, 0.0, 0.0],
        "lot_size": [None, 25.0, 75.0],
    })
    lots = {date(2023, 7, 27): 50, date(2025, 1, 30): 25, date(2025, 2, 27): 65}
    got = check_settled_lots(frame, "NIFTY", lots.get)
    assert (got["checked"], got["published"], got["derived"]) == (3, 2, 1)
    assert got["mismatches"] == [{"expiry": "2025-02-27", "stored": 65, "published": 75}]


def test_legacy_file_with_two_digit_years_parses():
    """NSE's file for 2012-05-14 printed '14-May-12' / '31-May-12' instead of four-digit years (M25.5 fetch)."""
    import io
    import zipfile

    csv_text = (
        "INSTRUMENT,SYMBOL,EXPIRY_DT,STRIKE_PR,OPTION_TYP,OPEN,HIGH,LOW,CLOSE,SETTLE_PR,CONTRACTS,VAL_INLAKH,OPEN_INT,CHG_IN_OI,TIMESTAMP,\n"
        "FUTIDX,NIFTY,31-May-12,0,XX,4950,4960,4900,4910,4910,100,1000,5000,10,14-May-12,\n"
        "\n*Updated\n"  # the same file ends with a blank line and a footer
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("fo14MAY2012bhav.csv", csv_text)
    df = parse_fo_bhavcopy_legacy(buf.getvalue(), date(2012, 5, 14))
    assert df.iloc[0]["expiry"] == pd.Timestamp("2012-05-31")
