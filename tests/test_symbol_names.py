"""NSE symbols with '&' (M&M, J&KBANK, M&MFIN) must be storable; path tricks must still be refused."""

from __future__ import annotations

import pytest

from algo_dashboard.data.store import BarStore


@pytest.mark.parametrize("sym", ["M&M", "J&KBANK", "BAJAJ-AUTO", "ARE&M"])
def test_ampersand_symbols_round_trip(tmp_path, daily_frame, sym):
    store = BarStore(tmp_path)
    store.save(sym, daily_frame.tz_localize("Asia/Kolkata"), "daily")
    assert sym in store.symbols("daily") and len(store.load(sym, "daily")) == len(daily_frame)


@pytest.mark.parametrize("sym", ["../x", "a/b", "..", "", "M&M;rm", "A B"])
def test_unsafe_symbols_are_refused(tmp_path, daily_frame, sym):
    with pytest.raises(ValueError):
        BarStore(tmp_path).save(sym, daily_frame.tz_localize("Asia/Kolkata"), "daily")
