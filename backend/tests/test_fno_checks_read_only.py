"""fo-reference-check and fno-expiry-check --dhan read stored data only (fix plan P3-6, P3-7): no NSE or Dhan request;
a gap is reported with the command that fills it."""

from __future__ import annotations

import json
from datetime import date

import pytest

from algo_dashboard import cli
from algo_dashboard.data import nse_archives as na
from algo_dashboard.data.fo_reference_check import weekly_sample_dates
from algo_dashboard.db import Database

START, END = "2025-01-01", "2025-01-31"


class NoFetch:
    def get(self, url):
        raise AssertionError(f"read-only command fetched {url}")


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_nse_archive",
                        lambda s: na.NSEArchive(s.data_dir, Database(s.data_dir / "algo.db"), fetcher=NoFetch()))
    monkeypatch.setattr(cli, "_client", lambda s: (_ for _ in ()).throw(AssertionError("read-only command made a client")))
    return tmp_path


def test_missing_files_fail_with_the_nse_fetch_command(data_dir, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["fo-reference-check", "--underlying", "NIFTY", "--from", START, "--to", END])
    err = capsys.readouterr().err
    assert exc.value.code == 1
    assert "algod nse-fetch fo_bhavcopy --from 2025-01-01 --to 2025-01-27" in err and "2025-01-01" in err


def test_stored_files_are_checked_without_a_request(data_dir, capsys):
    archive = cli._nse_archive(type("S", (), {"data_dir": data_dir})())
    for d in weekly_sample_dates(date.fromisoformat(START), date.fromisoformat(END)):
        archive._record(na.IngestResult("fo_bhavcopy", d, "ok"))
    cli.main(["fo-reference-check", "--underlying", "NIFTY", "--from", START, "--to", END])
    assert json.loads(capsys.readouterr().out)["underlyings"]["NIFTY"]


def test_the_retired_fetch_flag_points_at_nse_fetch(data_dir, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["fo-reference-check", "--from", START, "--to", END, "--fetch"])
    assert exc.value.code == 2 and "nse-fetch" in capsys.readouterr().err


def test_fno_expiry_check_dhan_reads_the_option_cache_only(data_dir, monkeypatch, capsys):
    from algo_dashboard.data import fo_reference_check as frc

    monkeypatch.setattr(frc, "settled_expiries", lambda frame, u: [date(2025, 1, 30)])
    monkeypatch.setattr(frc, "load_index_fo", lambda archive, s, e: __import__("pandas").DataFrame())
    cli.main(["fno-expiry-check", "--underlying", "NIFTY", "--from", START, "--to", END, "--dhan", "--full"])
    rep = json.loads(capsys.readouterr().out)
    assert rep["dhan"]["with_missing_series"] == ["2025-01-30"]  # nothing cached: a gap, listed, not fetched
    assert "fno-backfill" in rep["dhan"]["fill_with"]
