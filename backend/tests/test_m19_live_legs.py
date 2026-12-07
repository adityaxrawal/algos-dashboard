"""M19 / QS-STR-06 in paper and live: a leg group is all-or-none. Every leg is checked before any is sent, BUY legs go
first, and a leg that is refused or does not fill within the order wait is cancelled and the filled legs are unwound."""

from __future__ import annotations

from datetime import datetime

import pandas as pd
from test_dhan_broker import FakeDhan, _nifty

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.execution.broker import OrderResult
from algo_dashboard.execution.dhan_live import DhanBroker
from algo_dashboard.execution.feed import FakeQuoteFeed
from algo_dashboard.execution.journal import TradeJournal
from algo_dashboard.execution.notify import Notifier
from algo_dashboard.execution.paper import PaperBroker
from algo_dashboard.execution.runner import LoopConfig, TradingLoop
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.types import Instrument, OrderIntent, ProductType, Segment, Side

T = pd.Timestamp("2025-03-18 10:00", tz="Asia/Kolkata")
INSTS = {s: Instrument(str(i), s, Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0) for i, s in enumerate(("AAA", "BBB", "CCC"), 1)}


class _Idle(Strategy):
    name = "idle"

    def on_bar(self, ctx):
        return []


class _Notes(Notifier):
    def __init__(self):
        super().__init__()
        self.sent: list[str] = []

    def send(self, text, *a, **k):
        self.sent.append(text)

    def rejection(self, *a, **k):
        self.sent.append("rejection: " + " ".join(str(x) for x in a))

    def fill(self, *a, **k):
        pass


class _Scripted(PaperBroker):
    """Paper broker that refuses or leaves pending chosen symbols and records every placement."""

    def __init__(self, refuse=(), pend=(), cancel_ok=True, **kw):
        super().__init__(starting_capital=1_000_000, cost_model=CostModel(slippage_pct=0.0), **kw)
        self.refuse, self.pend, self.cancel_ok, self.placed, self.cancelled = set(refuse), set(pend), cancel_ok, [], []

    def place(self, intent, instrument, ref_price, timeout_s=None):
        self.placed.append((intent.side.value, intent.symbol, intent.quantity, dict(intent.meta or {})))
        if intent.symbol in self.refuse:
            return OrderResult(False, "", "exchange rejected")
        if intent.symbol in self.pend:
            return OrderResult(True, f"oid-{intent.symbol}", "submitted, fill pending")
        return super().place(intent, instrument, ref_price, timeout_s)

    def cancel(self, order_id):
        self.cancelled.append(order_id)
        return self.cancel_ok


def _loop(tmp_path, broker, mode="paper", capital=1_000_000):
    notes = _Notes()
    loop = TradingLoop(
        strategy=_Idle(), broker=broker, feed=FakeQuoteFeed({s: 100.0 for s in INSTS}), instruments=INSTS,
        config=LoopConfig(strategy_name="t", mode=mode, poll_seconds=0, max_iterations=1), cost_model=CostModel(slippage_pct=0.0),
        starting_capital=capital, journal=TradeJournal(tmp_path / "j"), notifier=notes, clock=lambda: datetime(2025, 3, 18, 10, 0),
    )
    loop.prices.update({s: 100.0 for s in INSTS})
    return loop, notes


def _leg(sym, side, qty=10, group="g1"):
    return OrderIntent(sym, side, qty, product=ProductType.INTRADAY, tag=f"{group}-{sym}", reason="legs", meta={"leg_group": group})


def test_buy_legs_go_first_and_all_fill(tmp_path):
    broker = _Scripted()
    loop, notes = _loop(tmp_path, broker)
    loop.portfolio.apply("CCC", Side.BUY, 10, 100.0, 0.0, 1.0, "seed", T)  # so the SELL leg closes a position
    loop._execute_group("g1", [_leg("CCC", Side.SELL), _leg("AAA", Side.BUY)], T)
    assert [(p[0], p[1]) for p in broker.placed] == [("BUY", "AAA"), ("SELL", "CCC")]
    assert loop._held("AAA") == 10 and loop._held("CCC") == 0 and notes.sent == []


def test_a_refused_second_leg_unwinds_the_first_at_market(tmp_path):
    broker = _Scripted(refuse={"BBB"})
    loop, notes = _loop(tmp_path, broker)
    loop._execute_group("g1", [_leg("AAA", Side.BUY), _leg("BBB", Side.BUY), _leg("CCC", Side.BUY)], T)
    assert [(p[0], p[1]) for p in broker.placed] == [("BUY", "AAA"), ("BUY", "BBB"), ("SELL", "AAA")]  # CCC never sent
    assert loop._held("AAA") == 0 and loop._held("CCC") == 0
    msg = [m for m in notes.sent if "leg group g1 failed" in m]
    assert msg and "BBB rejected" in msg[0] and "AAA filled" in msg[0] and "NOT FULLY UNWOUND" not in msg[0]


def test_a_leg_left_pending_is_cancelled_and_the_filled_legs_unwound(tmp_path):
    broker = _Scripted(pend={"BBB"})
    loop, notes = _loop(tmp_path, broker)
    loop._execute_group("g1", [_leg("AAA", Side.BUY), _leg("BBB", Side.BUY)], T)
    assert broker.cancelled == ["oid-BBB"] and not loop._pending_orders
    assert loop._held("AAA") == 0 and "STILL WORKING" not in notes.sent[-1]


def test_a_pending_leg_that_cannot_be_cancelled_is_reported_loudly(tmp_path):
    broker = _Scripted(pend={"BBB"}, cancel_ok=False)
    loop, notes = _loop(tmp_path, broker)
    loop._execute_group("g1", [_leg("AAA", Side.BUY), _leg("BBB", Side.BUY)], T)
    assert "oid-BBB" in loop._pending_orders  # still tracked, never forgotten
    assert "STILL WORKING" in notes.sent[-1] and "NOT FULLY UNWOUND" in notes.sent[-1]


def test_a_group_that_fails_the_precheck_sends_nothing(tmp_path):
    broker = _Scripted()
    loop, notes = _loop(tmp_path, broker, capital=1_500)  # 2 x 10 x 100 = 2,000 needed
    loop._execute_group("g1", [_leg("AAA", Side.BUY), _leg("BBB", Side.BUY)], T)
    assert broker.placed == []
    assert any("leg group g1" in m and "capital" in m for m in notes.sent)


def test_a_working_order_on_any_leg_refuses_the_group(tmp_path):
    broker = _Scripted()
    loop, _ = _loop(tmp_path, broker)
    loop._pending_orders["x"] = {"intent": OrderIntent("BBB", Side.BUY, 1), "ts": T}
    loop._execute_group("g1", [_leg("AAA", Side.BUY), _leg("BBB", Side.BUY)], T)
    assert broker.placed == []


def test_live_asks_the_broker_for_the_baskets_margin_and_marks_legs_prechecked(tmp_path):
    class _Live(_Scripted):
        def __init__(self, verdict=None):
            super().__init__()
            self.verdict, self.checked = verdict, []

        def group_margin_check(self, legs, instruments, prices):
            self.checked.append([leg.symbol for leg in legs])
            return self.verdict

    ok = _Live()
    loop, _ = _loop(tmp_path, ok, mode="live")
    loop._execute_group("g1", [_leg("AAA", Side.BUY), _leg("BBB", Side.BUY)], T)
    assert ok.checked == [["AAA", "BBB"]] and all(p[3].get("margin_prechecked") for p in ok.placed)
    refused = _Live(verdict="Insufficient margin for the group")
    loop2, notes = _loop(tmp_path / "b", refused, mode="live")
    loop2._execute_group("g1", [_leg("AAA", Side.BUY), _leg("BBB", Side.BUY)], T)
    assert refused.placed == [] and any("Insufficient margin" in m for m in notes.sent)


def test_paper_loop_dispatches_groups_and_singles_in_strategy_order(tmp_path):
    broker = _Scripted()
    loop, _ = _loop(tmp_path, broker)
    loop.portfolio.apply("BBB", Side.BUY, 10, 100.0, 0.0, 1.0, "seed", T)
    loop._dispatch([OrderIntent("CCC", Side.BUY, 1), _leg("BBB", Side.SELL), _leg("AAA", Side.BUY)], T)
    assert [(p[0], p[1]) for p in broker.placed] == [("BUY", "CCC"), ("BUY", "AAA"), ("SELL", "BBB")]



def test_dispatch_strips_a_strategy_set_margin_prechecked_flag(tmp_path):
    """Only the loop may mark an order prechecked (after the basket check); a strategy setting it must not skip Dhan's gate."""
    broker = _Scripted()
    loop, _ = _loop(tmp_path, broker, mode="live")
    loop._dispatch([OrderIntent("CCC", Side.BUY, 1, meta={"margin_prechecked": True, "note": "kept"})], T)
    assert broker.placed and broker.placed[0][3] == {"note": "kept"}

# ---- DhanBroker.group_margin_check against Dhan's multi-order margin ---------------------------------------------------


class _Margin:
    def __init__(self, need, available, error=None):
        self.need, self.available, self.error, self.scrips = need, available, error, None

    def margin_calculator_multi(self, scrips, include_position=True):
        if self.error:
            raise self.error
        self.scrips = scrips
        return self.need

    def fund_limits(self):
        return {"availabelBalance": self.available}


def _dhan(margin):
    return DhanBroker("c", "t", _client=FakeDhan(), margin_client=margin, instruments={"NIFTY": _nifty()}, fill_timeout_s=0.1, fill_poll_s=0.0)


def test_dhan_group_margin_check_sends_the_whole_basket_and_compares_with_available_funds():
    legs = [OrderIntent("NIFTY", Side.BUY, 75, product=ProductType.INTRADAY), OrderIntent("NIFTY", Side.SELL, 75, product=ProductType.INTRADAY)]
    m = _Margin(need=40_000, available=50_000)
    assert _dhan(m).group_margin_check(legs, {"NIFTY": _nifty()}, {"NIFTY": 120.0}) is None
    assert [x["transactionType"] for x in m.scrips] == ["BUY", "SELL"] and m.scrips[0]["exchangeSegment"] == "NSE_FNO"
    short = _dhan(_Margin(need=60_000, available=50_000)).group_margin_check(legs, {"NIFTY": _nifty()}, {"NIFTY": 120.0})
    assert short and "60,000" in short and "50,000" in short
    down = _dhan(_Margin(0, 0, error=ConnectionError("down"))).group_margin_check(legs, {"NIFTY": _nifty()}, {"NIFTY": 120.0})
    assert down and "unavailable" in down  # fail closed


def test_a_prechecked_leg_skips_the_per_order_margin_gate():
    class _Single:
        calls = 0

        def margin_calculator(self, **kw):
            _Single.calls += 1
            raise AssertionError("per-order gate must not run for a prechecked leg")

    broker = _dhan(_Single())
    leg = OrderIntent("NIFTY", Side.SELL, 75, product=ProductType.INTRADAY, meta={"margin_prechecked": True})
    assert broker._margin_gate(leg, _nifty(), 120.0, "NSE_FNO") is None and _Single.calls == 0


def test_group_margin_check_through_the_real_client_against_the_fake_dhan_server():
    from algo_dashboard.data.dhan_client import DhanClient
    from algo_dashboard.testing import FakeDhanServer

    legs = [OrderIntent("NIFTY", Side.BUY, 75, product=ProductType.INTRADAY), OrderIntent("NIFTY", Side.SELL, 75, product=ProductType.INTRADAY)]
    with FakeDhanServer() as srv:
        client = DhanClient("1000000001", "fake-jwt-token", srv.v2_url)
        hedged = client.margin_calculator_multi([
            {"securityId": "1", "exchangeSegment": "NSE_FNO", "transactionType": "BUY", "quantity": 75, "productType": "INTRADAY", "price": 50.0, "triggerPrice": 0},
            {"securityId": "2", "exchangeSegment": "NSE_FNO", "transactionType": "SELL", "quantity": 75, "productType": "INTRADAY", "price": 100.0, "triggerPrice": 0},
        ])
        naked = client.margin_calculator_multi([
            {"securityId": "2", "exchangeSegment": "NSE_FNO", "transactionType": "SELL", "quantity": 75, "productType": "INTRADAY", "price": 100.0, "triggerPrice": 0},
        ])
        assert naked == 900.0 and hedged == 75 * 50.0 + 900.0 * 0.3  # the fake gives the hedge a benefit
        assert _dhan(client).group_margin_check(legs, {"NIFTY": _nifty()}, {"NIFTY": 120.0}) is None  # fund limits read from the server
