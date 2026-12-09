"""M32.9 — one timestamp format.

`clock.utc_iso()` = fixed-width `YYYY-MM-DDTHH:MM:SS.ffffffZ`, so text order = time order; every write uses it; no
`datetime.now(` / `%SZ` outside clock.py; migration v31 normalises the stored timestamps of an explicit column list
(date-only columns untouched), so a range query over old and new rows is right at the boundary."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from test_migration_v27 import _db_at

from algo_dashboard import clock
from algo_dashboard.db import migrations as m

SRC = Path(__file__).resolve().parents[1] / "src" / "algo_dashboard"
FIXED = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")


# ---- clock helpers ---------------------------------------------------------------------------------------------------


def test_utc_iso_is_fixed_width_utc():
    ist = datetime(2026, 12, 9, 15, 30, 0, tzinfo=clock.IST)
    assert clock.utc_iso(ist) == "2026-12-09T10:00:00.000000Z"
    assert clock.utc_iso(datetime(2026, 1, 2, 3, 4, 5, 6, tzinfo=timezone.utc)) == "2026-01-02T03:04:05.000006Z"
    assert FIXED.match(clock.utc_iso())
    with pytest.raises(ValueError):
        clock.utc_iso(datetime(2026, 1, 1))  # naive: refuse to guess


def test_text_order_is_time_order():
    base = datetime(2026, 12, 9, 9, 59, 59, 999999, tzinfo=timezone.utc)
    stamps = [base + timedelta(microseconds=i * 7_919) for i in range(500)]
    texts = [clock.utc_iso(t) for t in stamps]
    assert texts == sorted(texts)


@pytest.mark.parametrize("raw", ["2026-12-09T10:00:00Z", "2026-12-09T10:00:00+00:00", "2026-12-09T15:30:00+05:30",
                                 "2026-12-09T10:00:00.000Z", "2026-12-09 10:00:00+00:00", "2026-12-09T10:00:00.000000Z"])
def test_parse_utc_reads_every_old_format(raw):
    assert clock.parse_utc(raw) == datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
    assert clock.normalise_ts(raw) == "2026-12-09T10:00:00.000000Z"


def test_normalise_leaves_naive_and_garbage_alone():
    assert clock.normalise_ts("2026-12-09 10:00:00") == "2026-12-09 10:00:00"  # no zone: not guessed
    assert clock.normalise_ts("x") == "x"
    assert clock.normalise_ts(None) is None


def test_file_stamp():
    assert clock.file_stamp(datetime(2026, 12, 9, 10, 1, 2, tzinfo=timezone.utc)) == "20261209T100102Z"


# ---- the rule --------------------------------------------------------------------------------------------------------


def test_no_wall_clock_or_seconds_z_format_outside_clock_py():
    bad = []
    for path in SRC.rglob("*.py"):
        if path.name == "clock.py" and path.parent == SRC:
            continue
        for n, line in enumerate(path.read_text().splitlines(), 1):
            code = line.split("#", 1)[0]
            if "datetime.now(" in code or "%SZ" in code or "datetime.utcnow(" in code:
                bad.append(f"{path.relative_to(SRC)}:{n}: {line.strip()}")
    assert not bad, "use algo_dashboard.clock (utc_iso / utc_now / ist_now / file_stamp):\n" + "\n".join(bad)


# ---- migration v31 ---------------------------------------------------------------------------------------------------


def test_v31_normalises_the_listed_timestamp_columns_and_leaves_dates():
    conn = _db_at(30)
    conn.execute("INSERT INTO audit_log (actor, action, target, details_json, ts_utc) VALUES ('a', 'x', 't', '{}', '2026-12-09T10:00:00Z')")
    conn.execute("INSERT INTO audit_log (actor, action, target, details_json, ts_utc) VALUES ('a', 'x', 't', '{}', '2026-12-09T15:30:00.5+05:30')")
    conn.execute("INSERT INTO settings (key, value_json, updated_at, updated_by) VALUES ('k', '1', '2026-12-06T16:16:41Z', 'u')")
    conn.execute("INSERT INTO nse_ingests (dataset, trade_date, status, fetched_at) VALUES ('d', '2019-10-01', 'ok', "
                 "'2026-12-03T11:50:23.697667+00:00')")
    conn.execute("INSERT INTO surveillance (snapshot_date, exchange, list, symbol) VALUES ('2026-12-08', 'NSE', 'ASM', 'X')")
    conn.commit()
    assert m.apply_migrations(conn)[0] == 31
    assert [r[0] for r in conn.execute("SELECT ts_utc FROM audit_log ORDER BY id")] == [
        "2026-12-09T10:00:00.000000Z", "2026-12-09T10:00:00.500000Z"]
    assert conn.execute("SELECT updated_at FROM settings").fetchone()[0] == "2026-12-06T16:16:41.000000Z"
    assert tuple(conn.execute("SELECT trade_date, fetched_at FROM nse_ingests").fetchone()) == (
        "2019-10-01", "2026-12-03T11:50:23.697667Z")
    assert conn.execute("SELECT snapshot_date FROM surveillance").fetchone()[0] == "2026-12-08"


def test_every_listed_column_exists_and_no_date_column_is_listed():
    conn = _db_at(0)
    m.apply_migrations(conn)
    for table, cols in m.V31_TIMESTAMP_COLUMNS.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        assert set(cols) <= have, (table, set(cols) - have)
        for c in cols:
            assert not c.endswith("_date") and c not in ("date_from", "date_to", "ex_date", "effective_from", "valid_from",
                                                          "valid_to", "window_start", "window_end", "expiry"), (table, c)


def test_a_range_query_over_old_and_new_rows_is_right_at_the_boundary():
    conn = _db_at(30)
    old = ["2026-12-09T09:59:59Z", "2026-12-09T10:00:00Z", "2026-12-09T10:00:00+00:00"]
    for i, ts in enumerate(old):
        conn.execute("INSERT INTO kill_switch_events (layer, action, reason, actor, ts_utc) VALUES (1, 'engage', ?, 'a', ?)", (f"old{i}", ts))
    conn.commit()
    m.apply_migrations(conn)
    conn.execute("INSERT INTO kill_switch_events (layer, action, reason, actor, ts_utc) VALUES (1, 'engage', 'new', 'a', ?)",
                 (clock.utc_iso(datetime(2026, 12, 9, 10, 0, 0, 1, tzinfo=timezone.utc)),))
    lo = clock.utc_iso(datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc))
    got = [r[0] for r in conn.execute("SELECT reason FROM kill_switch_events WHERE ts_utc >= ? ORDER BY ts_utc, rowid", (lo,))]
    assert got == ["old1", "old2", "new"]  # before v31 the 'Z' row sorted after '.000001Z' and '+00:00' before both
