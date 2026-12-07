"""QS-STR-01..04: forecast combination, rank-buffer selection, capped inverse-volatility weights, minimum position,
no-trade band and rebalance dates (strategies/_shared/portfolio.py). Every expected value is hand-computed."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.strategies._shared import portfolio as pf

# --- QS-STR-01: combination -----------------------------------------------------------------------------------------

def test_combine_is_the_equal_weight_mean_and_needs_every_signal():
    a = pd.Series({"X": 1.0, "Y": -1.0, "Z": 0.5})
    b = pd.Series({"X": 0.0, "Y": 0.6, "Z": np.nan})
    out = pf.combine({"a": a, "b": b})
    assert out["X"] == pytest.approx(0.5) and out["Y"] == pytest.approx(-0.2)
    assert "Z" not in out.index  # a name missing one signal has no combined view
    assert out.between(-1, 1).all()


def test_combine_clips_to_the_cap():
    out = pf.combine({"a": pd.Series({"X": 1.0}), "b": pd.Series({"X": 1.0})}, cap=0.5)
    assert out["X"] == 0.5


# --- QS-STR-02 gate 3 / QS-STR-04: rank buffer ------------------------------------------------------------------------

def test_buffer_keeps_a_holding_inside_b_times_n_and_fills_free_slots_from_the_top():
    forecast = pd.Series({"A": 0.9, "B": 0.8, "C": 0.7, "D": 0.6, "E": 0.5, "F": 0.4})
    # n=2, b=2: E is rank 5 > 4 -> dropped; D is rank 4 <= 4 -> kept; one free slot -> A
    assert pf.select_with_buffer(forecast, held={"D", "E"}, n=2, buffer=2.0) == ["A", "D"]
    # b=1 means no buffer: plain top-n
    assert pf.select_with_buffer(forecast, held={"D", "E"}, n=2, buffer=1.0) == ["A", "B"]
    # a holding no longer ranked at all (no forecast) is dropped
    assert pf.select_with_buffer(forecast, held={"GONE"}, n=1, buffer=2.0) == ["A"]


# --- QS-STR-03: weights -------------------------------------------------------------------------------------------

def test_inverse_vol_weights_without_binding_caps():
    w = pf.capped_weights(pd.Series({"A": 0.01, "B": 0.02, "C": 0.04}), name_cap=1.0)
    # 1/vol = 100, 50, 25 -> 4/7, 2/7, 1/7
    assert w.to_dict() == pytest.approx({"A": 4 / 7, "B": 2 / 7, "C": 1 / 7})


def test_name_cap_redistributes_the_excess_to_the_others():
    w = pf.capped_weights(pd.Series({"A": 0.01, "B": 0.02, "C": 0.04}), name_cap=0.5)
    # A capped at 0.5; the other 0.5 split 2:1 between B and C
    assert w.to_dict() == pytest.approx({"A": 0.5, "B": 1 / 3, "C": 1 / 6})
    assert w.sum() == pytest.approx(1.0)


def test_industry_cap_moves_weight_to_other_industries():
    vols = pd.Series({"A": 0.02, "B": 0.02, "C": 0.02, "D": 0.02})
    ind = {"A": "Bank", "B": "Bank", "C": "Bank", "D": "IT"}
    w = pf.capped_weights(vols, name_cap=1.0, industries=ind, industry_cap=0.5)
    assert w[["A", "B", "C"]].sum() == pytest.approx(0.5) and w["D"] == pytest.approx(0.5)
    assert w["A"] == pytest.approx(w["B"]) == pytest.approx(1 / 6)


def test_names_without_an_industry_are_each_their_own_industry():
    vols = pd.Series({"A": 0.02, "B": 0.02})
    w = pf.capped_weights(vols, name_cap=1.0, industries={}, industry_cap=0.5)
    assert w.to_dict() == pytest.approx({"A": 0.5, "B": 0.5})


def test_infeasible_caps_leave_the_rest_in_cash():
    w = pf.capped_weights(pd.Series({"A": 0.02, "B": 0.03}), name_cap=0.15)
    assert w.to_dict() == pytest.approx({"A": 0.15, "B": 0.15})  # 70 % stays uninvested, never above a cap


def test_minimum_position_drops_the_smallest_and_reweights():
    vols = pd.Series({"A": 0.01, "B": 0.01, "C": 0.10})
    # uncapped: 1/vol 100, 100, 10 -> C = 10/210 of 3 lakh = 14,286 < 25,000 -> dropped; A, B 50 % each
    targets = pf.target_values(vols, capital=300_000, name_cap=1.0, min_position=25_000)
    assert targets == pytest.approx({"A": 150_000, "B": 150_000})


def test_target_values_apply_caps_after_dropping():
    vols = pd.Series({f"S{i}": 0.02 for i in range(10)})
    targets = pf.target_values(vols, capital=300_000, name_cap=0.15, min_position=25_000)
    assert len(targets) == 10 and all(v == pytest.approx(30_000) for v in targets.values())


# --- QS-STR-04: no-trade band -------------------------------------------------------------------------------------

def test_no_trade_band_leaves_small_drifts_alone():
    targets = {"A": 30_000, "B": 30_000, "C": 30_000}
    current = {"A": 36_000, "B": 40_000, "D": 20_000}
    out = pf.apply_band(targets, current, band=0.25)
    # A off by 20 % -> left at its current value; B off by 33 % -> resized; C new; D exits
    assert out == {"A": 36_000, "B": 30_000, "C": 30_000, "D": 0.0}


# --- rebalance dates ----------------------------------------------------------------------------------------------

def test_rebalance_on_the_last_trading_day_of_the_period():
    nxt = {date(2024, 1, 31): date(2024, 2, 1), date(2024, 1, 30): date(2024, 1, 31),
           date(2024, 3, 28): date(2024, 4, 1), date(2024, 1, 5): date(2024, 1, 8), date(2024, 1, 4): date(2024, 1, 5)}
    assert pf.is_rebalance_day(date(2024, 1, 31), nxt[date(2024, 1, 31)], "monthly")
    assert not pf.is_rebalance_day(date(2024, 1, 30), nxt[date(2024, 1, 30)], "monthly")
    assert pf.is_rebalance_day(date(2024, 3, 28), nxt[date(2024, 3, 28)], "monthly")  # Good Friday 29 Mar
    assert pf.is_rebalance_day(date(2024, 1, 5), nxt[date(2024, 1, 5)], "weekly")  # Friday
    assert not pf.is_rebalance_day(date(2024, 1, 4), nxt[date(2024, 1, 4)], "weekly")
    with pytest.raises(ValueError):
        pf.is_rebalance_day(date(2024, 1, 4), date(2024, 1, 5), "daily")
