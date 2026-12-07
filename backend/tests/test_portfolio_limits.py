"""M13a — portfolio-level limits across ALL active deployments: total-capital cap and one-symbol concentration cap."""

from __future__ import annotations

import pytest
from test_deployments import FakeWorker, NullStrategy, _create, svc  # noqa: F401  (fixtures + helpers)

from algo_dashboard.errors import AppError
from algo_dashboard.execution.portfolio_guard import (
    SymbolConcentrationGuard,
    build_portfolio_check,
)
from algo_dashboard.execution.risk import RiskLimits, RiskManager
from algo_dashboard.strategies import registry
from algo_dashboard.types import OrderIntent, Position, Side


@pytest.fixture()
def two(svc):  # noqa: F811
    class NullB(NullStrategy):
        name = "null-strat-b"

    registry.unregister("null-strat-b")
    registry.register("null-strat-b", NullB)
    yield svc
    registry.unregister("null-strat-b")


# ---- the limits themselves -------------------------------------------------------------------------------------


def test_limits_roundtrip_validate_and_clear(svc):  # noqa: F811
    out = svc.put_limits({"max_total_capital": "1000000", "max_symbol_concentration_pct": "25"})
    assert out["limits"]["max_total_capital"] == "1000000" and out["limits"]["max_symbol_concentration_pct"] == "25"
    assert out["usage"]["committed_capital"] == "0"
    for bad in ({"max_total_capital": "0"}, {"max_total_capital": "-5"}, {"max_symbol_concentration_pct": "0"},
                {"max_symbol_concentration_pct": "101"}, {"max_symbol_concentration_pct": "abc"}):
        with pytest.raises(AppError) as e:
            svc.put_limits(bad)
        assert e.value.error_code == "INVALID_PARAMS", bad
    cleared = svc.put_limits({"max_total_capital": None, "max_symbol_concentration_pct": None})
    assert cleared["limits"]["max_total_capital"] is None and cleared["limits"]["max_symbol_concentration_pct"] is None


def test_total_capital_cap_blocks_the_start_that_would_exceed_it(two):
    two.put_limits({"max_total_capital": "1000000"})
    a = _create(two, capital="600000")
    b = _create(two, strategy_id="null-strat-b", capital="600000")
    two.start(a["deployment_id"])
    assert two.get_limits()["usage"]["committed_capital"] == "600000"
    with pytest.raises(AppError) as e:
        two.start(b["deployment_id"])
    assert e.value.error_code == "PRECONDITION_FAILED" and "capital cap" in str(e.value).lower()
    assert two.get(b["deployment_id"])["state"] == "created"          # refused BEFORE any state change
    two.stop(a["deployment_id"])
    assert two.start(b["deployment_id"])["state"] in ("preflight", "running")  # room again once A is stopped


def test_a_deployment_that_fits_exactly_may_start_and_no_cap_means_no_limit(two):
    a = _create(two, capital="700000")
    b = _create(two, strategy_id="null-strat-b", capital="900000")
    two.start(a["deployment_id"])
    two.start(b["deployment_id"])  # no cap set
    two.stop(a["deployment_id"])
    two.stop(b["deployment_id"])
    two.put_limits({"max_total_capital": "1600000"})
    two.start(a["deployment_id"])
    two.start(b["deployment_id"])  # 700k + 900k == the cap


def test_resuming_a_paused_deployment_is_not_double_counted(two):
    two.put_limits({"max_total_capital": "600000"})
    a = _create(two, capital="600000")
    two.start(a["deployment_id"])
    two.pause(a["deployment_id"])
    assert two.start(a["deployment_id"])["state"] in ("running", "resuming", "preflight")  # resume passes the gate


# ---- concentration guard ---------------------------------------------------------------------------------------------


def _seed_position(db, dep_id, symbol, qty, avg):
    with db.transaction() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO positions (run_id, symbol, security_id, product, qty, avg_price, realized_pnl, updated_at) "
            "VALUES (?, ?, '1', 'INTRADAY', ?, ?, 0, '2025-01-01T00:00:00Z')", (dep_id, symbol, qty, avg))


def _setup(two):
    a = _create(two, capital="500000")
    b = _create(two, strategy_id="null-strat-b", capital="500000")
    two.start(a["deployment_id"])
    two.start(b["deployment_id"])
    return a["deployment_id"], b["deployment_id"]


def _buy(qty, sym="RELIANCE"):
    return OrderIntent(sym, Side.BUY, qty, tag="t", reason="x")


def test_guard_counts_other_active_deployments_not_stopped_ones(two):
    a, b = _setup(two)
    _seed_position(two.db, b, "RELIANCE", 100, 1000.0)          # B holds 1,00,000
    guard = SymbolConcentrationGuard(two.db, a, pct=25.0)        # cap = 25% of 10,00,000 = 2,50,000
    assert guard.check(_buy(100), 1000.0, held=0) is None         # 1L (B) + 1L (new) = 2L <= 2.5L
    msg = guard.check(_buy(160), 1000.0, held=0)                  # 1L + 1.6L = 2.6L > 2.5L
    assert msg and msg.startswith("symbol concentration") and "RELIANCE" in msg
    two.stop(b)  # B is no longer active: its position stops counting AND its capital leaves the denominator
    assert guard.check(_buy(120), 1000.0, held=0) is None         # 1.2L <= 25% of A's 5L (1.25L)
    assert guard.check(_buy(160), 1000.0, held=0) is not None     # 1.6L > 1.25L: the cap shrank with the capital


def test_guard_includes_this_deployments_own_position_and_orders_that_flip(two):
    a, _b = _setup(two)
    guard = SymbolConcentrationGuard(two.db, a, pct=20.0)        # cap 2,00,000
    assert guard.check(_buy(100), 1000.0, held=100) is None       # own 1L + 1L = 2L: exactly at the cap
    assert guard.check(_buy(101), 1000.0, held=100) is not None
    flip_to_cap = OrderIntent("RELIANCE", Side.SELL, 300, tag="t", reason="x")      # long 100 -> short 200 = 2,00,000: exactly the cap
    assert guard.check(flip_to_cap, 1000.0, held=100) is None
    assert guard.check(OrderIntent("RELIANCE", Side.SELL, 301, tag="t", reason="x"), 1000.0, held=100) is not None
    sell_small = OrderIntent("RELIANCE", Side.SELL, 150, tag="t", reason="x")
    assert guard.check(sell_small, 1000.0, held=100) is None      # flips to a 50-share short: far under the cap


def test_risk_manager_never_blocks_a_reducing_order_on_the_portfolio_cap(two):
    a, b = _setup(two)
    _seed_position(two.db, b, "RELIANCE", 500, 1000.0)           # others already far over any cap
    guard = SymbolConcentrationGuard(two.db, a, pct=10.0)
    rm = RiskManager(limits=RiskLimits(allow_overnight=True, entry_start=__import__("datetime").time(0, 0), entry_end=__import__("datetime").time(23, 59, 59)))
    rm.portfolio_check = guard.check
    positions = {"RELIANCE": Position("RELIANCE", quantity=50, avg_price=1000.0)}
    reduce = OrderIntent("RELIANCE", Side.SELL, 50, tag="t", reason="exit")
    assert rm.approve(reduce, 1e6, 1e6, positions, ref_price=1000.0) is None
    grow = OrderIntent("RELIANCE", Side.BUY, 10, tag="t", reason="add", product=__import__("algo_dashboard.types", fromlist=["ProductType"]).ProductType.CNC)
    why = rm.approve(grow, 1e6, 1e6, positions, ref_price=1000.0)
    assert why and why.startswith("symbol concentration")


def test_build_portfolio_check_is_none_without_a_cap(two):
    a, _ = _setup(two)
    assert build_portfolio_check(two.db, {"deployment_id": a, "portfolio_limits": {}}) is None
    assert build_portfolio_check(two.db, {"deployment_id": a, "portfolio_limits": {"max_symbol_concentration_pct": 25.0}}) is not None
