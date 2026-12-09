"""Shared fixtures: synthetic OHLCV frames."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from algo_dashboard.paths import REPO_ROOT
from algo_dashboard.types import Instrument, Segment

# --- Hermetic tests: never read the developer's real .env and never touch the real SMTP/Dhan. -----------------------
# Without this, `make verify` loaded real SMTP credentials from .env and sent test alerts through the developer's
# Gmail to fake recipients (me@example.com), producing bounce emails.
_SECRET_PREFIXES = ("SMTP_", "DHAN_", "ALERT_", "API_TOKEN")


def _scrub_env() -> None:
    import os

    for key in list(os.environ):
        if key.startswith(_SECRET_PREFIXES):
            os.environ.pop(key, None)


_scrub_env()


def _research_sandbox() -> None:
    """Point ALGO_RESEARCH_DIR at a throwaway copy of docs/research for the whole session (set before any test or
    spawned server starts). Without it, API tests that run backtests for unregistered strategies appended rows to the
    repo's git-tracked docs/research/exploration.md; tests that need a specific dir still monkeypatch it."""
    import atexit
    import os
    import shutil
    import tempfile
    from pathlib import Path

    src = REPO_ROOT / "docs" / "research"
    tmp = Path(tempfile.mkdtemp(prefix="algo-research-"))
    shutil.copytree(src, tmp / "research")
    os.environ["ALGO_RESEARCH_DIR"] = str(tmp / "research")
    atexit.register(shutil.rmtree, tmp, True)


_research_sandbox()


def _data_sandbox() -> None:
    """Point ALGO_DATA_DIR at a throwaway dir for the session. Without it, a test that starts the API with default
    settings made the lifespan create `backend/data/state/dhan_budget.db` (M32.2) in the working tree; tests that need
    their own data dir still monkeypatch it."""
    import atexit
    import os
    import shutil
    import tempfile

    tmp = tempfile.mkdtemp(prefix="algo-data-")
    os.environ.setdefault("ALGO_DATA_DIR", tmp)
    os.environ.setdefault("ALGO_SERVER_LOCK", "0")  # M32.11: many app instances share this dir in one process
    atexit.register(shutil.rmtree, tmp, True)


_data_sandbox()


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch):
    import smtplib
    from pathlib import Path

    from algo_dashboard import config

    real_env = (REPO_ROOT / ".env").resolve()
    real_loader = config._load_dotenv
    # Skip only the developer's real .env; tests that point at their own temp env file still exercise the loader.
    monkeypatch.setattr(config, "_load_dotenv", lambda path: None if Path(path).resolve() == real_env else real_loader(path))

    def _no_real_smtp(*a, **kw):
        raise AssertionError("tests must not open a real SMTP connection — inject a transport")

    monkeypatch.setattr(smtplib, "SMTP", _no_real_smtp)
    yield
    # A test that loads its own temp .env writes credentials straight into os.environ (not via monkeypatch); drop
    # them so a later Settings.load() cannot build a real DhanClient against api.dhan.co.
    _scrub_env()


@pytest.fixture
def daily_frame() -> pd.DataFrame:
    rng = np.random.default_rng(42)
    n = 120
    idx = pd.bdate_range("2024-01-01", periods=n)
    close = 100 + np.cumsum(rng.normal(0.05, 1.0, n))
    high = close + rng.uniform(0.2, 1.2, n)
    low = close - rng.uniform(0.2, 1.2, n)
    open_ = close + rng.normal(0, 0.4, n)
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": rng.integers(10_000, 100_000, n)},
        index=idx,
    )


@pytest.fixture
def intraday_frame() -> pd.DataFrame:
    """Three sessions of 5-minute bars, 09:15-15:00."""
    rng = np.random.default_rng(7)
    frames = []
    for day in pd.bdate_range("2024-06-03", periods=3):
        times = pd.date_range(f"{day.date()} 09:15", f"{day.date()} 15:00", freq="5min")
        n = len(times)
        close = 22000 + np.cumsum(rng.normal(0, 12, n))
        frames.append(
            pd.DataFrame(
                {
                    "open": close + rng.normal(0, 3, n),
                    "high": close + rng.uniform(2, 15, n),
                    "low": close - rng.uniform(2, 15, n),
                    "close": close,
                    "volume": rng.integers(1_000, 20_000, n),
                },
                index=times,
            )
        )
    return pd.concat(frames)


@pytest.fixture
def equity_instrument() -> Instrument:
    return Instrument("1", "TEST", Segment.NSE_EQ, "EQUITY", lot_size=1, margin_pct=1.0)


@pytest.fixture
def fut_instrument() -> Instrument:
    return Instrument("13", "NIFTY", Segment.NSE_FNO, "FUTIDX", lot_size=75, margin_pct=0.12)
