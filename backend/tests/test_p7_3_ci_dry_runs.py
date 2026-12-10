"""Fix plan P7-3 — the CI gate for the data jobs: every job that has a plan-only mode runs it against an empty data
directory, makes no broker request and writes no market data. (The help snapshot, the run-twice harness and the generated
command reference are their own tests; CI runs the whole suite plus `gen_command_docs.py --check`.)"""

from __future__ import annotations

import argparse

import pytest

from algo_dashboard import cli

#: argv for each dry-runnable job; the test below fails when a new `--dry-run` job is missing from here.
DRY_RUNS = {
    "fno-backfill": ["fno-backfill", "--underlying", "NIFTY", "--from", "2026-12-01", "--to", "2026-12-04", "--dry-run"],
    "bars-backfill": ["bars-backfill", "--universe", "nifty500", "--dry-run"],
    "data-sync": ["data-sync", "--once", "--dry-run"],
}


def _dry_run_jobs() -> set[str]:
    jobs = set()
    for a in cli.build_parser()._actions:
        if isinstance(a, argparse._SubParsersAction):
            jobs |= {n for n, p in a.choices.items() if any("--dry-run" in x.option_strings for x in p._actions)}
    return jobs - {"new-strategy"}  # scaffolding a strategy is not a data job


def test_every_dry_run_job_is_covered():
    assert _dry_run_jobs() == set(DRY_RUNS)


@pytest.mark.parametrize("job", sorted(DRY_RUNS))
def test_dry_run_on_an_empty_data_dir_sends_nothing_and_writes_no_data(job, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DHAN_CLIENT_ID", "x")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "y")

    class NoNetwork:
        def __getattr__(self, name):
            raise AssertionError(f"{job} --dry-run touched the broker: {name}")

    monkeypatch.setattr(cli, "_client", lambda s: NoNetwork())
    if job == "bars-backfill":  # the universe file and the instrument master are the plan's inputs, not market data
        (tmp_path / "instruments").mkdir()
        (tmp_path / "instruments" / "NSE_EQ.csv").write_text(
            "exch_id,segment,security_id,underlying_symbol,series\nNSE,E,1,AAA,EQ\n")
        (tmp_path / "universes").mkdir()
        (tmp_path / "universes" / "nifty500.csv").write_text("symbol,valid_from,valid_to\nAAA,2020-01-01,2099-12-31\n")
    try:
        cli.main(DRY_RUNS[job])
    except SystemExit as exc:
        assert exc.code in (0, None), f"{job} --dry-run exited {exc.code}: {capsys.readouterr()}"
    written = {p.relative_to(tmp_path).parts[0] for p in tmp_path.rglob("*") if p.is_file()}
    assert not (written & {"daily", "5m", "1m", "fno", "raw"}), written
