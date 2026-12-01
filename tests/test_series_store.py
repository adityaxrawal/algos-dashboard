"""M15 — alternative-data series (e.g. FII/DII net flows): store, CSV import, inbox folder, point-in-time access."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from algo_dashboard.backtest.engine import Context
from algo_dashboard.data.series import SeriesStore, parse_series_csv
from algo_dashboard.db import Database
from algo_dashboard.errors import AppError


@pytest.fixture()
def store(tmp_path):
    return SeriesStore(Database(tmp_path / "algo.db"), inbox_dir=tmp_path / "inbox")


CSV = "date,value\n2025-03-03,-1200.5\n2025-03-04,850\n2025-03-05,-300.25\n"


def test_csv_parsing_normalises_and_rejects_bad_files():
    s = parse_series_csv(CSV)
    assert list(s.index.strftime("%Y-%m-%d")) == ["2025-03-03", "2025-03-04", "2025-03-05"] and list(s) == [-1200.5, 850.0, -300.25]
    assert parse_series_csv("Date , Value\n2025-03-03,5\n").iloc[0] == 5.0  # header case/spacing is tolerated, dates must be ISO
    for bad in ("", "date,value\n", "when,amount\n2025-03-03,1\n", "date,value\nnot-a-date,1\n", "date,value\n03-03-2025,1\n", "date,value\n2025-03-03,abc\n",
                "date,value\n2025-03-03,1\n2025-03-03,2\n", "date,value\n2025-03-03,inf\n"):
        with pytest.raises(AppError) as e:
            parse_series_csv(bad)
        assert e.value.error_code == "INVALID_PARAMS", bad


def test_put_get_list_delete_roundtrip(store):
    out = store.import_csv("fii_net_cash", CSV, source="manual csv")
    assert out == {"name": "fii_net_cash", "rows": 3, "first": "2025-03-03", "last": "2025-03-05", "source": "manual csv"}
    got = store.get("fii_net_cash")
    assert list(got) == [-1200.5, 850.0, -300.25]
    assert [s["name"] for s in store.list()] == ["fii_net_cash"] and store.list()[0]["rows"] == 3
    store.import_csv("fii_net_cash", "date,value\n2025-03-04,999\n2025-03-06,1\n")  # upsert by date
    assert store.get("fii_net_cash").loc["2025-03-04"] == 999.0 and len(store.get("fii_net_cash")) == 4
    store.delete("fii_net_cash")
    assert store.list() == []
    with pytest.raises(AppError) as e:
        store.delete("fii_net_cash")
    assert e.value.http_status == 404


def test_names_are_validated(store):
    for bad in ("", "has space", "../x", "a" * 65, "UPPER-ok?"):
        with pytest.raises(AppError):
            store.import_csv(bad, CSV)


def test_the_inbox_folder_imports_files_and_moves_them_aside(store, tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "dii_net_cash.csv").write_text(CSV)
    (inbox / "broken.csv").write_text("nope")
    (inbox / "readme.txt").write_text("ignored")
    res = store.import_inbox()
    assert {r["name"] for r in res["imported"]} == {"dii_net_cash"} and len(res["failed"]) == 1 and res["failed"][0]["file"] == "broken.csv"
    assert store.get("dii_net_cash").iloc[0] == -1200.5
    assert not (inbox / "dii_net_cash.csv").exists() and (inbox / "done" / "dii_net_cash.csv").exists()
    assert (inbox / "broken.csv").exists()  # failures stay put so you can fix and retry
    assert store.import_inbox() == {"imported": [], "failed": [{"file": "broken.csv", "error": res["failed"][0]["error"]}]}


# ---- point-in-time access for strategies ---------------------------------------------------------------------------------


def _ctx(now, **data):
    return Context(now=pd.Timestamp(now), cash=1, equity=1, history={}, last_prices={}, positions={}, instruments={},
                   series_data={k: pd.Series(list(v.values()), index=pd.to_datetime(list(v))) for k, v in data.items()})


def test_a_strategy_only_sees_values_dated_before_today():
    ctx = _ctx("2025-03-05 10:00", flows={"2025-03-03": 1.0, "2025-03-04": 2.0, "2025-03-05": 3.0, "2025-03-06": 4.0})
    assert list(ctx.series("flows")) == [1.0, 2.0]  # today's number is published after the close; tomorrow's does not exist yet
    assert ctx.series_last("flows") == 2.0


def test_unknown_series_and_empty_windows_are_handled_without_guessing():
    ctx = _ctx("2025-03-03 10:00", flows={"2025-03-03": 1.0})
    assert ctx.series("flows").empty and ctx.series_last("flows") is None
    with pytest.raises(KeyError):
        ctx.series("not-requested")  # a typo must not silently read as "no data"


def test_load_many_returns_the_requested_names_and_complains_about_missing_ones(store):
    store.import_csv("a", CSV)
    assert list(store.load_many(["a"])) == ["a"]
    with pytest.raises(AppError) as e:
        store.load_many(["a", "ghost"])
    assert e.value.error_code == "PRECONDITION_FAILED" and "ghost" in str(e.value)
    assert date(2025, 3, 3).isoformat() == store.get("a").index[0].strftime("%Y-%m-%d")
