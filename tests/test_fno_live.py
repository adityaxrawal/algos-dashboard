"""M16 — F&O in paper/live: contracts from the Dhan master, the strategy-facing chain, short-option margin, expiry exits (no network)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.data.fno_reference import format_option_symbol
from algo_dashboard.errors import AppError
from algo_dashboard.execution.feed import FakeQuoteFeed
from algo_dashboard.execution.fno_live import (
    LiveChainManager,
    LiveFnoConfig,
    build_option_contracts,
    prepare_master,
    select_expiries,
)
from algo_dashboard.execution.journal import TradeJournal
from algo_dashboard.execution.notify import Notifier
from algo_dashboard.execution.paper import PaperBroker
from algo_dashboard.execution.runner import LoopConfig, TradingLoop
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import (
    Instrument,
    OrderIntent,
    OrderType,
    ProductType,
    Segment,
    Side,
)

TODAY = date(2026, 12, 2)
COLS = ["underlying_symbol", "instrument", "security_id", "lot_size", "sm_expiry_date", "strike_price", "option_type", "tick_size", "sm_freeze_qty"]
EXPIRIES = ["2026-12-08", "2026-12-15", "2026-12-29"]
STRIKES = [25400.0 + 100 * i for i in range(7)]  # 25400 .. 26000


def _master(extra=()):
    rows, sid = [], 50_000
    for exp in EXPIRIES:
        for k in STRIKES:
            for t in ("CE", "PE"):
                sid += 1
                rows.append(("NIFTY", "OPTIDX", sid, 65, exp, k, t, 0.05, 1756))
    rows.append(("NIFTY", "FUTIDX", 49081, 65, "2026-12-29", 0.0, "", 10.0, 1756))
    rows += list(extra)
    return pd.DataFrame(rows, columns=COLS)


def _cfg(**kw):
    base = {"underlyings": [{"symbol": "NIFTY", "security_id": "13", "kind": "index"}], "offsets": 2, "expiry_code": 1}
    return LiveFnoConfig.from_dict({**base, **kw})


def _sym(exp, k, t):
    return format_option_symbol("NIFTY", date.fromisoformat(exp), k, t)


# ---- discovery ---------------------------------------------------------------------------------------------------------------


def test_expiry_selection_weekly_monthly_and_past_dates_are_ignored():
    rows = prepare_master(_master())
    assert select_expiries(rows, "weekly", 2, TODAY) == [date(2026, 12, 8), date(2026, 12, 15)]
    assert select_expiries(rows, "monthly", 1, TODAY) == [date(2026, 12, 29)]
    assert select_expiries(rows, "weekly", 5, date(2026, 12, 9))[0] == date(2026, 12, 15)


def test_contracts_are_the_atm_window_with_dhan_attributes_and_backtest_symbols():
    rows = prepare_master(_master())
    got = build_option_contracts(rows, "NIFTY", [date(2026, 12, 8)], 25712.0, offsets=1, types=("CE", "PE"))
    assert sorted({i.expiry for i in got.values()}) == [date(2026, 12, 8)]
    strikes = sorted({float(s.split("-")[2]) for s in got})
    assert strikes == [25600.0, 25700.0, 25800.0]  # nearest to 25712 is 25700, +-1 strike
    inst = got[_sym("2026-12-08", 25700.0, "CE")]
    assert (inst.lot_size, inst.freeze_qty, inst.segment, inst.instrument_type, inst.underlying) == (65, 1756, Segment.NSE_FNO, "OPTIDX", "NIFTY")
    assert inst.margin_pct == 1.0 and inst.is_deriv and str(inst.security_id).isdigit()
    assert len(got) == 6


def test_a_bad_master_is_a_precondition_error():
    with pytest.raises(AppError) as e:
        prepare_master(pd.DataFrame({"x": [1]}))
    assert e.value.error_code == "PRECONDITION_FAILED"


def test_manager_waits_for_a_spot_then_adds_only_new_strikes_as_spot_moves():
    mgr = LiveChainManager(_cfg(), _master())
    assert mgr.refresh({}, TODAY) == ({}, [])  # no underlying price yet
    new, _ = mgr.refresh({"NIFTY": 25700.0}, TODAY)
    assert len(new) == 10  # 5 strikes x CE/PE, one expiry
    again, _ = mgr.refresh({"NIFTY": 25700.0}, TODAY)
    assert again == {}
    moved, _ = mgr.refresh({"NIFTY": 25900.0}, TODAY)  # window slides up: only the strikes not already tracked
    assert {float(s.split("-")[2]) for s in moved} == {26000.0}
    assert len(mgr.contracts) == 12


def test_expired_contracts_are_dropped_unless_held():
    mgr = LiveChainManager(_cfg(), _master())
    mgr.refresh({"NIFTY": 25700.0}, TODAY)
    held = _sym("2026-12-08", 25700.0, "CE")
    _, expired = mgr.refresh({"NIFTY": 25700.0}, date(2026, 12, 9), keep={held})
    assert held not in expired and held in mgr.contracts
    assert len(expired) == len([s for s in mgr.contracts if False]) + 9  # every other 8-Dec contract


def test_futures_are_added_when_enabled_with_futures_margin():
    mgr = LiveChainManager(_cfg(futures=True, options=False, futures_margin_pct=0.11), _master())
    new, _ = mgr.refresh({"NIFTY": 25700.0}, TODAY)
    assert list(new) == ["NIFTY-FUT-29DEC2026"] and new["NIFTY-FUT-29DEC2026"].margin_pct == 0.11


# ---- enrichment ---------------------------------------------------------------------------------------------------------------


class ChainFeed(FakeQuoteFeed):
    def __init__(self, prices, chains=None):
        super().__init__(prices)
        self.chains = chains or {}
        self.watched = []
        self.registered = {}
        self.now = pd.Timestamp("2026-12-02 09:20", tz="Asia/Kolkata")  # quotes carry the simulated time, not the wall clock

    def fetch(self, symbols):
        out = super().fetch(symbols)
        for q in out.values():
            q.ts = self.now
        return out


def test_bars_get_spot_always_and_oi_iv_when_the_chain_cache_has_the_strike():
    feed = ChainFeed({"NIFTY": 25700.0}, {"13|2026-12-08": {"spot": 25701.0, "strikes": {25700.0: {"CE": {"oi": 123000.0, "iv": 13.4}}}}})
    mgr = LiveChainManager(_cfg(), _master(), feed=feed)
    mgr.refresh({"NIFTY": 25700.0}, TODAY)
    assert feed.watched == [("13", "IDX_I", "2026-12-08")]  # the feed is told which chains to poll
    ce, pe = _sym("2026-12-08", 25700.0, "CE"), _sym("2026-12-08", 25700.0, "PE")
    assert mgr.enrich(ce, {"NIFTY": 25700.0}) == {"spot": 25700.0, "oi": 123000.0, "iv": 13.4}
    assert mgr.enrich(pe, {"NIFTY": 25700.0}) == {"spot": 25700.0}
    assert mgr.enrich("NIFTY", {"NIFTY": 25700.0}) == {}  # not a contract
    bar = pd.Series({"open": 1.0, "high": 2.0, "low": 1.0, "close": 2.0, "volume": 5.0}, name=pd.Timestamp("2026-12-02 09:25"))
    out = mgr.enrich_bar(ce, bar, {"NIFTY": 25700.0})
    assert out.name == bar.name and out["oi"] == 123000.0


# ---- the loop ----------------------------------------------------------------------------------------------------------------


def _loop(strategy, *, capital=2_000_000.0, cfg_kw=None, prices=None, tmp_path, now=datetime(2026, 12, 2, 9, 20)):
    mgr = LiveChainManager(_cfg(**(cfg_kw or {})), _master())
    contracts = {f: 0 for f in ()}
    px = {"NIFTY": 25700.0}
    for exp in EXPIRIES:
        for k in STRIKES:
            for t in ("CE", "PE"):
                px[_sym(exp, k, t)] = 100.0 if t == "CE" else 90.0
    px.update(prices or {})
    feed = ChainFeed(px)
    insts = {"NIFTY": Instrument("13", "NIFTY", Segment.IDX_I, "EQUITY")}
    broker = PaperBroker(starting_capital=capital, cost_model=CostModel(slippage_pct=0.0))
    loop = TradingLoop(strategy, broker, feed, insts, config=LoopConfig(strategy_name="fno", mode="paper", poll_seconds=0, square_off=datetime(2026, 1, 1, 15, 0).time()),
                       cost_model=CostModel(slippage_pct=0.0), starting_capital=capital, journal=TradeJournal(tmp_path / "j"), notifier=Notifier(),
                       chain=mgr, clock=lambda: pd.Timestamp(now))
    loop.risk.limits.allow_overnight = True  # what a deployment's `allow_overnight: true` sets
    loop.risk.limits.allow_short_options = mgr.cfg.allow_shorts  # what effective_limits derives from the deployment's fno block
    loop._feed_time = lambda ts: setattr(feed, "now", ts.tz_localize("Asia/Kolkata") if ts.tzinfo is None else ts)
    return loop, feed, broker, mgr, contracts


def _at(loop, ts):
    loop._feed_time(pd.Timestamp(ts))
    loop.run_once(pd.Timestamp(ts))


def _tick(loop, start=datetime(2026, 12, 2, 9, 20), n=4):
    for i in range(n):
        _at(loop, start + timedelta(minutes=5 * i))


class Spy(Strategy):
    name = "spy"

    def __init__(self):
        self.seen = []

    def on_bar(self, ctx):
        ce = ctx.contracts.atm("NIFTY", "CE") if ctx.contracts else None
        self.seen.append((ctx.contracts is not None, ce, ctx.contracts.nearest_expiry("NIFTY") if ctx.contracts else None, ctx.contracts.spot("NIFTY") if ctx.contracts else None))
        return []


def test_the_strategy_sees_the_same_chain_api_as_in_a_backtest(tmp_path):
    spy = Spy()
    loop, feed, _, mgr, _ = _loop(spy, tmp_path=tmp_path)
    _tick(loop)
    assert mgr.contracts and set(feed.registered) == set(mgr.contracts)  # the feed was told about every contract
    assert set(mgr.contracts) <= set(loop.instruments)
    has, ce, exp, spot = spy.seen[-1]
    assert has and ce == _sym("2026-12-08", 25700.0, "CE") and exp == date(2026, 12, 8) and spot == 25700.0


class SellPut(Strategy):
    name = "sell-put"

    def __init__(self, qty=65):
        self.qty, self.done = qty, False

    def on_bar(self, ctx):
        if self.done or not ctx.contracts:
            return []
        sym = ctx.contracts.atm("NIFTY", "PE")
        if sym is None:
            return []
        self.done = True
        return [OrderIntent(sym, Side.SELL, self.qty, OrderType.MARKET, product=ProductType.MARGIN, tag="t", reason="short put")]


def test_a_short_option_is_margined_on_the_underlying_not_the_premium(tmp_path):
    loop, _, broker, _, _ = _loop(SellPut(), tmp_path=tmp_path, capital=2_000_000.0)
    _tick(loop)
    sym = _sym("2026-12-08", 25700.0, "PE")
    assert broker.positions().get(sym) == -65
    # 15% of the 25,700 underlying x 65 qty ~ 250.6k locked, not the ~5.9k premium
    reserved = 2_000_000.0 - broker.cash
    assert 240_000 < reserved < 260_000
    assert loop._margin_rates()[sym] == pytest.approx(0.15 * 25700.0 / 90.0)


def test_too_little_capital_rejects_the_short_instead_of_pretending(tmp_path):
    loop, _, broker, _, _ = _loop(SellPut(), tmp_path=tmp_path, capital=100_000.0)
    _tick(loop)
    assert broker.positions() == {}


def test_shorts_can_be_switched_off(tmp_path):
    loop, _, broker, _, _ = _loop(SellPut(), tmp_path=tmp_path, cfg_kw={"allow_shorts": False})
    _tick(loop)
    assert broker.positions() == {}
    log = (tmp_path / "j")
    assert any("short options are disabled" in f.read_text() for f in log.rglob("*") if f.is_file())


class BuyCall(Strategy):
    name = "buy-call"

    def __init__(self):
        self.done = False

    def on_bar(self, ctx):
        if self.done or not ctx.contracts:
            return []
        sym = ctx.contracts.atm("NIFTY", "CE")
        if sym is None:
            return []
        self.done = True
        return [OrderIntent(sym, Side.BUY, 65, OrderType.MARKET, product=ProductType.MARGIN, tag="t", reason="long call")]


def test_a_long_option_costs_its_premium_and_is_closed_before_index_expiry(tmp_path):
    loop, _, broker, _, _ = _loop(BuyCall(), tmp_path=tmp_path, cfg_kw={"index_expiry_exit_days": 0})
    _tick(loop)
    sym = _sym("2026-12-08", 25700.0, "CE")
    assert broker.positions().get(sym) == 65 and 2_000_000.0 - broker.cash == pytest.approx(65 * 100.0, rel=0.02)
    # expiry day, before the square-off time: still held
    _at(loop, "2026-12-08 10:00")
    assert broker.positions().get(sym) == 65
    # expiry day at/after the square-off time: closed before the exchange settles it
    _at(loop, "2026-12-08 15:05")
    assert broker.positions().get(sym) in (None, 0)


def test_no_chain_means_no_contracts_and_nothing_changes(tmp_path):
    inst = Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY")
    loop = TradingLoop(Spy(), PaperBroker(starting_capital=50_000), FakeQuoteFeed({"TEST": 100.0}), {"TEST": inst},
                       config=LoopConfig(strategy_name="x", poll_seconds=0), journal=TradeJournal(tmp_path / "j"), notifier=Notifier())
    assert loop._context(pd.Timestamp("2026-12-02 09:20")).contracts is None
