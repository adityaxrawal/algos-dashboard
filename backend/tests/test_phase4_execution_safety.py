"""Phase 4 execution safety tests: OrderFSM, DhanBroker v2.6 via FakeDhanServer,
protective stops + SL-L escalation, RiskManager caps, crash recovery, and 3-layer kill switch."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from algo_dashboard.backtest.costs import CostModel
from algo_dashboard.data.dhan_client import DhanClient
from algo_dashboard.execution.broker import OrderResult
from algo_dashboard.execution.dhan_live import DhanBroker, slice_by_freeze_qty
from algo_dashboard.execution.feed import FakeQuoteFeed
from algo_dashboard.execution.journal import TradeJournal
from algo_dashboard.execution.killswitch import KillSwitchCoordinator
from algo_dashboard.execution.notify import Notifier
from algo_dashboard.execution.order_fsm import (
    InvalidOrderTransition,
    OrderState,
    OrderStateMachine,
    make_correlation_id,
)
from algo_dashboard.execution.paper import PaperBroker
from algo_dashboard.execution.protective_stops import (
    ProtectiveStopConfig,
    ProtectiveStopManager,
    compute_option_stop_limit,
)
from algo_dashboard.execution.risk import RiskLimits, RiskManager
from algo_dashboard.execution.runner import LoopConfig, TradingLoop
from algo_dashboard.strategies.base import Strategy
from algo_dashboard.testing.fake_dhan import FakeDhanServer
from algo_dashboard.types import (
    Instrument,
    OrderIntent,
    OrderType,
    ProductType,
    Segment,
    Side,
)


def test_order_fsm_lifecycle_duplicate_and_illegal_transitions():
    cid = make_correlation_id("run-abc1234567890", 7, tag="s1-long-extra-chars")
    assert len(cid) <= 30

    fsm = OrderStateMachine("run1")
    rec = fsm.create(
        symbol="NIFTY",
        side="BUY",
        quantity=130,
        order_type="MARKET",
        product="INTRADAY",
    )
    assert rec.state == OrderState.INTENT
    with pytest.raises(InvalidOrderTransition):
        fsm.transition(rec.order_uid, OrderState.FILLED)

    fsm.transition(rec.order_uid, OrderState.RISK_APPROVED)
    fsm.transition(rec.order_uid, OrderState.SUBMITTED)
    _, d0 = fsm.apply_dhan_update(rec.order_uid, "TRANSIT", broker_order_id="ORD-1")
    assert d0 == 0 and rec.state == OrderState.ACKED

    _, d1 = fsm.apply_dhan_update(rec.order_uid, "PART_TRADED", filled_qty=65, avg_price=24000.0)
    assert d1 == 65 and rec.remaining_qty == 65
    # Duplicate PART_TRADED notification must yield zero delta
    _, d_dup = fsm.apply_dhan_update(rec.order_uid, "PART_TRADED", filled_qty=65)
    assert d_dup == 0

    _, d2 = fsm.apply_dhan_update(rec.order_uid, "TRADED", filled_qty=130, avg_price=24005.0)
    assert d2 == 65 and rec.is_terminal and rec.state == OrderState.FILLED

    fsm2 = OrderStateMachine("run1")
    fsm2.load_state(fsm.dump_state())
    assert fsm2.find_by_broker_id("ORD-1").filled_qty == 130


def test_dhan_broker_http_fake_server_and_slice_freeze_qty():
    assert slice_by_freeze_qty(2600, 1800, lot_size=65) == [1755, 845]

    with FakeDhanServer() as srv:
        client = DhanClient("1000000001", "fake-jwt-token", base_url=srv.v2_url)
        inst = Instrument("49081", "NIFTY", Segment.NSE_FNO, "FUTIDX", lot_size=65, margin_pct=0.12)
        broker = DhanBroker.from_dhan_client(
            client, fill_timeout_s=0.2, fill_poll_s=0.0, instruments={"NIFTY": inst}
        )
        res = broker.place(
            OrderIntent("NIFTY", Side.BUY, 65, OrderType.MARKET, product=ProductType.INTRADAY, tag="cid-buy-1"),
            inst,
            ref_price=24000.0,
        )
        assert res.ok and res.fill is not None
        assert res.fill.quantity == 65
        assert broker.positions() == {"NIFTY": 65}

        # Layer 2 & 3 kill switch against FakeDhanServer
        coord = KillSwitchCoordinator()
        with pytest.raises(PermissionError):
            coord.trigger_layer3(client, confirmed=False)
        with pytest.raises(RuntimeError):
            coord.trigger_layer3(client, confirmed=True, verify_flat=True)  # still has open position

        l2 = coord.trigger_layer2(dhan_client=client, ack_timeout_s=0.0)
        assert l2["positions_closed"] is True
        assert broker.positions() == {}

        l3 = coord.trigger_layer3(client, confirmed=True, verify_flat=True)
        assert l3["activated"] is True
        assert client.kill_switch_status().killSwitchStatus == "ACTIVE"


def test_idempotent_retry_on_timeout_and_option_slm_rejection():
    class _TimeoutThenReconcileClient:
        def __init__(self):
            self.calls = 0

        def place_order(self, **kwargs):
            self.calls += 1
            raise TimeoutError("simulated read timeout")

        def get_order_by_correlationID(self, cid):
            return {
                "status": "success",
                "data": {"orderId": "REC-99", "orderStatus": "TRADED", "tradedPrice": 24100.0, "tradedQuantity": 65},
            }

        def get_order_by_id(self, oid):
            return {
                "status": "success",
                "data": {"orderId": oid, "orderStatus": "TRADED", "tradedPrice": 24100.0, "tradedQuantity": 65},
            }

    fut = Instrument("49081", "NIFTYFUT", Segment.NSE_FNO, "FUTIDX", lot_size=65, margin_pct=0.12)
    broker = DhanBroker("c", "t", fill_timeout_s=0.1, fill_poll_s=0.0, _client=_TimeoutThenReconcileClient())
    res = broker.place(
        OrderIntent("NIFTYFUT", Side.BUY, 65, OrderType.MARKET, tag="cid-rec-1"),
        fut,
        ref_price=24100.0,
    )
    assert res.ok and res.order_id == "REC-99" and res.fill is not None

    # SL-M banned on NSE options
    opt = Instrument("55555", "NIFTY24000CE", Segment.NSE_FNO, "OPTIDX", lot_size=65, margin_pct=1.0, tick_size=0.05)
    bad_slm = broker.place(
        OrderIntent("NIFTY24000CE", Side.SELL, 65, OrderType.STOP_MARKET, stop_price=100.0),
        opt,
        ref_price=120.0,
    )
    assert bad_slm.ok is False and "SL-M" in bad_slm.message


def test_protective_stops_option_sll_modify_escalation_and_emergency_flatten():
    opt = Instrument("55555", "NIFTY24000CE", Segment.NSE_FNO, "OPTIDX", lot_size=65, margin_pct=1.0, tick_size=0.05)
    lim = compute_option_stop_limit(100.0, Side.SELL, opt, band_pct=0.02, min_ticks=2)
    assert lim == pytest.approx(98.0)

    class _MockStopBroker:
        def __init__(self, *, fail_stops: bool = False):
            self.placed: list[OrderIntent] = []
            self.modified: list[tuple] = []
            self.cancelled: list[str] = []
            self.fail_stops = fail_stops
            self._seq = 0

        def place(self, intent, inst, ref_price, timeout_s=0.0):
            self.placed.append(intent)
            if self.fail_stops and intent.order_type != OrderType.MARKET:
                return OrderResult(False, "", "rejected stop")
            self._seq += 1
            return OrderResult(True, f"SL-{self._seq}", "pending")

        def modify(self, oid, **kw):
            self.modified.append((oid, kw))
            return True

        def cancel(self, oid):
            self.cancelled.append(oid)
            return True

        def positions(self):
            return {"NIFTY24000CE": 130}

    mgr = ProtectiveStopManager(ProtectiveStopConfig(escalation_timeout_s=5.0))
    brk = _MockStopBroker()
    r1 = mgr.sync_stop(
        brk, symbol="NIFTY24000CE", position_qty=65, product=ProductType.INTRADAY,
        stop_price=100.0, instrument=opt, ref_price=110.0,
    )
    assert r1["status"] == "placed" and r1["order_type"] == "STOP_LIMIT"
    assert brk.placed[-1].limit_price == pytest.approx(98.5)  # 100 * (1 - 0.015)

    # Partial fill doubles position -> modifies existing protective stop qty without duplicating
    r2 = mgr.sync_stop(
        brk, symbol="NIFTY24000CE", position_qty=130, product=ProductType.INTRADAY,
        stop_price=100.0, instrument=opt, ref_price=110.0,
    )
    assert r2["status"] == "modified" and brk.modified[-1][1]["quantity"] == 130

    # Option SL-L triggered & unfilled past 5s -> escalates to aggressive limit
    t0 = datetime(2026, 6, 3, 10, 0, 0)
    assert mgr.check_escalation(brk, symbol="NIFTY24000CE", instrument=opt, ref_price=99.0, now=t0)["escalated"] is False
    esc = mgr.check_escalation(brk, symbol="NIFTY24000CE", instrument=opt, ref_price=97.0, now=t0 + timedelta(seconds=6))
    assert esc["escalated"] is True

    # Failed stop retries trigger emergency MARKET flatten
    brk_fail = _MockStopBroker(fail_stops=True)
    emg = ProtectiveStopManager(ProtectiveStopConfig(max_retries=1)).sync_stop(
        brk_fail, symbol="NIFTY24000CE", position_qty=65, product=ProductType.INTRADAY,
        stop_price=100.0, instrument=opt, ref_price=110.0,
    )
    assert emg["status"] == "emergency_flattened"
    assert brk_fail.placed[-1].order_type == OrderType.MARKET


def test_risk_manager_weekly_loss_ops_breaker_ban_and_physical_settlement():
    clock_dt = datetime(2026, 6, 3, 10, 0, 0)  # Wednesday
    rm = RiskManager(
        RiskLimits(
            max_loss_per_day_inr=6_000.0,
            max_loss_per_week_inr=15_000.0,
            max_orders_per_min=3,
            max_consecutive_rejects=3,
            stock_fno_entry_cutoff_days=4,
            phase1_live_max_lots=1,
            phase1_live_max_eq_notional=50_000.0,
        ),
        clock=lambda: clock_dt,
    )
    # Physical settlement guard blocks FUTSTK entry <= 4 trading days to expiry
    futstk = Instrument(
        "100", "RELIANCEFUT", Segment.NSE_FNO, "FUTSTK",
        lot_size=250, margin_pct=0.20, underlying="RELIANCE", expiry=date(2026, 6, 5),
    )
    res_phy = rm.approve(
        OrderIntent("RELIANCEFUT", Side.BUY, 250, OrderType.MARKET, product=ProductType.MARGIN),
        500_000, 500_000, {}, ref_price=100.0, lot_size=250, instrument=futstk,
    )
    assert res_phy is not None and "physical settlement" in res_phy

    # F&O ban list blocks derivative entry
    fut_far = Instrument(
        "101", "TCSFUT", Segment.NSE_FNO, "FUTSTK",
        lot_size=100, margin_pct=0.20, underlying="TCS", expiry=date(2026, 6, 25),
    )
    rm.update_ban_list({"TCS"})
    res_ban = rm.approve(
        OrderIntent("TCSFUT", Side.BUY, 100, OrderType.MARKET, product=ProductType.MARGIN),
        500_000, 500_000, {}, ref_price=100.0, lot_size=100, instrument=fut_far,
    )
    assert res_ban is not None and "ban list" in res_ban
    rm.update_ban_list(set())

    # Phase-1 live cap: max 1 lot
    res_lot = rm.approve(
        OrderIntent("TCSFUT", Side.BUY, 200, OrderType.MARKET, product=ProductType.MARGIN),
        500_000, 500_000, {}, ref_price=100.0, lot_size=100, instrument=fut_far,
    )
    assert res_lot is not None and "Phase-1" in res_lot

    # Weekly loss limit persists across trading days within the same ISO week, resets Monday
    rm.record_fill_pnl(-5_000.0, now=datetime(2026, 6, 1, 10, 0))
    rm.record_fill_pnl(-5_000.0, now=datetime(2026, 6, 2, 10, 0))
    rm.record_fill_pnl(-5_500.0, now=clock_dt)  # weekly = -15,500; daily = -5,500 (> -6,000)
    res_wk = rm.approve(
        OrderIntent("TCSFUT", Side.BUY, 100, OrderType.MARKET, product=ProductType.MARGIN),
        500_000, 500_000, {}, ref_price=100.0, lot_size=100, instrument=fut_far, now=clock_dt,
    )
    assert res_wk is not None and "weekly loss" in res_wk

    # OPS throttle + 3 consecutive rejects circuit breaker
    rm2 = RiskManager(RiskLimits(max_orders_per_min=2, max_consecutive_rejects=3), clock=lambda: clock_dt)
    rm2.record_order_submitted(clock_dt)
    rm2.record_order_submitted(clock_dt)
    res_ops = rm2.approve(
        OrderIntent("INFY", Side.BUY, 10, OrderType.MARKET), 500_000, 500_000, {}, ref_price=100.0, now=clock_dt
    )
    assert res_ops is not None and "rate limit" in res_ops

    rm2.record_order_result(False)
    rm2.record_order_result(False)
    rm2.record_order_result(False)
    assert rm2.circuit_breaker_tripped is True


def test_live_startup_unknown_position_halts_and_watermark_dedups_restart(tmp_path):
    class _PreExistingBroker(PaperBroker):
        def position_details(self):
            return [{"symbol": "TEST", "quantity": 5, "product": ProductType.INTRADAY, "avg_price": 100.0}]

        def positions(self):
            return {"TEST": 5}

    class _CounterStrategy(Strategy):
        name = "cnt"

        def __init__(self):
            self.calls = 0

        def on_bar(self, ctx):
            self.calls += 1
            return []

    inst = {"TEST": Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)}
    t0 = datetime(2026, 6, 3, 9, 25, 0)
    # 1) Unknown live position at startup halts new entries until acknowledged
    loop_live = TradingLoop(
        strategy=_CounterStrategy(),
        broker=_PreExistingBroker(starting_capital=100_000.0),
        feed=FakeQuoteFeed({"TEST": 100.0}),
        instruments=inst,
        config=LoopConfig(strategy_name="s1", mode="live"),
        journal=TradeJournal(tmp_path / "j1"),
        notifier=Notifier(),
        clock=lambda: t0,
    )
    loop_live.reconcile_startup()
    assert loop_live.risk.kill_switch is True
    assert "TEST" in loop_live._unknown_broker_positions
    loop_live.acknowledge_unknown_positions()
    assert loop_live.risk.kill_switch is False

    # 2) Processed bar watermark prevents duplicate on_bar evaluation on restart
    j2 = TradeJournal(tmp_path / "j2")
    strat1 = _CounterStrategy()
    l1 = TradingLoop(
        strategy=strat1,
        broker=PaperBroker(starting_capital=100_000.0, cost_model=CostModel(slippage_pct=0.0)),
        feed=FakeQuoteFeed({"TEST": 100.0}),
        instruments=inst,
        config=LoopConfig(strategy_name="s1", mode="paper", bar_interval_min=5),
        journal=j2,
        notifier=Notifier(),
        clock=lambda: t0,
    )
    l1.run_once(pd.Timestamp("2026-06-03 09:25"))
    l1.run_once(pd.Timestamp("2026-06-03 09:30"))  # emits 09:25 bar
    assert strat1.calls == 1

    strat2 = _CounterStrategy()
    l2 = TradingLoop(
        strategy=strat2,
        broker=PaperBroker(starting_capital=100_000.0, cost_model=CostModel(slippage_pct=0.0)),
        feed=FakeQuoteFeed({"TEST": 100.0}),
        instruments=inst,
        config=LoopConfig(strategy_name="s1", mode="paper", bar_interval_min=5),
        journal=j2,
        notifier=Notifier(),
        clock=lambda: t0,
    )
    l2.reconcile_startup()
    # Replay same completed bar timestamp 09:25 -> skipped by watermark!
    l2.run_once(pd.Timestamp("2026-06-03 09:25"))
    l2.run_once(pd.Timestamp("2026-06-03 09:30"))
    assert strat2.calls == 0
