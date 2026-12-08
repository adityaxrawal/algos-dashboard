"""M27.6 — live capital and the sleeve split live in Settings (owner 2026-12-08: ₹6 L = equity ₹3 L / F&O ₹2.5 L / cash
₹0.5 L; stops account 15 %, equity sleeve 15 %, F&O sleeve 20 %). A gate run with capital_source "sleeve" reads them."""

from __future__ import annotations

from decimal import Decimal

import pytest

from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.services import app_settings


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "algo.db")


def test_capital_defaults_are_the_owners_split(db):
    c = app_settings.get_defaults(db)["capital"]
    assert c == {"live": "600000", "equity": "300000", "fno": "250000",
                 "account_stop_pct": 15.0, "equity_stop_pct": 15.0, "fno_stop_pct": 20.0}
    assert app_settings.sleeve_capital(db, "fno") == Decimal(250000)
    assert app_settings.sleeve_stop_pct(db, "equity") == 15.0


def test_capital_is_editable_and_validated(db):
    out = app_settings.put_settings(db, {"capital": {"live": "700000", "fno": "300000"}})
    assert out["defaults"]["capital"]["fno"] == "300000" and out["defaults"]["capital"]["equity"] == "300000"
    assert app_settings.sleeve_capital(db, "fno") == Decimal(300000)
    for bad in ({"fno": "500000"},                 # equity + fno > live
                {"live": "-1"}, {"equity": "abc"}, {"fno": 0},
                {"fno_stop_pct": 0}, {"equity_stop_pct": 101}, {"account_stop_pct": True}, {"nope": 1}):
        with pytest.raises(AppError):
            app_settings.put_settings(db, {"capital": bad})
    with pytest.raises(AppError):
        app_settings.sleeve_capital(db, "crypto")
