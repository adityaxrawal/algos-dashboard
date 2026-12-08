"""M27.2 — index signal -> option leg: ITM choice by strike steps, expiry-day skip, missing strike -> no trade + reason,
index-level exits, and the BANKNIFTY weekly -> monthly switch for the near expiry."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pandas as pd
import pytest

from algo_dashboard.backtest.contracts import ContractBook
from algo_dashboard.data.fno_reference import format_option_symbol
from algo_dashboard.strategies._shared.index_option import (
    exit_on_index_level,
    near_expiry_kind,
    pick_leg,
)
from algo_dashboard.types import Instrument, Segment

NOW = pd.Timestamp("2025-03-18 10:00", tz="Asia/Kolkata")
E1, E2 = date(2025, 3, 20), date(2025, 3, 27)
STRIKES = (24_900, 24_950, 25_000, 25_050, 25_100)


def _ctx(spot=25_020.0, today=None, expiries=(E1, E2), strikes=STRIKES, index_close=25_020.0):
    insts, hist = {}, {}
    for e in expiries:
        for k in strikes:
            for t in ("CE", "PE"):
                sym = format_option_symbol("NIFTY", e, k, t)
                insts[sym] = Instrument("", sym, Segment.NSE_FNO, "OPTIDX", lot_size=75, underlying="NIFTY", expiry=e)
                hist[sym] = pd.DataFrame({"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 1.0, "oi": 1.0,
                                          "iv": 14.0, "spot": spot}, index=[NOW])
    hist["NIFTY"] = pd.DataFrame({"open": index_close, "high": index_close, "low": index_close, "close": index_close,
                                  "volume": 0.0}, index=[NOW])
    skips: list[str] = []
    ctx = SimpleNamespace(now=NOW, history=hist, contracts=ContractBook(insts, hist, NOW, today=today), record_skip=skips.append)
    return ctx, skips


def test_one_strike_itm_call_for_up_and_put_for_down():
    ctx, _ = _ctx()  # spot 25,020 -> ATM 25,000
    assert pick_leg(ctx, "NIFTY", "up", moneyness=1).symbol == format_option_symbol("NIFTY", E1, 24_950, "CE")
    assert pick_leg(ctx, "NIFTY", "down", moneyness=1).symbol == format_option_symbol("NIFTY", E1, 25_050, "PE")
    assert pick_leg(ctx, "NIFTY", "up", moneyness=0).symbol == format_option_symbol("NIFTY", E1, 25_000, "CE")
    assert pick_leg(ctx, "NIFTY", "down", moneyness=-1).symbol == format_option_symbol("NIFTY", E1, 24_950, "PE")  # 1 OTM


def test_next_expiry_on_request():
    ctx, _ = _ctx()
    assert pick_leg(ctx, "NIFTY", "up", expiry="next").symbol == format_option_symbol("NIFTY", E2, 24_950, "CE")


def test_expiry_day_is_skipped_when_asked():
    ctx, skips = _ctx(today=E1)
    pick = pick_leg(ctx, "NIFTY", "up", skip_expiry_day=True)
    assert pick.symbol is None and "expiry day" in pick.reason and skips == [pick.reason]
    assert pick_leg(ctx, "NIFTY", "up").symbol is not None  # not asked: trades the expiring contract


def test_a_missing_strike_is_no_trade_with_a_reason():
    ctx, skips = _ctx(strikes=(25_000, 25_050))  # no 24,950 for a 1-ITM call
    pick = pick_leg(ctx, "NIFTY", "up", moneyness=1)
    assert pick.symbol is None and "24950" in pick.reason.replace(",", "") and skips == [pick.reason]


def test_no_chain_is_no_trade():
    ctx, _ = _ctx(expiries=())
    pick = pick_leg(ctx, "NIFTY", "up")
    assert pick.symbol is None and "no option chain" in pick.reason


def test_bad_direction_is_an_error():
    ctx, _ = _ctx()
    with pytest.raises(ValueError):
        pick_leg(ctx, "NIFTY", "sideways")


def test_exit_on_index_level():
    ctx, _ = _ctx(index_close=24_980.0)
    assert exit_on_index_level(ctx, "NIFTY", "up", stop=24_990.0) is True      # long call: index fell through the stop
    assert exit_on_index_level(ctx, "NIFTY", "up", stop=24_900.0, target=25_100.0) is False
    assert exit_on_index_level(ctx, "NIFTY", "down", stop=25_100.0, target=24_980.0) is True  # long put: target reached
    empty, _ = _ctx()
    empty.history["NIFTY"] = empty.history["NIFTY"].iloc[:0]
    assert exit_on_index_level(empty, "NIFTY", "up", stop=1.0) is False


def test_banknifty_near_expiry_is_monthly_after_its_last_weekly():
    class Ref:
        def near_expiry_flag(self, underlying, day):
            return "MONTH" if underlying == "BANKNIFTY" and day > date(2024, 11, 13) else "WEEK"

    assert near_expiry_kind(Ref(), "BANKNIFTY", date(2024, 11, 13)) == "weekly"
    assert near_expiry_kind(Ref(), "BANKNIFTY", date(2024, 11, 14)) == "monthly"
    assert near_expiry_kind(Ref(), "NIFTY", date(2026, 1, 5)) == "weekly"
