"""M31.1: paper/live warm up from the local bar store; Dhan only tops up the latest days the store does not have.
The warm-up length is the plugin's `warmup_bars` (default: the loop's 90 days)."""

import pandas as pd
import pytest

from algo_dashboard.data.store import BarStore
from algo_dashboard.execution.journal import TradeJournal
from algo_dashboard.execution.notify import Notifier
from algo_dashboard.execution.paper import PaperBroker
from algo_dashboard.execution.runner import LoopConfig, TradingLoop
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import Instrument, Segment

NOW = pd.Timestamp("2026-12-09 15:30", tz="Asia/Kolkata")


class Long(Strategy):
    name = "long-warmup"
    warmup_bars = 250

    def on_bar(self, ctx):
        return []


class Plain(Strategy):
    name = "plain"

    def on_bar(self, ctx):
        return []


def _bars(start: str, end: str, freq: str = "B", close: float = 100.0) -> pd.DataFrame:
    idx = pd.date_range(start, end, freq=freq, tz="Asia/Kolkata")
    return pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close, "volume": 1000.0}, index=idx)


class RecordingFeed:
    def __init__(self, daily: pd.DataFrame | None = None, intraday: pd.DataFrame | None = None):
        self.daily, self.intraday = daily, intraday
        self.daily_calls: list[tuple[str, str]] = []
        self.intraday_calls: list[tuple[int, str, str]] = []

    def fetch(self, symbols):
        return {}

    def daily_history(self, symbol, from_date, to_date):
        self.daily_calls.append((from_date, to_date))
        f = self.daily if self.daily is not None else _bars("2000-01-03", "2000-01-03").iloc[:0]
        return f[(f.index.date >= pd.Timestamp(from_date).date()) & (f.index.date <= pd.Timestamp(to_date).date())]

    def history(self, symbol, interval_min, from_date, to_date):
        self.intraday_calls.append((interval_min, from_date, to_date))
        f = self.intraday if self.intraday is not None else _bars("2000-01-03", "2000-01-03").iloc[:0]
        return f[f.index.date >= pd.Timestamp(from_date).date()]


def _loop(strategy, feed, tmp_path, timeframe="daily", store=True):
    inst = {"NIFTY": Instrument("13", "NIFTY", Segment.IDX_I, "INDEX")}
    cfg = LoopConfig(strategy_name="w", mode="paper", timeframe=timeframe, max_iterations=1, poll_seconds=0,
                     store_root=str(tmp_path / "data") if store else None)
    return TradingLoop(strategy, PaperBroker(starting_capital=300_000), feed, inst, config=cfg,
                       journal=TradeJournal(tmp_path / "journal"), notifier=Notifier(), clock=lambda: NOW)


@pytest.fixture()
def stored(tmp_path):
    BarStore(tmp_path / "data").save("NIFTY", _bars("2025-06-02", "2026-12-07"), "daily")
    return tmp_path


def test_a_250_bar_warm_up_comes_from_the_store_and_dhan_only_tops_up(stored):
    feed = RecordingFeed(daily=_bars("2026-12-07", "2026-12-09", close=200.0))
    loop = _loop(Long(), feed, stored)
    loop.warmup()
    hist = loop.history["NIFTY"]
    assert len(hist) >= 250 and hist.index.is_unique and hist.index.is_monotonic_increasing
    assert hist.index[-1].date().isoformat() == "2026-12-09" and hist["close"].iloc[-1] == 200.0
    # one Dhan call, from the last stored day on: no stored day is fetched again except that last (maybe partial) one
    assert feed.daily_calls == [("2026-12-07", "2026-12-09")]


def test_without_warmup_bars_the_window_stays_90_days(stored):
    loop = _loop(Plain(), RecordingFeed(), stored)
    loop.warmup()
    first = loop.history["NIFTY"].index[0].date()
    assert pd.Timestamp("2026-09-10").date() <= first <= pd.Timestamp("2026-09-14").date()


def test_with_nothing_stored_dhan_serves_the_whole_window(tmp_path):
    feed = RecordingFeed(daily=_bars("2025-06-02", "2026-12-09"))
    loop = _loop(Long(), feed, tmp_path)
    loop.warmup()
    assert feed.daily_calls == [("2025-11-19", "2026-12-09")]  # 250 bars x 1.5 + 10 = 385 calendar days back
    assert len(loop.history["NIFTY"]) > 200


def test_a_loop_without_a_store_fetches_from_dhan_as_before(stored):
    feed = RecordingFeed(daily=_bars("2026-09-01", "2026-12-09"))
    _loop(Plain(), feed, stored, store=False).warmup()
    assert feed.daily_calls == [("2026-09-10", "2026-12-09")]


def test_intraday_warm_up_reads_stored_5m_bars_first(tmp_path):
    BarStore(tmp_path / "data").save("NIFTY", _bars("2026-12-01 09:15", "2026-12-08 15:25", freq="5min"), "5m")
    feed = RecordingFeed(intraday=_bars("2026-12-09 09:15", "2026-12-09 15:25", freq="5min", close=300.0))
    loop = _loop(Plain(), feed, tmp_path, timeframe="intraday")
    loop.warmup()
    hist = loop.history["NIFTY"]
    assert hist.index[0].date().isoformat() == "2026-12-01"  # the 10-day intraday window, all of it stored
    assert hist["close"].iloc[-1] == 300.0 and hist.index.is_unique
    assert [c[1] for c in feed.intraday_calls] == ["2026-12-08"]


def test_fut_trend_states_its_warm_up_from_its_ema():
    from algo_dashboard.strategies.fut_trend.strategy import FutTrend

    assert FutTrend(ema_n=200, atr_n=20).warmup_bars == 620
    assert FutTrend(ema_n=50).warmup_bars == 170
