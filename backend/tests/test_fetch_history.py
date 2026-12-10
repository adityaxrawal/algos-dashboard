"""`algod fetch-history` daily: a short window tops up the stored history and never replaces it (a `--from` one
week ago once wiped 118 full histories down to 5 bars). If Dhan's prices on the overlapping day moved by one ratio (a
split re-adjusted the series), the whole history is fetched again (the sync worker's rebase, M32.14; fix plan P3-2)."""

from __future__ import annotations

import pandas as pd

from algo_dashboard import cli
from algo_dashboard.data.store import BarStore


def _bars(start: str, n: int, scale: float = 1.0) -> pd.DataFrame:
    idx = pd.bdate_range(start, periods=n, tz="Asia/Kolkata")
    close = pd.Series([100.0 + i for i in range(n)], index=idx)
    prices = pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close}) * scale
    return prices.assign(volume=1000.0)


class _Client:
    def __init__(self, full: pd.DataFrame) -> None:
        self.full, self.calls = full, []

    def historical_daily(self, security_id, exchange_segment, instrument, from_date, to_date, oi=False):
        self.calls.append(from_date)
        f = self.full
        return f[(f.index >= pd.Timestamp(from_date, tz="Asia/Kolkata")) & (f.index <= pd.Timestamp(to_date, tz="Asia/Kolkata"))]


def _run(tmp_path, monkeypatch, client, start):
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_client", lambda settings: client)
    cli.main(["fetch-history", "--symbols", "ABC:123", "--from", start, "--to", "2025-03-31"])
    return BarStore(tmp_path).load("ABC", "daily")


def test_short_daily_fetch_appends_instead_of_replacing(tmp_path, monkeypatch):
    history = _bars("2025-01-01", 60)
    BarStore(tmp_path).save("ABC", history.iloc[:55], "daily")
    out = _run(tmp_path, monkeypatch, _Client(history), "2025-03-17")
    assert len(out) == 60 and out["close"].iloc[0] == 100.0 and out["close"].iloc[-1] == 159.0


def test_readjusted_overlap_refetches_the_whole_history(tmp_path, monkeypatch):
    BarStore(tmp_path).save("ABC", _bars("2025-01-01", 55), "daily")
    adjusted = _bars("2025-01-01", 60, scale=0.5)  # a 2:1 split: Dhan now serves every old price halved
    client = _Client(adjusted)
    out = _run(tmp_path, monkeypatch, client, "2025-03-17")
    assert client.calls == ["2025-03-18", "2000-01-01"]  # from the last stored session; then the full history
    assert len(out) == 60 and out["close"].iloc[0] == 50.0


def test_one_symbol_failing_does_not_stop_the_rest_and_the_command_still_fails(tmp_path, monkeypatch, capsys):
    """`make data-dhan` fetches ~500 stocks in one call: one bad symbol must not drop the ones after it."""
    import pytest

    from algo_dashboard.data.dhan_client import DhanAPIError

    history = _bars("2025-01-01", 20)

    class Flaky(_Client):
        def historical_daily(self, security_id, *args, **kw):
            if security_id == "1":
                raise DhanAPIError("HTTP 400: DH-905 bad security id")
            return super().historical_daily(security_id, *args, **kw)

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_client", lambda settings: Flaky(history))
    with pytest.raises(SystemExit) as exit_:
        cli.main(["fetch-history", "--symbols", "BAD:1", "GOOD:2", "--from", "2025-01-01", "--to", "2025-03-31"])
    assert exit_.value.code == 1 and "BAD" in capsys.readouterr().err  # exit_codes.PARTIAL
    assert len(BarStore(tmp_path).load("GOOD", "daily")) == 20


def test_an_auth_error_stops_fetch_history_at_once(tmp_path, monkeypatch, capsys):
    import pytest

    from algo_dashboard.data.dhan_client import DhanAuthError

    class Expired(_Client):
        def historical_daily(self, security_id, exchange_segment, instrument, from_date, to_date, oi=False):
            self.calls.append(from_date)
            raise DhanAuthError("HTTP 401: token expired")

    client = Expired(_bars("2025-01-01", 5))
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_client", lambda settings: client)
    with pytest.raises(SystemExit) as exit_:
        cli.main(["fetch-history", "--symbols", "A:1", "B:2", "C:3", "--from", "2025-01-01", "--to", "2025-03-31"])
    assert exit_.value.code == 2 and "token" in capsys.readouterr().err  # exit_codes.AUTH
    assert len(client.calls) == 1
