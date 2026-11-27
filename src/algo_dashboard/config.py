"""Environment-driven configuration."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def validate_safe_name(value: str, label: str = "name") -> str:
    """Reject empty names, '.', '..', path separators, and unsafe characters."""
    if (
        not value
        or value in {".", ".."}
        or ".." in value
        or "/" in value
        or "\\" in value
        or not _SAFE_NAME_RE.fullmatch(value)
    ):
        raise ValueError(f"invalid {label}: {value!r}")
    return value


def ensure_within(path: Path, base_dir: Path) -> Path:
    """Ensure ``path`` resolves inside ``base_dir``."""
    resolved_base = base_dir.resolve()
    resolved_path = path.resolve()
    if not resolved_path.is_relative_to(resolved_base):
        raise ValueError(f"path {path} escapes base directory {base_dir}")
    return path


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader (no external dependency)."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        k = key.strip()
        v = value.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        elif " #" in v:
            v = v.split(" #", 1)[0].strip()
        if k:
            os.environ.setdefault(k, v)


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
        cap_raw = os.environ.get("PAPER_CAPITAL", "300000").strip()
        try:
            paper_capital = float(cap_raw)
        except ValueError as exc:
            raise ValueError(f"invalid PAPER_CAPITAL={cap_raw!r}") from exc
        if paper_capital <= 0:
            raise ValueError(f"PAPER_CAPITAL must be > 0, got {paper_capital}")
        return cls(
            dhan_client_id=os.environ.get("DHAN_CLIENT_ID", ""),
            dhan_access_token=os.environ.get("DHAN_ACCESS_TOKEN", ""),
            paper_capital=paper_capital,
            data_dir=Path(os.environ.get("ALGO_DATA_DIR", "data")),
            live_trading_enabled=live_raw in ("1", "true", "yes", "on"),
        )

    @property
    def has_dhan_credentials(self) -> bool:
        return bool(self.dhan_client_id and self.dhan_access_token)
