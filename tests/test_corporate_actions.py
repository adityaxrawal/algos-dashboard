"""M11a — corporate actions: daily-volume basis correction, anomaly detection, storage, request wiring.

Verified against live Dhan data (2026-12-01): daily/intraday PRICES are split- and bonus-adjusted, but DAILY
VOLUME is raw (pre-event volumes are in old shares) while intraday volume is adjusted.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.data.corporate_actions import (
    CorporateActionStore,
    adjust_daily_volume,
    detect_volume_steps,
)
from algo_dashboard.db import Database
from algo_dashboard.errors import AppError


def _daily(n=8, vol=1000.0, start="2022-07-20"):
    idx = pd.bdate_range(start, periods=n, tz="Asia/Kolkata")
    return pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": float(vol)}, index=idx)


# ---- volume adjustment -------------------------------------------------------------------------------


def test_volume_before_the_ex_date_is_scaled_and_the_ex_date_is_not():
    f = _daily()
    out = adjust_daily_volume(f, [{"ex_date": "2022-07-26", "factor": 10.0}])
    assert list(out["volume"][:4]) == [10_000.0] * 4  # 07-20,21,22,25
    assert list(out["volume"][4:]) == [1000.0] * 4    # ex-date 07-26 and later untouched
    assert list(f["volume"]) == [1000.0] * 8           # input not mutated
    assert (out[["open", "high", "low", "close"]] == f[["open", "high", "low", "close"]]).all().all()


def test_actions_compound_and_unrelated_inputs_pass_through():
    f = _daily(10)
    out = adjust_daily_volume(f, [{"ex_date": "2022-07-26", "factor": 2.0}, {"ex_date": "2022-07-29", "factor": 5.0}])
    v = list(out["volume"])
    assert v[0] == 1000 * 2 * 5          # before both
    assert v[4] == 1000 * 5              # between (07-26 ≤ d < 07-29)
    assert v[-1] == 1000                 # after both
    assert adjust_daily_volume(f, []).equals(f)
    assert adjust_daily_volume(f.iloc[:0], [{"ex_date": "2022-07-26", "factor": 2.0}]).empty


def test_factor_is_validated():
    for bad in (0, -1, 1.0, 1000.0):
        with pytest.raises(ValueError):
            adjust_daily_volume(_daily(), [{"ex_date": "2022-07-26", "factor": bad}])


# ---- anomaly detection ----------------------------------------------------------------------------------


def test_a_tenfold_volume_step_is_suggested_as_a_split():
    rng = np.random.default_rng(1)
    vol = np.concatenate([1e6 * np.exp(rng.normal(0, 0.15, 40)), 1e7 * np.exp(rng.normal(0, 0.15, 40))])
    idx = pd.bdate_range("2022-05-02", periods=80, tz="Asia/Kolkata")
    f = pd.DataFrame({"close": 100.0, "volume": vol}, index=idx)
    found = detect_volume_steps(f, window=10)
    assert len(found) == 1
    c = found[0]
    assert abs((pd.Timestamp(c["date"]).tz_localize(None) - idx[40].tz_localize(None)).days) <= 4
    assert c["ratio"] == pytest.approx(10, rel=0.25) and c["suggested_factor"] == 10


def test_ordinary_volume_noise_raises_nothing():
    rng = np.random.default_rng(2)
    idx = pd.bdate_range("2022-05-02", periods=120, tz="Asia/Kolkata")
    f = pd.DataFrame({"close": 100.0, "volume": 1e6 * np.exp(rng.normal(0, 0.25, 120))}, index=idx)
    assert detect_volume_steps(f, window=10) == []
    assert detect_volume_steps(f.iloc[:15], window=10) == []  # too short to judge


# ---- storage -------------------------------------------------------------------------------------------------


@pytest.fixture()
def store(tmp_path):
    return CorporateActionStore(Database(tmp_path / "algo.db"))


def test_migration_creates_the_table_and_store_roundtrips(store):
    a = store.add("tatasteel", "2022-07-28", "split", 10.0, "10:1 split")
    assert a["symbol"] == "TATASTEEL" and a["factor"] == 10.0 and a["id"]
    assert store.list(symbol="TATASTEEL")[0]["ex_date"] == "2022-07-28"
    assert store.actions_for("TATASTEEL") == [{"ex_date": "2022-07-28", "factor": 10.0}]
    assert store.actions_for("OTHER") == []
    store.delete(a["id"])
    assert store.list() == []


def test_store_validates_and_rejects_duplicates(store):
    for args in [("", "2022-07-28", "split", 10.0), ("X", "28-07-2022", "split", 10.0), ("X", "2022-07-28", "merger", 10.0),
                 ("X", "2022-07-28", "split", 1.0), ("X", "2022-07-28", "split", 0.0)]:
        with pytest.raises(AppError) as e:
            store.add(*args)
        assert e.value.error_code == "INVALID_PARAMS"
    store.add("X", "2022-07-28", "split", 10.0)
    with pytest.raises(AppError) as dup:
        store.add("X", "2022-07-28", "split", 5.0)
    assert dup.value.http_status == 409
    with pytest.raises(AppError) as nf:
        store.delete("ca-nope")
    assert nf.value.http_status == 404
