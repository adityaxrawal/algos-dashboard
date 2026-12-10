"""Characterization of services/alerts.put_config (python-doctor refactor safety net): exact messages, which check
wins when several keys are bad, and what a valid body stores."""

from __future__ import annotations

import pytest

from algo_dashboard.db import Database
from algo_dashboard.errors import AppError
from algo_dashboard.services import alerts

EV = "events must map fill, order_reject, error, kill_switch, token_expiry, data_health, daily_summary to booleans"
REC = "recipients must be at most 10 valid email addresses"
TIME = "daily_summary_time must be HH:MM"


@pytest.fixture()
def db(tmp_path):
    return Database(tmp_path / "algo.db")


@pytest.mark.parametrize(("body", "message"), [
    ({"zeta": 1, "alpha": 2}, "Unknown alert setting 'alpha'"),
    ({"events": []}, EV),
    ({"events": {"nope": True}}, EV),
    ({"events": {"fill": 1}}, EV),
    ({"recipients": "a@b.co"}, REC),
    ({"recipients": [f"u{i}@x.io" for i in range(11)]}, REC),
    ({"recipients": ["not-an-email"]}, REC),
    ({"recipients": [3]}, REC),
    ({"daily_summary_time": "24:00"}, TIME),
    ({"daily_summary_time": 930}, TIME),
    ({"events": {"x": 1}, "recipients": "bad", "daily_summary_time": "x"}, EV),   # events checked first
    ({"recipients": "bad", "daily_summary_time": "x"}, REC),                        # then recipients
])
def test_invalid_bodies_exact_message(db, body, message):
    with pytest.raises(AppError) as e:
        alerts.put_config(db, body)
    assert str(e.value) == message and e.value.http_status == 400 and e.value.error_code == "INVALID_PARAMS"


def test_a_failed_put_stores_nothing(db):
    alerts.put_config(db, {"recipients": ["a@b.co"]})
    with pytest.raises(AppError):
        alerts.put_config(db, {"events": {"fill": True}, "daily_summary_time": "99:99"})
    cfg = alerts.get_config(db)
    assert cfg["events"]["fill"] is False and cfg["recipients"] == ["a@b.co"]


def test_valid_bodies_merge_and_store(db):
    out = alerts.put_config(db, {"events": {"fill": True}, "recipients": [" a@b.co ", "c@d.io"]})
    assert out["events"] == {**alerts.DEFAULTS["events"], "fill": True}
    assert out["recipients"] == ["a@b.co", "c@d.io"] and out["daily_summary_time"] == "16:00"
    out = alerts.put_config(db, {"daily_summary_time": "09:05", "events": {"error": False}})
    assert out["events"] == {**alerts.DEFAULTS["events"], "fill": True, "error": False}
    assert out["recipients"] == ["a@b.co", "c@d.io"] and out["daily_summary_time"] == "09:05"
    assert alerts.put_config(db, {"recipients": []})["recipients"] == []
    assert alerts.put_config(db, {})["daily_summary_time"] == "09:05"
