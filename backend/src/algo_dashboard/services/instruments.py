"""Instrument master → SQLite (`instruments` table) sync and queries.

The CSV cache managed by :class:`InstrumentMaster` remains the download
target; this module projects it into SQLite for fast search/pagination and
for the dashboard's instrument pickers.
"""

from __future__ import annotations

import logging
from typing import Any

from ..clock import utc_iso
from ..config import Settings
from ..data.dhan_client import DhanAPIError, DhanAuthError
from ..data.instruments import InstrumentMaster
from ..errors import AppError

logger = logging.getLogger(__name__)

DEFAULT_SEGMENTS = ("NSE_EQ", "NSE_FNO", "IDX_I")
_SEARCH_LIMIT = 5_000_000  # effectively "everything in the CSV"


def instrument_id(item: dict[str, Any]) -> str:
    """Stable id: segment|symbol|instrument|security_id|expiry|strike|opt."""
    return "|".join(
        str(item.get(k) or "")
        for k in ("segment", "symbol", "instrument", "security_id", "expiry", "strike", "option_type")
    )


def sync_instrument_master(log, params: dict[str, Any]) -> dict[str, Any]:
    """Job fn: optionally refresh master CSVs, then project them into SQLite.

    params: {segments?: [...], refresh?: bool}
    """
    from ..db import Database

    settings = Settings.load()
    segments = [str(s).upper() for s in (params.get("segments") or DEFAULT_SEGMENTS)]
    refresh = bool(params.get("refresh", True))
    master = InstrumentMaster(settings.data_dir / "instruments")
    db = Database(settings.data_dir / "algo.db")

    synced_at = utc_iso()
    per_segment: list[dict[str, Any]] = []
    total_rows = 0

    for i, seg in enumerate(segments):
        if refresh and settings.has_dhan_credentials:
            try:
                log(f"Refreshing {seg} master from Dhan…")
                master.refresh(
                    seg,
                    settings.dhan_access_token,
                    settings.dhan_client_id,
                    base_url=settings.api_base,
                )
            except (DhanAuthError, DhanAPIError) as exc:
                # Fall back to the cached CSV rather than failing the whole sync.
                log(f"{seg} refresh failed ({exc}); using cached CSV if present")
        try:
            items = master.search("", segments=(seg,), limit=_SEARCH_LIMIT, mode="all")
        except FileNotFoundError:
            log(f"No cached CSV for {seg} — skipped")
            per_segment.append({"segment": seg, "rows": 0, "cached": False})
            continue
        rows = upsert_instruments(db, items, synced_at)
        total_rows += rows
        per_segment.append({"segment": seg, "rows": rows, "cached": True})
        log(f"{seg}: upserted {rows} instruments", int(100 * (i + 1) / len(segments)))

    return {"segments": per_segment, "total_rows": total_rows, "synced_at": synced_at}


def _str_or_none(it: dict[str, Any], key: str) -> str | None:
    """str(value) when the key holds a value (0 included), else None."""
    return str(it[key]) if it.get(key) is not None else None


def _text_or_none(it: dict[str, Any], key: str) -> str | None:
    """The text, or None when it is missing or blank (0 counts as blank)."""
    return str(it.get(key) or "") or None


def _instrument_row(it: dict[str, Any], synced_at: str) -> tuple:
    return (
        instrument_id(it),
        str(it.get("symbol") or "").upper(),
        it.get("name"),
        str(it.get("segment") or ""),
        str(it.get("instrument") or "").upper(),
        _text_or_none(it, "security_id"),
        int(it["lot_size"]) if it.get("lot_size") is not None else None,
        _str_or_none(it, "tick_size"),
        _str_or_none(it, "expiry"),
        _str_or_none(it, "strike"),
        _text_or_none(it, "option_type"),
        _text_or_none(it, "underlying"),
        _str_or_none(it, "margin_pct"),
        None,
        None,
        synced_at,
        str(it.get("kind") or "contract"),
    )


def upsert_instruments(db, items: list[dict[str, Any]], synced_at: str) -> int:
    rows = [_instrument_row(it, synced_at) for it in items]
    if not rows:
        return 0
    with db.transaction() as conn:
        conn.executemany(
            """
            INSERT INTO instruments
                (instrument_id, symbol, name, segment, instrument_type, security_id,
                 lot_size, tick_size, expiry, strike, option_type, underlying,
                 margin_pct, valid_from, valid_to, master_synced_at, kind)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(instrument_id) DO UPDATE SET
                symbol = excluded.symbol,
                name = excluded.name,
                instrument_type = excluded.instrument_type,
                security_id = excluded.security_id,
                lot_size = excluded.lot_size,
                tick_size = excluded.tick_size,
                expiry = excluded.expiry,
                strike = excluded.strike,
                option_type = excluded.option_type,
                underlying = excluded.underlying,
                margin_pct = excluded.margin_pct,
                master_synced_at = excluded.master_synced_at,
                kind = excluded.kind
            """,
            rows,
        )
    return len(rows)


def _row_to_dict(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "instrument_id": r["instrument_id"],
        "symbol": r["symbol"],
        "name": r["name"],
        "segment": r["segment"],
        "instrument_type": r["instrument_type"],
        "security_id": r["security_id"],
        "lot_size": r["lot_size"],
        "tick_size": str(r["tick_size"]) if r["tick_size"] is not None else None,
        "expiry": r["expiry"],
        "strike": str(r["strike"]) if r["strike"] is not None else None,
        "option_type": r["option_type"],
        "underlying": r["underlying"],
        "margin_pct": str(r["margin_pct"]) if r["margin_pct"] is not None else None,
        "kind": r["kind"],
        "master_synced_at": r["master_synced_at"],
    }


def list_instruments(
    db,
    *,
    q: str = "",
    segment: str | None = None,
    instrument_type: str | None = None,
    after: tuple[str, str] | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Ordered by (symbol, instrument_id); `after` enables keyset pagination."""
    where: list[str] = []
    args: list[Any] = []
    if q:
        where.append("(symbol LIKE ? OR UPPER(COALESCE(name, '')) LIKE ?)")
        like = f"%{q.upper()}%"
        args.extend([like, like])
    if segment:
        where.append("segment = ?")
        args.append(segment.upper())
    if instrument_type:
        where.append("instrument_type = ?")
        args.append(instrument_type.upper())
    if after is not None:
        where.append("(symbol > ? OR (symbol = ? AND instrument_id > ?))")
        args.extend([after[0].upper(), after[0].upper(), after[1]])
    sql = "SELECT * FROM instruments"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY symbol, instrument_id LIMIT ?"
    args.append(limit)
    with db.connection() as conn:
        cur = conn.execute(sql, args)
        return [_row_to_dict(dict(row)) for row in cur.fetchall()]


def get_instrument(db, instrument_id_: str) -> dict[str, Any] | None:
    with db.connection() as conn:
        cur = conn.execute("SELECT * FROM instruments WHERE instrument_id = ?", (instrument_id_,))
        row = cur.fetchone()
        if row is None:
            return None
        return _row_to_dict(dict(row))


def require_instrument(db, instrument_id_: str) -> dict[str, Any]:
    found = get_instrument(db, instrument_id_)
    if found is None:
        raise AppError(
            f"Unknown instrument {instrument_id_!r}",
            error_code="NOT_FOUND",
            http_status=404,
        )
    return found
