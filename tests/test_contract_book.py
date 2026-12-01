"""M12d — ContractBook: what a strategy sees of the option chain at `ctx.now` (backtest)."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from algo_dashboard.backtest.contracts import ContractBook
from algo_dashboard.data.fno_reference import format_option_symbol
from algo_dashboard.types import Instrument, Segment

IDX = pd.date_range("2025-03-18 09:15", periods=4, freq="5min", tz="Asia/Kolkata")
E1, E2 = date(2025, 3, 20), date(2025, 3, 27)


def _inst(sym, strike, typ, expiry):
    return Instrument("", sym, Segment.NSE_FNO, "OPTIDX", lot_size=50, margin_pct=1.0, underlying="NIFTY", expiry=expiry)


def _frame(price, spot, upto=4, start=0):
    idx = IDX[start:upto]
    return pd.DataFrame({"open": price, "high": price, "low": price, "close": price, "volume": 100.0, "oi": 10.0, "iv": 14.0,
                         "spot": spot, "strike": 0.0}, index=idx)


@pytest.fixture()
def book():
    insts, hist = {}, {}
    for e in (E1, E2):
        for k in (24_900, 24_950, 25_000, 25_050, 25_100):
            for t in ("CE", "PE"):
                sym = format_option_symbol("NIFTY", e, k, t)
                insts[sym] = _inst(sym, k, t, e)
                hist[sym] = _frame(100.0 + k * 0.001, 25_020.0)
    # a contract that dropped out of the fetched window two bars ago is stale at `now`
    stale = format_option_symbol("NIFTY", E1, 24_000, "CE")
    insts[stale] = _inst(stale, 24_000, "CE", E1)
    hist[stale] = _frame(1.0, 25_020.0, upto=2)
    return ContractBook(insts, hist, IDX[3])


def test_spot_comes_from_the_latest_bar(book):
    assert book.spot("NIFTY") == pytest.approx(25_020.0)
    assert book.spot("NOSUCH") is None


def test_chain_is_sorted_filtered_and_only_includes_contracts_quoted_now(book):
    chain = book.chain("NIFTY", expiry=E1, option_type="CE")
    assert [c.strike for c in chain] == [24_900, 24_950, 25_000, 25_050, 25_100]  # the stale 24000 strike is excluded
    assert all(c.expiry == E1 and c.option_type == "CE" and c.price > 0 for c in chain)
    assert {c.expiry for c in book.chain("NIFTY")} == {E1, E2}
    assert book.chain("NOSUCH") == []


def test_atm_and_nearest_expiry(book):
    assert book.nearest_expiry("NIFTY") == E1
    assert book.atm("NIFTY", "CE") == format_option_symbol("NIFTY", E1, 25_000, "CE")   # spot 25,020 -> 25,000
    assert book.atm("NIFTY", "PE", expiry=E2) == format_option_symbol("NIFTY", E2, 25_000, "PE")
    assert book.atm("NIFTY", "CE", offset=1) == format_option_symbol("NIFTY", E1, 25_050, "CE")   # one strike above ATM
    assert book.atm("NIFTY", "CE", offset=-2) == format_option_symbol("NIFTY", E1, 24_900, "CE")
    assert book.atm("NIFTY", "CE", offset=9) is None  # off the end of the available chain


def test_expired_contracts_are_not_nearest(book):
    later = ContractBook(book.instruments, book.history, IDX[3], today=date(2025, 3, 21))
    assert later.nearest_expiry("NIFTY") == E2
