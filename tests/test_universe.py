"""M11b — stored point-in-time universes, liquidity-filtered universes, and their wiring into backtests."""

from __future__ import annotations

import itertools
from datetime import date

import numpy as np
import pandas as pd
import pytest
from pydantic import BaseModel
from test_research_service import BASE, env  # noqa: F401

from algo_dashboard.config import Settings
from algo_dashboard.data.liquidity import LiquidUniverse
from algo_dashboard.errors import AppError
from algo_dashboard.services import backtest as bt
from algo_dashboard.services import universes as uni
from algo_dashboard.strategies import Strategy, registry
from algo_dashboard.types import OrderIntent, ProductType, Side


def _frame(n=60, price=100.0, vol=10_000.0, start="2024-01-01", vol_fn=None):
    idx = pd.bdate_range(start, periods=n, tz="Asia/Kolkata")
    v = np.array([vol_fn(i) if vol_fn else vol for i in range(n)], dtype=float)
    return pd.DataFrame({"open": price, "high": price, "low": price, "close": price, "volume": v}, index=idx)


# ---- stored universes ------------------------------------------------------------------------------------


GOOD = "symbol,valid_from,valid_to\nTCS,2022-01-01,2026-12-31\nyesbank,2022-01-01,2023-06-15\n"


def test_save_list_get_delete_roundtrip(tmp_path):
    saved = uni.save_universe(tmp_path, "nifty-test", GOOD)
    assert saved["name"] == "nifty-test" and saved["n_rows"] == 2 and saved["n_symbols"] == 2
    assert [u["name"] for u in uni.list_universes(tmp_path)] == ["nifty-test"]
    got = uni.get_universe(tmp_path, "nifty-test")
    assert {r["symbol"] for r in got["rows"]} == {"TCS", "YESBANK"}  # normalised upper-case
    uni.delete_universe(tmp_path, "nifty-test")
    assert uni.list_universes(tmp_path) == []
    with pytest.raises(AppError) as e:
        uni.get_universe(tmp_path, "nifty-test")
    assert e.value.http_status == 404


@pytest.mark.parametrize(
    "name,text",
    [
        ("bad name!", GOOD),
        ("../escape", GOOD),
        ("ok", "sym,from,to\nA,2022-01-01,2022-02-01\n"),
        ("ok", "symbol,valid_from,valid_to\nA,2022-13-01,2022-02-01\n"),
        ("ok", "symbol,valid_from,valid_to\nA,2023-01-01,2022-02-01\n"),
        ("ok", "symbol,valid_from,valid_to\n"),
        ("ok", "symbol,valid_from,valid_to\n,2022-01-01,2022-02-01\n"),
    ],
)
def test_invalid_universes_are_rejected(tmp_path, name, text):
    with pytest.raises(AppError) as e:
        uni.save_universe(tmp_path, name, text)
    assert e.value.error_code == "INVALID_PARAMS"
    assert uni.list_universes(tmp_path) == []


# ---- liquidity ------------------------------------------------------------------------------------------------


def test_adv_and_price_thresholds_filter_members():
    data = {"BIG": _frame(vol=100_000), "SMALL": _frame(vol=100), "PENNY": _frame(price=5.0, vol=1_000_000)}
    u = LiquidUniverse(data, base=None, min_adv_inr=5_000_000, min_price=20.0, window=10)
    assert u.members_at(date(2024, 3, 4)) == ["BIG"]  # BIG ADV 10M; SMALL 10k; PENNY has the turnover but price < 20


def test_no_lookahead_a_symbol_turns_liquid_only_after_its_window_is_in_the_past():
    # volume jumps at bar 30; with a 10-day window the first fully-liquid week starts well after bar 30
    data = {"A": _frame(vol_fn=lambda i: 100.0 if i < 30 else 100_000.0)}
    u = LiquidUniverse(data, base=None, min_adv_inr=5_000_000, min_price=0, window=10)
    idx = data["A"].index
    assert u.members_at(idx[29].date()) == []
    assert u.members_at(idx[30].date()) == []      # the spike bar itself is not yet history
    assert u.members_at(idx[44].date()) == ["A"]   # 10 liquid days are behind us


def test_membership_is_held_for_the_week_to_avoid_churn():
    # liquidity collapses mid-week; the set only changes at the next week's start
    data = {"A": _frame(vol_fn=lambda i: 100_000.0 if i < 33 else 1.0)}
    u = LiquidUniverse(data, base=None, min_adv_inr=1_000_000, min_price=0, window=5)
    days = [d.date() for d in data["A"].index[28:40]]
    states = [bool(u.members_at(d)) for d in days]
    changes = sum(1 for a, b in itertools.pairwise(states) if a != b)
    assert changes <= 1
    for d in days:  # same ISO week -> same answer
        wk = [x for x in days if x.isocalendar()[:2] == d.isocalendar()[:2]]
        assert len({tuple(u.members_at(x)) for x in wk}) == 1


def test_point_in_time_membership_is_intersected(tmp_path):
    uni.save_universe(tmp_path, "pit", "symbol,valid_from,valid_to\nA,2024-01-01,2024-02-15\n")
    base = uni.load_point_in_time(tmp_path, "pit")
    data = {"A": _frame(vol=100_000), "B": _frame(vol=100_000)}
    u = LiquidUniverse(data, base=base, min_adv_inr=1_000_000, min_price=0, window=5)
    assert u.members_at(date(2024, 2, 5)) == ["A"]   # B is liquid but not in the index
    assert u.members_at(date(2024, 3, 4)) == []      # A left the index on 2024-02-15


def test_no_filters_means_all_symbols_and_diagnostics_explain_exclusions():
    data = {"A": _frame(vol=100_000), "S": _frame(vol=10)}
    everyone = LiquidUniverse(data, base=None, min_adv_inr=0, min_price=0, window=5)
    assert everyone.members_at(date(2024, 3, 4)) == ["A", "S"]
    u = LiquidUniverse(data, base=None, min_adv_inr=1_000_000, min_price=0, window=5)
    diag = {r["symbol"]: r for r in u.diagnostics(date(2024, 3, 4))}
    assert diag["A"]["eligible"] is True and diag["S"]["eligible"] is False and "turnover" in diag["S"]["reason"]


# ---- wiring ----------------------------------------------------------------------------------------------------


class _P(BaseModel):
    pass


class BuyAllVisible(Strategy):
    name = "uni-buy"
    version = "1.0.0"
    summary = "buys every symbol that is visible and has >= 6 bars of history"
    params_model = _P

    def on_bar(self, ctx):
        out = []
        for sym, h in ctx.history.items():
            if len(h) >= 6 and not ctx.position(sym).is_open and not ctx.has_pending(sym):
                out.append(OrderIntent(sym, Side.BUY, 10, product=ProductType.CNC, tag="u", reason="x"))
        return out


def _plant_second(data_dir):
    rng = np.random.default_rng(9)
    idx = pd.bdate_range("2024-01-01", periods=420, tz="UTC")
    close = 50 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, 420)))
    df = pd.DataFrame({"open": close, "high": close * 1.002, "low": close * 0.998, "close": close, "volume": 200_000.0}, index=idx)
    df.index.name = "timestamp"
    df.to_parquet(data_dir / "daily" / "SILVER.parquet")


@pytest.fixture()
def two_symbols(env):  # noqa: F811
    _plant_second(Settings.load().data_dir)
    registry.unregister("uni-buy")
    registry.register("uni-buy", BuyAllVisible)
    yield
    registry.unregister("uni-buy")


def _body(**over):
    return {**BASE, "strategy_id": "uni-buy", "params": {}, "symbols": [{"symbol": "GOLD"}, {"symbol": "SILVER"}], **over}


def test_request_normalises_and_validates_the_universe_block():
    assert bt.validate_request(_body())["universe"] == {"name": None, "min_adv_inr": 0.0, "min_price": 0.0, "adv_window": 20}
    got = bt.validate_request(_body(universe={"name": "pit", "min_adv_inr": 5e6, "min_price": 20, "adv_window": 10}))["universe"]
    assert got == {"name": "pit", "min_adv_inr": 5e6, "min_price": 20.0, "adv_window": 10}
    for bad in ({"min_adv_inr": -1}, {"adv_window": 1}, {"adv_window": 500}, {"name": "x y"}, {"nope": 1}, "x"):
        with pytest.raises(AppError) as e:
            bt.validate_request(_body(universe=bad))
        assert e.value.error_code == "INVALID_PARAMS"


def test_a_stored_universe_restricts_what_the_backtest_can_trade(two_symbols):
    settings = Settings.load()
    uni.save_universe(settings.data_dir, "gold-only", "symbol,valid_from,valid_to\nGOLD,2000-01-01,2100-01-01\n")
    out = bt.run_backtest(lambda *_: None, _body(run_id="bt-u1", universe={"name": "gold-only"}))
    fills = pd.read_csv(bt._artifact(settings.data_dir, out["run_id"], "-fills.csv"))
    assert set(fills["symbol"]) == {"GOLD"}
    free = bt.run_backtest(lambda *_: None, _body(run_id="bt-u2"))
    assert set(pd.read_csv(bt._artifact(settings.data_dir, free["run_id"], "-fills.csv"))["symbol"]) == {"GOLD", "SILVER"}


def test_liquidity_floor_excludes_the_thin_symbol(two_symbols):
    settings = Settings.load()
    # GOLD trades around 100, SILVER around 50: a price floor of 80 keeps only GOLD (both have ~10M ADV)
    out = bt.run_backtest(lambda *_: None, _body(run_id="bt-u3", universe={"min_price": 80.0, "adv_window": 10}))
    fills = pd.read_csv(bt._artifact(settings.data_dir, out["run_id"], "-fills.csv"))
    assert len(fills) > 0 and set(fills["symbol"]) == {"GOLD"}


def test_unknown_universe_is_a_clean_error(two_symbols):
    with pytest.raises(AppError) as e:
        bt.run_backtest(lambda *_: None, _body(run_id="bt-u4", universe={"name": "does-not-exist"}))
    assert e.value.http_status in (404, 412)
