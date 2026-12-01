"""CR-07 regression tests: warmup bar duplication and live volume accounting."""

import pandas as pd

from algo_dashboard.execution.feed import DhanQuoteFeed, FakeQuoteFeed
from algo_dashboard.execution.journal import TradeJournal
from algo_dashboard.execution.notify import Notifier
from algo_dashboard.execution.paper import PaperBroker
from algo_dashboard.execution.runner import LiveBarBuilder, LoopConfig, TradingLoop
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import Instrument, Segment


class Noop(Strategy):
    name = "noop"

    def on_bar(self, ctx):
        return []


class FakeDhan:
    """Serves canned marketfeed/intraday responses and records calls."""

    def __init__(self, quotes=None):
        self.quotes = quotes or {}
        self.intraday_calls = []

    def quote(self, request):
        return {"status": "success", "data": self.quotes}

    def ltp(self, request):
        return {"status": "success", "data": self.quotes}

    def intraday_minute(self, **kw):
        self.intraday_calls.append(kw)
        return pd.DataFrame(
            {"open": [100.0], "high": [101.0], "low": [99.0], "close": [100.5], "volume": [10]},
            index=pd.DatetimeIndex(["2024-06-03 09:15"]),
        )


def _instruments() -> dict[str, Instrument]:
    return {"NIFTY": Instrument("49081", "NIFTY", Segment.NSE_FNO, "FUTIDX", lot_size=75, margin_pct=0.12)}


def _warmup_frame(n: int = 10) -> pd.DataFrame:
    idx = pd.date_range("2024-06-03 09:15", periods=n, freq="5min")
    return pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 1000.0}, index=idx
    )


# ---- warmup must not duplicate bars ----------------------------------------

def test_warmup_history_not_duplicated_on_run_once():
    frame = _warmup_frame(10)
    feed = FakeQuoteFeed({"NIFTY": 100.5}, {"NIFTY": frame})
    loop = TradingLoop(
        strategy=Noop(),
        broker=PaperBroker(starting_capital=300_000),
        feed=feed,
        instruments=_instruments(),
        config=LoopConfig(strategy_name="noop", mode="paper", max_iterations=1, poll_seconds=0),
        journal=TradeJournal("/tmp/cr07-test-journal"),
        notifier=Notifier(),
    )
    loop.warmup()
    assert len(loop.history["NIFTY"]) == 10

    # CR-07 pre-fix: drain() replayed frame.iloc[:-1] -> 19 rows with duplicates
    loop.run_once(pd.Timestamp("2024-06-03 09:20:00"))
    hist = loop.history["NIFTY"]
    assert hist.index.is_unique, "warmup bars were duplicated"
    assert len(hist) >= 10  # 10 warmup (+ possibly 1 completed live bar)


def test_append_bar_overwrites_in_progress_warmup_bar():
    frame = _warmup_frame(3)  # 09:15, 09:20, 09:25
    feed = FakeQuoteFeed({"NIFTY": 100.5}, {"NIFTY": frame})
    loop = TradingLoop(
        strategy=Noop(),
        broker=PaperBroker(starting_capital=300_000),
        feed=feed,
        instruments=_instruments(),
        config=LoopConfig(strategy_name="noop", mode="paper", max_iterations=1, poll_seconds=0),
        journal=TradeJournal("/tmp/cr07-test-journal-2"),
        notifier=Notifier(),
    )
    loop.warmup()
    # simulate live rebuild of the 09:25 slot (same timestamp as warmup's last bar)
    rebuilt = pd.Series({"open": 99.0, "high": 102.0, "low": 98.0, "close": 101.0, "volume": 42.0},
                        name=pd.Timestamp("2024-06-03 09:25"))
    loop._append_bar("NIFTY", rebuilt)
    hist = loop.history["NIFTY"]
    assert hist.index.is_unique
    assert len(hist) == 3
    assert float(hist.loc[pd.Timestamp("2024-06-03 09:25"), "close"]) == 101.0  # live version wins


# ---- volume: deltas accumulate per bar, not cumulative day volume ----------

def test_bar_builder_accumulates_volume_deltas():
    builder = LiveBarBuilder(interval_min=5)
    t0 = pd.Timestamp("2024-06-03 09:15")
    builder.update("NIFTY", t0, 100.0, volume_delta=5.0)
    builder.update("NIFTY", t0 + pd.Timedelta(minutes=1), 100.5, volume_delta=5.0)
    builder.update("NIFTY", t0 + pd.Timedelta(minutes=2), 100.2, volume_delta=10.0)
    builder.update("NIFTY", t0 + pd.Timedelta(minutes=5), 101.0, volume_delta=1.0)  # next slot
    completed = builder.drain()
    assert len(completed) == 1
    _, bar = completed[0]
    assert bar["volume"] == 20.0  # 5 + 5 + 10, not max(cumulative)


def test_dhan_quote_feed_returns_volume_deltas():
    fake = FakeDhan(quotes={"NSE_FNO": {"49081": {"last_price": 22000.0, "volume": 1000.0}}})
    feed = DhanQuoteFeed(fake, _instruments())
    q1 = feed.fetch(["NIFTY"])["NIFTY"]
    assert q1.volume == 0.0  # first poll is a baseline (delta unknown)

    fake.quotes = {"NSE_FNO": {"49081": {"last_price": 22001.0, "volume": 1500.0}}}
    q2 = feed.fetch(["NIFTY"])["NIFTY"]
    assert q2.volume == 500.0  # 1500 cumulative - 1000 previous

    fake.quotes = {"NSE_FNO": {"49081": {"last_price": 22001.0, "volume": 1200.0}}}  # counter reset
    q3 = feed.fetch(["NIFTY"])["NIFTY"]
    assert q3.volume == 0.0  # never negative


# ---- history must carry the instrument type (FUTIDX, not EQUITY) -----------

def test_dhan_history_passes_instrument_type():
    fake = FakeDhan()
    feed = DhanQuoteFeed(fake, _instruments())
    feed.history("NIFTY", 5, "2024-06-01", "2024-06-03")
    call = fake.intraday_calls[0]
    assert call["instrument"] == "FUTIDX"
    assert call["security_id"] == "49081"
    assert call["exchange_segment"] == "NSE_FNO"


def test_quote_volume_none_when_absent():
    fake = FakeDhan(quotes={"NSE_FNO": {"49081": {"last_price": 22000.0}}})  # no volume key
    feed = DhanQuoteFeed(fake, _instruments())
    q = feed.fetch(["NIFTY"])["NIFTY"]
    assert q.volume is None


def test_dhan_quote_feed_accepts_uppercase_ltp_key():
    fake = FakeDhan(quotes={"NSE_FNO": {"49081": {"LTP": 22123.5}}})
    feed = DhanQuoteFeed(fake, _instruments())
    q = feed.fetch(["NIFTY"])["NIFTY"]
    assert q.ltp == 22123.5
