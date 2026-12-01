"""M15 — SER-01..04 over HTTP, and alt-data inside the paper/live loop."""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import requests
from test_research_api import srv  # noqa: F401

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.execution.feed import FakeQuoteFeed
from algo_dashboard.execution.journal import TradeJournal
from algo_dashboard.execution.notify import Notifier
from algo_dashboard.execution.paper import PaperBroker
from algo_dashboard.execution.runner import LoopConfig, TradingLoop
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import Instrument, Segment

CSV = "date,value\n2025-03-03,-1200.5\n2025-03-04,850\n"


def test_series_crud_over_http(srv):  # noqa: F811
    base = f"{srv.base}/api/v1/data-series"
    put = requests.put(f"{base}/fii_net", json={"csv": CSV}, timeout=10)
    assert put.status_code == 200 and put.json()["rows"] == 2 and put.json()["last"] == "2025-03-04"
    items = requests.get(base, timeout=10).json()["items"]
    assert [i["name"] for i in items] == ["fii_net"] and items[0]["rows"] == 2
    assert requests.put(f"{base}/Bad Name", json={"csv": CSV}, timeout=10).status_code in (400, 404)
    assert requests.put(f"{base}/x", json={"csv": "date,value\nnope,1\n"}, timeout=10).status_code == 400
    assert requests.delete(f"{base}/fii_net", timeout=10).status_code == 204
    assert requests.delete(f"{base}/fii_net", timeout=10).status_code == 404


def test_inbox_import_over_http(srv):  # noqa: F811
    from algo_dashboard.config import Settings

    inbox = Settings.load().data_dir / "series_inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / "dii_net.csv").write_text(CSV)
    (inbox / "broken.csv").write_text("nope")
    out = requests.post(f"{srv.base}/api/v1/data-series/inbox/import", timeout=10).json()
    assert [i["name"] for i in out["imported"]] == ["dii_net"] and out["failed"][0]["file"] == "broken.csv"
    assert [i["name"] for i in requests.get(f"{srv.base}/api/v1/data-series", timeout=10).json()["items"]] == ["dii_net"]


# ---- the live/paper loop -------------------------------------------------------------------------------------------------


class _Idle(Strategy):
    name = "idle"

    def on_bar(self, ctx):
        return []


def _loop(tmp_path, loader, day):
    inst = Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)
    return TradingLoop(
        strategy=_Idle(), broker=PaperBroker(starting_capital=50_000, cost_model=CostModel(slippage_pct=0.0)),
        feed=FakeQuoteFeed({"TEST": 100.0}), instruments={"TEST": inst},
        config=LoopConfig(strategy_name="t", mode="paper", poll_seconds=0, max_iterations=1, series=["flows"]),
        cost_model=CostModel(slippage_pct=0.0), starting_capital=50_000, journal=TradeJournal(tmp_path / "j"), notifier=Notifier(),
        clock=lambda: day[0], series_loader=loader,
    )


def test_the_loop_exposes_series_point_in_time_and_reloads_each_new_day(tmp_path):
    calls = []

    def loader(names):
        calls.append(names)
        vals = {"2025-03-03": 1.0, "2025-03-04": 2.0} if len(calls) == 1 else {"2025-03-03": 1.0, "2025-03-04": 2.0, "2025-03-05": 3.0}
        return {"flows": pd.Series(list(vals.values()), index=pd.to_datetime(list(vals)))}

    day = [pd.Timestamp("2025-03-05 10:00", tz="Asia/Kolkata")]
    loop = _loop(tmp_path, loader, day)
    loop._refresh_series(day[0])
    assert calls == [["flows"]]
    ctx = loop._context(day[0])
    assert list(ctx.series("flows")) == [1.0, 2.0]       # today's (the 5th) is not visible yet even if it is in the store
    loop._refresh_series(day[0])
    assert len(calls) == 1                                # same day: no reload
    day[0] = pd.Timestamp("2025-03-06 10:00", tz="Asia/Kolkata")
    loop._refresh_series(day[0])
    assert len(calls) == 2 and loop._context(day[0]).series_last("flows") == 3.0


def test_a_failing_reload_keeps_yesterdays_data_instead_of_dropping_it(tmp_path):
    state = {"n": 0}

    def loader(names):
        state["n"] += 1
        if state["n"] > 1:
            raise RuntimeError("db busy")
        return {"flows": pd.Series([5.0], index=pd.to_datetime(["2025-03-03"]))}

    day = [pd.Timestamp("2025-03-05 10:00", tz="Asia/Kolkata")]
    loop = _loop(tmp_path, loader, day)
    loop._refresh_series(day[0])
    day[0] = pd.Timestamp("2025-03-06 10:00", tz="Asia/Kolkata")
    loop._refresh_series(day[0])  # must not raise
    assert loop._context(day[0]).series_last("flows") == 5.0
    assert datetime(2025, 3, 6).day == 6
