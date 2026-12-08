"""M26.3 — intraday margin per symbol from the latest margin-sheet snapshot in the DB: 1 / min(leverage, cap)."""

from __future__ import annotations

from datetime import date

import pytest

from algo_dashboard.db import Database
from algo_dashboard.services.margins import intraday_margin_rates


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "algo.db")
    with d.transaction() as conn:
        conn.executemany("INSERT INTO equity_leverage VALUES (?, ?, ?, ?, ?, ?)", [
            ("2026-12-01", "RELIANCE", "INE002A01018", "4", None, None),
            ("2026-12-08", "RELIANCE", "INE002A01018", "5", "4", None),
            ("2026-12-08", "SMALL", "INE000000001", "1", None, None),
            ("2026-12-08", "NOMIS", "INE000000002", None, None, "1"),
            ("2026-12-08", "ZEAL", "INE0PPS01018", "5", None, None),   # one symbol, two companies:
            ("2026-12-08", "ZEAL", "INE819S01025", "1", None, None),   # take the lower leverage
        ])
    return d


def test_rate_is_one_over_the_capped_leverage(db):
    out = intraday_margin_rates(db, ["RELIANCE", "SMALL", "NOMIS", "ZEAL", "ABSENT"], cap=2.0)
    assert out.snapshot_date == date(2026, 12, 8)
    assert out.rates == {"RELIANCE": 0.5, "SMALL": 1.0, "NOMIS": 1.0, "ZEAL": 1.0, "ABSENT": 1.0}
    assert out.missing == ["ABSENT"]
    assert intraday_margin_rates(db, ["RELIANCE"], cap=5.0).rates == {"RELIANCE": 0.2}


def test_snapshot_on_or_before_a_date(db):
    out = intraday_margin_rates(db, ["RELIANCE"], cap=5.0, on_or_before=date(2026, 12, 5))
    assert out.snapshot_date == date(2026, 12, 1) and out.rates == {"RELIANCE": 0.25}


def test_no_snapshot_means_cash_for_everything_and_says_so(tmp_path):
    out = intraday_margin_rates(Database(tmp_path / "empty.db"), ["RELIANCE"], cap=2.0)
    assert out.snapshot_date is None and out.rates == {"RELIANCE": 1.0} and out.missing == ["RELIANCE"]
    assert "margins-import" in out.warning()


def test_a_run_config_records_the_rates_and_the_engine_uses_them(db):
    from algo_dashboard.services import backtest as bt
    from algo_dashboard.services.app_settings import put_settings

    put_settings(db, {"margins": {"equity_intraday_leverage_cap": 3}})
    config = {"symbols": [{"symbol": "RELIANCE", "segment": "NSE_EQ"}, {"symbol": "NIFTY-FUT", "segment": "NSE_FNO"}]}
    warning = bt.resolve_intraday_margin(config, db)
    assert config["intraday_margin"] == {"snapshot_date": "2026-12-08", "cap": 3.0, "rates": {"RELIANCE": pytest.approx(1 / 3)}}
    assert "2026-12-08" in warning and "cap 3x" in warning
    again = dict(config)
    assert bt.resolve_intraday_margin(again, db) == warning and again["intraday_margin"] is config["intraday_margin"]  # kept

    assert bt._engine_margin_kwargs(config) == {"intraday_margin": config["intraday_margin"]["rates"]}
    assert bt._engine_margin_kwargs({}) == {}
