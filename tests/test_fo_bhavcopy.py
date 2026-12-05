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
