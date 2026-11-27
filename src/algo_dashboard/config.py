"""Environment-driven configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader (no external dependency)."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


@dataclass
class Settings:
    dhan_client_id: str = ""
    dhan_access_token: str = ""
    paper_capital: float = 300_000.0
    data_dir: Path = field(default_factory=lambda: Path("data"))
    api_base: str = "https://api.dhan.co/v2"
    live_trading_enabled: bool = False

    @classmethod
    def load(cls, env_file: str | Path = ".env") -> Settings:
        _load_dotenv(Path(env_file))
        live_raw = os.environ.get("LIVE_TRADING_ENABLED", "").strip().lower()
        return cls(
            dhan_client_id=os.environ.get("DHAN_CLIENT_ID", ""),
            dhan_access_token=os.environ.get("DHAN_ACCESS_TOKEN", ""),
            paper_capital=float(os.environ.get("PAPER_CAPITAL", "300000")),
            data_dir=Path(os.environ.get("ALGO_DATA_DIR", "data")),
            live_trading_enabled=live_raw in ("1", "true", "yes", "on"),
        )

    @property
    def has_dhan_credentials(self) -> bool:
        return bool(self.dhan_client_id and self.dhan_access_token)
