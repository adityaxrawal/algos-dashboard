"""Characterization of services/instruments.upsert_instruments (python-doctor refactor safety net): how each field
of a master item is stored (zeros, blanks, None, case), and that a re-sync updates in place."""

from __future__ import annotations

from algo_dashboard.db import Database
from algo_dashboard.services.instruments import upsert_instruments

COLS = ("instrument_id, symbol, name, segment, instrument_type, security_id, lot_size, tick_size, expiry, strike, "
        "option_type, underlying, margin_pct, valid_from, valid_to, master_synced_at, kind")


def _rows(db):
    with db.connection() as conn:
        return [tuple(r) for r in conn.execute(f"SELECT {COLS} FROM instruments ORDER BY instrument_id")]  # nosec B608 - constant columns


def test_fields_are_stored_as_before(tmp_path):
    db = Database(tmp_path / "t.db")
    items = [
        {"segment": "NSE_EQ", "symbol": "infy", "name": "Infosys", "instrument": "equity", "security_id": "1594",
         "lot_size": 1, "tick_size": 0.05, "margin_pct": 0.2, "kind": "equity"},
        {"segment": "NSE_FNO", "symbol": "NIFTY25DEC24000CE", "instrument": "OPTIDX", "security_id": 0, "lot_size": 0,
         "tick_size": 0, "expiry": "2025-12-25", "strike": 24000.0, "option_type": "CE", "underlying": "NIFTY",
         "margin_pct": 0},
        {"segment": None, "symbol": None, "instrument": None, "security_id": "", "option_type": "", "underlying": "",
         "kind": ""},
    ]
    assert upsert_instruments(db, items, "S1") == 3
    # ordered by instrument_id; the text written for tick_size / strike / margin_pct comes back as a number (the
    # columns' numeric affinity)
    assert _rows(db) == [
        ("NSE_EQ|infy|equity|1594|||", "INFY", "Infosys", "NSE_EQ", "EQUITY", "1594", 1, 0.05, None, None, None, None,
         0.2, None, None, "S1", "equity"),
        ("NSE_FNO|NIFTY25DEC24000CE|OPTIDX||2025-12-25|24000.0|CE", "NIFTY25DEC24000CE", None, "NSE_FNO", "OPTIDX", None,
         0, 0, "2025-12-25", 24000, "CE", "NIFTY", 0, None, None, "S1", "contract"),
        ("||||||", "", None, "", "", None, None, None, None, None, None, None, None, None, None, "S1", "contract"),
    ]


def test_resync_updates_in_place_and_empty_is_a_no_op(tmp_path):
    db = Database(tmp_path / "t.db")
    item = {"segment": "NSE_EQ", "symbol": "TCS", "instrument": "EQUITY", "security_id": "11536", "lot_size": 1}
    upsert_instruments(db, [item], "S1")
    upsert_instruments(db, [{**item, "name": "Tata", "lot_size": 5}], "S2")
    assert [(r[2], r[6], r[15]) for r in _rows(db)] == [("Tata", 5, "S2")]
    assert upsert_instruments(db, [], "S3") == 0


def test_exact_parameters_sent_to_sqlite():
    """The column affinity hides str-vs-number: pin the exact tuples handed to executemany."""
    from contextlib import contextmanager

    sent: list = []

    class Conn:
        def executemany(self, sql, rows):
            sent.extend(rows)

    class FakeDb:
        @contextmanager
        def transaction(self):
            yield Conn()

    upsert_instruments(FakeDb(), [
        {"segment": "NSE_FNO", "symbol": "x", "instrument": "optidx", "security_id": 0, "lot_size": "75", "tick_size": 0.05,
         "expiry": "2025-12-25", "strike": 24000.0, "option_type": "PE", "underlying": "NIFTY", "margin_pct": 0},
        {"symbol": "y", "name": "", "security_id": 7},
    ], "S")
    assert sent == [
        ("NSE_FNO|x|optidx||2025-12-25|24000.0|PE", "X", None, "NSE_FNO", "OPTIDX", None, 75, "0.05", "2025-12-25",
         "24000.0", "PE", "NIFTY", "0", None, None, "S", "contract"),
        ("|y||7|||", "Y", "", "", "", "7", None, None, None, None, None, None, None, None, None, "S", "contract"),
    ]
