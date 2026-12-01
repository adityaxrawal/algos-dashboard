"""SER-* endpoints: alternative-data series (docs/api/reference.md)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ..data.series import SeriesStore
from .common import data_dir, db

router = APIRouter(prefix="/api/v1")


class SeriesCsv(BaseModel):
    model_config = ConfigDict(extra="ignore")

    csv: str


def _store() -> SeriesStore:
    return SeriesStore(db(), inbox_dir=data_dir() / "series_inbox")


@router.get("/data-series")
def list_series() -> dict[str, Any]:
    """SER-01 — stored series with row counts and date range."""
    return {"items": _store().list()}


# declared before /data-series/{name} so "inbox" is never read as a series name
@router.post("/data-series/inbox/import")
def import_inbox() -> dict[str, Any]:
    """SER-04 — import every `<name>.csv` in `<data_dir>/series_inbox/` (successes move to `done/`, failures stay)."""
    return _store().import_inbox()


@router.put("/data-series/{name}")
def put_series(name: str, body: SeriesCsv) -> dict[str, Any]:
    """SER-02 — create or upsert-by-date from CSV text `date,value`."""
    return _store().import_csv(name, body.csv)


@router.delete("/data-series/{name}", status_code=204)
def delete_series(name: str) -> None:
    """SER-03 — delete a series."""
    _store().delete(name)
