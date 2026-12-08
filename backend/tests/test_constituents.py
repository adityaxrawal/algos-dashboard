"""M17 / QS-DATA-02, QS-DATA-06 — index constituents: snapshots + change log -> point-in-time universe."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from algo_dashboard.data import constituents as c
from algo_dashboard.data.universe import PointInTimeUniverse

FIX = Path(__file__).parent / "fixtures" / "nse_samples"


def _list(*symbols: str) -> bytes:
    rows = "".join(f"{s} Ltd.,Industry,{s},EQ,INE{s[:6]:0<6}01\n" for s in symbols)
    return ("Company Name,Industry,Symbol,Series,ISIN Code\n" + rows).encode()


def test_parse_constituent_list_reads_real_file():
    df = c.parse_constituent_list((FIX / "ind_nifty500list.csv").read_bytes())
    assert list(df.columns) == ["symbol", "company", "industry", "series", "isin"]
    assert df["symbol"].iloc[0] == "360ONE" and len(df) == 5


def test_parse_constituent_list_rejects_html():
    with pytest.raises(c.ParseError):
        c.parse_constituent_list((FIX / "not_found.html").read_bytes())


def test_index_slug_is_validated(tmp_path):
    store = c.ConstituentStore(tmp_path)
    with pytest.raises(ValueError):
        store.save_snapshot("../nifty", date(2026, 1, 1), _list("A"))


def test_single_snapshot_without_changes_is_valid_from_its_date_only(tmp_path):
    store = c.ConstituentStore(tmp_path)
    store.save_snapshot("nifty50", date(2026, 6, 1), _list("A", "B"))
    res = store.build_universe("nifty50", start=date(2022, 1, 1), end=date(2026, 12, 31))
    # Without a change log nothing is known before the snapshot: history starts at the snapshot, not at `start`.
    assert res.coverage_from == date(2026, 6, 1)
    assert set(res.frame["symbol"]) == {"A", "B"}
    assert (res.frame["valid_from"] == date(2026, 6, 1)).all() and (res.frame["valid_to"] == date(2026, 12, 31)).all()


def test_change_log_reconstructs_membership_before_the_snapshot(tmp_path):
    store = c.ConstituentStore(tmp_path)
    store.save_snapshot("nifty50", date(2026, 6, 1), _list("A", "B", "NEW"))
    store.save_changes(
        "nifty50",
        pd.DataFrame(
            [
                {"effective_date": "2024-03-28", "symbol": "NEW", "action": "add", "source": "prs 2024-02-23"},
                {"effective_date": "2024-03-28", "symbol": "OLD", "action": "remove", "source": "prs 2024-02-23"},
            ]
        ),
    )
    res = store.build_universe("nifty50", start=date(2022, 1, 1), end=date(2026, 12, 31))
    uni = res.frame.set_index("symbol")
    assert uni.loc["OLD", "valid_from"] == date(2022, 1, 1) and uni.loc["OLD", "valid_to"] == date(2024, 3, 27)
    assert uni.loc["NEW", "valid_from"] == date(2024, 3, 28)
    assert uni.loc["A", "valid_from"] == date(2022, 1, 1)
    assert res.coverage_from == date(2022, 1, 1) and res.inferred == []


def test_unexplained_difference_between_snapshots_is_inferred_and_flagged(tmp_path):
    store = c.ConstituentStore(tmp_path)
    store.save_snapshot("nifty50", date(2026, 1, 1), _list("A", "B"))
    store.save_snapshot("nifty50", date(2026, 6, 1), _list("A", "C"))
    res = store.build_universe("nifty50", start=date(2026, 1, 1), end=date(2026, 12, 31))
    uni = res.frame.set_index("symbol")
    assert uni.loc["B", "valid_to"] == date(2026, 5, 31) and uni.loc["C", "valid_from"] == date(2026, 6, 1)
    assert {(e["symbol"], e["action"]) for e in res.inferred} == {("B", "remove"), ("C", "add")}


def test_logged_change_between_snapshots_uses_the_logged_date(tmp_path):
    store = c.ConstituentStore(tmp_path)
    store.save_snapshot("nifty50", date(2026, 1, 1), _list("A", "B"))
    store.save_snapshot("nifty50", date(2026, 6, 1), _list("A", "C"))
    store.save_changes(
        "nifty50",
        pd.DataFrame(
            [
                {"effective_date": "2026-03-30", "symbol": "C", "action": "add", "source": "prs"},
                {"effective_date": "2026-03-30", "symbol": "B", "action": "remove", "source": "prs"},
            ]
        ),
    )
    res = store.build_universe("nifty50", start=date(2026, 1, 1), end=date(2026, 12, 31))
    uni = res.frame.set_index("symbol")
    assert uni.loc["B", "valid_to"] == date(2026, 3, 29) and uni.loc["C", "valid_from"] == date(2026, 3, 30)
    assert res.inferred == []


def test_symbol_that_leaves_and_rejoins_gets_two_windows(tmp_path):
    store = c.ConstituentStore(tmp_path)
    store.save_snapshot("nifty50", date(2026, 6, 1), _list("A"))
    store.save_changes(
        "nifty50",
        pd.DataFrame(
            [
                {"effective_date": "2023-01-02", "symbol": "A", "action": "remove", "source": "x"},
                {"effective_date": "2025-01-02", "symbol": "A", "action": "add", "source": "x"},
            ]
        ),
    )
    res = store.build_universe("nifty50", start=date(2022, 1, 1), end=date(2026, 12, 31))
    windows = sorted(zip(res.frame["valid_from"], res.frame["valid_to"], strict=True))
    assert windows == [(date(2022, 1, 1), date(2023, 1, 1)), (date(2025, 1, 2), date(2026, 12, 31))]


def test_change_log_inconsistent_with_snapshot_is_reported(tmp_path):
    store = c.ConstituentStore(tmp_path)
    store.save_snapshot("nifty50", date(2026, 6, 1), _list("A"))
    # Log says A was removed in 2025 and never re-added, yet the 2026 snapshot has it.
    store.save_changes("nifty50", pd.DataFrame([{"effective_date": "2025-01-02", "symbol": "A", "action": "remove", "source": "x"}]))
    res = store.build_universe("nifty50", start=date(2022, 1, 1), end=date(2026, 12, 31))
    assert any("A" in w for w in res.warnings)


def test_written_universe_loads_in_point_in_time_universe(tmp_path):
    store = c.ConstituentStore(tmp_path)
    store.save_snapshot("nifty50", date(2026, 6, 1), _list("A", "NEW"))
    store.save_changes(
        "nifty50",
        pd.DataFrame(
            [
                {"effective_date": "2024-03-28", "symbol": "NEW", "action": "add", "source": "x"},
                {"effective_date": "2024-03-28", "symbol": "OLD", "action": "remove", "source": "x"},
            ]
        ),
    )
    res = store.build_universe("nifty50", start=date(2022, 1, 1), end=date(2026, 12, 31))
    path = res.write(tmp_path / "u.csv")
    uni = PointInTimeUniverse(path)
    assert set(uni.members_at(date(2023, 1, 2))) == {"A", "OLD"}
    assert set(uni.members_at(date(2025, 1, 2))) == {"A", "NEW"}


def test_missing_history_lists_members_without_stored_bars(tmp_path, daily_frame):
    from algo_dashboard.data.store import BarStore

    bars = BarStore(tmp_path / "bars")
    bars.save("A", daily_frame.tz_localize("Asia/Kolkata"), "daily")
    frame = pd.DataFrame({"symbol": ["A", "GONE"], "valid_from": [date(2022, 1, 1)] * 2, "valid_to": [date(2026, 1, 1)] * 2})
    assert c.missing_history(frame, bars) == ["GONE"]


def test_cli_build_saves_a_universe_the_api_can_list(tmp_path, monkeypatch, capsys):
    import json

    from algo_dashboard import cli
    from algo_dashboard.services.universes import list_universes

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    c.ConstituentStore(tmp_path).save_snapshot("nifty50", date(2026, 6, 1), _list("A", "B"))
    ref = tmp_path / "nse" / "reference" / "symbolchange.csv"  # present, so the build makes no network call
    ref.parent.mkdir(parents=True)
    ref.write_text("SM_NAME_OF_COMPANY,OLD SYMBOL,NEW SYMBOL,EFFECTIVE DATE\nB Ltd.,B,NEWB,01-AUG-2026\n")
    cli.main(["constituents-build", "nifty50", "--from", "2022-01-01", "--to", "2026-12-31"])
    out = json.loads(capsys.readouterr().out)
    # B became NEWB on 2026-08-01, inside the coverage, so the universe holds three symbols.
    assert out["universe"] == "nifty50-pit" and out["symbols"] == 3 and out["missing_daily_history"] == ["A", "B", "NEWB"]
    assert [u["name"] for u in list_universes(tmp_path)] == ["nifty50-pit"]


def test_dhan_ids_maps_latest_snapshot_by_isin_any_series(tmp_path):
    store = c.ConstituentStore(tmp_path)
    store.save_snapshot("nifty500", date(2026, 1, 1), _list("OLDONLY"))
    raw = (
        b"Company Name,Industry,Symbol,Series,ISIN Code\n"
        b"Mahindra & Mahindra Ltd.,Auto,M&M,EQ,INE101A01026\n"
        b"Some REIT,Realty,BIRET,RR,INE0FDU25010\n"
        b"Missing Ltd.,X,NOPE,EQ,INE000000000\n"
    )
    store.save_snapshot("nifty500", date(2026, 12, 3), raw)
    master = tmp_path / "NSE_EQ.csv"
    master.write_text(
        "security_id,isin,instrument,series,underlying_symbol\n"
        "2031,INE101A01026,EQUITY,EQ,M&M\n"
        "9999,INE0FDU25010,EQUITY,RR,BIRET\n"
    )
    pairs, missing = c.dhan_security_ids(store, "nifty500", master)
    assert pairs == ["BIRET:9999", "M&M:2031"] and missing == ["NOPE"]


def test_replay_check_walks_back_from_snapshot_and_follows_renames():
    members = {"NEWCO", "KEEP", "ADDED"}
    changes = [
        {"effective_date": date(2024, 3, 28), "symbol": "ADDED", "action": "add", "source": "a.pdf"},
        {"effective_date": date(2024, 3, 28), "symbol": "GONE", "action": "remove", "source": "a.pdf"},
        {"effective_date": date(2022, 9, 30), "symbol": "OLDCO", "action": "add", "source": "b.pdf"},  # renamed later
        {"effective_date": date(2022, 9, 30), "symbol": "X", "action": "remove", "source": "b.pdf"},
        {"effective_date": date(2021, 3, 31), "symbol": "NEVER", "action": "add", "source": "c.pdf"},  # conflict
        {"effective_date": date(2021, 3, 31), "symbol": "KEEP", "action": "remove", "source": "c.pdf"},  # conflict
    ]
    renames = [(date(2023, 5, 2), "OLDCO", "NEWCO")]
    res = c.replay_check(members, changes, renames)
    assert [(x["effective_date"], x["symbol"], x["problem"]) for x in res.conflicts] == [
        (date(2021, 3, 31), "NEVER", "added but not a member after this date"),
        (date(2021, 3, 31), "KEEP", "removed but still a member before this date"),
    ]
    assert res.members_at_start == {"KEEP", "GONE", "X"}


def test_parse_symbol_changes_reads_nse_file():
    raw = b"NAME OF THE COMPANY,OLD SYMBOL,NEW SYMBOL,EFFECTIVE DATE\n Foo Ltd,OLDCO,NEWCO,02-MAY-2023\n"
    assert c.parse_symbol_changes(raw) == [(date(2023, 5, 2), "OLDCO", "NEWCO")]


def test_renames_carry_membership_to_the_old_symbol_before_the_rename(tmp_path):
    store = c.ConstituentStore(tmp_path)
    store.save_snapshot("nifty500", date(2026, 6, 1), _list("A", "NEWCO"))
    store.save_changes(
        "nifty500",
        pd.DataFrame([{"effective_date": "2023-03-31", "symbol": "OLDCO", "action": "add", "source": "prs"}]),
    )
    renames = [(date(2025, 1, 10), "OLDCO", "NEWCO"), (date(2024, 1, 1), "ZZ", "YY")]  # YY never a member
    res = store.build_universe("nifty500", start=date(2022, 1, 1), end=date(2026, 12, 31), renames=renames)
    uni = res.frame.set_index("symbol")
    assert (uni.loc["OLDCO", "valid_from"], uni.loc["OLDCO", "valid_to"]) == (date(2023, 3, 31), date(2025, 1, 9))
    assert (uni.loc["NEWCO", "valid_from"], uni.loc["NEWCO", "valid_to"]) == (date(2025, 1, 10), date(2026, 12, 31))
    assert "ZZ" not in uni.index and "YY" not in uni.index
    assert not any("OLDCO" in w or "NEWCO" in w for w in res.warnings) and res.inferred == []


def test_cli_apply_writes_changes_from_draft_and_corrections(tmp_path, monkeypatch, capsys):
    import json

    from algo_dashboard import cli

    monkeypatch.setenv("ALGO_DATA_DIR", str(tmp_path))
    base = tmp_path / "nse" / "constituents" / "nifty500"
    base.mkdir(parents=True)
    (base / "changes_draft.csv").write_text(
        "effective_date,symbol,action,source,company\n"
        "2024-03-28,IREDA,add,prs1.pdf,IREDA Ltd\n"
        "2024-03-28,OLD,remove,prs1.pdf,Old Ltd\n"
        "2024-09-30,KEEP,add,prs2.pdf,Keep Ltd\n"
    )
    (base / "corrections.csv").write_text(
        "op,effective_date,symbol,action,source,note\n"
        "drop,2024-03-28,IREDA,add,prs3.pdf,revoked\n"
        "drop,2020-01-01,GONE,add,prs0.pdf,no longer in the draft\n"
        "add,2013-06-11,NEW,add,prs4.pdf,table without symbols\n"
        "add,2024-09-30,KEEP,add,prs2.pdf,now read by the extractor\n"
    )
    cli.main(["constituents-apply", "nifty500"])
    out = json.loads(capsys.readouterr().out)
    rows = pd.read_csv(base / "changes.csv", dtype=str)
    assert rows[["effective_date", "symbol", "action"]].values.tolist() == [
        ["2013-06-11", "NEW", "add"],
        ["2024-03-28", "OLD", "remove"],
        ["2024-09-30", "KEEP", "add"],
    ]
    assert out["changes"] == 3 and out["dropped"] == 1 and out["added"] == 1
    assert out["stale"] == ["drop 2020-01-01 GONE add: not in the draft", "add 2024-09-30 KEEP add: already in the draft"]


def test_nifty50_dvr_period_holds_one_extra_member(tmp_path):
    """M25.6: NSE added Tata Motors DVR to NIFTY 50 as a 51st security (2016-04-01) and removed it without a replacement
    (2017-09-29); the replay must give 51 members in between and 50 either side."""
    store = c.ConstituentStore(tmp_path)
    base = [f"S{i:02d}" for i in range(50)]
    store.save_snapshot("nifty50", date(2026, 6, 1), _list(*base))
    store.save_changes("nifty50", pd.DataFrame([
        {"effective_date": "2016-04-01", "symbol": "DVR", "action": "add", "source": "ind_prs22022016_2.pdf"},
        {"effective_date": "2017-09-29", "symbol": "DVR", "action": "remove", "source": "ind_prs28082017.pdf"},
    ]))
    res = store.build_universe("nifty50", start=date(2015, 1, 1), end=date(2026, 6, 1))
    f = res.frame

    def members(d):
        return int(((f["valid_from"] <= d) & (f["valid_to"] >= d)).sum())

    assert (members(date(2016, 3, 31)), members(date(2016, 4, 1)), members(date(2017, 9, 28)), members(date(2017, 9, 29))) == (50, 51, 51, 50)
    assert res.inferred == []


def test_tracked_nifty50_corrections_are_well_formed():
    path = Path(__file__).resolve().parents[2] / "docs" / "reference" / "nifty50-corrections.csv"
    rows = pd.read_csv(path, dtype=str).fillna("")
    assert list(rows.columns) == ["op", "effective_date", "symbol", "action", "source", "note"]
    assert set(rows["op"]) <= {"add", "drop"} and set(rows["action"]) <= {"add", "remove"}
    assert all(date.fromisoformat(d) for d in rows["effective_date"]) and all(rows["symbol"].str.match(r"^[A-Z0-9&-]+$"))
    assert all(rows["source"].str.startswith("ind_prs")) and all(rows["note"] != "")
