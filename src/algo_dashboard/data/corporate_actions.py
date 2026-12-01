"""Corporate actions and the daily-volume basis.

Verified on live Dhan data (2026-12-01): daily AND intraday prices are back-adjusted for splits and bonus issues, so
prices need no correction. Volumes differ by timeframe: intraday volume is adjusted to today's share count, but DAILY
volume is raw (pre-event days are in old shares — e.g. TATASTEEL daily volume 5.3M the day before its 10:1 split, 52.5M
in intraday-summed terms). Anything that reads daily volume across an event (liquidity filters, participation caps,
volume signals) is wrong by the split factor unless it is re-based, which is what `adjust_daily_volume` does.

`factor` = new shares per old share: a 10:1 split is 10, a 1:1 bonus is 2, a 1:2 bonus is 1.5. Dividends do not change
share count and are not modelled here.
"""

from __future__ import annotations

import math
import sqlite3
import uuid
from datetime import date, datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from ..db import Database
from ..errors import AppError

KINDS = ("split", "bonus")
MAX_FACTOR = 100.0
COMMON_FACTORS = (1.5, 2, 3, 4, 5, 10, 20)


def _check_factor(factor: float) -> float:
    f = float(factor)
    if not (0 < f <= MAX_FACTOR) or math.isclose(f, 1.0):
        raise ValueError(f"factor must be in (0, {MAX_FACTOR:g}] and not 1 (new shares per old share)")
    return f


def adjust_daily_volume(frame: pd.DataFrame, actions: list[dict[str, Any]]) -> pd.DataFrame:
    """Copy of `frame` whose volume on days BEFORE each ex-date is multiplied by that action's factor (compounding)."""
    if frame.empty or not actions or "volume" not in frame:
        return frame.copy() if not frame.empty else frame
    out = frame.copy()
    idx = pd.DatetimeIndex(out.index)
    days = (idx.tz_localize(None) if idx.tz is not None else idx).normalize()
    scale = np.ones(len(out))
    for a in actions:
        factor = _check_factor(a["factor"])
        scale = np.where(days < pd.Timestamp(a["ex_date"]), scale * factor, scale)
    out["volume"] = out["volume"].astype("float64") * scale
    return out


def detect_volume_steps(frame: pd.DataFrame, window: int = 10, min_ratio: float = 1.8) -> list[dict[str, Any]]:
    """Dates where the median daily volume of the next `window` days differs from the previous `window` by >= min_ratio.

    A SUGGESTION list: a persistent step in raw daily volume is what an un-modelled split/bonus looks like, but a
    genuine change of interest (index inclusion, takeover) looks the same. Confirm before recording an action.
    """
    if "volume" not in frame or len(frame) < 2 * window + 1:
        return []
    v = frame["volume"].to_numpy(dtype=float)
    cands: list[tuple[int, float]] = []
    for t in range(window, len(v) - window + 1):
        before, after = float(np.median(v[t - window:t])), float(np.median(v[t:t + window]))
        if before <= 0 or after <= 0:
            continue
        r = after / before
        if r >= min_ratio or r <= 1.0 / min_ratio:
            cands.append((t, r))
    out: list[dict[str, Any]] = []
    group: list[tuple[int, float]] = []

    def flush() -> None:
        if not group:
            return
        t, r = max(group, key=lambda c: abs(math.log(c[1])))
        near = min(COMMON_FACTORS, key=lambda f: abs(math.log(r / f))) if r > 1 else None
        out.append({
            "date": pd.Timestamp(frame.index[t]).isoformat(), "ratio": float(r), "direction": "up" if r > 1 else "down",
            "suggested_factor": near if near is not None and abs(math.log(r / near)) < math.log(1.25) else None,
        })

    for c in cands:
        if group and c[0] - group[-1][0] > window:
            flush()
            group = []
        group.append(c)
    flush()
    return out


class CorporateActionStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _row(r: sqlite3.Row) -> dict[str, Any]:
        return {k: r[k] for k in ("id", "symbol", "ex_date", "kind", "factor", "note", "source", "created_at")}

    def add(self, symbol: str, ex_date: str, kind: str, factor: float, note: str = "", source: str = "manual") -> dict[str, Any]:
        sym = str(symbol or "").strip().upper()
        if not sym:
            raise AppError("symbol is required", error_code="INVALID_PARAMS", http_status=400)
        try:
            ex = date.fromisoformat(str(ex_date).strip()).isoformat()
        except ValueError as exc:
            raise AppError("ex_date must be YYYY-MM-DD", error_code="INVALID_PARAMS", http_status=400) from exc
        if kind not in KINDS:
            raise AppError(f"kind must be one of {', '.join(KINDS)}", error_code="INVALID_PARAMS", http_status=400)
        try:
            f = _check_factor(factor)
        except (ValueError, TypeError) as exc:
            raise AppError(str(exc), error_code="INVALID_PARAMS", http_status=400) from exc
        rid = f"ca-{uuid.uuid4().hex[:10]}"
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            with self.db.transaction() as conn:
                conn.execute(
                    "INSERT INTO corporate_actions (id, symbol, ex_date, kind, factor, note, source, created_at) VALUES (?,?,?,?,?,?,?,?)",
                    (rid, sym, ex, kind, f, note or "", source, now),
                )
        except sqlite3.IntegrityError as exc:
            raise AppError(f"{sym} already has a {kind} on {ex}", error_code="CONFLICT", http_status=409) from exc
        return {"id": rid, "symbol": sym, "ex_date": ex, "kind": kind, "factor": f, "note": note or "", "source": source, "created_at": now}

    def list(self, symbol: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM corporate_actions", ()
        if symbol:
            sql, args = sql + " WHERE symbol = ?", (symbol.strip().upper(),)
        with self.db.connection() as conn:
            return [self._row(r) for r in conn.execute(sql + " ORDER BY symbol, ex_date", args)]

    def actions_for(self, symbol: str) -> list[dict[str, Any]]:
        return [{"ex_date": r["ex_date"], "factor": r["factor"]} for r in self.list(symbol)]

    def delete(self, action_id: str) -> None:
        with self.db.transaction() as conn:
            n = conn.execute("DELETE FROM corporate_actions WHERE id = ?", (action_id,)).rowcount
        if n == 0:
            raise AppError(f"Unknown corporate action {action_id!r}", error_code="NOT_FOUND", http_status=404)
