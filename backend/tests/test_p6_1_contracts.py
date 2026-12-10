"""Fix plan P6-1 — data contracts: per dataset the columns, the key, a plausible row count and a freshness SLA, checked
at ingest. A file that breaks its contract is quarantined (data/quarantine/<dataset>/<date>.csv + reason), is recorded as
an `error` for that date only, and never overwrites good stored data or stops the range."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from algo_dashboard.clock import SimulatedClock
from algo_dashboard.data import contracts
from algo_dashboard.data import nse_archives as na
from algo_dashboard.db import Database

FIX = Path(__file__).parent / "fixtures" / "nse_samples"
D = date(2026, 12, 2)


def test_every_dataset_has_a_contract_that_names_its_key():
    assert set(contracts.CONTRACTS) == set(na.DATASETS)
    for name, c in contracts.CONTRACTS.items():
        assert c.key == na.DATASETS[name].key and c.min_rows <= c.max_rows and c.max_lag_sessions >= 1


@pytest.mark.parametrize("dataset,fixture,when", [
    ("bhavcopy", "sec_bhavdata_full_02122026.csv", D),
    ("fo_ban", "fo_secban_02122026.csv", D),
    ("participant_oi", "fao_participant_oi_02122026.csv", D),
    ("index_close", "ind_close_all_02122026.csv", D),
    ("delivery_mto", "MTO_01012015.DAT", date(2015, 1, 1)),
    ("bhavcopy_legacy", "cm01JAN2015bhav.csv.zip", date(2015, 1, 1)),
])
def test_real_parsed_files_carry_every_required_column(dataset, fixture, when):
    frame = na.DATASETS[dataset].parse((FIX / fixture).read_bytes(), when)
    missing = [c for c in contracts.CONTRACTS[dataset].columns if c not in frame.columns]
    assert not missing, missing


def test_check_reports_each_kind_of_breach():
    c = contracts.CONTRACTS["participant_oi"]
    ok = pd.DataFrame({"client_type": ["Client", "DII", "FII", "Pro", "TOTAL"]})
    assert contracts.check(c, ok) == []
    assert "rows" in contracts.check(c, ok.head(2))[0]                                  # too few rows
    assert any("missing column" in v for v in contracts.check(c, pd.DataFrame({"x": [1, 2, 3, 4, 5]})))
    assert any("duplicate" in v for v in contracts.check(c, pd.concat([ok, ok.head(1)])))
    assert any("null" in v for v in contracts.check(c, ok.assign(client_type=[None, "a", "b", "c", "d"])))


def test_freshness_sla_counts_sessions():
    c = contracts.CONTRACTS["bhavcopy"]
    assert not contracts.is_stale(c, lag_sessions=c.max_lag_sessions)
    assert contracts.is_stale(c, lag_sessions=c.max_lag_sessions + 1)


@pytest.fixture
def archive(tmp_path, monkeypatch):
    clock = SimulatedClock(datetime(2026, 12, 3, 4, 0, tzinfo=timezone.utc))
    state = {"frame": pd.DataFrame({"client_type": ["Client", "DII", "FII", "Pro", "TOTAL"]})}
    ds = replace(na.DATASETS["participant_oi"], parse=lambda raw, d: state["frame"])
    monkeypatch.setitem(na.DATASETS, "participant_oi", ds)

    class F:
        def get(self, url):
            return 200, b"x"

    arch = na.NSEArchive(tmp_path, Database(tmp_path / "algo.db"), fetcher=F(), clock=clock, delay_s=0,
                         enforce_contracts=True)
    arch.state = state
    return arch


def test_a_breaking_file_is_quarantined_and_good_data_is_kept(archive, tmp_path):
    assert archive.ingest("participant_oi", D).status == "ok"
    good = pd.read_parquet(tmp_path / "nse" / "participant_oi" / "parsed" / "2026.parquet")
    archive.state["frame"] = archive.state["frame"].head(2)  # NSE re-publishes a truncated file
    res = archive.ingest("participant_oi", D, force=True)
    assert res.status == "error" and res.error.startswith("contract:")
    q = tmp_path / "quarantine" / "participant_oi"
    assert (q / f"{D.isoformat()}.csv").exists() and "rows" in (q / f"{D.isoformat()}.reason.txt").read_text()
    after = pd.read_parquet(tmp_path / "nse" / "participant_oi" / "parsed" / "2026.parquet")
    pd.testing.assert_frame_equal(good, after)  # the good day is untouched


def test_a_breach_never_stops_the_range(archive):
    archive.state["frame"] = archive.state["frame"].head(2)
    res = archive.ingest_range("participant_oi", date(2026, 12, 1), date(2026, 12, 3))
    assert [r.status for r in res] == ["error", "error", "error"]


def test_contracts_are_off_unless_asked_for(tmp_path, monkeypatch):
    ds = replace(na.DATASETS["participant_oi"], parse=lambda raw, d: pd.DataFrame({"client_type": ["TOTAL"]}))
    monkeypatch.setitem(na.DATASETS, "participant_oi", ds)

    class F:
        def get(self, url):
            return 200, b"x"

    arch = na.NSEArchive(tmp_path, Database(tmp_path / "algo.db"), fetcher=F(), delay_s=0)
    assert arch.ingest("participant_oi", D).status == "ok"


def test_cli_archive_enforces_contracts_unless_switched_off(tmp_path, monkeypatch):
    from algo_dashboard import cli
    from algo_dashboard.config import Settings

    settings = Settings(data_dir=tmp_path)
    assert cli._nse_archive(settings).enforce_contracts is True
    monkeypatch.setenv("ALGOD_NSE_CONTRACTS", "off")
    assert cli._nse_archive(settings).enforce_contracts is False
