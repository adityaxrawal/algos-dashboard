"""Characterisation tests for every entry gate in RiskManager.approve.

These pin today's behaviour (reason text fragments and gate order) so `approve` can later be split into one
check per rule without changing what is approved or refused. They add to tests/test_risk.py, which covers the
exit-always-passes rule, the reference-price rule, the per-trade cap, the entry window, overnight and lot size.
"""

from datetime import date, datetime

import pytest

from algo_dashboard.execution.risk import RiskLimits, RiskManager
from algo_dashboard.types import (
    Instrument,
    OrderIntent,
    OrderType,
    Position,
    ProductType,
    Segment,
    Side,
)

NOW = datetime(2024, 6, 3, 10, 0, 0)  # Monday, inside the 09:20-14:45 entry window


def _rm(**limits) -> RiskManager:
    rm = RiskManager(limits=RiskLimits(**limits), clock=lambda: NOW)
    rm._roll_day(NOW)  # pin the day/ISO week so recorded P&L is not rolled away
    return rm


def _intent(symbol="INFY", side=Side.BUY, qty=10, **kw) -> OrderIntent:
    return OrderIntent(symbol=symbol, side=side, quantity=qty, order_type=OrderType.MARKET,
                       product=kw.pop("product", ProductType.INTRADAY), tag="t", reason="entry", **kw)


def _approve(rm, intent=None, positions=None, **kw):
    return rm.approve(intent or _intent(), cash=1_000_000, equity=1_000_000, positions=positions or {},
                      ref_price=kw.pop("ref_price", 100.0), **kw)


def _inst(itype="FUTSTK", symbol="INFY24JUNFUT", underlying="INFY", lot=100, expiry=None) -> Instrument:
    return Instrument(security_id="1", symbol=symbol, segment=Segment.NSE_FNO, instrument_type=itype,
                      lot_size=lot, underlying=underlying, expiry=expiry)


def test_clean_entry_is_approved():
    assert _approve(_rm()) is None


def test_non_positive_quantity_refused():
    assert _approve(_rm(), _intent(qty=0)) == "non-positive quantity"


# ---- halts -----------------------------------------------------------------

def test_kill_switch_refuses_entries():
    rm = _rm()
    rm.engage_kill_switch()
    assert _approve(rm) == "kill switch engaged"


def test_circuit_breaker_trips_after_consecutive_rejects_and_resets():
    rm = _rm(max_consecutive_rejects=2)
    rm.record_order_result(False)
    assert _approve(rm) is None
    rm.record_order_result(False)
    assert "circuit breaker tripped after 2" in _approve(rm)
    rm.reset_circuit_breaker()
    assert _approve(rm) is None


def test_successful_order_resets_the_reject_streak():
    rm = _rm(max_consecutive_rejects=2)
    rm.record_order_result(False)
    rm.record_order_result(True)
    rm.record_order_result(False)
    assert _approve(rm) is None


def test_daily_loss_limit_refuses_at_the_limit_not_before():
    rm = _rm(max_loss_per_day_inr=1_000)
    rm.record_fill_pnl(-999.99, NOW)
    assert _approve(rm) is None
    rm.record_fill_pnl(-0.01, NOW)
    assert _approve(rm).startswith("daily loss limit hit")


def test_daily_halt_blocks_entries_for_the_day_only():
    rm = _rm()
    rm.trip_daily_halt(NOW)
    assert _approve(rm).startswith("daily loss limit hit")
    next_day = datetime(2024, 6, 4, 10, 0, 0)
    assert rm.approve(_intent(), 1e6, 1e6, {}, ref_price=100.0, now=next_day) is None


def test_weekly_loss_limit_refuses():
    rm = _rm(max_loss_per_day_inr=1e9, max_loss_per_week_inr=5_000)
    rm.record_fill_pnl(-5_000, NOW)
    assert _approve(rm).startswith("weekly loss limit hit")


def test_daily_pnl_resets_on_a_new_day_but_weekly_carries_within_the_week():
    rm = _rm(max_loss_per_day_inr=1_000, max_loss_per_week_inr=1e9)
    rm.record_fill_pnl(-1_000, NOW)
    tuesday = datetime(2024, 6, 4, 10, 0, 0)
    assert rm.approve(_intent(), 1e6, 1e6, {}, ref_price=100.0, now=tuesday) is None
    assert rm.weekly_pnl_dec == -1_000
    next_monday = datetime(2024, 6, 10, 10, 0, 0)
    rm.approve(_intent(), 1e6, 1e6, {}, ref_price=100.0, now=next_monday)
    assert rm.weekly_pnl_dec == 0


def test_daily_loss_breached_counts_unrealised():
    rm = _rm(max_loss_per_day_inr=1_000)
    rm.record_fill_pnl(-400, NOW)
    assert not rm.daily_loss_breached(-599, NOW)
    assert rm.daily_loss_breached(-600, NOW)


# ---- order caps ------------------------------------------------------------

def test_daily_order_cap():
    rm = _rm(max_orders_per_day=2, max_orders_per_min=99)
    rm.record_order_submitted(NOW)
    rm.record_order_submitted(NOW)
    assert _approve(rm) == "daily order cap 2 reached"


def test_per_minute_rate_limit_and_window_expiry():
    rm = _rm(max_orders_per_min=2, max_orders_per_day=99)
    rm.record_order_submitted(NOW)
    rm.record_order_submitted(NOW)
    assert _approve(rm) == "rate limit 2/min reached"
    later = datetime(2024, 6, 3, 10, 1, 0)
    assert rm.approve(_intent(), 1e6, 1e6, {}, ref_price=100.0, now=later) is None


def test_max_positions_blocks_a_new_symbol_but_not_a_scale_in():
    rm = _rm(max_positions=1)
    held = {"INFY": Position(symbol="INFY", quantity=10, avg_price=100.0)}
    assert _approve(rm, _intent("TCS"), held) == "max positions 1 reached"
    assert _approve(rm, _intent("INFY"), held) is None


# ---- instrument rules ------------------------------------------------------

def test_spot_index_is_not_tradable():
    msg = _approve(_rm(), _intent("NIFTY"), instrument=_inst("INDEX", "NIFTY", ""))
    assert msg == "spot INDEX NIFTY is non-tradable"


def test_short_option_disallowed_unless_enabled():
    opt = _inst("OPTIDX", "NIFTY24JUN23000CE", "NIFTY", 25)
    sell = _intent("NIFTY24JUN23000CE", Side.SELL, 25)
    assert "short option" in _approve(_rm(), sell, instrument=opt, lot_size=25)
    assert _approve(_rm(allow_short_options=True), sell, instrument=opt, lot_size=25) is None
    buy = _intent("NIFTY24JUN23000CE", Side.BUY, 25)
    assert _approve(_rm(), buy, instrument=opt, lot_size=25) is None


def test_ban_list_matches_symbol_or_underlying_for_derivatives_only():
    fut = _inst("FUTIDX", "INFY24JUNFUT", "INFY", 100)
    rm = _rm()
    rm.update_ban_list({"infy"})
    msg = _approve(rm, _intent("INFY24JUNFUT", qty=100), instrument=fut, lot_size=100)
    assert msg == "INFY24JUNFUT is in NSE F&O ban list"
    cash_eq = Instrument(security_id="2", symbol="INFY", segment=Segment.NSE_EQ, instrument_type="EQUITY")
    assert _approve(rm, instrument=cash_eq) is None


def test_ban_loader_failure_does_not_block():
    rm = _rm()
    rm.ban_loader = lambda d: (_ for _ in ()).throw(RuntimeError("down"))
    fut = _inst("FUTIDX")
    assert _approve(rm, _intent("INFY24JUNFUT", qty=100), instrument=fut, lot_size=100) is None


def test_ban_loader_is_consulted_with_the_trading_date():
    seen = []
    rm = _rm()
    rm.ban_loader = lambda d: seen.append(d) or {"INFY"}
    fut = _inst("FUTIDX")
    assert "ban list" in _approve(rm, _intent("INFY24JUNFUT", qty=100), instrument=fut, lot_size=100)
    assert seen == [date(2024, 6, 3)]


def test_surveillance_list_refuses_entries_and_fails_open():
    rm = _rm()
    rm.surveillance_loader = lambda d: {"INFY": "NSE ASM stage 2"}
    eq = Instrument(security_id="2", symbol="INFY", segment=Segment.NSE_EQ, instrument_type="EQUITY")
    assert _approve(rm, instrument=eq) == "SURVEILLANCE_LIST: INFY is on NSE ASM stage 2 - new entries refused"
    rm.surveillance_loader = lambda d: (_ for _ in ()).throw(RuntimeError("down"))
    assert _approve(rm, instrument=eq) is None


def test_physical_settlement_entry_cutoff():
    # Mon 2024-06-03 -> expiry Fri 2024-06-07 is 4 trading days: at the cutoff, refused
    near = _inst("FUTSTK", expiry=date(2024, 6, 7))
    msg = _approve(_rm(), _intent("INFY24JUNFUT", qty=100), instrument=near, lot_size=100)
    assert msg.startswith("physical settlement guard") and "4 trading days" in msg
    far = _inst("FUTSTK", expiry=date(2024, 6, 10))
    assert _approve(_rm(), _intent("INFY24JUNFUT", qty=100), instrument=far, lot_size=100) is None


def test_physical_settlement_exits_due_on_expiry_eve_after_cutoff():
    rm = _rm()
    fut = _inst("FUTSTK", expiry=date(2024, 6, 4))
    pos = {"INFY24JUNFUT": Position(symbol="INFY24JUNFUT", quantity=100, avg_price=1.0)}
    assert rm.physical_settlement_exits_due(pos, {"INFY24JUNFUT": fut}, NOW) == []
    after = datetime(2024, 6, 3, 15, 0, 0)
    assert rm.physical_settlement_exits_due(pos, {"INFY24JUNFUT": fut}, after) == ["INFY24JUNFUT"]


def test_phase1_lot_cap_for_derivatives():
    fut = _inst("FUTIDX", "NIFTY24JUNFUT", "NIFTY", 25)
    rm = _rm(phase1_live_max_lots=1)
    ok = _approve(rm, _intent("NIFTY24JUNFUT", qty=25), instrument=fut, lot_size=25)
    assert ok is None
    msg = _approve(rm, _intent("NIFTY24JUNFUT", qty=50), instrument=fut, lot_size=25)
    assert msg == "Phase-1 live cap: max 1 lot(s) allowed"


def test_phase1_equity_notional_cap():
    rm = _rm(phase1_live_max_eq_notional=5_000)
    assert _approve(rm, _intent(qty=50), ref_price=100.0) is None
    assert _approve(rm, _intent(qty=51), ref_price=100.0).startswith("Phase-1 live equity cap")


# ---- cross-deployment guard and gate order -----------------------------------

def test_portfolio_check_can_refuse_and_receives_price_and_held_qty():
    calls = []

    def check(intent, price, held):
        calls.append((intent.symbol, price, held))
        return "portfolio cap"

    rm = _rm()
    rm.portfolio_check = check
    held = {"INFY": Position(symbol="INFY", quantity=5, avg_price=100.0)}
    assert _approve(rm, _intent("INFY", qty=10), held, ref_price=101.0) == "portfolio cap"
    assert calls == [("INFY", 101.0, 5)]


def test_limit_price_wins_over_ref_price_for_the_reference():
    rm = _rm(phase1_live_max_eq_notional=5_000)
    assert _approve(rm, _intent(qty=50, limit_price=200.0), ref_price=1.0).startswith("Phase-1 live equity cap")


@pytest.mark.parametrize("setup,expected", [
    ("kill", "kill switch engaged"),
    ("daily", "daily loss limit hit"),
])
def test_halts_are_checked_before_every_later_gate(setup, expected):
    rm = _rm(max_loss_per_day_inr=100)
    if setup == "kill":
        rm.engage_kill_switch()
    else:
        rm.record_fill_pnl(-100, NOW)
    # also outside the window, over the position cap and with no price: the halt must still be the reason
    late = datetime(2024, 6, 3, 16, 0, 0)
    msg = rm.approve(_intent(), 1e6, 1e6, {}, ref_price=0.0, now=late)
    assert msg.startswith(expected)


def test_no_price_is_checked_before_the_entry_window():
    late = datetime(2024, 6, 3, 16, 0, 0)
    assert _rm().approve(_intent(), 1e6, 1e6, {}, ref_price=0.0, now=late) == "no reference price for order"
    assert _rm().approve(_intent(), 1e6, 1e6, {}, ref_price=100.0, now=late) == "outside entry window"
