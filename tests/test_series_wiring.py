"""M15 — alt-data series through a backtest: request, point-in-time ctx access, hashing, errors."""

from __future__ import annotations

import pytest
from pydantic import BaseModel
from test_research_service import BASE, env  # noqa: F401

from algo_dashboard.config import Settings
from algo_dashboard.data.series import SeriesStore
from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.services import backtest as bt
from algo_dashboard.strategies import Strategy, registry

SEEN: list[tuple[str, float | None]] = []


class _P(BaseModel):
    pass


class FlowReader(Strategy):
    name = "flow-reader"
    version = "1.0.0"
    summary = "records the latest FII number it is allowed to see on each new day"
    params_model = _P

    def __init__(self):
        self.last_day = None

    def on_bar(self, ctx):
        day = str(ctx.now.date())
        if day != self.last_day:
            self.last_day = day
            SEEN.append((day, ctx.series_last("fii_net")))
        return []


@pytest.fixture()
def flows(env):  # noqa: F811
    registry.unregister("flow-reader")
    registry.register("flow-reader", FlowReader)
    SEEN.clear()
    settings = Settings.load()
    store = SeriesStore(Database(settings.data_dir / "algo.db"))
    store.import_csv("fii_net", "date,value\n2024-01-02,10\n2024-01-03,20\n2024-01-04,30\n2024-01-05,40\n2024-01-08,50\n")
    yield settings, store
    registry.unregister("flow-reader")
    SEEN.clear()


def _body(**over):
    return {**BASE, "strategy_id": "flow-reader", "params": {}, "to": "2024-01-31", "series": ["fii_net"], **over}


def test_request_normalises_and_validates_series_names():
    assert bt.validate_request(_body())["series"] == ["fii_net"]
    assert bt.validate_request({**_body(), "series": None})["series"] == []
    assert bt.validate_request(_body(series=["b", "a", "a"]))["series"] == ["a", "b"]  # de-duplicated, ordered (stable hash)
    for bad in (["Has Space"], ["../x"], "fii_net", [""], [f"s{i}" for i in range(25)]):
        with pytest.raises(AppError) as e:
            bt.validate_request(_body(series=bad))
        assert e.value.error_code == "INVALID_PARAMS"


def test_a_strategy_sees_only_yesterdays_and_older_numbers(flows):
    bt.run_backtest(lambda *_: None, _body(run_id="bt-s1"))
    seen = dict(SEEN)
    assert seen["2024-01-02"] is None            # nothing is known before the first published day
    assert seen["2024-01-03"] == 10.0            # the 2nd's number is usable on the 3rd, not on the 2nd
    assert seen["2024-01-04"] == 20.0
    assert seen["2024-01-08"] == 40.0            # the 5th was the last published trading day before Monday the 8th
    assert seen["2024-01-09"] == 50.0


def test_changing_the_series_changes_the_data_hash_so_runs_stay_reproducible(flows):
    _settings, store = flows
    a = bt.run_backtest(lambda *_: None, _body(run_id="bt-s2"))
    same = bt.run_backtest(lambda *_: None, _body(run_id="bt-s3"))
    assert a["data_version_hash"] == same["data_version_hash"]
    store.import_csv("fii_net", "date,value\n2024-01-03,21\n")  # one revised number
    b = bt.run_backtest(lambda *_: None, _body(run_id="bt-s4"))
    assert b["data_version_hash"] != a["data_version_hash"]


def test_an_unknown_series_fails_before_running(flows):
    with pytest.raises(AppError) as e:
        bt.run_backtest(lambda *_: None, _body(run_id="bt-s6", series=["ghost"]))
    assert e.value.error_code == "PRECONDITION_FAILED" and "ghost" in str(e.value)


def test_requesting_a_series_the_strategy_did_not_ask_for_is_a_loud_error(flows):
    class Typo(FlowReader):
        name = "flow-typo"

        def on_bar(self, ctx):
            ctx.series("fii_nett")  # typo
            return []

    registry.unregister("flow-typo")
    registry.register("flow-typo", Typo)
    try:
        with pytest.raises(KeyError, match="not requested"):
            bt.run_backtest(lambda *_: None, _body(run_id="bt-s7", strategy_id="flow-typo"))
    finally:
        registry.unregister("flow-typo")
