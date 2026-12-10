"""Fix plan P5-5: the nightly's constants live in one typed `DataCommandSettings`; defaults are today's values and
every field can be overridden from the environment (`.env`), validated."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from algo_dashboard.ops import nightly
from algo_dashboard.ops.data_settings import DataCommandSettings
from algo_dashboard.ops.launchd import NIGHTLY_NSE_DATASETS


def test_defaults_equal_the_constants_in_use_today():
    s = DataCommandSettings()
    assert (s.step_timeout_s, s.nse_timeout_s, s.sync_timeout_s) == (1800, 7200, 21600)
    assert (s.catch_up_days, s.retry_wait_s, s.token_horizon_hours) == (60, 300, 3)
    assert s.nse_datasets == NIGHTLY_NSE_DATASETS


def test_environment_overrides(monkeypatch):
    env = {"ALGOD_NIGHTLY_SYNC_TIMEOUT_S": "100", "ALGOD_NIGHTLY_CATCH_UP_DAYS": "10",
           "ALGOD_NIGHTLY_NSE_DATASETS": "bhavcopy, fo_ban"}
    s = DataCommandSettings.load(env)
    assert s.sync_timeout_s == 100 and s.catch_up_days == 10 and s.nse_datasets == ("bhavcopy", "fo_ban")
    assert s.nse_timeout_s == 7200  # untouched


@pytest.mark.parametrize("env", [{"ALGOD_NIGHTLY_CATCH_UP_DAYS": "0"}, {"ALGOD_NIGHTLY_RETRY_WAIT_S": "x"},
                                 {"ALGOD_NIGHTLY_NSE_DATASETS": "bhavcopy,nope"}])
def test_invalid_values_are_rejected(env):
    with pytest.raises(ValueError):
        DataCommandSettings.load(env)


def test_build_steps_follow_the_settings():
    cfg = DataCommandSettings(sync_timeout_s=5, nse_timeout_s=6, catch_up_days=3, nse_datasets=("bhavcopy",))
    steps = {s.name: s for s in nightly.build_steps("algod", date(2026, 12, 10), cfg)}
    assert steps["data-sync"].timeout_s == 5 and steps["nse-fetch"].timeout_s == 6
    assert steps["nse-fetch"].argv == ["algod", "nse-fetch", "bhavcopy", "--since-last-ok"]
    assert steps["constituents-scan"].argv[3] == "2026-12-07"
    assert steps["nse-fetch"].argv is not None and "--max-days" not in steps["nse-fetch"].argv


def test_token_horizon_and_retry_wait_follow_the_settings():
    cfg = DataCommandSettings(token_horizon_hours=1)
    start = datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc)
    soon = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)
    assert nightly._token_warning(soon, start, cfg) is None
    assert nightly._token_warning(soon, start) is not None  # default 3 h
