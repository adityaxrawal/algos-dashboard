from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock

import pandas as pd
import pytest

from algo_dashboard.data.dhan_client import DhanClient
from algo_dashboard.jobs import JobRunner, _resolve_date_range, _shift_months


def test_shift_months_handles_leap_and_month_end():
    assert _shift_months(date(2024, 2, 29), 60) == date(2019, 2, 28)
    assert _shift_months(date(2024, 2, 29), 120) == date(2014, 2, 28)
    assert _shift_months(date(2026, 3, 31), 1) == date(2026, 2, 28)


def test_resolve_date_range_5y_and_10y():
    from_5y, to_5y, warn_5y = _resolve_date_range({"range": "5y", "to_date": "2026-11-29"})
    assert (from_5y, to_5y, warn_5y) == ("2021-11-29", "2026-11-29", None)

    from_10y, to_10y, warn_10y = _resolve_date_range({"range": "10y", "to_date": "2026-11-29"})
    assert (from_10y, to_10y, warn_10y) == ("2016-11-29", "2026-11-29", None)

    from_all, to_all, warn_all = _resolve_date_range({"range": "all", "to_date": "2026-11-29"})
    assert (from_all, to_all, warn_all) == (None, "2026-11-29", None)


def test_resolve_date_range_clamps_intraday_to_5y():
    from_d, to_d, warn = _resolve_date_range({"range": "10y"}, max_years=5)
    expected_min = _shift_months(date.today(), 60).isoformat()
    assert from_d == expected_min
    assert to_d == date.today().isoformat()
    assert warn is not None and "5Y intraday limit" in warn


def test_resolve_date_range_rejects_inverted_and_invalid_dates():
    with pytest.raises(ValueError, match="must be <= to_date"):
        _resolve_date_range({"from_date": "2026-11-29", "to_date": "2020-01-01"})

    with pytest.raises(ValueError):
        _resolve_date_range({"from_date": "not-a-date", "to_date": "2026-11-29"})

    with pytest.raises(ValueError, match="Unsupported range preset"):
        _resolve_date_range({"range": "99y"})


def test_dhan_client_historical_daily_inverted_dates_returns_empty():
    client = DhanClient("cid", "tok")
    client._request = MagicMock()
    df = client.historical_daily("13", "IDX_I", "INDEX", "2026-11-29", "2020-01-01")
    assert df.empty
    client._request.assert_not_called()


def test_dhan_client_intraday_minute_clamps_over_5y():
    client = DhanClient("cid", "tok")
    client._request = MagicMock(return_value={})
    too_old = (date.today() - timedelta(days=365 * 10)).isoformat()
    end = (date.today() - timedelta(days=365 * 4)).isoformat()
    df = client.intraday_minute("13", "IDX_I", "INDEX", too_old, end, interval=5)
    assert isinstance(df, pd.DataFrame)
    assert client._request.called
    first_call_payload = client._request.call_args_list[0].args[2]
    assert first_call_payload["fromDate"][:10] >= (date.today() - timedelta(days=366 * 5)).isoformat()


def test_job_runner_deduplicates_active_jobs():
    import threading

    runner = JobRunner(max_workers=2)
    gate = threading.Event()

    def slow_job(_log):
        gate.wait(timeout=2)
        return {"ok": True}

    j1 = runner.submit("data_fetch", slow_job, dedupe_key="same-key")
    j2 = runner.submit("data_fetch", slow_job, dedupe_key="same-key")
    assert j1["job_id"] == j2["job_id"]
    gate.set()
