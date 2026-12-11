"""M25.4 — coverage of the option cache: per session x offset x type, and per probe (a grid point's legs, entry to exit)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from algo_dashboard.backtest.options_model import bs_price
from algo_dashboard.data.fno_coverage import Probe, coverage_report, load_probes
from algo_dashboard.data.fno_data import MissingLedger, cache_key
from algo_dashboard.data.fno_reference import FnoReference
from algo_dashboard.db import Database

IST = timezone(timedelta(hours=5, minutes=30))
STEP, N = 50, 10
EXPIRY = date(2024, 12, 12)  # NIFTY weekly (Thursday)
DAYS = [date(2024, 12, 9), date(2024, 12, 10), date(2024, 12, 11), EXPIRY]


def _write_session(cache, day, spot_at, iv=15.0, offsets=N, skip=()):
    """375 one-minute bars; the ATM strike follows `spot_at(minute)`; every offset x type, as Dhan's rolling series."""
    t0 = datetime(day.year, day.month, day.day, 9, 15, tzinfo=IST)
    exp_t = datetime(EXPIRY.year, EXPIRY.month, EXPIRY.day, 15, 30, tzinfo=IST)
    stamps = [t0 + timedelta(minutes=i) for i in range(375)]
    spots = [spot_at(i) for i in range(375)]
    for off in range(-offsets, offsets + 1):
        for typ in ("CE", "PE"):
            if (off, typ) in skip:
                continue
            rows = []
            for ts, s in zip(stamps, spots, strict=True):
                k = round(s / STEP) * STEP + off * STEP
                t = max((exp_t - ts).total_seconds() / (365 * 86400), 1e-6)
                px = max(bs_price(s, k, t, 0.0, iv / 100, typ), 0.05)
                rows.append({"open": px, "high": px, "low": px, "close": px, "volume": 10.0, "oi": 1.0, "iv": iv,
                             "spot": s, "strike": float(k)})
            df = pd.DataFrame(rows, index=pd.DatetimeIndex(stamps, name="timestamp"))
            df.to_parquet(cache / cache_key("NIFTY", "WEEK", 1, off, typ, day, 1))


@pytest.fixture()
def env(tmp_path):
    cache = tmp_path / "fno"
    cache.mkdir()
    return cache, FnoReference(Database(tmp_path / "algo.db"))


def _flat(_i):
    return 24_500.0


def _straddle(wing):
    return Probe.parse({"id": f"iron fly wing={wing}", "entry": {"time": "09:20"}, "exit": {"time": "15:15"},
                        "legs": [{"type": "CE", "offset": 0}, {"type": "PE", "offset": 0},
                                 {"type": "CE", "offset": wing}, {"type": "PE", "offset": -wing}]})


def test_session_coverage_counts_written_empty_and_not_fetched(env):
    cache, ref = env
    for d in DAYS:
        _write_session(cache, d, _flat, skip={(10, "CE")} if d == DAYS[1] else ())
    led = MissingLedger(cache)
    led.add(cache_key("NIFTY", "WEEK", 1, 10, "CE", DAYS[1], 1), "empty", "x")
    led.save()
    rep = coverage_report(cache, ref, "NIFTY", DAYS[0], EXPIRY, offsets=N, interval=1, probes=[])
    s = rep["sessions"]
    assert s["sessions"] == 4 and s["expected"] == 4 * 42 and s["written"] == 4 * 42 - 1 and s["empty"] == 1
    assert s["not_fetched"] == 0 and s["incomplete_sessions"] == [{"day": "2024-12-10", "empty": ["ATM+10/CE"], "not_fetched": []}]
    assert s["written_pct"] == pytest.approx(100 * 167 / 168, abs=0.01)


def test_offset_legs_are_uncovered_when_spot_drifts_them_out_of_the_window(env):
    cache, ref = env
    _write_session(cache, DAYS[0], _flat)
    _write_session(cache, DAYS[1], lambda i: 24_500.0 + min(i, 180) * (8 * STEP / 180))  # +8 strikes by ~12:15
    rep = coverage_report(cache, ref, "NIFTY", DAYS[0], DAYS[1], offsets=N, interval=1, probes=[_straddle(2), _straddle(4)])
    by = {p["id"]: p for p in rep["probes"]}
    assert by["iron fly wing=2"]["entries"] == 2 and by["iron fly wing=2"]["covered_pct"] == 100.0
    w4 = by["iron fly wing=4"]
    assert w4["covered"] == 1 and w4["covered_pct"] == 50.0
    assert w4["uncovered"] == [{"day": "2024-12-10", "reason": "PE@-4 left the ATM±10 window"}]
    assert w4["priceable"] == 1  # the -4 put has no bars once it is 12 strikes from ATM: not priceable either
    assert rep["below_threshold"] == ["iron fly wing=4"]


def test_delta_legs_pick_the_nearest_strike_and_flag_targets_beyond_the_window(env):
    cache, ref = env
    _write_session(cache, DAYS[0], _flat, iv=15.0)
    _write_session(cache, DAYS[1], _flat, iv=90.0)  # a 0.15-delta strike is far beyond ATM±10 at this vol
    probe = Probe.parse({"id": "condor d=0.15 wing=2", "entry": {"time": "15:00"}, "exit": {"time": "15:15"},
                         "legs": [{"type": "CE", "delta": 0.15}, {"type": "CE", "delta": 0.15, "wing": 2},
                                  {"type": "PE", "delta": 0.15}, {"type": "PE", "delta": 0.15, "wing": 2}]})
    rep = coverage_report(cache, ref, "NIFTY", DAYS[0], DAYS[1], offsets=N, interval=1, probes=[probe])
    p = rep["probes"][0]
    assert p["entries"] == 2 and p["covered"] == 1
    assert p["uncovered"][0]["day"] == "2024-12-10" and "delta 0.15 is beyond the window" in p["uncovered"][0]["reason"]


def test_multi_session_holds_are_checked_on_every_session_and_entries_follow_the_expiry(env):
    cache, ref = env
    for d in DAYS:
        _write_session(cache, d, _flat)
    probe = Probe.parse({"id": "weekly", "entry": {"time": "15:00", "sessions_before_expiry": 3},
                         "exit": {"time": "15:15", "sessions_before_expiry": 1},
                         "legs": [{"type": "PE", "offset": -3}, {"type": "PE", "offset": -5}]})
    rep = coverage_report(cache, ref, "NIFTY", DAYS[0], EXPIRY, offsets=N, interval=1, probes=[probe])
    assert rep["probes"][0]["entries"] == 1 and rep["probes"][0]["covered"] == 1  # entry 9 Dec, exit 11 Dec
    (cache / cache_key("NIFTY", "WEEK", 1, -5, "PE", DAYS[1], 1)).unlink()  # 10 Dec: flat spot, so 24250 PE is only at -5
    rep = coverage_report(cache, ref, "NIFTY", DAYS[0], EXPIRY, offsets=N, interval=1, probes=[probe])
    assert rep["probes"][0]["covered"] == 0 and rep["probes"][0]["uncovered"][0]["reason"] == "PE@-5 has no bars on 2024-12-10"


def test_skip_expiry_day_by_flag(env):
    cache, ref = env
    _write_session(cache, EXPIRY, _flat)
    raw = {"id": "x", "entry": {"time": "09:20"}, "exit": {"time": "15:15"}, "legs": [{"type": "CE", "offset": 0}]}
    keep = coverage_report(cache, ref, "NIFTY", EXPIRY, EXPIRY, offsets=N, interval=1, probes=[Probe.parse(raw)])
    skip = coverage_report(cache, ref, "NIFTY", EXPIRY, EXPIRY, offsets=N, interval=1,
                           probes=[Probe.parse({**raw, "skip_expiry_day": ["WEEK"]})])
    assert keep["probes"][0]["entries"] == 1 and skip["probes"][0]["entries"] == 0


def test_probe_file_is_validated(tmp_path):
    good = tmp_path / "p.json"
    good.write_text(json.dumps({"probes": [{"id": "a", "entry": {"time": "09:20"}, "exit": {"time": "15:15"},
                                            "legs": [{"type": "CE", "offset": 0}]}]}))
    assert [p.id for p in load_probes(good)] == ["a"]
    bad = tmp_path / "b.json"
    bad.write_text(json.dumps({"probes": [{"id": "a", "entry": {"time": "9h"}, "exit": {"time": "15:15"}, "legs": []}]}))
    with pytest.raises(ValueError, match="entry.time"):
        load_probes(bad)


def test_shipped_library_probes_parse():
    from algo_dashboard.data.fno_coverage import DEFAULT_PROBES

    probes = load_probes(DEFAULT_PROBES)
    # L06 wings 2/3/4/6/8 (2 and 3 added 2026-12-11 for the narrower re-prereg) + L07's 18 points
    assert len(probes) == 5 + 18 and len({p.id for p in probes}) == 23


def test_cli_writes_the_report_for_the_gate(tmp_path, capsys):
    import argparse

    from algo_dashboard import cli
    from algo_dashboard.config import Settings

    cache = tmp_path / "fno"
    cache.mkdir()
    _write_session(cache, DAYS[0], _flat)
    probes = tmp_path / "p.json"
    probes.write_text(json.dumps({"probes": [{"id": "atm", "entry": {"time": "09:20"}, "exit": {"time": "15:15"},
                                              "legs": [{"type": "CE", "offset": 0}]}]}))
    settings = Settings(data_dir=tmp_path)
    cli.cmd_fno_coverage(argparse.Namespace(underlying="nifty", from_="2024-12-09", to="2024-12-09", offsets=N, interval=1,
                                            probes=str(probes)), settings)
    out = capsys.readouterr().out
    assert "42/42 series written (100.0%)" in out and "atm" in out
    report = json.loads(next((tmp_path / "reports").glob("fno-coverage-NIFTY-*.json")).read_text())
    assert report["probes"][0]["covered_pct"] == 100.0 and report["below_threshold"] == []


def test_priceable_forgives_a_brief_exit_from_the_window(env):
    cache, ref = env
    # +3 strikes for 10 minutes around 12:00, then back: a wing at -8 is 11 strikes away briefly
    _write_session(cache, DAYS[0], lambda i: 24_500.0 + (3 * STEP if 165 <= i < 175 else 0.0))
    rep = coverage_report(cache, ref, "NIFTY", DAYS[0], DAYS[0], offsets=N, interval=1, probes=[_straddle(8)])
    p = rep["probes"][0]
    assert p["covered"] == 0 and p["priceable"] == 1 and p["priceable_pct"] == 100.0
