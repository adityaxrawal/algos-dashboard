"""M32.1 — the one owner of data-directory paths.

Curated paths are unchanged on disk (`<data>/<timeframe>/<SYMBOL>.parquet`, `<data>/fno/…`), so nothing moves under a
running fetch. New zones: `<data>/raw/` (immutable source responses, M32.3) and `<data>/state/` (cross-process state:
the Dhan budget, the server lock, the live-capture database). Every name is checked to stay inside the data root."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..config import ensure_within, validate_safe_name, validate_symbol


@dataclass(frozen=True)
class DataLayout:
    root: Path

    def __init__(self, root: str | Path) -> None:
        object.__setattr__(self, "root", Path(root))

    def _zone(self, *parts: str) -> Path:
        return ensure_within(self.root.joinpath(*parts), self.root)

    # curated (unchanged on disk)
    def bars_dir(self, timeframe: str) -> Path:
        validate_safe_name(timeframe, "timeframe")
        return self._zone(timeframe)

    def bars(self, symbol: str, timeframe: str) -> Path:
        validate_symbol(symbol)
        return ensure_within(self.bars_dir(timeframe) / f"{symbol}.parquet", self.root)

    def fno(self) -> Path:
        return self._zone("fno")

    def futures(self) -> Path:
        return self._zone("futures")

    def instruments(self) -> Path:
        return self._zone("instruments")

    def universes(self) -> Path:
        return self._zone("universes")

    def logs(self) -> Path:
        return self._zone("logs")

    def reports(self, name: str | None = None) -> Path:
        if name is None:
            return self._zone("reports")
        validate_safe_name(name, "report name")
        return self._zone("reports", name)

    # new zones (M32)
    def raw_root(self) -> Path:
        return self._zone("raw")

    def raw(self, source: str, dataset: str) -> Path:
        validate_safe_name(source, "raw source")
        validate_safe_name(dataset, "raw dataset")
        return self._zone("raw", source, dataset)

    def reference(self, name: str) -> Path:
        validate_safe_name(name, "reference file")
        return self._zone("reference", name)

    def state(self, name: str) -> Path:
        validate_safe_name(name, "state file")
        return self._zone("state", name)

    def live_db(self) -> Path:
        return self.state("live.db")

    def server_lock(self) -> Path:
        return self.state("server.lock")

    def budget_db(self) -> Path:
        return self.state("dhan_budget.db")
