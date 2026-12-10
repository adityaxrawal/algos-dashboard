"""Fix plan P8-4 (ADR 0013) — NSE parsed rows are stored one file per trading day, `parsed/<year>/<date>.parquet`.

A new day is one atomic file write (no read-modify-write of the whole year). The old `parsed/<year>.parquet` files stay
readable while they exist: precedence is day file > compacted year file > legacy year file, per trade date. `algod
nse-layout` migrates (with a per-day comparison), finalizes (moves a verified legacy file aside, never deletes it) and
compacts a year's day files into one file."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

import pandas as pd
import pytest

from algo_dashboard import cli
from algo_dashboard.clock import SimulatedClock
from algo_dashboard.data import nse_archives as na
from algo_dashboard.data import nse_parsed as parsed
from algo_dashboard.db import Database

DAYS = [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)]


def _frame(day, n=3):
    return pd.DataFrame({"symbol": [f"S{i}" for i in range(n)], "close": [float(i) + day.day for i in range(n)]})


@pytest.fixture
def arch(tmp_path):
    return na.NSEArchive(tmp_path, Database(tmp_path / "algo.db"), delay_s=0,
                         clock=SimulatedClock(datetime(2026, 12, 4, 4, 0, tzinfo=timezone.utc)))


def _pdir(root, ds="fo_ban"):
    return root / "nse" / ds / "parsed"


def _legacy_year_file(root, ds="fo_ban", days=DAYS):
    """What the old layout wrote: every day of the year in one file, trade_date and available_at included."""
    frames = []
    for d in days:
        f = _frame(d)
        f.insert(0, "trade_date", pd.Timestamp(d))
        f["available_at"] = pd.Timestamp(na.available_at(ds, d))
        frames.append(f)
    path = _pdir(root, ds) / "2026.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.concat(frames, ignore_index=True).to_parquet(path)
    return path


def _load(arch, ds="fo_ban"):
    return arch.load(ds, date(2026, 1, 1), date(2026, 12, 31)).sort_values(["trade_date", "symbol"]).reset_index(drop=True)


def test_a_day_is_one_file_and_no_year_file_is_touched(arch, tmp_path):
    arch._write_parsed("fo_ban", DAYS[0], _frame(DAYS[0]))
    assert [p.name for p in (_pdir(tmp_path) / "2026").glob("*.parquet")] == ["2026-12-01.parquet"]
    assert not (_pdir(tmp_path) / "2026.parquet").exists()
    arch._write_parsed("fo_ban", DAYS[0], _frame(DAYS[0], n=2))  # a re-fetch replaces the day, never duplicates it
    got = _load(arch)
    assert len(got) == 2 and got["trade_date"].nunique() == 1


def test_load_windows_and_point_in_time_still_work(arch):
    for d in DAYS:
        arch._write_parsed("fo_ban", d, _frame(d))
    one = arch.load("fo_ban", DAYS[1], DAYS[1])
    assert set(one["trade_date"].dt.date) == {DAYS[1]}
    before_all = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)  # the ban list is out at 08:00 IST on its own date
    assert arch.load("fo_ban", DAYS[0], DAYS[2], as_of=before_all).empty
    mid = datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc)
    assert set(arch.load("fo_ban", DAYS[0], DAYS[2], as_of=mid)["trade_date"].dt.date) == {DAYS[0]}


def test_legacy_year_file_is_read_and_the_day_file_wins_a_clash(arch, tmp_path):
    _legacy_year_file(tmp_path)
    assert len(_load(arch)) == 9
    arch._write_parsed("fo_ban", DAYS[1], _frame(DAYS[1], n=1))  # re-fetched day: the new layout wins
    got = _load(arch)
    assert len(got) == 7 and (got["trade_date"] == pd.Timestamp(DAYS[1])).sum() == 1
    arch._write_parsed("fo_ban", date(2026, 12, 4), _frame(date(2026, 12, 4)))
    assert len(_load(arch)) == 10  # new days sit beside the legacy file


def test_migrate_verifies_every_day_and_is_idempotent(arch, tmp_path):
    _legacy_year_file(tmp_path)
    before = _load(arch)
    rep = parsed.migrate(_pdir(tmp_path))
    assert rep[0]["year"] == 2026 and rep[0]["days"] == 3 and rep[0]["written"] == 3 and rep[0]["mismatched"] == []
    assert len(list((_pdir(tmp_path) / "2026").glob("*.parquet"))) == 3
    pd.testing.assert_frame_equal(_load(arch), before)
    again = parsed.migrate(_pdir(tmp_path))
    assert again[0]["written"] == 0 and again[0]["already"] == 3


def test_finalize_moves_a_verified_legacy_file_aside_and_refuses_a_damaged_year(arch, tmp_path):
    legacy = _legacy_year_file(tmp_path)
    before = _load(arch)
    parsed.migrate(_pdir(tmp_path))
    day = _pdir(tmp_path) / "2026" / "2026-12-02.parquet"
    good = day.read_bytes()
    pd.read_parquet(day).head(1).to_parquet(day)  # damage one migrated day
    res = parsed.finalize(_pdir(tmp_path))
    assert res["finalized"] == [] and "2026" in {str(k) for k in res["refused"]} and legacy.exists()
    day.write_bytes(good)
    res = parsed.finalize(_pdir(tmp_path))
    assert res["finalized"] == [2026] and not legacy.exists()
    assert (tmp_path / "nse" / "fo_ban" / "parsed_legacy" / "2026.parquet").exists()  # kept, never deleted
    pd.testing.assert_frame_equal(_load(arch), before)


def test_compact_merges_day_files_without_changing_what_is_read(arch, tmp_path):
    for d in DAYS:
        arch._write_parsed("fo_ban", d, _frame(d))
    before = _load(arch)
    rep = parsed.compact(_pdir(tmp_path))
    assert rep[0]["merged_days"] == 3 and rep[0]["rows"] == 9
    year = _pdir(tmp_path) / "2026"
    assert [p.name for p in year.glob("*.parquet")] == ["_compact.parquet"]
    pd.testing.assert_frame_equal(_load(arch), before)
    arch._write_parsed("fo_ban", DAYS[0], _frame(DAYS[0], n=1))  # a later re-fetch overrides the compacted day
    got = _load(arch)
    assert len(got) == 7
    parsed.compact(_pdir(tmp_path))
    assert len(_load(arch)) == 7


def test_nse_prices_reads_the_partitioned_bhavcopy(arch, tmp_path):
    from algo_dashboard.data import nse_prices as npx

    cols = ["symbol", "series", "open", "high", "low", "close", "volume"]
    for d in DAYS:
        arch._write_parsed("bhavcopy", d, pd.DataFrame([["AAA", "EQ", 1, 2, 0.5, 1.5, 10]], columns=cols))
    rows = npx.load_bhavcopy(tmp_path)
    assert len(rows) == 3 and rows["symbol"].tolist() == ["AAA"] * 3


def test_cli_status_migrate_finalize_compact(arch, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    _legacy_year_file(tmp_path)

    def run(*argv):
        try:
            cli.main(["nse-layout", *argv])
        except SystemExit as exc:
            return exc.code, capsys.readouterr().out
        return 0, capsys.readouterr().out

    code, out = run("status")
    assert code == 0 and json.loads(out)["fo_ban"]["legacy_years"] == [2026]
    assert run("migrate", "--dataset", "fo_ban")[0] == 0
    assert run("finalize", "--dataset", "fo_ban")[0] == 0
    code, out = run("status")
    assert json.loads(out)["fo_ban"] == {"legacy_years": [], "partitioned_days": 3, "compacted_years": [], "set_aside_years": [2026]}
    assert run("compact", "--dataset", "fo_ban")[0] == 0
    assert json.loads(run("status")[1])["fo_ban"]["compacted_years"] == [2026]
