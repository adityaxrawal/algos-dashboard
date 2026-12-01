"""M11a — daily volume is re-based for recorded corporate actions in backtests and research runs."""

from __future__ import annotations

import pytest
from pydantic import BaseModel
from test_research_service import BASE, env  # noqa: F401  (fixture strategy bars: GOLD daily, volume 100,000)

from algo_dashboard.config import Settings
from algo_dashboard.data.corporate_actions import CorporateActionStore
from algo_dashboard.db import Database
from algo_dashboard.services import backtest as bt
from algo_dashboard.services import research as rs
from algo_dashboard.strategies import Strategy, registry

SEEN: list[float] = []


class _P(BaseModel):
    pass


class VolumeProbe(Strategy):
    name = "vol-probe"
    version = "1.0.0"
    summary = "records the first daily volume it is shown"
    params_model = _P

    def on_bar(self, ctx):
        if not SEEN:
            sym = next(iter(ctx.history))
            SEEN.append(float(ctx.history[sym]["volume"].iloc[0]))
        return []


@pytest.fixture()
def probe(env):  # noqa: F811
    registry.unregister("vol-probe")
    registry.register("vol-probe", VolumeProbe)
    SEEN.clear()
    db = Database(Settings.load().data_dir / "algo.db")
    CorporateActionStore(db).add("GOLD", "2024-06-03", "split", 10.0)
    yield
    registry.unregister("vol-probe")
    SEEN.clear()


def _body(**over):
    return {**BASE, "strategy_id": "vol-probe", "params": {}, **over}


def test_request_defaults_to_adjusting_volume():
    assert bt.validate_request(_body())["adjust_volume"] is True
    assert bt.validate_request(_body(adjust_volume=False))["adjust_volume"] is False


def test_backtest_sees_rebased_daily_volume(probe):
    bt.run_backtest(lambda *_: None, _body(run_id="bt-v1"))
    assert SEEN == [1_000_000.0]  # 100,000 raw x 10 (first bar is before the 2024-06-03 ex-date)


def test_backtest_can_opt_out(probe):
    bt.run_backtest(lambda *_: None, _body(run_id="bt-v2", adjust_volume=False))
    assert SEEN == [100_000.0]


def test_adjustment_changes_the_config_hash():
    from algo_dashboard.backtest.repro import compute_config_hash

    a, b = bt.validate_request(_body()), bt.validate_request(_body(adjust_volume=False))
    assert compute_config_hash(a) != compute_config_hash(b)


def test_the_shared_loader_rebases_and_research_uses_it(probe):
    settings = Settings.load()
    data = bt.load_run_data(bt.validate_request(_body()), settings, Database(settings.data_dir / "algo.db"))
    assert float(data["GOLD"]["volume"].iloc[0]) == 1_000_000.0
    assert float(data["GOLD"]["volume"].iloc[-1]) == 100_000.0  # after the ex-date: untouched
    assert rs.bt.load_run_data is bt.load_run_data  # research runs go through the same function
