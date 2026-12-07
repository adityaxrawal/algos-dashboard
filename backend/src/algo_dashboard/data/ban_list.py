"""NSE F&O Ban List loader and cache (`fo_secban_<DDMMYYYY>.csv`)."""

from __future__ import annotations

import csv
import io
from datetime import date
from pathlib import Path


class FnOBanList:
    """Tracks securities in NSE F&O ban period (>=95% MWPL)."""

    def __init__(self, cache_dir: str | Path = "data/ban_list") -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._cache: dict[date, set[str]] = {}

    @staticmethod
    def parse_csv(text: str) -> set[str]:
        """Parse NSE `fo_secban_<DDMMYYYY>.csv` text into uppercase symbols."""
        banned: set[str] = set()
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if not lines:
            return banned
        # NSE format can have a header line like "Securities in Ban For Trade Date ..."
        if "," not in lines[0] and len(lines) > 1:
            lines = lines[1:]
        if not lines:
            return banned
        first_lower = lines[0].lower()
        if "symbol" in first_lower or "security" in first_lower:
            reader = csv.DictReader(io.StringIO("\n".join(lines)))
            for row in reader:
                for key in row:
                    if key and ("symbol" in key.lower() or "security" in key.lower()):
                        val = (row.get(key) or "").strip().upper()
                        if val and not val.startswith("SECURITIES"):
                            banned.add(val)
                        break
            if banned:
                return banned
        # Fallback: second column or single token per line (e.g. "1,IDEA" or "IDEA")
        for ln in lines:
            parts = [p.strip().upper() for p in ln.split(",") if p.strip()]
            if not parts:
                continue
            cand = parts[-1] if parts[0].isdigit() and len(parts) > 1 else parts[0]
            if cand and not cand.startswith("SECURITIES") and cand not in ("SYMBOL", "SR NO", "S.NO"):
                banned.add(cand)
        return banned

    def save_for_date(self, for_date: date, csv_text: str) -> set[str]:
        syms = self.parse_csv(csv_text)
        p = self.cache_dir / f"fo_secban_{for_date.strftime('%d%m%Y')}.csv"
        p.write_text(csv_text)
        self._cache[for_date] = syms
        return syms

    def load_for_date(self, for_date: date) -> set[str]:
        if for_date in self._cache:
            return set(self._cache[for_date])
        p = self.cache_dir / f"fo_secban_{for_date.strftime('%d%m%Y')}.csv"
        if not p.exists():
            return set()
        syms = self.parse_csv(p.read_text())
        self._cache[for_date] = syms
        return set(syms)

    def is_banned(self, symbol: str, for_date: date) -> bool:
        return symbol.strip().upper() in self.load_for_date(for_date)
