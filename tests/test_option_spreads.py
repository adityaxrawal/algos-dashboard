"""M19 / QS-STR-08 — the option-spread sampler: spreads in ticks by signed moneyness from a Dhan chain snapshot."""

from __future__ import annotations

from algo_dashboard.data.option_spreads import chain_rows, summarise


def _chain():
    def leg(bid, ask):
        return {"bid": bid, "ask": ask, "security_id": "1"}

    return {"spot": 25_010.0, "strikes": {
        24_900.0: {"CE": leg(150.0, 150.5), "PE": leg(40.0, 40.1)},
        24_950.0: {"CE": leg(110.0, 110.2), "PE": leg(0.0, 55.0)},   # one-sided: skipped
        25_000.0: {"CE": leg(80.0, 80.1), "PE": leg(70.0, 70.15)},
        25_050.0: {"CE": leg(55.0, 55.1), "PE": leg(99.0, 98.0)},    # crossed: skipped
        25_100.0: {"CE": leg(35.0, 35.05), "PE": leg(130.0, 130.3)},
        25_400.0: {"CE": leg(5.0, 5.05), "PE": leg(400.0, 401.0)},   # beyond ATM ± 2: ignored
    }}


def test_rows_are_signed_otm_positive_and_skip_bad_books():
    rows, skipped = chain_rows("NIFTY", _chain(), steps_each_side=2)
    by = {(r["strike"], r["type"]): r for r in rows}
    assert skipped == 2 and (25_400.0, "CE") not in by
    assert by[(25_100.0, "CE")]["moneyness"] == 2 and by[(24_900.0, "PE")]["moneyness"] == 2   # both OTM
    assert by[(24_900.0, "CE")]["moneyness"] == -2 and by[(25_000.0, "PE")]["moneyness"] == 0
    assert by[(24_900.0, "CE")]["spread_ticks"] == 10 and by[(25_000.0, "PE")]["spread_ticks"] == 3


def test_summary_gives_median_by_moneyness_and_overall():
    rows, _ = chain_rows("NIFTY", _chain(), steps_each_side=2)
    s = summarise(rows)["NIFTY"]
    assert s["0"] == {"n": 2, "median_ticks": 2.5, "p75_ticks": 3, "max_ticks": 3}
    assert s["all"]["n"] == len(rows) and list(s)[-1] == "all"


def test_an_empty_or_spotless_chain_gives_nothing():
    assert chain_rows("NIFTY", {"spot": 0, "strikes": {}}) == ([], 0)


def test_cli_samples_the_fake_dhan_chain_and_writes_a_report(tmp_path, monkeypatch, capsys):
    import argparse
    import json
    from datetime import datetime

    import pytest
    from test_option_chain_client import EXPIRY, PAYLOAD

    from algo_dashboard import cli
    from algo_dashboard.clock import IST
    from algo_dashboard.config import Settings
    from algo_dashboard.data.dhan_client import DhanClient
    from algo_dashboard.data.rate_limiter import DhanRateLimiter
    from algo_dashboard.testing import FakeDhanServer

    args = argparse.Namespace(underlying=["NIFTY"], samples=1, interval=0.0, strikes=2, force=False)
    settings = Settings(dhan_client_id="1000000001", dhan_access_token="fake-jwt-token", data_dir=tmp_path)
    monkeypatch.setattr("algo_dashboard.clock.RealClock.now_ist", lambda self: datetime(2026, 12, 4, 11, 0, tzinfo=IST))  # a Friday session
    with FakeDhanServer() as srv:
        srv.state.option_expiries = ["2026-12-15", EXPIRY]
        srv.state.option_chains[EXPIRY] = PAYLOAD
        monkeypatch.setattr(cli, "_client", lambda s: DhanClient("1000000001", "fake-jwt-token", base_url=srv.v2_url,
                                                                 rate_limiter=DhanRateLimiter(enabled=False)))
        cli.cmd_option_spreads(args, settings)
    report = json.loads(capsys.readouterr().out)
    assert report["expiries"] == {"NIFTY": EXPIRY}  # the nearest listed expiry
    assert report["spread_ticks"]["NIFTY"]["0"]["median_ticks"] == 4  # 140.1 / 140.3 and 124.7 / 124.9 at ATM
    assert (tmp_path / "reports" / "option-spreads-20261204.jsonl").read_text().count("\n") == 2

    monkeypatch.setattr("algo_dashboard.clock.RealClock.now_ist", lambda self: datetime(2026, 12, 5, 11, 0, tzinfo=IST))  # Saturday
    with pytest.raises(SystemExit, match="outside market hours"):
        cli.cmd_option_spreads(args, settings)
