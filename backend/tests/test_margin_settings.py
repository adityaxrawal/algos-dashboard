"""M26.1 / M26.3 — margin settings: the Dhan margin sheet id and the equity intraday leverage cap live in Settings."""

from __future__ import annotations

import pytest

from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.services import app_settings


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "algo.db")


def test_margin_defaults(db):
    m = app_settings.get_defaults(db)["margins"]
    assert m == {"sheet_id": "1zqhM3geRNW_ZzEx62y0W5U2ZlaXxG-NDn0V8sJk5TQ4", "equity_intraday_leverage_cap": 2.0}


def test_margin_settings_are_editable_and_validated(db):
    out = app_settings.put_settings(db, {"margins": {"equity_intraday_leverage_cap": 3}})
    assert out["defaults"]["margins"]["equity_intraday_leverage_cap"] == 3.0
    assert out["defaults"]["margins"]["sheet_id"].startswith("1zqh")
    out = app_settings.put_settings(db, {"margins": {"sheet_id": " abcDEF_123-x "}})
    assert out["defaults"]["margins"]["sheet_id"] == "abcDEF_123-x"
    for bad in ({"equity_intraday_leverage_cap": 0.5}, {"equity_intraday_leverage_cap": 6}, {"equity_intraday_leverage_cap": True},
                {"sheet_id": ""}, {"sheet_id": "https://evil/x"}, {"nope": 1}):
        with pytest.raises(AppError):
            app_settings.put_settings(db, {"margins": bad})
