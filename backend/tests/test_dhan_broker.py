"""CR-03 regression tests: DhanBroker payload correctness + live fill reconciliation.

The fake SDK client records the exact payload Dhan receives and serves canned
order-status responses, so assertions are on the wire format (securityId,
exchangeSegment, correlationId) and on the Fill reconciliation contract —
never on shared internal helpers.
"""

from algo_dashboard.execution.dhan_live import DhanBroker
from algo_dashboard.types import (
    Instrument,
    OrderIntent,
    OrderType,
    ProductType,
    Segment,
    Side,
)


class FakeDhan:
    """Minimal stand-in for the dhanhq SDK surface DhanBroker uses."""

    def __init__(self, order_status=None, place_response=None):
        self.calls = {}
        self.order_status = order_status or {"orderStatus": "TRADED", "tradedPrice": 22001.5, "tradedQuantity": 75}
        self.place_response = place_response or {"status": "success", "data": {"orderId": "42"}}

    def place_order(self, **kwargs):
        self.calls["place"] = kwargs
        return self.place_response

    def get_order_by_id(self, order_id):
        self.calls["get_order_by_id"] = order_id
        return {"status": "success", "data": self.order_status}

    def cancel_order(self, order_id):
        return {"status": "success"}


def _nifty() -> Instrument:
    return Instrument("49081", "NIFTY", Segment.NSE_FNO, "FUTIDX", lot_size=75, margin_pct=0.12)


def _equity() -> Instrument:
    return Instrument("2885", "RELIANCE", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)


def _intent(**kw) -> OrderIntent:
    base = {"symbol": "NIFTY", "side": Side.BUY, "quantity": 75, "order_type": OrderType.MARKET,
            "product": ProductType.INTRADAY, "tag": "s1-20261126-long"}
    base.update(kw)
    return OrderIntent(**base)


def _broker(fake: FakeDhan, **kw) -> DhanBroker:
    kw.setdefault("fill_timeout_s", 0.2)
    kw.setdefault("fill_poll_s", 0.0)
    return DhanBroker("client", "token", _client=fake, **kw)


# ---- wire-format: securityId / exchangeSegment / correlationId -------------

def test_place_sends_numeric_security_id_not_symbol():
    fake = FakeDhan()
    _broker(fake).place(_intent(), _nifty(), ref_price=22000.0)
    payload = fake.calls["place"]
    assert payload["security_id"] == "49081"       # NOT "NIFTY" and NOT spot ID "13"
    assert payload["exchange_segment"] == "NSE_FNO"


def test_intraday_fno_order_routes_to_nse_fno():
    """CR-03: ProductType.INTRADAY F&O must not be routed to NSE_EQ."""
    fake = FakeDhan()
    _broker(fake).place(_intent(product=ProductType.INTRADAY), _nifty(), ref_price=22000.0)
    assert fake.calls["place"]["exchange_segment"] == "NSE_FNO"


def test_equity_order_routes_to_nse_eq():
    fake = FakeDhan()
    _broker(fake).place(
        _intent(symbol="RELIANCE", quantity=10, product=ProductType.CNC), _equity(), ref_price=100.0
    )
    assert fake.calls["place"]["exchange_segment"] == "NSE_EQ"
    assert fake.calls["place"]["security_id"] == "2885"


def test_correlation_id_carries_intent_tag():
    fake = FakeDhan()
    broker = _broker(fake)
    broker.place(_intent(tag="my-tag-123"), _nifty(), ref_price=22000.0)
    first = fake.calls["place"]["tag"]
    broker.place(_intent(tag="my-tag-123"), _nifty(), ref_price=22000.0)
    second = fake.calls["place"]["tag"]
    # Dhan de-duplicates on correlationId: the tag is the readable prefix, uniqueness is per order
    assert first.startswith("my-tag-123-") and second.startswith("my-tag-123-") and first != second
    assert len(first) <= 30


# ---- fill reconciliation ----------------------------------------------------

def test_traded_order_returns_fill_with_traded_price():
    fake = FakeDhan(order_status={
        "orderStatus": "TRADED", "tradedPrice": 22001.5, "tradedQuantity": 75,
        "quantity": 75, "remainingQuantity": 0,
    })
    result = _broker(fake).place(_intent(), _nifty(), ref_price=22000.0)
    assert result.ok and result.fill is not None and not result.pending
    assert result.fill.price == 22001.5
    assert result.fill.quantity == 75
    assert result.fill.symbol == "NIFTY"
    assert result.fill.costs.get("brokerage", 0) > 0  # costs computed via CostModel


def test_partial_fill_quantity_from_remaining():
    fake = FakeDhan(order_status={
        "orderStatus": "TRADED", "tradedPrice": 22000.0, "quantity": 75, "remainingQuantity": 25,
    })
    result = _broker(fake).place(_intent(), _nifty(), ref_price=22000.0)
    assert result.fill.quantity == 50  # 75 - 25


def test_pending_order_returns_ok_without_fill():
    fake = FakeDhan(order_status={"orderStatus": "PENDING", "quantity": 75, "remainingQuantity": 75})
    result = _broker(fake).place(_intent(), _nifty(), ref_price=22000.0)
    assert result.ok is True
    assert result.fill is None
    assert result.pending is True


def test_venue_rejection_returns_not_ok():
    fake = FakeDhan(place_response={"status": "failure", "remarks": "RMS margin"})
    result = _broker(fake).place(_intent(), _nifty(), ref_price=22000.0)
    assert result.ok is False
    assert "RMS" in result.message


def test_venue_reject_during_poll_returns_no_fill():
    fake = FakeDhan(order_status={"orderStatus": "REJECTED", "rejectionReason": "freeze qty"})
    result = _broker(fake).place(_intent(), _nifty(), ref_price=22000.0)
    assert result.ok is True and result.fill is None  # placed, then venue-rejected while polling


# ---- runner contract: pending fills must not update portfolio ----------------

def test_runner_treats_pending_fill_as_pending_not_rejection(tmp_path):
    from datetime import datetime

    from algo_dashboard.execution.journal import TradeJournal
    from algo_dashboard.execution.notify import Notifier
    from algo_dashboard.execution.runner import LoopConfig, TradingLoop
    from algo_dashboard.strategies.base import Strategy

    class BuyOnce(Strategy):
        name = "buy-once"

        def __init__(self):
            self.sent = False

        def on_bar(self, ctx):
            if self.sent:
                return []
            self.sent = True
            return [OrderIntent("NIFTY", Side.BUY, 75, OrderType.MARKET, tag="t1", reason="entry")]

    fake = FakeDhan(order_status={"orderStatus": "PENDING", "quantity": 75, "remainingQuantity": 75})
    broker = _broker(fake)
    journal = TradeJournal(tmp_path / "j")

    class RecordingNotifier(Notifier):
        def __init__(self):
            super().__init__()
            self.messages = []

        def send(self, message, level="info"):
            self.messages.append((level, message))

    notifier = RecordingNotifier()
    from algo_dashboard.execution.risk import RiskLimits, RiskManager

    clock = lambda: datetime(2024, 6, 3, 9, 25, 0)
    loop = TradingLoop(
        strategy=BuyOnce(), broker=broker,
        feed=_feed(), instruments={"NIFTY": _nifty()},
        config=LoopConfig(strategy_name="buy-once", mode="live", max_iterations=1, poll_seconds=0),
        starting_capital=300_000, journal=journal, notifier=notifier,
        risk=RiskManager(RiskLimits(), clock=clock),
        clock=clock,
    )
    import pandas as pd

    loop.run_once(pd_ts())
    loop.run_once(pd_ts() + pd.Timedelta(minutes=5))
    orders = journal.orders()
    assert len(orders) == 1
    assert orders.iloc[0]["status"] == "pending"       # not "rejected"
    assert loop.portfolio.positions.get("NIFTY") is None or not loop.portfolio.positions["NIFTY"].is_open
    assert all(level != "error" for level, _ in notifier.messages)


def _feed():
    from algo_dashboard.execution.feed import FakeQuoteFeed

    return FakeQuoteFeed({"NIFTY": 22000.0})


def pd_ts():
    import pandas as pd

    return pd.Timestamp("2024-06-03 09:25:00")


# ---- HI-02 / ME-02: STOP_MARKET price=0, zero-price fill guard, positions mapping, pending reconciliation ----

def test_stop_market_sends_zero_price_and_trigger_price():
    fake = FakeDhan()
    _broker(fake).place(
        _intent(order_type=OrderType.STOP_MARKET, stop_price=22100.0),
        _nifty(),
        ref_price=22000.0,
    )
    payload = fake.calls["place"]
    assert payload["order_type"] == "STOP_LOSS_MARKET"
    assert payload["price"] == 0.0
    assert payload["trigger_price"] == 22100.0


def test_missing_traded_price_does_not_fabricate_zero_price_fill():
    fake = FakeDhan(order_status={"orderStatus": "TRADED", "tradedQuantity": 75})
    result = _broker(fake).place(_intent(), _nifty(), ref_price=22000.0)
    assert result.fill is None


def test_dhan_broker_positions_maps_security_id_and_product():
    fake = FakeDhan()
    fake.get_positions = lambda: {
        "status": "success",
        "data": [{"securityId": "49081", "netQty": 75, "productType": "MARGIN", "costPrice": 22150.0}],
    }
    broker = DhanBroker("client", "token", instruments={"NIFTY": _nifty()}, _client=fake, fill_timeout_s=0.1, fill_poll_s=0)
    assert broker.positions() == {"NIFTY": 75}
    details = broker.position_details()
    assert details[0]["symbol"] == "NIFTY"
    assert details[0]["product"] == ProductType.MARGIN
    assert details[0]["avg_price"] == 22150.0


def test_trading_loop_reconciles_pending_order_to_filled(tmp_path):
    from datetime import datetime

    import pandas as pd

    from algo_dashboard.execution.journal import TradeJournal
    from algo_dashboard.execution.notify import Notifier
    from algo_dashboard.execution.risk import RiskLimits, RiskManager
    from algo_dashboard.execution.runner import LoopConfig, TradingLoop
    from algo_dashboard.strategies.base import Strategy

    class BuyOnce(Strategy):
        name = "buy-once"

        def __init__(self):
            self.sent = False

        def on_bar(self, ctx):
            if self.sent:
                return []
            self.sent = True
            return [OrderIntent("NIFTY", Side.BUY, 75, OrderType.MARKET, tag="t1", reason="entry")]

    fake = FakeDhan(order_status={"orderStatus": "PENDING", "quantity": 75, "remainingQuantity": 75})
    broker = _broker(fake)
    journal = TradeJournal(tmp_path / "j")
    clock = lambda: datetime(2024, 6, 3, 9, 25, 0)
    loop = TradingLoop(
        strategy=BuyOnce(),
        broker=broker,
        feed=_feed(),
        instruments={"NIFTY": _nifty()},
        config=LoopConfig(strategy_name="buy-once", mode="live", max_iterations=1, poll_seconds=0),
        starting_capital=300_000,
        journal=journal,
        notifier=Notifier(),
        risk=RiskManager(RiskLimits(), clock=clock),
        clock=clock,
    )
    loop.run_once(pd.Timestamp("2024-06-03 09:25"))
    loop.run_once(pd.Timestamp("2024-06-03 09:30"))
    assert "42" in loop._pending_orders
    assert not loop.portfolio.positions.get("NIFTY")

    # Venue fills the pending order before the next poll
    fake.order_status = {"orderStatus": "TRADED", "tradedPrice": 22010.0, "tradedQuantity": 75}
    loop.run_once(pd.Timestamp("2024-06-03 09:31"))
    assert loop._pending_orders == {}
    assert loop.portfolio.positions["NIFTY"].quantity == 75
    assert len(journal.fills()) == 1


# ---- CRIT-01: spot IDX_I rejection & NSE_FNO contract resolution ----------

def test_dhan_broker_rejects_idx_i_spot_and_spot_id_on_fno():
    fake = FakeDhan()
    spot_idx = Instrument("13", "NIFTY", Segment.IDX_I, "INDEX", lot_size=75, margin_pct=0.12)
    res1 = _broker(fake).place(_intent(), spot_idx, ref_price=22000.0)
    assert res1.ok is False
    assert "place" not in fake.calls

    bad_fno = Instrument("13", "NIFTY", Segment.NSE_FNO, "FUTIDX", lot_size=75, margin_pct=0.12)
    res2 = _broker(fake).place(_intent(), bad_fno, ref_price=22000.0)
    assert res2.ok is False
    assert "place" not in fake.calls


def test_instrument_master_resolves_nearest_active_fno_contract(tmp_path):
    from datetime import date

    import pandas as pd

    from algo_dashboard.data.instruments import InstrumentMaster

    csv_path = tmp_path / "NSE_FNO.csv"
    pd.DataFrame([
        {
            "security_id": "49001", "trading_symbol": "NIFTY-OCT2026-FUT",
            "underlying_symbol": "NIFTY", "instrument": "FUTIDX",
            "expiry_date": "2026-10-29", "lot_size": 75, "tick_size": 0.05,
        },
        {
            "security_id": "49081", "trading_symbol": "NIFTY-DEC2026-FUT",
            "underlying_symbol": "NIFTY", "instrument": "FUTIDX",
            "expiry_date": "2026-12-31", "lot_size": 75, "tick_size": 0.05,
        },
        {
            "security_id": "49099", "trading_symbol": "NIFTY-JAN2027-FUT",
            "underlying_symbol": "NIFTY", "instrument": "FUTIDX",
            "expiry_date": "2027-01-28", "lot_size": 75, "tick_size": 0.05,
        },
    ]).to_csv(csv_path, index=False)

    master = InstrumentMaster(tmp_path)
    inst = master.find("NIFTY", "NSE_FNO", instrument_type="FUTIDX", as_of=date(2026, 11, 27))
    assert inst is not None
    assert inst.security_id == "49081"
    assert inst.segment == Segment.NSE_FNO
    assert inst.lot_size == 75


def test_quote_feed_preserves_idx_i_segment_distinct_from_nse_fno():
    from algo_dashboard.execution.feed import DhanQuoteFeed

    spot = Instrument("13", "NIFTY", Segment.IDX_I, "INDEX")
    fut = Instrument("49081", "NIFTY_FUT", Segment.NSE_FNO, "FUTIDX")
    assert DhanQuoteFeed._segment(spot) == "IDX_I"
    assert DhanQuoteFeed._segment(fut) == "NSE_FNO"


def test_zero_fill_quantity_does_not_fabricate_intent_quantity():
    """MED-02: TRADED order with remainingQuantity == quantity or tradedQuantity == 0 returns None."""
    fake1 = FakeDhan(order_status={
        "orderStatus": "TRADED", "tradedPrice": 22000.0, "quantity": 75, "remainingQuantity": 75,
    })
    assert _broker(fake1).place(_intent(), _nifty(), ref_price=22000.0).fill is None

    fake2 = FakeDhan(order_status={
        "orderStatus": "TRADED", "tradedPrice": 22000.0, "tradedQuantity": 0, "remainingQuantity": 75,
    })
    assert _broker(fake2).place(_intent(), _nifty(), ref_price=22000.0).fill is None

    fake3 = FakeDhan(order_status={"orderStatus": "TRADED", "tradedPrice": 22000.0})
    assert _broker(fake3).place(_intent(), _nifty(), ref_price=22000.0).fill is None
