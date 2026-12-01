"""M14 — Dhan Super Order (entry + target + stop + optional trailing jump) as an optional per-strategy bracket."""

from __future__ import annotations

import pytest
from test_dhan_broker import FakeDhan, _equity, _intent, _nifty

from algo_dashboard.data.dhan_client import DhanAPIError, DhanClient
from algo_dashboard.execution.dhan_live import DhanBroker, DhanHttpAdapter
from algo_dashboard.testing import FakeDhanServer
from algo_dashboard.types import OrderType, Side


class FakeSuper(FakeDhan):
    def place_super_order(self, **kw):
        self.calls["super"] = kw
        return {"status": "success", "data": {"orderId": "77"}}


def _broker(fake, **kw):
    kw.setdefault("fill_timeout_s", 0.1)
    kw.setdefault("fill_poll_s", 0.0)
    return DhanBroker("c", "t", _client=fake, **kw)


BR = {"stop": 21_900.0, "target": 22_200.0, "trail": 20.0}


def test_a_bracket_entry_is_sent_as_one_super_order_with_all_legs():
    fake = FakeSuper(order_status={"orderStatus": "PENDING"})
    b = _broker(fake)
    intent = _intent(meta={"bracket": BR})
    assert b.supports_super_order(intent)
    res = b.place(intent, _nifty(), ref_price=22_000.0)
    assert res.ok and "place" not in fake.calls
    sent = fake.calls["super"]
    assert sent["security_id"] == "49081" and sent["exchange_segment"] == "NSE_FNO" and sent["transaction_type"] == "BUY"
    assert (sent["target_price"], sent["stop_loss_price"], sent["trailing_jump"]) == (22_200.0, 21_900.0, 20.0)
    assert sent["order_type"] == "MARKET" and sent["price"] == 22_000.0 and sent["quantity"] == 75


def test_a_limit_entry_keeps_its_limit_price_and_no_trail_sends_zero():
    fake = FakeSuper(order_status={"orderStatus": "PENDING"})
    _broker(fake).place(_intent(order_type=OrderType.LIMIT, limit_price=21_990.0, meta={"bracket": {"stop": 21_900.0, "target": 22_200.0}}), _nifty(), 22_000.0)
    sent = fake.calls["super"]
    assert sent["order_type"] == "LIMIT" and sent["price"] == 21_990.0 and sent["trailing_jump"] == 0.0


def test_a_short_bracket_is_validated_on_the_other_side():
    fake = FakeSuper()
    ok = _broker(fake).place(_intent(side=Side.SELL, meta={"bracket": {"stop": 22_100.0, "target": 21_800.0}}), _nifty(), 22_000.0)
    assert ok.ok and "super" in fake.calls


def test_an_incoherent_bracket_is_refused_before_anything_is_sent():
    fake = FakeSuper()
    res = _broker(fake).place(_intent(meta={"bracket": {"stop": 22_100.0, "target": 21_800.0}}), _nifty(), 22_000.0)  # inverted for a BUY
    assert res.ok is False and "bracket" in res.message.lower()
    assert "super" not in fake.calls and "place" not in fake.calls


def test_orders_without_a_bracket_or_on_a_client_without_super_support_use_the_normal_path():
    fake = FakeSuper()
    assert _broker(fake).place(_intent(), _nifty(), 22_000.0).ok and "place" in fake.calls and "super" not in fake.calls
    plain = FakeDhan()  # an SDK/adapter that has no place_super_order
    b = _broker(plain)
    assert not b.supports_super_order(_intent(meta={"bracket": BR}))
    b.place(_intent(meta={"bracket": BR}), _nifty(), 22_000.0)
    assert "place" in plain.calls  # falls back; the loop's software bracket then protects it


def test_the_http_adapter_maps_the_fields_dhan_expects():
    class _Client:
        client_id = "1000000001"

        def __init__(self):
            self.sent = None

        def place_super_order(self, payload):
            self.sent = payload
            return {"orderId": "9", "orderStatus": "PENDING"}

    c = _Client()
    out = DhanHttpAdapter(c).place_super_order(
        security_id="14366", exchange_segment="NSE_EQ", transaction_type="BUY", quantity=1, order_type="LIMIT", product_type="CNC",
        price=13.0, target_price=14.0, stop_loss_price=12.5, trailing_jump=0.1, tag="t1")
    assert out["status"] == "success" and out["data"]["orderId"] == "9"
    assert c.sent == {"transactionType": "BUY", "exchangeSegment": "NSE_EQ", "productType": "CNC", "orderType": "LIMIT", "securityId": "14366",
                      "quantity": 1, "price": 13.0, "targetPrice": 14.0, "stopLossPrice": 12.5, "trailingJump": 0.1, "correlationId": "t1"}


def test_the_client_posts_a_super_order_to_the_fake_dhan_server():
    with FakeDhanServer() as srv:
        client = DhanClient("1000000001", "fake-jwt-token", srv.v2_url)
        ok = client.place_super_order({"transactionType": "BUY", "exchangeSegment": "NSE_EQ", "productType": "CNC", "orderType": "MARKET",
                                       "securityId": "14366", "quantity": 1, "price": 13.0, "targetPrice": 14.0, "stopLossPrice": 12.5, "trailingJump": 0.0})
        assert ok["orderId"] and ok["orderStatus"] in ("PENDING", "TRADED")
        with pytest.raises(DhanAPIError):  # a BUY whose stop is above its target is rejected by the server
            client.place_super_order({"transactionType": "BUY", "exchangeSegment": "NSE_EQ", "productType": "CNC", "orderType": "MARKET",
                                      "securityId": "14366", "quantity": 1, "price": 13.0, "targetPrice": 12.0, "stopLossPrice": 14.0, "trailingJump": 0.0})


def test_equity_cash_orders_work_too():
    fake = FakeSuper()
    res = _broker(fake).place(_intent(symbol="RELIANCE", quantity=1, meta={"bracket": {"stop": 2_850.0, "target": 2_990.0}}), _equity(), 2_900.0)
    assert res.ok and fake.calls["super"]["exchange_segment"] == "NSE_EQ"
