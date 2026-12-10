"""Fix plan P8-5 — `nse-prices` only works on symbols whose inputs changed since the last run: a new NSE row, or a changed
stored daily series (a Dhan rebase). `--full` (the Friday nightly) rechecks everything. Counters say what was skipped."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.data import nse_prices as npx


def _rows(symbols_days: dict[str, int]) -> pd.DataFrame:
    parts = []
    for sym, n in symbols_days.items():
        days = pd.bdate_range("2020-01-01", periods=n)
        c = 100 * np.exp(np.cumsum(np.random.default_rng(len(sym)).normal(0, 0.005, n)))
        parts.append(pd.DataFrame({"trade_date": days, "symbol": sym, "series": "EQ", "open": c, "high": c * 1.01,
                                   "low": c * 0.99, "close": c, "volume": 1000.0, "isin": "INE000A01010"}))
    return pd.concat(parts, ignore_index=True)


@pytest.fixture
def world(tmp_path, monkeypatch):
    state = {"rows": _rows({"AAA": 40, "BBB": 40})}
    monkeypatch.setattr(npx, "load_bhavcopy", lambda data_dir, symbols=None: state["rows"])
    return tmp_path, state


def _run(root, **kw):
    return npx.run(root, {"AAA", "BBB"}, [], state_path=root / "state" / "nse_prices.json", **kw)


def test_first_run_builds_everything_and_the_second_skips_everything(world):
    root, _ = world
    first = _run(root)
    assert first["built"] == 2 and first["skipped_unchanged"] == 0
    second = _run(root)
    assert second["built"] == 0 and second["skipped_unchanged"] == 2


def test_only_the_symbol_with_a_new_nse_day_is_processed(world):
    root, state = world
    _run(root)
    state["rows"] = _rows({"AAA": 41, "BBB": 40})  # one new session for AAA only
    again = _run(root)
    assert again["built"] == 1 and again["skipped_unchanged"] == 1


def test_a_changed_stored_series_is_reprocessed(world):
    root, _ = world
    _run(root)
    path = root / "daily" / "BBB.parquet"
    frame = pd.read_parquet(path)
    frame.to_parquet(path)  # rewritten (as a rebase would): new mtime
    import os

    os.utime(path, ns=(1, 1))
    again = _run(root)
    assert again["built"] == 1 and again["skipped_unchanged"] == 1


def test_full_rechecks_everything(world):
    root, _ = world
    _run(root)
    full = _run(root, full=True)
    assert full["built"] == 2 and full["skipped_unchanged"] == 0


def test_no_state_path_keeps_the_old_behaviour(world):
    root, _ = world
    assert npx.run(root, {"AAA", "BBB"}, [])["built"] == 2
    assert npx.run(root, {"AAA", "BBB"}, [])["built"] == 2  # rebuilt, never skipped


def test_nightly_rechecks_everything_on_fridays_only():
    from datetime import date

    from algo_dashboard.ops.nightly import build_steps

    def argv(day):
        return next(s.argv for s in build_steps("algod", day) if s.name == "nse-prices")

    assert argv(date(2026, 12, 10)) == ["algod", "nse-prices"]            # Thursday
    assert argv(date(2026, 12, 11)) == ["algod", "nse-prices", "--full"]  # Friday
