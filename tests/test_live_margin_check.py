"""M12g — live F&O entries are checked against Dhan's margin calculator before an order is sent."""

from __future__ import annotations

from test_dhan_broker import FakeDhan, _equity, _intent, _nifty

from algo_dashboard.data.dhan_client import DhanAPIError
from algo_dashboard.data.dhan_models import MarginCalculatorResponse
from algo_dashboard.execution.dhan_live import DhanBroker


class FakeMargin:
    def __init__(self, total=100_000.0, available=500_000.0, error=None):
        self.total, self.available, self.error, self.calls = total, available, error, []

    def margin_calculator(self, **kw):
        self.calls.append(kw)
        if self.error:
            raise self.error
        short = max(0.0, self.total - self.available)
        return MarginCalculatorResponse(totalMargin=self.total, availableBalance=self.available, insufficientBalance=short)


class FakeDhanWithPositions(FakeDhan):
    def __init__(self, positions=None, **kw):
        super().__init__(**kw)
        self._positions = positions or []

    def get_positions(self):
        return {"status": "success", "data": self._positions}


def _broker(fake, margin, **kw):
    kw.setdefault("fill_timeout_s", 0.1)
    kw.setdefault("fill_poll_s", 0.0)
    return DhanBroker("c", "t", _client=fake, margin_client=margin, instruments={"NIFTY": _nifty()}, **kw)


def test_sufficient_margin_lets_the_order_through_and_asks_the_calculator_with_the_real_order():
    fake, margin = FakeDhanWithPositions(), FakeMargin(total=100_000, available=500_000)
    res = _broker(fake, margin).place(_intent(), _nifty(), ref_price=22_000.0)
    assert res.ok and "place" in fake.calls
    call = margin.calls[0]
    assert call["security_id"] == "49081" and call["exchange_segment"] == "NSE_FNO" and call["transaction_type"] == "BUY"
    assert call["quantity"] == 75 and call["product_type"] == "INTRADAY" and call["price"] == 22_000.0


def test_insufficient_margin_blocks_the_order_before_it_is_sent():
    fake, margin = FakeDhanWithPositions(), FakeMargin(total=900_000, available=500_000)
    res = _broker(fake, margin).place(_intent(), _nifty(), ref_price=22_000.0)
    assert res.ok is False and "Insufficient margin" in res.message
    assert "400,000" in res.message and "900,000" in res.message  # what is needed and what is missing
    assert "place" not in fake.calls


def test_exits_that_reduce_a_position_skip_the_check():
    pos = [{"securityId": "49081", "netQty": 75, "productType": "INTRADAY", "costPrice": 22_000.0}]
    fake, margin = FakeDhanWithPositions(positions=pos), FakeMargin(total=9e9, available=1.0)
    res = _broker(fake, margin).place(_intent(side=_intent().side.__class__.SELL), _nifty(), ref_price=22_000.0)
    assert res.ok and margin.calls == []  # a sell against a 75-lot long is risk-reducing: never blocked by margin


def test_a_bigger_order_than_the_open_position_is_still_checked():
    pos = [{"securityId": "49081", "netQty": 75, "productType": "INTRADAY", "costPrice": 22_000.0}]
    fake, margin = FakeDhanWithPositions(positions=pos), FakeMargin(total=900_000, available=500_000)
    res = _broker(fake, margin).place(_intent(side=_intent().side.__class__.SELL, quantity=150), _nifty(), ref_price=22_000.0)
    assert res.ok is False and "Insufficient margin" in res.message  # flipping to a 75-lot short needs margin


def test_cash_equity_is_not_checked_here():
    fake, margin = FakeDhanWithPositions(), FakeMargin(total=9e9, available=1.0)
    res = _broker(fake, margin).place(_intent(symbol="RELIANCE", quantity=1), _equity(), ref_price=2_900.0)
    assert res.ok and margin.calls == []


def test_calculator_failure_blocks_entries_fail_closed():
    fake = FakeDhanWithPositions()
    res = _broker(fake, FakeMargin(error=DhanAPIError("boom"))).place(_intent(), _nifty(), ref_price=22_000.0)
    assert res.ok is False and "margin check unavailable" in res.message.lower() and "place" not in fake.calls


def test_without_a_margin_client_behaviour_is_unchanged():
    fake = FakeDhanWithPositions()
    res = DhanBroker("c", "t", _client=fake, fill_timeout_s=0.1, fill_poll_s=0.0).place(_intent(), _nifty(), ref_price=22_000.0)
    assert res.ok and "place" in fake.calls
