"""Characterization of services/broker.ip_status (python-doctor refactor safety net): every branch of the whitelist
verdict, the registered-IP filtering, and both errors."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from algo_dashboard.errors import AppError
from algo_dashboard.services import broker


def _setup(monkeypatch, items=None, raises=None, creds=True):
    monkeypatch.setattr(broker.Settings, "load", classmethod(lambda cls: NS(has_dhan_credentials=creds)))
    monkeypatch.setattr(broker, "utc_iso", lambda *a: "T")

    class Client:
        def get_ip(self):
            if raises:
                raise raises
            return items or []

    monkeypatch.setattr(broker, "_client", lambda s: Client())


def _ip(**kw):
    base = {"primaryIP": None, "secondaryIP": None, "detectedIP": None, "ipMatchStatus": None, "ordersAllowed": None}
    return NS(**{**base, **kw})


@pytest.mark.parametrize(("items", "current", "expect"), [
    # Dhan's ordersAllowed wins over everything
    ([_ip(primaryIP="1.1.1.1", ipMatchStatus="MISMATCH", ordersAllowed=True)], "9.9.9.9",
     {"whitelisted": True, "orders_allowed": True, "ip_match_status": "MISMATCH", "registered_ips": ["1.1.1.1"]}),
    ([_ip(ordersAllowed=False, ipMatchStatus="MATCH")], "1.1.1.1", {"whitelisted": False, "orders_allowed": False}),
    # then ipMatchStatus (case/space-normalised)
    ([_ip(ipMatchStatus=" match ", detectedIP=" 2.2.2.2 ")], None,
     {"whitelisted": True, "ip_match_status": "MATCH", "dhan_detected_ip": "2.2.2.2"}),
    ([_ip(ipMatchStatus="MISMATCH")], "1.1.1.1", {"whitelisted": False}),
    # then our egress IP against the registered list
    ([_ip(primaryIP=" 1.1.1.1 ", secondaryIP="NA"), _ip(primaryIP="", secondaryIP="3.3.3.3")], "3.3.3.3",
     {"whitelisted": True, "registered_ips": ["1.1.1.1", "3.3.3.3"]}),
    ([_ip(primaryIP="na", secondaryIP="  ")], "1.1.1.1", {"whitelisted": False, "registered_ips": []}),
    ([_ip(primaryIP="1.1.1.1")], None, {"whitelisted": None, "current_ip": None}),
    ([], "", {"whitelisted": None, "registered_ips": []}),
    # the last item's Dhan fields win; ordersAllowed 0 is a real value
    ([_ip(detectedIP="a", ipMatchStatus="MATCH"), _ip(detectedIP="b", ipMatchStatus="MISMATCH", ordersAllowed=0)], "x",
     {"dhan_detected_ip": "b", "ip_match_status": "MISMATCH", "orders_allowed": False, "whitelisted": False}),
])
def test_verdict_branches(monkeypatch, items, current, expect):
    _setup(monkeypatch, items)
    out = broker.ip_status(resolver=lambda: current)
    assert {k: out[k] for k in expect} == expect
    assert out["checked_at"] == "T" and out["note"].startswith("Static IPs are managed")
    assert list(out) == ["current_ip", "dhan_detected_ip", "ip_match_status", "orders_allowed", "registered_ips",
                         "whitelisted", "checked_at", "note"]


def test_no_credentials_is_412(monkeypatch):
    _setup(monkeypatch, creds=False)
    with pytest.raises(AppError) as e:
        broker.ip_status(resolver=lambda: "1.1.1.1")
    assert e.value.http_status == 412 and str(e.value) == "No credentials configured — PUT /api/v1/broker/credentials first"


def test_upstream_failure_is_502_naming_only_the_type(monkeypatch):
    _setup(monkeypatch, raises=RuntimeError("token=SECRET"))
    with pytest.raises(AppError) as e:
        broker.ip_status(resolver=lambda: "1.1.1.1")
    assert e.value.http_status == 502 and str(e.value) == "Could not fetch registered static IPs from Dhan: RuntimeError"
