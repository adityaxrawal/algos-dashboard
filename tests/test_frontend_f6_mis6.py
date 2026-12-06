"""F6 tests for MIS-6 (NIFTY 500 membership history)."""

from __future__ import annotations

from datetime import date

from algo_dashboard.services.nifty500_history import build_history


def test_mis6_nifty500_history_returns_members_corrections_and_conflicts(tmp_path):
    u_dir = tmp_path / "universes"
    u_dir.mkdir(parents=True)
    (u_dir / "nifty500-pit.csv").write_text(
        "symbol,valid_from,valid_to\nINFY,2011-02-08,2099-12-31\nOLDCO,2011-02-08,2020-01-01\n"
    )
    (u_dir / "changes.csv").write_text("date,action,symbol\n2020-01-01,remove,OLDCO\n")
    ref_dir = tmp_path / "docs" / "reference"
    ref_dir.mkdir(parents=True)
    (ref_dir / "nifty500-corrections.csv").write_text("release,symbol,reason\n2021-01-01,PCBL,rename\n")

    res = build_history(tmp_path, date(2024, 1, 1), repo_root=tmp_path)
    assert res["members"] == ["INFY"]
    assert len(res["changes"]) == 1
    assert len(res["corrections"]) == 1
    assert {c["symbol"] for c in res["conflicts"]} == {"BALKRISIND", "MUNJALSHOW"}
