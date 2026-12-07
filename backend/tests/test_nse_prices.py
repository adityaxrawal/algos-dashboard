"""QS-DATA-02 prices: daily bars from NSE bhavcopy for past index members, adjusted for splits/bonuses detected in the
raw prices; and repair of level breaks in Dhan's adjusted history that NSE shows no reason for."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.data import nse_prices as npx


def _raw(closes, isins=None, start="2020-01-01", opens=None, series="EQ", symbol="ABC"):
    days = pd.bdate_range(start, periods=len(closes))
    closes = np.asarray(closes, dtype=float)
    opens = np.asarray(opens if opens is not None else closes, dtype=float)
    return pd.DataFrame({
        "trade_date": days, "symbol": symbol, "series": series, "open": opens, "high": np.maximum(opens, closes) * 1.01,
        "low": np.minimum(opens, closes) * 0.99, "close": closes, "volume": 1000.0,
        "isin": isins if isins is not None else ["INE000A01010"] * len(closes),
    })


def _walk(n, seed=0, start=100.0):
    rng = np.random.default_rng(seed)
    return start * np.exp(np.cumsum(rng.normal(0, 0.01, n)))


# --- raw series ---------------------------------------------------------------------------------------------------

def test_raw_daily_prefers_eq_and_follows_renames():
    eq = _raw([10, 11, 12], symbol="OLDCO")
    be = _raw([99, 99, 99], series="BE", symbol="OLDCO")  # same days in BE: EQ wins
    new = _raw([13, 14], start="2020-01-06", symbol="NEWCO")
    rows = pd.concat([eq, be, new])
    out = npx.raw_daily(rows, "NEWCO", renames=[(date(2020, 1, 6), "OLDCO", "NEWCO")])
    assert out["close"].tolist() == [10, 11, 12, 13, 14]
    assert npx.raw_daily(rows, "OLDCO", renames=[])["close"].tolist() == [10, 11, 12]


# --- corporate actions --------------------------------------------------------------------------------------------

def test_split_with_isin_change_is_detected_and_snapped():
    c = _walk(40)
    c[20:] = c[20:] / 2.02  # trades a little off the exact half
    isins = ["INE000A01010"] * 20 + ["INE000A01028"] * 20
    acts = npx.detect_actions(npx.raw_daily(_raw(c, isins), "ABC", []))
    assert [(a.date, a.factor, a.kind) for a in acts] == [(pd.Timestamp(pd.bdate_range("2020-01-01", periods=40)[20]), 2.0, "split")]


def test_bonus_beyond_the_price_band_is_detected_without_isin_change():
    c = _walk(40, seed=1)
    c[25:] = c[25:] / 2  # 1:1 bonus
    acts = npx.detect_actions(npx.raw_daily(_raw(c), "ABC", []))
    assert [(a.factor, a.kind) for a in acts] == [(2.0, "bonus")]


def test_a_lower_circuit_day_is_not_a_corporate_action():
    c = _walk(40, seed=2)
    c[15:] = c[15:] * 0.80  # a 20 % fall: the most NSE's price band allows
    assert npx.detect_actions(npx.raw_daily(_raw(c), "ABC", [])) == []


def test_a_demerger_keeps_its_measured_ratio():
    c = _walk(40, seed=3)
    c[10:] = c[10:] / 1.7
    acts = npx.detect_actions(npx.raw_daily(_raw(c), "ABC", []))
    assert len(acts) == 1 and acts[0].kind == "other" and acts[0].factor == pytest.approx(1.7, rel=0.02)


def test_adjust_divides_prices_before_each_action_and_keeps_volume_raw():
    c = _walk(30, seed=4)
    c[10:] /= 2
    c[20:] /= 5
    raw = npx.raw_daily(_raw(c, ["A"] * 10 + ["B"] * 10 + ["C"] * 10), "ABC", [])
    acts = npx.detect_actions(raw)
    adj = npx.adjust(raw, acts)
    assert [a.factor for a in acts] == [2.0, 5.0]
    rets = adj["close"].pct_change().dropna()
    assert rets.abs().max() < 0.06  # no split-sized jumps left
    assert adj["close"].iloc[-1] == raw["close"].iloc[-1] and (adj["volume"] == raw["volume"]).all()
    assert adj["close"].iloc[0] == pytest.approx(raw["close"].iloc[0] / 10)


# --- Dhan breaks --------------------------------------------------------------------------------------------------

def _dhan(raw: pd.DataFrame, scale: pd.Series) -> pd.DataFrame:
    f = raw[["open", "high", "low", "close"]].mul(scale, axis=0)
    f["volume"] = raw["volume"]
    return f


def test_dhan_break_without_a_corporate_action_is_found_and_repaired():
    raw = npx.raw_daily(_raw(_walk(60, seed=5)), "ABC", [])
    scale = pd.Series(1 / 10.0, index=raw.index)
    scale.iloc[:30] = 1 / 5.0  # Dhan's history before day 30 is twice too high: a fake halving on day 30
    dhan = _dhan(raw, scale)
    breaks = npx.find_dhan_breaks(dhan, raw, npx.detect_actions(raw))
    assert [(b.date, round(b.factor, 3)) for b in breaks] == [(raw.index[30], 0.5)]
    fixed = npx.repair(dhan, breaks)
    assert fixed["close"].pct_change().abs().max() < 0.06
    assert fixed["close"].iloc[-1] == dhan["close"].iloc[-1]  # the recent, correct part is untouched
    assert (fixed["volume"] == dhan["volume"]).all()


def test_dhan_series_adjusted_for_a_real_split_has_no_break():
    c = _walk(60, seed=6)
    c[30:] /= 2
    raw = npx.raw_daily(_raw(c, ["A"] * 30 + ["B"] * 30), "ABC", [])
    dhan = npx.adjust(raw, npx.detect_actions(raw))  # what a correct adjusted vendor series looks like
    assert npx.find_dhan_breaks(dhan, raw, npx.detect_actions(raw)) == []


def test_one_day_vendor_blips_are_not_breaks():
    raw = npx.raw_daily(_raw(_walk(60, seed=7)), "ABC", [])
    scale = pd.Series(1.0, index=raw.index)
    scale.iloc[40] = 0.9  # one bad close that reverts the next day
    assert npx.find_dhan_breaks(_dhan(raw, scale), raw, []) == []


def test_an_undetectable_bonus_that_dhan_adjusted_is_not_a_break():
    # A 1:4 bonus moves the raw price by 20 % (indistinguishable from a lower circuit), so it is not detected; Dhan's
    # series is correct and calm that day. The jump is in NSE's raw price, not Dhan's: never "repair" it.
    c = _walk(60, seed=8)
    c[30:] /= 1.25
    raw = npx.raw_daily(_raw(c), "ABC", [])
    assert npx.detect_actions(raw) == []
    dhan = npx.adjust(raw, [npx.Action(raw.index[30], 1.25, "bonus")])
    assert npx.find_dhan_breaks(dhan, raw, []) == []


def test_multi_day_vendor_errors_are_rebuilt_from_nse():
    raw = npx.raw_daily(_raw(_walk(80, seed=9)), "ABC", [])
    scale = pd.Series(0.5, index=raw.index)
    scale.iloc[40:43] = 0.05  # three days Dhan divided by 20 instead of 2
    dhan = _dhan(raw, scale)
    fixed, n = npx.patch_bad_days(dhan, raw, [])
    assert n == 3
    assert fixed["close"].to_numpy() == pytest.approx((raw["close"] * 0.5).to_numpy())
    assert (fixed["volume"] == dhan["volume"]).all()


def test_patch_leaves_days_around_a_corporate_action_alone():
    c = _walk(80, seed=10)
    c[40:] /= 2
    raw = npx.raw_daily(_raw(c, ["A"] * 40 + ["B"] * 40), "ABC", [])
    acts = npx.detect_actions(raw)
    dhan = npx.adjust(raw, acts)
    fixed, n = npx.patch_bad_days(dhan, raw, acts)
    assert n == 0 and fixed.equals(dhan)


def test_repair_dhan_marks_the_rows_it_changed():
    raw = npx.raw_daily(_raw(_walk(80, seed=11)), "ABC", [])
    scale = pd.Series(1.0, index=raw.index)
    scale.iloc[:30] = 2.0  # fake halving on day 30
    scale.iloc[60] = 3.0  # and a one-day blip
    dhan = _dhan(raw, scale)
    dhan.index = raw.index.tz_localize("Asia/Kolkata")
    dhan["source"] = "dhan"
    fixed, report = npx.repair_dhan(dhan, raw)
    assert report == {"breaks": 1, "patched_days": 1}
    assert fixed["close"].to_numpy() == pytest.approx(raw["close"].to_numpy())
    assert set(fixed["source"].iloc[:30]) == {"dhan+nse"} and fixed["source"].iloc[60] == "dhan+nse"
    assert fixed["source"].iloc[45] == "dhan"
    _, report2 = npx.repair_dhan(fixed, raw)
    assert report2 == {"breaks": 0, "patched_days": 0}  # idempotent


def test_nse_bars_are_adjusted_and_indexed_like_dhan_daily_bars():
    c = _walk(40, seed=12)
    c[20:] /= 2
    bars = npx.nse_bars(pd.concat([_raw(c, ["A"] * 20 + ["B"] * 20)]), "ABC", [])
    assert str(bars.index.tz) == "Asia/Kolkata" and (bars.index.hour == 0).all()
    assert bars["close"].pct_change().abs().max() < 0.06
    assert npx.nse_bars(_raw(c), "NOPE", []) is None


def test_cli_builds_past_members_and_repairs_dhan_series(tmp_path, monkeypatch):
    from algo_dashboard import cli
    from algo_dashboard.data.store import BarStore

    data = tmp_path / "data"
    leg = data / "nse" / "bhavcopy_legacy" / "parsed"
    leg.mkdir(parents=True)
    live = _raw(_walk(80, seed=13), symbol="LIVE")
    gone = _raw(_walk(80, seed=14), symbol="GONE")
    pd.concat([live, gone]).to_parquet(leg / "2020.parquet")
    ref = data / "nse" / "reference"
    ref.mkdir(parents=True)
    (ref / "symbolchange.csv").write_text("COMPANY NAME,OLD SYMBOL,NEW SYMBOL,EFFECTIVE DATE\n")
    (data / "universes").mkdir()
    (data / "universes" / "test-pit.csv").write_text("symbol,valid_from,valid_to\nLIVE,2020-01-01,2020-12-31\nGONE,2020-01-01,2020-03-01\n")
    store = BarStore(data)
    raw_live = npx.raw_daily(live, "LIVE", [])
    scale = pd.Series(1.0, index=raw_live.index)
    scale.iloc[:30] = 2.0
    dhan = _dhan(raw_live, scale)
    dhan.index = raw_live.index.tz_localize("Asia/Kolkata")
    store.save("LIVE", dhan, "daily", source="dhan")

    class S:
        data_dir = data
    cli.cmd_nse_prices(type("A", (), {"universe": "test-pit"})(), S())

    gone_bars = store.load_raw("GONE", "daily")
    assert len(gone_bars) == 80 and set(gone_bars["source"]) == {"nse"}
    live_bars = store.load_raw("LIVE", "daily")
    assert live_bars["close"].to_numpy() == pytest.approx(raw_live["close"].to_numpy())
    assert "dhan+nse" in set(live_bars["source"])


def test_a_rename_onto_a_relisting_years_later_is_not_followed():
    # NSE maps WIDIA -> KENNAMET on 2019-08-19, but WIDIA last traded on NSE in 2002: no continuous price history.
    old = _raw([70, 71, 72], start="2002-09-26", symbol="WIDIA")
    new = _raw([985, 970], start="2019-08-19", symbol="KENNAMET")
    out = npx.raw_daily(pd.concat([old, new]), "KENNAMET", renames=[(date(2019, 8, 19), "WIDIA", "KENNAMET")])
    assert out["close"].tolist() == [985, 970]


def test_dhan_not_adjusting_a_demerger_is_corrected_like_nse_bars():
    c = _walk(60, seed=15)
    c[30:] /= 1.7  # demerger: the raw price drops 41 % and Dhan follows it unadjusted
    raw = npx.raw_daily(_raw(c), "ABC", [])
    acts = npx.detect_actions(raw)
    assert [a.kind for a in acts] == ["other"]
    dhan = _dhan(raw, pd.Series(1.0, index=raw.index))
    breaks = npx.find_dhan_breaks(dhan, raw, acts)
    assert len(breaks) == 1 and breaks[0].factor == pytest.approx(1 / 1.7, rel=0.02)
    fixed = npx.repair(dhan, breaks)
    assert fixed["close"].to_numpy() == pytest.approx(npx.adjust(raw, acts)["close"].to_numpy(), rel=0.02)


def test_dhan_adjusting_a_bonus_twice_is_corrected():
    c = _walk(60, seed=16)
    c[30:] /= 2
    raw = npx.raw_daily(_raw(c), "ABC", [])
    acts = npx.detect_actions(raw)
    scale = pd.Series(1.0, index=raw.index)
    scale.iloc[:30] = 1 / 4  # Dhan divided the earlier prices by 4, not 2
    breaks = npx.find_dhan_breaks(_dhan(raw, scale), raw, acts)
    assert len(breaks) == 1 and breaks[0].factor == pytest.approx(2.0, rel=0.02)


def test_dhan_factor_that_explains_the_raw_gap_is_trusted():
    # A 1:2 bonus (1.5) on a day the market also fell ~9 %: the raw gap of ~1.64 snaps to nothing standard, but Dhan's
    # 1.5 explains it within the price band, so Dhan (which knows the announced ratio) is left alone.
    c = _walk(60, seed=17)
    c[30:] /= 1.5 * 1.09
    raw = npx.raw_daily(_raw(c), "ABC", [])
    acts = npx.detect_actions(raw)
    assert len(acts) == 1
    dhan = npx.adjust(raw, [npx.Action(raw.index[30], 1.5, "bonus")])
    assert npx.find_dhan_breaks(dhan, raw, acts) == []


def test_known_action_days_are_adjusted_by_the_close_gap(monkeypatch):
    # ADANIENT's 2015 demerger: NSE's file opens at the old price, so only the close shows the gap.
    c = _walk(40, seed=18)
    opens = c.copy()
    c[20:] /= 5.5
    opens[21:] /= 5.5  # day 20 opens at the old level
    rows = _raw(c, opens=opens, symbol="XYZ")
    raw = npx.raw_daily(rows, "XYZ", [])
    assert npx.detect_actions(raw) == []
    monkeypatch.setitem(npx.KNOWN_ACTIONS, "XYZ", (raw.index[20].date(),))
    acts = npx.detect_actions(raw, symbol="XYZ")
    assert len(acts) == 1 and acts[0].kind == "other" and acts[0].factor == pytest.approx(5.5, rel=0.05)
    assert npx.nse_bars(rows, "XYZ", [])["close"].pct_change().abs().max() < 0.06
